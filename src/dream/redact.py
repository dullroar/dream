"""Secret filter. Call these functions before any data leaves the machine.

Redaction is defense in depth. It finds the secret formats that it knows and
some values that look random. It does not prove that data is safe. A secret
in a format that this module does not know stays in the text. The
authorization of the user and the list of restricted files are the primary
controls.

A finding never contains the secret value. It contains the kind, the line
number and a short fingerprint.
"""
from __future__ import annotations

import hashlib
import math
import re
from fnmatch import fnmatchcase
from typing import NamedTuple

# The kinds of finding. The order is the priority when two matches overlap.
KIND_PRIVATE_KEY = "private-key"
KIND_API_KEY = "api-key"
KIND_GITHUB_TOKEN = "github-token"
KIND_AWS_ACCESS_KEY = "aws-access-key"
KIND_BEARER_TOKEN = "bearer-token"
KIND_PASSWORD = "password"
KIND_HIGH_ENTROPY = "high-entropy"

# File names that the tool never reads for transmission. The match is on the
# last part of the path, in lower case.
RESTRICTED_NAME_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "id_rsa*",
    "*.pfx",
    "*.p12",
    "credentials*.json",
    "auth.json",
    ".netrc",
    ".npmrc",
    ".pypirc",
)

# File names that match a pattern above and are not restricted.
UNRESTRICTED_NAMES = frozenset({".env.example"})

# The limits of the high-entropy rule.
ENTROPY_MIN_LENGTH = 20
ENTROPY_MIN_BITS = 3.5

# The number of hexadecimal characters in a fingerprint.
FINGERPRINT_LENGTH = 8

_KEY_BLOCK_END = r"-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
_ASSIGN = r"[\"']?\s*(?::=|=>|[:=])\s*"
_VALUE = r"(?:\"(?P<dq>[^\"\n]+)\"|'(?P<sq>[^'\n]+)'|(?P<bare>[^\s\"'`,;]+))"
_PASS_NAMES = r"password|passwd|pwd|passphrase"
_KEY_NAMES = (
    r"secret|token|api[_\-]?key|access[_\-]?key|private[_\-]?key|auth|credential|signature"
)


def _assignment(names: str) -> re.Pattern[str]:
    """Return the pattern of an assignment to a name that contains one of the names."""
    return re.compile(
        r"(?i)(?<![\w.\-])[\w.\-]*(?:" + names + r")[\w.\-]*" + _ASSIGN + _VALUE
    )


# Each rule is (kind, pattern). The value is the first named group that
# matched, or the full match when the pattern has no named group.
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        KIND_PRIVATE_KEY,
        # A block with no end line goes to the end of the text.
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:" + _KEY_BLOCK_END + r"|\Z)",
            re.DOTALL,
        ),
    ),
    (KIND_API_KEY, re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    (KIND_API_KEY, re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}")),
    (KIND_API_KEY, re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    (KIND_GITHUB_TOKEN, re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}")),
    (KIND_GITHUB_TOKEN, re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}")),
    (KIND_AWS_ACCESS_KEY, re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    (KIND_BEARER_TOKEN, re.compile(r"(?i)\bbearer\s+(?P<bare>[A-Za-z0-9._~+/\-]{16,}=*)")),
    (KIND_PASSWORD, _assignment(_PASS_NAMES)),
    (KIND_HIGH_ENTROPY, _assignment(_KEY_NAMES)),
)

_PLACEHOLDER_STARTS = ("<", "${", "{{", "$", "[REDACTED:")
_PLACEHOLDER_VALUES = frozenset({"none", "null", "nil", "true", "false", "..."})
_ENTROPY_CHARS = re.compile(r"[A-Za-z0-9+/=_\-.~]+")


class Finding(NamedTuple):
    """One secret-like value that the filter found. It does not hold the value."""

    kind: str
    line: int
    fingerprint: str


class Classification(NamedTuple):
    """The result of classify.

    When `excluded` is true, `text` is empty and the caller must not send
    the original text.
    """

    text: str
    findings: tuple[Finding, ...]
    excluded: bool


def is_restricted_path(path) -> bool:
    """Return true when the file name shows that the file can hold secrets."""
    name = re.split(r"[\\/]", str(path))[-1].lower()
    if not name or name in UNRESTRICTED_NAMES:
        return False
    return any(fnmatchcase(name, pattern) for pattern in RESTRICTED_NAME_PATTERNS)


def fingerprint(value: str) -> str:
    """Return the first characters of the SHA-256 of the value, in hexadecimal."""
    digest = hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()
    return digest[:FINGERPRINT_LENGTH]


def _entropy(value: str) -> float:
    """Return the Shannon entropy of the value in bits for each character."""
    counts: dict[str, int] = {}
    for char in value:
        counts[char] = counts.get(char, 0) + 1
    total = len(value)
    return -sum(n / total * math.log2(n / total) for n in counts.values())


def _is_placeholder(value: str) -> bool:
    return value.startswith(_PLACEHOLDER_STARTS) or value.lower() in _PLACEHOLDER_VALUES


def _looks_random(value: str) -> bool:
    """Return true for a long value of token characters with high entropy."""
    if len(value) < ENTROPY_MIN_LENGTH or not _ENTROPY_CHARS.fullmatch(value):
        return False
    if not (any(c.isdigit() for c in value) and any(c.isalpha() for c in value)):
        return False
    return _entropy(value) >= ENTROPY_MIN_BITS


def _value_span(match: re.Match[str]) -> tuple[int, int]:
    """Return the span of the secret value in the match."""
    for group in ("dq", "sq", "bare"):
        if group in match.re.groupindex and match.group(group) is not None:
            return match.span(group)
    return match.span()


def _spans(text: str) -> list[tuple[int, int, str]]:
    """Return the spans to replace as (start, end, kind), in text order, with no overlap."""
    accepted: list[tuple[int, int, str]] = []
    for kind, pattern in _RULES:
        found: list[tuple[int, int, str]] = []
        for match in pattern.finditer(text):
            start, end = _value_span(match)
            value = text[start:end]
            if kind in (KIND_PASSWORD, KIND_HIGH_ENTROPY) and _is_placeholder(value):
                continue
            if kind == KIND_HIGH_ENTROPY and not _looks_random(value):
                continue
            if any(start < b and a < end for a, b, _ in accepted):
                continue
            found.append((start, end, kind))
        accepted.extend(found)
        accepted.sort()
    return accepted


def redact(text: str) -> tuple[str, list[Finding]]:
    """Replace each secret-like value with `[REDACTED:<kind>]`.

    Return the clean text and the findings in text order. The same input
    gives the same output.
    """
    parts: list[str] = []
    findings: list[Finding] = []
    position = 0
    line = 1
    for start, end, kind in _spans(text):
        line += text.count("\n", position, start)
        parts.append(text[position:start])
        parts.append(f"[REDACTED:{kind}]")
        findings.append(Finding(kind, line, fingerprint(text[start:end])))
        line += text.count("\n", start, end)
        position = end
    parts.append(text[position:])
    return "".join(parts), findings


def classify(text: str, strict: bool) -> Classification:
    """Decide what the caller can send for this text.

    In strict mode, a text with a finding is excluded completely and is not
    redacted (fail closed). In the other mode, the text is redacted.
    """
    clean, findings = redact(text)
    if strict and findings:
        return Classification("", tuple(findings), True)
    return Classification(clean, tuple(findings), False)
