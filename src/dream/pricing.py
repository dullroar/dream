"""The price table: the documented prices of each provider and model.

The default table is `data/pricing.toml` in the package. The user can replace it with
a file `pricing.toml` in `userdirs.config_dir()`. The user file replaces the full table.

The tool stops when it cannot establish a price. Thus each failure in this module is a
`BudgetError`: a table that cannot be read, a model that is not in the table, a mode
that is not known.
"""
from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path
from typing import Any

from dream import userdirs
from dream.errors import BudgetError

PRICING_FILE_NAME = "pricing.toml"
DEFAULT_TABLE_PATH = Path(__file__).parent / "data" / PRICING_FILE_NAME
TABLE_VERSION = 1

# The modes. `standard` is one request at a time. `batch` is the Batch API.
MODE_STANDARD = "standard"
MODE_BATCH = "batch"
MODES = (MODE_STANDARD, MODE_BATCH)

_TOP_LEVEL_KEYS = ("version", "unit_tokens")
_PRICE_KEYS = tuple(f"{mode}_{kind}" for mode in MODES for kind in ("input", "output"))


@dataclass(frozen=True)
class Price:
    """The price of one model in one mode, for one size of request.

    `input` and `output` are the prices for `unit_tokens` tokens. `date` is the date
    on which the prices were read from `source`.
    """

    provider: str
    model: str
    mode: str
    input: float
    output: float
    unit_tokens: int
    currency: str
    date: str
    source: str

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        """The cost of the given numbers of tokens, in `currency`."""
        return (input_tokens * self.input + output_tokens * self.output) / self.unit_tokens


@dataclass(frozen=True)
class _Tier:
    max_input_tokens: int | None
    prices: dict[str, float]


@dataclass(frozen=True)
class _Model:
    currency: str
    date: str
    source: str
    tiers: tuple[_Tier, ...]


@dataclass(frozen=True)
class PriceTable:
    """A validated price table. `path` is the file that it came from."""

    path: Path
    unit_tokens: int
    models: dict[tuple[str, str], _Model]

    def entries(self) -> list[tuple[str, str]]:
        """The (provider, model) pairs of the table, in sorted order."""
        return sorted(self.models)

    def price(self, provider: str, model: str, mode: str, input_tokens: int = 0) -> Price:
        """The price of `model` in `mode` for a request with `input_tokens` input tokens.

        A mode that is not known, or a model that is not in the table, raises `BudgetError`.
        """
        if mode not in MODES:
            raise BudgetError(f"cannot establish a price: the mode {mode!r} is not known")
        entry = self.models.get((provider, model))
        if entry is None:
            raise BudgetError(
                f"cannot establish a price: the model {model!r} of the provider {provider!r} "
                f"is not in the price table {self.path}. Add the model to a file "
                f"{PRICING_FILE_NAME} in the configuration directory, with the documented prices."
            )
        tier = entry.tiers[-1]
        for candidate in entry.tiers:
            if candidate.max_input_tokens is None or input_tokens <= candidate.max_input_tokens:
                tier = candidate
                break
        return Price(
            provider=provider,
            model=model,
            mode=mode,
            input=tier.prices[f"{mode}_input"],
            output=tier.prices[f"{mode}_output"],
            unit_tokens=self.unit_tokens,
            currency=entry.currency,
            date=entry.date,
            source=entry.source,
        )


def user_table_path() -> Path:
    """The path of the price table of the user. The file is optional."""
    return userdirs.config_dir() / PRICING_FILE_NAME


def table_path() -> Path:
    """The path of the price table in use: the user file if it exists, else the default."""
    user = user_table_path()
    return user if user.is_file() else DEFAULT_TABLE_PATH


def load_table(path: Path | None = None) -> PriceTable:
    """Load and validate a price table. Without `path`, load the table in use."""
    path = Path(path) if path is not None else table_path()
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except OSError as exc:
        raise BudgetError(f"cannot establish a price: cannot read the price table {path}: {exc}") from exc
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise BudgetError(f"cannot establish a price: the price table {path} is not valid TOML: {exc}") from exc
    return _parse(data, path)


def price(
    provider: str,
    model: str,
    mode: str,
    input_tokens: int = 0,
    table: PriceTable | None = None,
) -> Price:
    """The price of `model` in `mode`. See `PriceTable.price`.

    Without `table`, the function loads the table in use.
    """
    table = table if table is not None else load_table()
    return table.price(provider, model, mode, input_tokens)


# ----- validation


def _bad(path: Path, where: str, problem: str) -> BudgetError:
    return BudgetError(f"cannot establish a price: the price table {path}: {where}: {problem}")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _parse(data: dict[str, Any], path: Path) -> PriceTable:
    if data.get("version") != TABLE_VERSION:
        raise _bad(path, "version", f"must be {TABLE_VERSION}")
    unit_tokens = data.get("unit_tokens")
    if not _positive_int(unit_tokens):
        raise _bad(path, "unit_tokens", "must be an integer of 1 or more")
    models: dict[tuple[str, str], _Model] = {}
    for provider, entries in data.items():
        if provider in _TOP_LEVEL_KEYS:
            continue
        if not isinstance(entries, dict):
            raise _bad(path, provider, "is not a known key and is not a provider table")
        for model, entry in entries.items():
            where = f"{provider}.{model}"
            if not isinstance(entry, dict):
                raise _bad(path, where, "must be a table")
            models[(provider, model)] = _parse_model(entry, path, where)
    if not models:
        raise _bad(path, "table", "has no model")
    return PriceTable(path=path, unit_tokens=unit_tokens, models=models)


def _parse_model(entry: dict[str, Any], path: Path, where: str) -> _Model:
    unknown = sorted(set(entry) - {"currency", "date", "source", "tiers"})
    if unknown:
        raise _bad(path, where, f"unknown key {unknown[0]!r}")
    currency, when, source = entry.get("currency"), entry.get("date"), entry.get("source")
    if not _text(currency):
        raise _bad(path, where, "the key 'currency' is necessary")
    # TOML has a date type. Accept it and a string of the form YYYY-MM-DD.
    if isinstance(when, _date):
        when = when.isoformat()
    try:
        _date.fromisoformat(when)
    except (TypeError, ValueError):
        raise _bad(path, where, "the key 'date' is necessary, in the form YYYY-MM-DD") from None
    if not _text(source) or not source.startswith(("https://", "http://")):
        raise _bad(path, where, "the key 'source' is necessary and must be a URL")
    raw_tiers = entry.get("tiers")
    if not isinstance(raw_tiers, list) or not raw_tiers:
        raise _bad(path, where, "one or more 'tiers' tables are necessary")
    tiers: list[_Tier] = []
    for index, raw in enumerate(raw_tiers):
        tier_where = f"{where}.tiers[{index}]"
        if not isinstance(raw, dict):
            raise _bad(path, tier_where, "must be a table")
        unknown = sorted(set(raw) - set(_PRICE_KEYS) - {"max_input_tokens"})
        if unknown:
            raise _bad(path, tier_where, f"unknown key {unknown[0]!r}")
        prices: dict[str, float] = {}
        for key in _PRICE_KEYS:
            value = raw.get(key)
            if not _is_number(value) or value < 0:
                raise _bad(path, tier_where, f"the key {key!r} must be a number of 0 or more")
            prices[key] = float(value)
        limit = raw.get("max_input_tokens")
        last = index == len(raw_tiers) - 1
        if last:
            if limit is not None:
                raise _bad(path, tier_where, "the last tier must not have 'max_input_tokens'")
        else:
            if not _positive_int(limit):
                raise _bad(path, tier_where, "'max_input_tokens' must be an integer of 1 or more")
            if tiers and limit <= tiers[-1].max_input_tokens:
                raise _bad(path, tier_where, "'max_input_tokens' must increase from tier to tier")
        tiers.append(_Tier(max_input_tokens=limit, prices=prices))
    return _Model(currency=currency.strip(), date=when, source=source.strip(), tiers=tuple(tiers))
