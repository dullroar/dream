"""Tests for the secret filter.

Run me when: I change src/dream/redact.py.

Each secret-like string is built at run time from parts, so that no tracked
file contains a complete one.
"""
import hashlib
import unittest
from pathlib import Path, PureWindowsPath

from dream import redact

DASHES = "-" * 5
BODY = "a1B2c3D4e5F6g7H8" * 3


def anthropic_key():
    return "sk-" + "ant-" + BODY


def openai_key():
    return "sk-" + "proj-" + BODY


def github_token():
    return "gh" + "p_" + BODY[:36]


def github_pat():
    return "github" + "_pat_" + BODY[:30]


def aws_key():
    return "AK" + "IA" + "Q7RZ2M4X" * 2


def key_block(end=True):
    lines = [DASHES + "BEGIN RSA " + "PRIVATE KEY" + DASHES, BODY, BODY]
    if end:
        lines.append(DASHES + "END RSA " + "PRIVATE KEY" + DASHES)
    return "\n".join(lines)


def random_value():
    return hashlib.sha256(b"synthetic test value").hexdigest()


def pass_line(value):
    return "pass" + "word" + " = " + value


class RedactTests(unittest.TestCase):
    def assert_one(self, text, kind, value, line=1):
        clean, findings = redact.redact(text)
        self.assertNotIn(value, clean)
        self.assertIn(f"[REDACTED:{kind}]", clean)
        self.assertEqual([(f.kind, f.line) for f in findings], [(kind, line)])
        return clean, findings

    # The required tests

    def test_secret_removed_and_counted(self):
        values = [anthropic_key(), github_token(), aws_key()]
        text = "\n".join(
            [
                "# Notes",
                "The key is " + values[0] + " for the service.",
                "No secret on this line.",
                "git remote uses " + values[1],
                "id: " + values[2],
                "",
            ]
        )
        clean, findings = redact.redact(text)
        for value in values:
            self.assertNotIn(value, clean)
        self.assertEqual(len(findings), 3)
        self.assertEqual(
            [(f.kind, f.line) for f in findings],
            [("api-key", 2), ("github-token", 4), ("aws-access-key", 5)],
        )
        self.assertEqual(
            clean.splitlines()[1], "The key is [REDACTED:api-key] for the service."
        )
        self.assertIn("No secret on this line.", clean)
        self.assertEqual(clean.count("\n"), text.count("\n"))

    def test_env_file_excluded(self):
        restricted = [
            ".env",
            ".env.local",
            ".env.production",
            "config/.env",
            "server.pem",
            "tls/site.key",
            "id_rsa",
            "id_rsa.pub",
            "cert.pfx",
            "cert.p12",
            "credentials.json",
            "credentials-prod.json",
            "auth.json",
            ".netrc",
            ".npmrc",
            ".pypirc",
            "SERVER.PEM",
        ]
        for name in restricted:
            with self.subTest(name=name):
                self.assertTrue(redact.is_restricted_path(name))
        self.assertTrue(redact.is_restricted_path(Path("repo") / "deep" / ".env"))
        self.assertTrue(redact.is_restricted_path(PureWindowsPath("C:/repo/.env")))
        self.assertTrue(redact.is_restricted_path("repo\\sub\\.env"))
        allowed = [
            ".env.example",
            "config/.env.example",
            "environment.md",
            "env",
            "keys.md",
            "auth.json.md",
            "memory/credentials.md",
            "README.md",
            "",
        ]
        for name in allowed:
            with self.subTest(name=name):
                self.assertFalse(redact.is_restricted_path(name))

    def test_report_has_no_secret_value(self):
        secret = random_value()
        values = [anthropic_key(), secret, key_block()]
        text = "\n".join(
            [values[0], pass_line(secret), values[2], "api_" + "token: " + github_pat()]
        )
        values.append(github_pat())
        clean, findings = redact.redact(text)
        self.assertEqual(len(findings), 4)
        report = repr(findings) + "".join(str(tuple(f)) for f in findings)
        for value in values:
            self.assertNotIn(value, report)
            self.assertNotIn(value, clean)
        self.assertNotIn(BODY, report)
        self.assertNotIn(BODY, clean)
        for finding in findings:
            self.assertEqual(finding._fields, ("kind", "line", "fingerprint"))
            self.assertRegex(finding.fingerprint, r"^[0-9a-f]{8}$")
        self.assertEqual(
            findings[0].fingerprint,
            hashlib.sha256(values[0].encode("utf-8")).hexdigest()[:8],
        )
        result = redact.classify(text, strict=True)
        for value in values:
            self.assertNotIn(value, repr(result))

    def test_strict_mode_fails_closed(self):
        secret = github_token()
        text = "Line one.\ntoken " + secret + "\nLine three.\n"
        strict = redact.classify(text, strict=True)
        self.assertTrue(strict.excluded)
        self.assertEqual(strict.text, "")
        self.assertEqual([(f.kind, f.line) for f in strict.findings], [("github-token", 2)])
        self.assertNotIn(secret, repr(strict))

        loose = redact.classify(text, strict=False)
        self.assertFalse(loose.excluded)
        self.assertEqual(loose.text, "Line one.\ntoken [REDACTED:github-token]\nLine three.\n")
        self.assertEqual(loose.findings, strict.findings)

        for mode in (True, False):
            safe = redact.classify("Plain text.\n", strict=mode)
            self.assertFalse(safe.excluded)
            self.assertEqual(safe.text, "Plain text.\n")
            self.assertEqual(safe.findings, ())

    def test_same_input_same_output(self):
        text = "\n".join(
            [
                key_block(),
                "Authorization: Bearer " + BODY,
                pass_line("'" + random_value()[:12] + "'"),
                "first " + aws_key() + " second " + openai_key(),
                "client_" + "secret=" + random_value(),
            ]
        )
        first = redact.redact(text)
        for _ in range(3):
            self.assertEqual(redact.redact(text), first)
        self.assertEqual(redact.classify(text, True), redact.classify(text, True))
        self.assertEqual(redact.classify(text, False), redact.classify(text, False))
        # A second pass over clean text finds nothing and changes nothing.
        self.assertEqual(redact.redact(first[0]), (first[0], []))

    # More tests

    def test_private_key_block(self):
        block = key_block()
        text = "before\n" + block + "\nafter\n"
        clean, _ = self.assert_one(text, "private-key", BODY, line=2)
        self.assertEqual(clean, "before\n[REDACTED:private-key]\nafter\n")

    def test_private_key_block_without_end(self):
        text = "before\n" + key_block(end=False) + "\nmore " + BODY
        clean, _ = self.assert_one(text, "private-key", BODY, line=2)
        self.assertEqual(clean, "before\n[REDACTED:private-key]")

    def test_line_number_after_block(self):
        text = key_block() + "\n" + aws_key() + "\n"
        _, findings = redact.redact(text)
        self.assertEqual(
            [(f.kind, f.line) for f in findings], [("private-key", 1), ("aws-access-key", 5)]
        )

    def test_provider_keys(self):
        for value in (anthropic_key(), openai_key(), "sk-" + BODY, "AI" + "za" + BODY[:35]):
            with self.subTest(length=len(value)):
                self.assert_one("key " + value + " end", "api-key", value)

    def test_github_tokens(self):
        for value in (github_token(), github_pat()):
            with self.subTest(length=len(value)):
                self.assert_one("see " + value, "github-token", value)

    def test_bearer_token(self):
        clean, _ = self.assert_one("Authorization: Bearer " + BODY, "bearer-token", BODY)
        self.assertEqual(clean, "Authorization: Bearer [REDACTED:bearer-token]")

    def test_password_assignment(self):
        cases = {
            pass_line("hunter-" + "42"): "pass" + "word = [REDACTED:password]",
            "DB_PASS" + "WORD: \"two words\"": "DB_PASS" + "WORD: \"[REDACTED:password]\"",
            "pw" + "d='x9'": "pw" + "d='[REDACTED:password]'",
        }
        for text, expected in cases.items():
            with self.subTest(expected=expected):
                clean, findings = redact.redact(text)
                self.assertEqual(clean, expected)
                self.assertEqual([f.kind for f in findings], ["password"])

    def test_password_placeholder_kept(self):
        for value in ("<your-value>", "${DB_PASS}", "$DB_PASS", "{{ value }}", "null"):
            with self.subTest(value=value):
                text = pass_line(value)
                self.assertEqual(redact.redact(text), (text, []))

    def test_high_entropy_after_key_name(self):
        value = random_value()
        clean, _ = self.assert_one("client_" + "secret = \"" + value + "\"", "high-entropy", value)
        self.assertEqual(clean, "client_" + "secret = \"[REDACTED:high-entropy]\"")

    def test_low_entropy_values_kept(self):
        for text in (
            "token = required",
            "auth: see_the_configuration_guide_for_details",
            "secret = " + "a" * 40,
            "The commit is " + random_value() + ".",
            "Read the token budget in docs/budget.md.",
        ):
            with self.subTest(text=text[:20]):
                self.assertEqual(redact.redact(text), (text, []))

    def test_overlap_gives_one_finding(self):
        value = anthropic_key()
        clean, _ = self.assert_one("api_" + "key = " + value, "api-key", value)
        self.assertEqual(clean, "api_" + "key = [REDACTED:api-key]")

    def test_fingerprint_same_for_same_value(self):
        value = aws_key()
        _, findings = redact.redact(value + "\n" + value + "\n" + github_token())
        self.assertEqual(findings[0].fingerprint, findings[1].fingerprint)
        self.assertNotEqual(findings[0].fingerprint, findings[2].fingerprint)

    def test_empty_text(self):
        self.assertEqual(redact.redact(""), ("", []))
        self.assertEqual(redact.classify("", True), redact.Classification("", (), False))

    def test_docstring_states_the_limit(self):
        self.assertIn("defense in depth", redact.__doc__)
        self.assertIn("does not prove", redact.__doc__)


if __name__ == "__main__":
    unittest.main()
