"""Tests for the price table, the cost estimate and the cost ceiling.

Run me when: I change src/dream/pricing.py, src/dream/budget.py or src/dream/data/pricing.toml.
"""
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from dream import budget, pricing, state
from dream.errors import EXIT_BUDGET, BudgetError
from dream.prepare import estimate_tokens
from dream.providers.base import RESULT_FAILED, RESULT_SUCCEEDED, ModelRequest, ModelResult

SONNET = "claude-sonnet-5-5"
HAIKU = "claude-haiku-5-5"

USER_TABLE = """\
version = 1
unit_tokens = 1000

[fake.small]
currency = "USD"
date = "2026-01-15"
source = "https://prices.example/small"

[[fake.small.tiers]]
standard_input = 2.0
standard_output = 4.0
batch_input = 1.0
batch_output = 3.0
"""


def request(request_id="r1", model=SONNET, system="s" * 300, user="u" * 2700, max_output_tokens=1000):
    return ModelRequest(
        request_id=request_id,
        model=model,
        system=system,
        user=user,
        schema=None,
        max_output_tokens=max_output_tokens,
    )


def result(request_id="r1", input_tokens=0, output_tokens=0, status=RESULT_SUCCEEDED):
    return ModelResult(
        request_id=request_id, status=status, input_tokens=input_tokens, output_tokens=output_tokens
    )


class PricingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config_dir = Path(tmp.name) / "config"
        self.config_dir.mkdir()
        env = {
            "DREAM_CONFIG_DIR": str(self.config_dir),
            "DREAM_STATE_DIR": str(Path(tmp.name) / "state"),
        }
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)

    def open_store(self):
        store = state.StateStore()
        self.addCleanup(store.close)
        return store

    def new_run(self, store):
        return store.create_run(clone_id="clone-a", mode="now", provider="anthropic")

    def write_user_table(self, text=USER_TABLE):
        (self.config_dir / pricing.PRICING_FILE_NAME).write_text(text, encoding="utf-8")

    # ----- required tests

    def test_estimate_uses_batch_price_only_for_batch(self):
        requests = [request("r1"), request("r2")]
        # Each request: 100 + 900 estimated input tokens and the full 1000 output tokens.
        self.assertEqual(budget.request_input_tokens(requests[0]), 1000)
        standard = budget.estimate(requests, "anthropic", SONNET, pricing.MODE_STANDARD)
        batch = budget.estimate(requests, "anthropic", SONNET, pricing.MODE_BATCH)
        # Standard: 2.00 input and 10.00 output for one million tokens.
        self.assertAlmostEqual(standard.amount, 2 * (1000 * 2.00 + 1000 * 10.00) / 1_000_000)
        # Batch: the documented batch prices 1.00 and 5.00.
        self.assertAlmostEqual(batch.amount, 2 * (1000 * 1.00 + 1000 * 5.00) / 1_000_000)
        self.assertLess(batch.amount, standard.amount)
        self.assertEqual((standard.input_tokens, standard.output_tokens), (2000, 2000))
        self.assertEqual(standard.requests, 2)
        self.assertEqual(standard.currency, "USD")
        # The price in each mode comes from the table, not from a discount.
        self.assertEqual(pricing.price("anthropic", SONNET, "standard").input, 2.00)
        self.assertEqual(pricing.price("anthropic", SONNET, "batch").input, 1.00)

    def test_unknown_model_stops(self):
        with self.assertRaises(BudgetError) as caught:
            pricing.price("anthropic", "no-such-model", pricing.MODE_STANDARD)
        self.assertEqual(caught.exception.exit_code, EXIT_BUDGET)
        self.assertIn("no-such-model", str(caught.exception))
        # A known model of a different provider is not a match.
        with self.assertRaises(BudgetError):
            pricing.price("openai", SONNET, pricing.MODE_STANDARD)
        # The estimate stops also, with requests and with no request.
        with self.assertRaises(BudgetError):
            budget.estimate([request(model="no-such-model")], "anthropic", "no-such-model", "batch")
        with self.assertRaises(BudgetError):
            budget.estimate([], "anthropic", "no-such-model", "batch")
        # The actual cost of an unknown model cannot be recorded, and nothing is stored.
        store = self.open_store()
        run_id = self.new_run(store)
        with self.assertRaises(BudgetError):
            budget.record_actual(
                store, run_id, "extract", [result(input_tokens=5)],
                provider="anthropic", model="no-such-model", mode="batch",
            )
        self.assertEqual(store.list_costs(run_id), [])

    def test_ceiling_blocks_before_call(self):
        store = self.open_store()
        run_id = self.new_run(store)
        provider = mock.Mock()
        requests = [request()]
        estimate = budget.estimate(requests, "anthropic", SONNET, pricing.MODE_STANDARD)
        self.assertGreater(estimate.amount, 0)

        def paid_phase(ceiling):
            budget.check(store, run_id, estimate, ceiling)
            return provider.send(requests[0])

        with self.assertRaises(BudgetError) as caught:
            paid_phase(estimate.amount / 2)
        provider.send.assert_not_called()
        self.assertEqual(caught.exception.exit_code, EXIT_BUDGET)
        self.assertIn("2026-12-02", str(caught.exception))
        self.assertEqual(store.list_costs(run_id), [])
        # A ceiling of zero permits no paid call.
        with self.assertRaises(BudgetError):
            paid_phase(0)
        provider.send.assert_not_called()
        # With a sufficient ceiling the call is made. An estimate equal to the ceiling is permitted.
        paid_phase(estimate.amount)
        provider.send.assert_called_once_with(requests[0])

    def test_price_table_has_date_and_source(self):
        table = pricing.load_table()
        self.assertEqual(table.path, pricing.DEFAULT_TABLE_PATH)
        expected = {
            ("anthropic", "claude-haiku-5-5"),
            ("anthropic", "claude-sonnet-5-5"),
            ("anthropic", "claude-opus-5-5"),
            ("openai", "gpt-5.6-luna"),
            ("openai", "gpt-5.6-terra"),
            ("openai", "gpt-5.6-sol"),
        }
        self.assertEqual(set(table.entries()), expected)
        for provider, model in table.entries():
            for mode in pricing.MODES:
                with self.subTest(provider=provider, model=model, mode=mode):
                    found = table.price(provider, model, mode)
                    self.assertEqual(date.fromisoformat(found.date), date(2026, 12, 2))
                    self.assertTrue(found.source.startswith("https://"))
                    self.assertEqual(found.currency, "USD")
                    self.assertGreater(found.input, 0)
                    self.assertGreater(found.output, found.input)
        # The report line of an estimate always gives the date and the warning.
        line = budget.estimate([request()], "anthropic", SONNET, "batch").report_line()
        self.assertIn("2026-12-02", line)
        self.assertIn("price table", line)
        self.assertIn("out of date", line)
        self.assertIn("https://platform.claude.com/docs/en/about-claude/pricing", line)
        self.assertNotIn("\n", line)

    def test_actual_cost_recorded(self):
        store = self.open_store()
        run_id = self.new_run(store)
        results = [
            result("r1", input_tokens=1000, output_tokens=200),
            # A failed request with token usage is billed.
            result("r2", input_tokens=500, output_tokens=100, status=RESULT_FAILED),
            result("r3", status=RESULT_FAILED),
        ]
        actual = budget.record_actual(
            store, run_id, "extract", results, provider="anthropic", model=SONNET, mode="batch"
        )
        expected = (1500 * 1.00 + 300 * 5.00) / 1_000_000
        self.assertAlmostEqual(actual.amount, expected)
        self.assertEqual((actual.input_tokens, actual.output_tokens), (1500, 300))
        rows = store.list_costs(run_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["phase"], "extract")
        self.assertAlmostEqual(rows[0]["actual"], expected)
        self.assertEqual(rows[0]["currency"], "USD")
        self.assertEqual(rows[0]["price_date"], "2026-12-02")
        self.assertIn("out of date", actual.report_line())
        self.assertIn("2026-12-02", actual.report_line())
        # The cost of a retry of the same phase adds to the stored cost.
        again = budget.record_actual(
            store, run_id, "extract", [result("r3", input_tokens=1000, output_tokens=0)],
            provider="anthropic", model=SONNET, mode="batch",
        )
        self.assertAlmostEqual(again.amount, 1000 * 1.00 / 1_000_000)
        self.assertAlmostEqual(again.phase_total, expected + again.amount)
        self.assertAlmostEqual(store.list_costs(run_id)[0]["actual"], expected + again.amount)

    def test_spent_plus_estimate_compared(self):
        self.write_user_table()
        store = self.open_store()
        run_id = self.new_run(store)
        other_run = self.new_run(store)
        # 1000 input tokens and 1000 output tokens, standard: 2.0 + 4.0 = 6.0.
        estimate = budget.estimate([request(model="small")], "fake", "small", "standard")
        self.assertAlmostEqual(estimate.amount, 6.0)
        ceiling = 10.0
        # Nothing is spent: 0 + 6 is not more than 10.
        budget.check(store, run_id, estimate, ceiling)
        # A stored estimate is not money that was spent.
        budget.record_estimate(store, run_id, "extract", estimate)
        self.assertEqual(store.list_costs(run_id)[0]["estimated"], 6.0)
        self.assertEqual(budget.spent(store, run_id), 0.0)
        budget.check(store, run_id, estimate, ceiling)
        # Spend 3.0 in one phase and 1.0 in a second phase: 4 + 6 is equal to the ceiling.
        budget.record_actual(
            store, run_id, "extract", [result(input_tokens=1000, output_tokens=250)],
            provider="fake", model="small", mode="standard",
        )
        budget.record_actual(
            store, run_id, "consolidate", [result(input_tokens=500)],
            provider="fake", model="small", mode="standard",
        )
        self.assertAlmostEqual(budget.spent(store, run_id), 4.0)
        budget.check(store, run_id, estimate, ceiling)
        # Spend 0.5 more: 4.5 + 6 is more than 10. The estimate alone is below the ceiling.
        budget.record_actual(
            store, run_id, "consolidate", [result(input_tokens=250)],
            provider="fake", model="small", mode="standard",
        )
        self.assertLess(estimate.amount, ceiling)
        with self.assertRaises(BudgetError) as caught:
            budget.check(store, run_id, estimate, ceiling)
        message = str(caught.exception)
        self.assertIn("4.5000", message)
        self.assertIn("6.0000", message)
        self.assertIn("10.0000", message)
        self.assertIn("2026-01-15", message)
        # The cost of a different run does not count.
        budget.check(store, other_run, estimate, ceiling)

    # ----- more tests

    def test_default_table_has_documented_prices(self):
        table = pricing.load_table(pricing.DEFAULT_TABLE_PATH)
        self.assertEqual(table.unit_tokens, 1_000_000)
        expected = {
            ("anthropic", "claude-sonnet-5-5"): (2.00, 10.00, 1.00, 5.00),
            ("anthropic", "claude-opus-5-5"): (4.00, 20.00, 2.00, 10.00),
            ("openai", "gpt-5.6-luna"): (0.20, 1.20, 0.10, 0.60),
            ("openai", "gpt-5.6-terra"): (2.00, 12.00, 1.00, 6.00),
            ("openai", "gpt-5.6-sol"): (5.00, 30.00, 2.50, 15.00),
        }
        for (provider, model), numbers in expected.items():
            standard = table.price(provider, model, "standard")
            batch = table.price(provider, model, "batch")
            self.assertEqual(
                (standard.input, standard.output, batch.input, batch.output), numbers, model
            )

    def test_long_prompt_tier(self):
        table = pricing.load_table()
        low = table.price("anthropic", HAIKU, "standard", 100_000)
        high = table.price("anthropic", HAIKU, "standard", 100_001)
        self.assertEqual((low.input, low.output), (0.10, 0.50))
        self.assertEqual((high.input, high.output), (0.50, 2.50))
        batch_high = table.price("anthropic", HAIKU, "batch", 100_001)
        self.assertEqual((batch_high.input, batch_high.output), (0.25, 1.25))
        # The estimate uses the higher price for a request above the limit.
        big = request(model=HAIKU, system="", user="u" * 300_003, max_output_tokens=10)
        self.assertEqual(estimate_tokens(big.user), 100_001)
        estimate = budget.estimate([big], "anthropic", HAIKU, "standard")
        self.assertAlmostEqual(estimate.amount, (100_001 * 0.50 + 10 * 2.50) / 1_000_000)
        # The actual cost uses the tier of the real input tokens.
        store = self.open_store()
        run_id = self.new_run(store)
        actual = budget.record_actual(
            store, run_id, "extract", [result(input_tokens=200_000, output_tokens=0)],
            provider="anthropic", model=HAIKU, mode="standard",
        )
        self.assertAlmostEqual(actual.amount, 200_000 * 0.50 / 1_000_000)

    def test_schema_counts_as_input(self):
        plain = request()
        with_schema = ModelRequest(
            request_id="r1", model=SONNET, system=plain.system, user=plain.user,
            schema={"type": "object", "properties": {"a": {"type": "string"}}},
            max_output_tokens=1000,
        )
        self.assertGreater(
            budget.request_input_tokens(with_schema), budget.request_input_tokens(plain)
        )

    def test_user_table_replaces_default(self):
        self.write_user_table()
        self.assertEqual(pricing.table_path(), self.config_dir / "pricing.toml")
        found = pricing.price("fake", "small", "batch")
        self.assertEqual((found.input, found.output, found.unit_tokens), (1.0, 3.0, 1000))
        self.assertEqual(found.date, "2026-01-15")
        self.assertEqual(found.source, "https://prices.example/small")
        # The user file replaces the full table: a model of the default table is not known.
        with self.assertRaises(BudgetError) as caught:
            pricing.price("anthropic", SONNET, "batch")
        self.assertIn("pricing.toml", str(caught.exception))

    def test_bad_user_table_stops(self):
        bad_tables = {
            "not toml": "version = [",
            "no version": USER_TABLE.replace("version = 1\n", ""),
            "no date": USER_TABLE.replace('date = "2026-01-15"\n', ""),
            "bad date": USER_TABLE.replace("2026-01-15", "last week"),
            "no source": USER_TABLE.replace('source = "https://prices.example/small"\n', ""),
            "no currency": USER_TABLE.replace('currency = "USD"\n', ""),
            "no batch price": USER_TABLE.replace("batch_output = 3.0\n", ""),
            "negative price": USER_TABLE.replace("batch_output = 3.0", "batch_output = -3.0"),
            "text price": USER_TABLE.replace("batch_output = 3.0", 'batch_output = "3.0"'),
            "unknown key": USER_TABLE + "discount = 0.5\n",
            "no model": "version = 1\nunit_tokens = 1000\n",
            "limit on last tier": USER_TABLE + "max_input_tokens = 5\n",
        }
        for name, text in bad_tables.items():
            with self.subTest(name=name):
                self.write_user_table(text)
                with self.assertRaises(BudgetError):
                    pricing.price("fake", "small", "standard")

    def test_toml_date_value_is_accepted(self):
        self.write_user_table(USER_TABLE.replace('"2026-01-15"', "2026-01-15"))
        self.assertEqual(pricing.price("fake", "small", "standard").date, "2026-01-15")

    def test_unknown_mode_stops(self):
        with self.assertRaises(BudgetError):
            pricing.price("anthropic", SONNET, "now")

    def test_request_for_different_model_stops(self):
        with self.assertRaises(BudgetError):
            budget.estimate([request(model=HAIKU)], "anthropic", SONNET, "standard")

    def test_bad_ceiling_stops(self):
        store = self.open_store()
        run_id = self.new_run(store)
        estimate = budget.estimate([], "anthropic", SONNET, "standard")
        self.assertEqual(estimate.amount, 0.0)
        budget.check(store, run_id, estimate, 0)
        for ceiling in (None, -1.0, float("nan"), float("inf"), True, "2"):
            with self.subTest(ceiling=ceiling):
                with self.assertRaises(BudgetError):
                    budget.check(store, run_id, estimate, ceiling)

    def test_other_currency_is_not_compared(self):
        self.write_user_table(USER_TABLE.replace('"USD"', '"EUR"'))
        store = self.open_store()
        run_id = self.new_run(store)
        estimate = budget.estimate([request(model="small")], "fake", "small", "standard")
        self.assertEqual(estimate.currency, "EUR")
        with self.assertRaises(BudgetError):
            budget.check(store, run_id, estimate, 100.0)
        budget.record_actual(
            store, run_id, "extract", [result(input_tokens=10)],
            provider="fake", model="small", mode="standard",
        )
        with self.assertRaises(BudgetError):
            budget.spent(store, run_id)


if __name__ == "__main__":
    unittest.main()
