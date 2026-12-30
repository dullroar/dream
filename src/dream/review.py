"""The report, the action manifest and the patch of a run.

``write_review`` writes three files into a directory (usually the directory
of a run):

- ``report.md``: the report for a human.
- ``actions.json``: the action manifest for a program.
- ``proposed.patch``: one unified diff for ``git apply``.

``review_run`` does the same for a run of ``dream.engine``. It reads the data
of the run from the manifest of the run and from the state store. It also
keeps the validation result in ``validation.json`` in the run directory, so
that a later call (for example ``dream review --reject ID``) can write the
three files again.

Rules of this module:

- The model output is data. Text of the model goes into the report as a
  quotation or as inline code, after the secret filter. It never becomes a
  heading, a command or a path of a file to write.
- The report and the manifest do not copy the text that a removal deletes.
  They keep the evidence identifiers, the locator of the removed text and its
  hash. The patch must have the removed lines, because ``git apply`` needs
  them. The patch stays in the private state directory.
- An action whose new text has a secret-like value is not in the patch.
- The projected reduction of context is an estimate. Each line that gives it
  has the word ``estimate``.
- This module changes no file of the target repository and starts no process.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple, Sequence

from dream import engine, phases, redact, validation as validation_module
from dream.errors import DreamError, UsageError
from dream.prepare import estimate_tokens

REVIEW_VERSION = 1

REPORT_FILE = "report.md"
MANIFEST_FILE = "actions.json"
PATCH_FILE = "proposed.patch"
VALIDATION_FILE = "validation.json"

# ----- the results of a run

CHANGES_PROPOSED = "changes_proposed"
NO_CHANGES_PROPOSED = "no_changes_proposed"
NO_NEW_INPUT = "no_new_input"
SOURCES_UNAVAILABLE = "sources_unavailable"
PROCESSING_FAILED = "processing_failed"

RESULT_TEXTS: dict[str, str] = {
    CHANGES_PROPOSED: "changes proposed",
    NO_CHANGES_PROPOSED: "no changes proposed",
    NO_NEW_INPUT: "no new input",
    SOURCES_UNAVAILABLE: "sources unavailable",
    PROCESSING_FAILED: "processing failed",
}
"""The result kinds and the words that the report uses for each one."""

RESULTS = tuple(RESULT_TEXTS)

_RESULT_SENTENCES: dict[str, str] = {
    CHANGES_PROPOSED: "The tool proposes changes. It applied none of them. You must review each action.",
    NO_CHANGES_PROPOSED: "The model read the input. The tool has no change to propose.",
    NO_NEW_INPUT: "Nothing relevant changed since the last dream. The tool made zero requests.",
    SOURCES_UNAVAILABLE: "The tool could read no source. It cannot tell if the input changed. It made zero requests.",
    PROCESSING_FAILED: "The run failed before the tool had a complete result. Do not use a part of the result.",
}
# The names that other modules use for the same results.
_RESULT_ALIASES = {"failed": PROCESSING_FAILED}

# ----- the review states of an action

STATE_PENDING = "pending"
STATE_APPROVED = "approved"
STATE_REJECTED = "rejected"
REVIEW_STATES = (STATE_PENDING, STATE_APPROVED, STATE_REJECTED)

# ----- the sections of the report, in order

SECTION_REPOSITORY = "Repository, HEAD and snapshot"
SECTION_MODE = "Mode, provider and models"
SECTION_COVERAGE = "Source coverage and exclusions"
SECTION_SUMMARY = "Summary of changes"
SECTION_ACTIONS = "Proposed actions"
SECTION_CONFLICTS = "Conflicts that need a human decision"
SECTION_RECOMMENDATIONS = "Recommendations that the tool does not apply"
SECTION_COST = "Estimated and actual cost and token counts"
SECTION_REMAINING = "Remaining actions for the user"

SECTIONS = (
    SECTION_REPOSITORY,
    SECTION_MODE,
    SECTION_COVERAGE,
    SECTION_SUMMARY,
    SECTION_ACTIONS,
    SECTION_CONFLICTS,
    SECTION_RECOMMENDATIONS,
    SECTION_COST,
    SECTION_REMAINING,
)

ESTIMATE_NOTE = "This number is an estimate, not a guaranteed saving."

# ----- why an action is not in the patch

SKIP_REJECTED = "the user rejected the action"
SKIP_SECRET = "the new text has a secret-like value"
SKIP_DEPENDENCY = "the action depends on an action that is not in the patch"
SKIP_SAME_PATH = "an earlier action in the patch changes the same path"

_MAX_INLINE = 300
_MAX_QUOTE = 4000
_FAILED_RUN_STATES = (engine.FAILED, engine.EXPIRED, engine.CANCELLED)
_BACKTICKS = re.compile(r"`+")
_ACTION_ID = re.compile(r"A-[0-9a-f]{16}")
_RUN_ID = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{6}")


class ReviewFiles(NamedTuple):
    """The result of ``write_review``: the paths, the result kind and the manifest data.

    ``written`` is false when the caller asked for no write (a dry run).
    """

    report: Path
    manifest: Path
    patch: Path
    result: str
    data: dict[str, Any]
    report_text: str
    patch_text: str
    written: bool = True


# ----- text of the model in the report


def _clean(text: Any) -> str:
    """Return the text after the secret filter, without control characters."""
    clean = redact.redact(str(text))[0]
    return "".join(char for char in clean if char in "\n\t" or (ord(char) >= 32 and ord(char) != 127))


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _inline(text: Any) -> str:
    """Return a short value as inline code. The value cannot start a block or end the code."""
    clean = " ".join(_clean(text).split())
    return "`" + (_short(clean.replace("`", "'"), _MAX_INLINE) or " ") + "`"


def _quote(text: Any, indent: str = "") -> list[str]:
    """Return text of the model as the lines of a quotation."""
    clean = _short(_clean(text).strip("\n"), _MAX_QUOTE)
    return [f"{indent}> {line}".rstrip() for line in (clean.split("\n") if clean else ["(empty)"])]


def _fenced(text: str, language: str = "") -> list[str]:
    """Return the text in a code block. The fence is longer than each row of backticks in the text."""
    longest = max((len(match.group(0)) for match in _BACKTICKS.finditer(text)), default=0)
    fence = "`" * max(3, longest + 1)
    return [fence + language, *text.rstrip("\n").split("\n"), fence]


def _ids(values: Iterable[Any]) -> str:
    items = [_inline(value) for value in values]
    return ", ".join(items) if items else "none"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _whole(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


# ----- the diff of one action


def _diff_texts(diff: str) -> tuple[str, str]:
    """Return the removed text and the added text of a diff, without the signs."""
    removed: list[str] = []
    added: list[str] = []
    in_hunk = False
    for line in diff.split("\n"):
        if line.startswith("@@"):
            in_hunk = True
        elif line.startswith("diff --git "):
            in_hunk = False
        elif in_hunk and line.startswith("-"):
            removed.append(line[1:])
        elif in_hunk and line.startswith("+"):
            added.append(line[1:])
    return "\n".join(removed), "\n".join(added)


def _line_count(text: str) -> int:
    return text.count("\n") + 1 if text else 0


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


# ----- the manifest


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _clean_data(value: Any) -> Any:
    """Return JSON data with the secret filter applied to each text in it."""
    if isinstance(value, str):
        return _short(_clean(value), _MAX_QUOTE)
    if isinstance(value, Mapping):
        return {_clean(key): _clean_data(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_data(item) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _short(_clean(value), _MAX_QUOTE)


def _dicts(values: Any) -> list[dict[str, Any]]:
    """Return a list of JSON objects from a list of mappings or of objects with ``to_dict``.

    The secret filter is applied to each text.
    """
    result: list[dict[str, Any]] = []
    for value in values if isinstance(values, (list, tuple)) else ():
        if hasattr(value, "to_dict"):
            value = value.to_dict()
        if isinstance(value, Mapping):
            result.append(_clean_data(value))
    return result


def _validation_parts(validation: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return the validated and the rejected actions of a validation result."""
    if validation is None:
        return [], []
    if isinstance(validation, Mapping):
        validated, rejected = validation.get("validated"), validation.get("rejected")
    else:
        validated, rejected = getattr(validation, "validated", None), getattr(validation, "rejected", None)
    if not isinstance(validated, (list, tuple)) or not isinstance(rejected, (list, tuple)):
        raise DreamError("The validation result does not have the lists 'validated' and 'rejected'.")
    for item in validated:
        if not isinstance(item, Mapping) or not isinstance(item.get("action_id"), str):
            raise DreamError("A validated action has no identifier.")
    return [dict(item) for item in validated], [dict(item) for item in rejected if isinstance(item, Mapping)]


def result_kind(result: str | None, validated: Sequence[Any], failure: str = "") -> str:
    """Return the result kind of the review.

    ``result`` is the kind that the caller knows, or ``None``. Without it the
    kind is ``processing_failed`` for a failure, ``changes_proposed`` when
    there is a validated action, and ``no_changes_proposed`` if not.
    """
    if result is None:
        if failure:
            return PROCESSING_FAILED
        return CHANGES_PROPOSED if validated else NO_CHANGES_PROPOSED
    kind = _RESULT_ALIASES.get(result, result)
    if kind not in RESULT_TEXTS:
        raise DreamError(f"{result!r} is not a result of a review. The results are: {', '.join(RESULTS)}.")
    if kind == CHANGES_PROPOSED and not validated:
        return NO_CHANGES_PROPOSED
    if kind == NO_CHANGES_PROPOSED and validated:
        return CHANGES_PROPOSED
    return kind


def _patch_selection(actions: Sequence[dict[str, Any]], diffs: Mapping[str, str]) -> dict[str, str]:
    """Return why each action that is not in the patch is not in it: identifier -> reason.

    An action that the tool does not apply (a recommendation) is not in the
    result and not in the patch.
    """
    applicable = [action for action in actions if action["applicable"]]
    known = {action["action_id"] for action in applicable}
    skipped: dict[str, str] = {}
    for action in applicable:
        identifier = action["action_id"]
        if action["review_state"] == STATE_REJECTED:
            skipped[identifier] = SKIP_REJECTED
        elif redact.redact(_diff_texts(diffs.get(identifier, ""))[1])[1]:
            skipped[identifier] = SKIP_SECRET
    changed = True
    while changed:
        changed = False
        used: set[str] = set()
        for action in applicable:
            identifier = action["action_id"]
            if identifier in skipped:
                continue
            paths = {path for path in (action["target"], action["new_target"]) if path}
            if any(other not in known or other in skipped for other in action["depends_on"]):
                skipped[identifier] = SKIP_DEPENDENCY
                changed = True
            elif paths & used:
                skipped[identifier] = SKIP_SAME_PATH
                changed = True
            else:
                used |= paths
    return skipped


def _manifest_action(item: Mapping[str, Any], state: str) -> dict[str, Any]:
    """Return the manifest entry of one validated action. It has no content and no diff."""
    diff = item.get("diff") if isinstance(item.get("diff"), str) else ""
    kind = str(item.get("kind", ""))
    removed, added = _diff_texts(diff)
    entry: dict[str, Any] = {
        "action_id": item["action_id"],
        "operation": str(item.get("operation", "")),
        "kind": kind,
        "proposed_kind": str(item.get("proposed_kind", kind)),
        "applicable": bool(item.get("applicable")) and kind != validation_module.KIND_RECOMMEND and bool(diff),
        "target": str(item.get("target", "")),
        "new_target": str(item.get("new_target", "")),
        "preimage_sha256": item.get("preimage_sha256") if isinstance(item.get("preimage_sha256"), str) else None,
        "rationale": _short(_clean(item.get("rationale", "")), _MAX_QUOTE),
        "evidence_ids": [str(value) for value in item.get("evidence_ids") or ()],
        "risk": str(item.get("risk", "")),
        "confidence": _number(item.get("confidence")),
        "depends_on": [str(value) for value in item.get("depends_on_ids") or ()],
        "review_state": state,
        "in_patch": False,
        "not_in_patch_reason": "",
        "diff_sha256": _sha256(diff) if diff else None,
        "lines_removed": _line_count(removed),
        "lines_added": _line_count(added),
        "removed_text": None,
        "conflicts_needing_human": [
            _short(_clean(value), _MAX_QUOTE) for value in item.get("conflicts_needing_human") or ()
        ],
        "recommendation_reason": _clean(item.get("recommendation_reason", "")),
        "semantic_flags": [str(value) for value in item.get("semantic_flags") or ()],
        "warnings": [
            {"code": str(_mapping(value).get("code", "")), "message": _clean(_mapping(value).get("message", ""))}
            for value in item.get("warnings") or ()
        ],
        "semantic_review_needed": True,
    }
    if kind == "remove":
        # The evidence of a removal stays: where the text was and its hash. The text does not stay.
        entry["removed_text"] = {
            "locator": f"{entry['target']}#L1-L{max(1, entry['lines_removed'])}",
            "path": entry["target"],
            "first_line": 1,
            "last_line": max(1, entry["lines_removed"]),
            "sha256": entry["preimage_sha256"],
        }
    return entry


def _cost_data(costs: Any, requests: Any, estimate: Any) -> dict[str, Any]:
    """Return the cost and token data of the manifest."""
    phases: dict[str, dict[str, Any]] = {}

    def phase(name: Any) -> dict[str, Any]:
        return phases.setdefault(
            str(name),
            {
                "phase": str(name),
                "estimated_cost": None,
                "actual_cost": None,
                "currency": "",
                "price_date": "",
                "estimated_requests": None,
                "estimated_input_tokens": None,
                "estimated_output_tokens": None,
                "requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
            },
        )

    for row in _dicts(costs):
        entry = phase(row.get("phase"))
        entry["estimated_cost"] = _number(row.get("estimated"))
        entry["actual_cost"] = _number(row.get("actual"))
        entry["currency"] = str(row.get("currency") or "")
        entry["price_date"] = str(row.get("price_date") or "")
    for row in _dicts(_mapping(estimate).get("phases")):
        entry = phase(row.get("phase"))
        if entry["estimated_cost"] is None:
            entry["estimated_cost"] = _number(row.get("amount"))
        entry["estimated_requests"] = _whole(row.get("requests"))
        entry["estimated_input_tokens"] = _whole(row.get("input_tokens"))
        entry["estimated_output_tokens"] = _whole(row.get("output_tokens"))
        entry["price_date"] = entry["price_date"] or str(row.get("price_date") or "")
    for row in _dicts(requests):
        entry = phase(row.get("phase"))
        entry["requests"] += 1
        entry["input_tokens"] += _whole(row.get("input_tokens"))
        entry["output_tokens"] += _whole(row.get("output_tokens"))
    items = list(phases.values())
    currency = next((item["currency"] for item in items if item["currency"]), "") or str(
        _mapping(estimate).get("currency") or "USD"
    )
    estimated = [item["estimated_cost"] for item in items if item["estimated_cost"] is not None]
    actual = [item["actual_cost"] for item in items if item["actual_cost"] is not None]
    return {
        "currency": currency,
        "estimated_cost": sum(estimated) if estimated else None,
        "actual_cost": sum(actual) if actual else (0.0 if not items else None),
        "requests": sum(item["requests"] for item in items),
        "input_tokens": sum(item["input_tokens"] for item in items),
        "output_tokens": sum(item["output_tokens"] for item in items),
        "phases": items,
    }


def _reduction(actions: Sequence[dict[str, Any]], diffs: Mapping[str, str]) -> dict[str, Any]:
    """Return the projected reduction of context of the actions in the patch. It is an estimate."""
    removed_tokens = added_tokens = removed_chars = added_chars = 0
    for action in actions:
        if not action["in_patch"]:
            continue
        removed, added = _diff_texts(diffs.get(action["action_id"], ""))
        removed_tokens += estimate_tokens(removed)
        added_tokens += estimate_tokens(added)
        removed_chars += len(removed)
        added_chars += len(added)
    return {
        "is_estimate": True,
        "note": ESTIMATE_NOTE,
        "tokens": removed_tokens - added_tokens,
        "characters": removed_chars - added_chars,
        "tokens_removed": removed_tokens,
        "tokens_added": added_tokens,
    }


def _rejected_data(rejected: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return the actions that failed the validation: the index, the target and the reasons."""
    result = []
    for item in rejected:
        action = _mapping(item.get("action"))
        reasons = [
            {"code": str(_mapping(reason).get("code", "")), "message": _clean(_mapping(reason).get("message", ""))}
            for reason in item.get("reasons") or ()
        ]
        result.append(
            {
                "index": item.get("index"),
                "operation": _short(_clean(action.get("operation", "")), _MAX_INLINE),
                "kind": _short(_clean(action.get("kind", "")), _MAX_INLINE),
                "target": _short(_clean(action.get("target", "")), _MAX_INLINE),
                "reasons": reasons,
            }
        )
    return result


def build_review(
    info: Mapping[str, Any],
    validation: Any = None,
    *,
    result: str | None = None,
    failure: str = "",
    exclusions: Any = (),
    critique_findings: Iterable[Mapping[str, Any]] = (),
    costs: Any = (),
    requests: Any = (),
    estimate: Any = None,
    states: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], str, str]:
    """Build the manifest data, the text of the report and the text of the patch.

    ``info`` describes the run. It has the form of the manifest of a run:
    ``run_id``, ``repository`` (``clone_id``, ``worktree_id``, ``repo_root``),
    ``head``, ``snapshot_hash``, ``mode``, ``provider``, ``models``,
    ``contract_version`` and ``coverage``. ``validation`` is the result of
    ``validation.validate_actions`` or its JSON form, or ``None``.
    ``exclusions`` are the records that the prepare step left out. ``costs``
    and ``requests`` are the rows of the state store. ``estimate`` is the
    estimate of the preflight (``phases`` with ``input_tokens``,
    ``output_tokens``, ``requests`` and ``amount``). ``states`` gives the
    review state of an action identifier; the default state is ``pending``.

    The function writes nothing.
    """
    validated, rejected = _validation_parts(validation)
    kind = result_kind(result, validated, failure)
    states = states or {}
    identifiers = {item.get("index"): item["action_id"] for item in validated}
    indexes = set(identifiers) | {item.get("index") for item in rejected}
    findings = []
    for item in critique_findings:
        index = item.get("action_index")
        if type(index) is int and index in indexes:
            findings.append({
                "action_index": index, "action_id": identifiers.get(index),
                "issue": _short(_clean(item.get("issue")), _MAX_INLINE),
                "explanation": _short(_clean(item.get("explanation")), _MAX_QUOTE),
            })
    diffs: dict[str, str] = {}
    actions: list[dict[str, Any]] = []
    for item in validated:
        state = states.get(item["action_id"], STATE_PENDING)
        if state not in REVIEW_STATES:
            raise DreamError(f"{state!r} is not a review state.")
        entry = _manifest_action(item, state)
        if entry["applicable"]:
            diffs[entry["action_id"]] = item["diff"]
        elif item.get("proposed_kind") == "recommend" and re.fullmatch(
            r"plans/[a-z0-9][a-z0-9-]*/plan[.]md", entry["target"]
        ) and item.get("content"):
            entry["plan_draft"] = _clean(item["content"])
        actions.append(entry)
    skipped = _patch_selection(actions, diffs)
    for entry in actions:
        entry["in_patch"] = entry["applicable"] and entry["action_id"] not in skipped
        entry["not_in_patch_reason"] = skipped.get(entry["action_id"], "")
    patch = "".join(diffs[entry["action_id"]] for entry in actions if entry["in_patch"])

    repository = _mapping(info.get("repository"))
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    data: dict[str, Any] = {
        "review_version": REVIEW_VERSION,
        "generated_at": moment.isoformat(timespec="seconds"),
        "result": kind,
        "result_text": RESULT_TEXTS[kind],
        "failure": _short(_clean(failure), _MAX_QUOTE),
        "run": _clean_data(
            {
                "run_id": info.get("run_id"),
                "state": info.get("state"),
                "clone_id": repository.get("clone_id"),
                "worktree_id": repository.get("worktree_id"),
                "repo_root": repository.get("repo_root"),
                "head": info.get("head"),
                "snapshot_hash": info.get("snapshot_hash"),
                "mode": info.get("mode"),
                "provider": info.get("provider"),
                "models": dict(_mapping(info.get("models"))),
                "contract_version": info.get("contract_version"),
            }
        ),
        "coverage": _dicts(info.get("coverage")),
        "exclusions": _dicts(exclusions),
        "summary": {
            "actions": sum(1 for entry in actions if entry["applicable"]),
            "by_kind": {
                name: sum(1 for entry in actions if entry["applicable"] and entry["kind"] == name)
                for name in ("add", "modify", "remove", "move")
            },
            "in_patch": sum(1 for entry in actions if entry["in_patch"]),
            "recommendations": sum(1 for entry in actions if not entry["applicable"]),
            "conflicts": sum(1 for entry in actions if entry["conflicts_needing_human"]),
            "rejected_by_validation": len(rejected),
            "review_states": {
                name: sum(1 for entry in actions if entry["review_state"] == name) for name in REVIEW_STATES
            },
        },
        "actions": actions,
        "rejected_by_validation": _rejected_data(rejected),
        "critique_findings": findings,
        "context_reduction_estimate": _reduction(actions, diffs),
        "cost": _cost_data(costs, requests, estimate),
        "validation_note": validation_module.SEMANTIC_NOTE,
        "files": {"report": REPORT_FILE, "manifest": MANIFEST_FILE, "patch": PATCH_FILE},
        "patch_sha256": _sha256(patch),
    }
    return data, render_report(data, diffs), patch


# ----- the report


def _value(value: Any) -> str:
    return _inline(value) if value not in (None, "") else "not known"


def _reduction_line(reduction: Mapping[str, Any]) -> str:
    tokens = reduction["tokens"]
    if tokens >= 0:
        change = f"a reduction of approximately {tokens} token(s)"
    else:
        change = f"an increase of approximately {-tokens} token(s)"
    return (
        f"Projected change of the context (estimate): {change}, if you apply all actions in the patch "
        f"({reduction['tokens_removed']} removed, {reduction['tokens_added']} added). {ESTIMATE_NOTE}"
    )


def _coverage_lines(data: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    coverage = data["coverage"]
    if not coverage:
        lines.append("The run has no coverage record of the sources.")
    for item in coverage:
        text = (
            f"- {_inline(item.get('source', ''))}: {_clean(item.get('status', 'not known'))} "
            f"(found {_whole(item.get('found'))}, read {_whole(item.get('read'))}, "
            f"excluded {_whole(item.get('excluded'))})"
        )
        if item.get("reason"):
            text += f". Reason: {_inline(item['reason'])}"
        lines.append(text)
    lines.append("")
    exclusions = data["exclusions"]
    if not exclusions:
        lines.append("Exclusions: none recorded.")
    else:
        lines.append(f"Exclusions: {len(exclusions)} record(s). The tool did not send them.")
        for item in exclusions:
            kinds = item.get("kinds") or ()
            text = (
                f"- {_inline(item.get('evidence_id', ''))} from {_inline(item.get('source', ''))} "
                f"at {_inline(item.get('locator', ''))}: {_inline(item.get('reason', ''))}"
            )
            if kinds:
                text += " (kinds: " + ", ".join(_inline(kind) for kind in kinds) + ")"
            lines.append(text)
    return lines


def _summary_lines(data: Mapping[str, Any]) -> list[str]:
    summary = data["summary"]
    kinds = summary["by_kind"]
    lines = [
        f"Result: {data['result_text']}.",
        "",
        f"- Actions that the tool can apply: {summary['actions']} "
        f"(add {kinds['add']}, modify {kinds['modify']}, remove {kinds['remove']}, move {kinds['move']}).",
        f"- Actions in the patch: {summary['in_patch']}.",
        f"- Recommendations that the tool does not apply: {summary['recommendations']}.",
        f"- Actions with a conflict that needs a human decision: {summary['conflicts']}.",
        f"- Actions of the model that failed the validation: {summary['rejected_by_validation']}.",
        f"- {_reduction_line(data['context_reduction_estimate'])}",
        "",
        data["validation_note"],
    ]
    if data["rejected_by_validation"]:
        lines += ["", "Actions that failed the validation (the tool does not propose them):", ""]
        for item in data["rejected_by_validation"]:
            reasons = "; ".join(f"{_inline(reason['code'])} {_inline(reason['message'])}" for reason in item["reasons"])
            lines.append(
                f"- Action {_inline(item['index'])} ({_inline(item['kind'])} {_inline(item['target'])}): "
                f"{reasons or 'no reason recorded'}"
            )
    return lines


def _action_head(action: Mapping[str, Any]) -> list[str]:
    confidence = action["confidence"]
    lines = [
        f"### {action['action_id'] if _ACTION_ID.fullmatch(action['action_id']) else _inline(action['action_id'])}",
        "",
        f"- Identifier: {_inline(action['action_id'])}",
        f"- Operation: {_inline(action['operation'])}",
        f"- Kind: {_inline(action['kind'])}",
        f"- Target: {_inline(action['target'])}",
    ]
    if action["new_target"]:
        lines.append(f"- New target: {_inline(action['new_target'])}")
    lines.append("- Rationale:")
    lines += _quote(action["rationale"], "  ")
    lines += [
        f"- Evidence: {_ids(action['evidence_ids'])}",
        f"- Confidence: {'not known' if confidence is None else format(confidence, '.2f')}",
        f"- Risk: {_inline(action['risk'])}",
        f"- Depends on: {_ids(action['depends_on'])}",
        f"- Review state: {action['review_state']}",
    ]
    if action["semantic_flags"]:
        lines.append(f"- Flags: {_ids(action['semantic_flags'])}")
    for warning in action["warnings"]:
        lines.append(f"- Warning {_inline(warning['code'])}: {_inline(warning['message'])}")
    return lines


def _action_lines(action: Mapping[str, Any], diff: str) -> list[str]:
    lines = _action_head(action)
    preimage = action["preimage_sha256"]
    lines.append(f"- Expected preimage hash (SHA-256): {_inline(preimage) if preimage else 'none (the file is new)'}")
    if action["in_patch"]:
        lines.append("- In the patch: yes")
    else:
        lines.append(f"- In the patch: no, because {action['not_in_patch_reason']}.")
    removed = action["removed_text"]
    if removed is not None:
        lines += [
            f"- Removed text: {_inline(removed['locator'])} ({action['lines_removed']} line(s), "
            f"SHA-256 {_inline(removed['sha256'])}).",
            "- Diff: the action deletes the file. This report does not copy the removed text. "
            f"The evidence identifiers and the locator stay. The full diff is in `{PATCH_FILE}` "
            "when the action is in the patch.",
            "",
        ]
        return lines + _fenced(diff.split("\n--- ", 1)[0], "diff") + [""]
    shown, findings = redact.redact(diff)
    lines.append("- Diff:")
    if findings:
        lines.append(
            f"  The diff has {len(findings)} secret-like value(s). This report shows a mark in the place of each value."
        )
    lines.append("")
    return lines + _fenced(shown, "diff") + [""]


def _conflict_lines(actions: Sequence[Mapping[str, Any]]) -> list[str]:
    lines: list[str] = []
    for action in actions:
        if not action["conflicts_needing_human"]:
            continue
        lines.append(f"- {_inline(action['action_id'])} ({_inline(action['kind'])} {_inline(action['target'])}):")
        for text in action["conflicts_needing_human"]:
            lines += _quote(text, "  ")
            lines.append("")
    return lines or ["None."]


def _recommendation_lines(action: Mapping[str, Any]) -> list[str]:
    lines = _action_head(action)
    lines.append(f"- Proposed kind: {_inline(action['proposed_kind'])}")
    if action["recommendation_reason"]:
        lines.append(f"- Why the tool does not apply it: {_inline(action['recommendation_reason'])}")
    if action.get("plan_draft"):
        lines += ["", "Draft for ralph-looper. Review the evidence, paths and gates before adoption.",
                  "Dream does not create a plan directory or run these commands.", ""]
        lines += _fenced(action["plan_draft"], "markdown") + [""]
    else:
        lines += ["- The tool does not apply this recommendation. You can do the change yourself.", ""]
    return lines


def _money(value: Any, currency: str) -> str:
    return "not recorded" if value is None else f"{value:.4f} {currency}"


def _count(value: Any) -> str:
    return "not recorded" if value is None else str(value)


def _cost_lines(data: Mapping[str, Any]) -> list[str]:
    cost = data["cost"]
    currency = cost["currency"]
    lines = [
        f"- Estimated cost (an estimate before the run): {_money(cost['estimated_cost'], currency)}.",
        f"- Actual cost (from the token usage that the provider reported): {_money(cost['actual_cost'], currency)}.",
        f"- Requests: {cost['requests']}. Actual input tokens: {cost['input_tokens']}. "
        f"Actual output tokens: {cost['output_tokens']}.",
    ]
    if cost["phases"]:
        lines += [
            "",
            "| Phase | Estimated cost | Actual cost | Estimated input tokens | Estimated output tokens "
            "| Requests | Input tokens | Output tokens | Price date |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for item in cost["phases"]:
            lines.append(
                f"| {_inline(item['phase'])} | {_money(item['estimated_cost'], currency)} "
                f"| {_money(item['actual_cost'], currency)} | {_count(item['estimated_input_tokens'])} "
                f"| {_count(item['estimated_output_tokens'])} | {item['requests']} | {item['input_tokens']} "
                f"| {item['output_tokens']} | {_inline(item['price_date']) if item['price_date'] else 'not recorded'} |"
            )
        lines += ["", "The amounts come from a price table. The table can be out of date. The invoice of the provider is the final amount."]
    else:
        lines += ["", "The run made no request to a provider."]
    return lines


def _remaining_lines(data: Mapping[str, Any]) -> list[str]:
    kind = data["result"]
    summary = data["summary"]
    run_id = data["run"]["run_id"]
    run_option = f" --run {run_id}" if isinstance(run_id, str) and _RUN_ID.fullmatch(run_id) else ""
    lines: list[str] = []
    if kind == PROCESSING_FAILED:
        lines.append("1. Read the failure in this report. Correct the cause. Then start a new dream.")
        if summary["actions"] or summary["recommendations"]:
            lines.append("2. Do not apply the actions of this report. The result is not complete.")
        return lines
    if kind == SOURCES_UNAVAILABLE:
        return ["1. Read the source coverage in this report. Run `dream doctor`. Then start a new dream."]
    if kind == NO_NEW_INPUT:
        return ["1. No action is necessary. Use `--full-audit` if you want the tool to read all sources again."]
    step = 1
    if summary["actions"]:
        pending = summary["review_states"][STATE_PENDING]
        lines.append(
            f"{step}. Review each proposed action: the meaning, the evidence and the diff. "
            f"{pending} action(s) and recommendation(s) are in the state `pending`."
        )
        step += 1
        lines.append(
            f"{step}. Record your decisions: `dream review{run_option} --approve ID[,ID...]` "
            f"and `dream review{run_option} --reject ID[,ID...]`."
        )
        step += 1
        lines.append(
            f"{step}. Examine the patch in the repository: `git apply --check` with the file `{PATCH_FILE}`. "
            "The patch does not have the rejected actions."
        )
        step += 1
        lines.append(f"{step}. Apply the approved actions: `dream apply{run_option} --all-approved`.")
        step += 1
    if summary["conflicts"]:
        lines.append(f"{step}. Decide each conflict in the section \"{SECTION_CONFLICTS}\" before you approve its action.")
        step += 1
    if summary["recommendations"]:
        lines.append(f"{step}. Read the recommendations. The tool does not apply them. Do the changes yourself if you agree.")
        step += 1
    if summary["rejected_by_validation"]:
        lines.append(f"{step}. Read the actions that failed the validation. They can show a problem in the sources.")
        step += 1
    if not lines:
        lines.append("1. No action is necessary.")
    return lines


def render_report(data: Mapping[str, Any], diffs: Mapping[str, str]) -> str:
    """Return the text of ``report.md`` for the manifest data and the diffs of the actions."""
    run = data["run"]
    actions = data["actions"]
    lines = [
        "# Dream report",
        "",
        f"Result: **{data['result_text']}** (`{data['result']}`)",
        "",
        _RESULT_SENTENCES[data["result"]],
    ]
    if data["failure"]:
        lines += ["", "The failure:", ""] + _quote(data["failure"])
    lines += [
        "",
        f"Time of this report: {data['generated_at']}. The tool proposes. A human approves.",
        "",
        f"## {SECTION_REPOSITORY}",
        "",
        f"- Repository: {_value(run['repo_root'])}",
        f"- Clone identifier: {_value(run['clone_id'])}",
        f"- Worktree identifier: {_value(run['worktree_id'])}",
        f"- HEAD: {_value(run['head'])}",
        f"- Snapshot hash: {_value(run['snapshot_hash'])}",
        f"- Run: {_value(run['run_id'])} (state: {_value(run['state'])})",
        "",
        f"## {SECTION_MODE}",
        "",
        f"- Mode: {_value(run['mode'])}",
        f"- Provider: {_value(run['provider'])}",
    ]
    models = run["models"]
    if models:
        lines += [f"- Model for {_inline(name)}: {_value(models[name])}" for name in sorted(models)]
    else:
        lines.append("- Models: not known")
    lines += [f"- Contract version: {_value(run['contract_version'])}", "", f"## {SECTION_COVERAGE}", ""]
    lines += _coverage_lines(data)
    lines += ["", f"## {SECTION_SUMMARY}", ""]
    lines += _summary_lines(data)
    if data.get("critique_findings"):
        lines += ["", "## Model critique", "", "These findings are advisory. Check them against the sources.", ""]
        for finding in data["critique_findings"]:
            action = finding["action_id"] or f"proposal index {finding['action_index']}"
            lines.extend([f"- {_inline(action)} — {_inline(finding['issue'])}", "", *_quote(finding["explanation"]), ""])
    lines += ["", f"## {SECTION_ACTIONS}", ""]
    applicable = [action for action in actions if action["applicable"]]
    if not applicable:
        lines += ["None.", ""]
    for action in applicable:
        lines += _action_lines(action, diffs.get(action["action_id"], ""))
    lines += [f"## {SECTION_CONFLICTS}", ""]
    lines += _conflict_lines(actions)
    lines += ["", f"## {SECTION_RECOMMENDATIONS}", ""]
    recommendations = [action for action in actions if not action["applicable"]]
    if not recommendations:
        lines += ["None.", ""]
    for action in recommendations:
        lines += _recommendation_lines(action)
    lines += [f"## {SECTION_COST}", ""]
    lines += _cost_lines(data)
    lines += ["", f"## {SECTION_REMAINING}", ""]
    lines += _remaining_lines(data)
    return "\n".join(lines).rstrip("\n") + "\n"


# ----- the files


def _write_private(path: Path, data: bytes) -> None:
    """Write ``data`` to a temporary name with a private mode, then move it to ``path``."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise DreamError(f"The tool cannot write the file {path}: {exc}") from exc
    if os.name == "posix":
        os.chmod(path, 0o600)


def _json_bytes(data: Any) -> bytes:
    try:
        text = json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise DreamError(f"The data of the review is not JSON data: {exc}") from exc
    return (text + "\n").encode("utf-8", "surrogatepass")


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise DreamError(f"The tool cannot read the file {path}: {exc}") from exc


def read_states(directory: str | os.PathLike[str]) -> dict[str, str]:
    """Return the review states in ``actions.json`` of a directory: identifier -> state."""
    data = _read_json(Path(directory) / MANIFEST_FILE)
    states: dict[str, str] = {}
    for action in _mapping(data).get("actions") or ():
        identifier, state = _mapping(action).get("action_id"), _mapping(action).get("review_state")
        if isinstance(identifier, str) and state in REVIEW_STATES:
            states[identifier] = state
    return states


def write_review(
    directory: str | os.PathLike[str],
    info: Mapping[str, Any],
    validation: Any = None,
    *,
    states: Mapping[str, str] | None = None,
    write: bool = True,
    **options: Any,
) -> ReviewFiles:
    """Write ``report.md``, ``actions.json`` and ``proposed.patch`` into ``directory``.

    The arguments are those of ``build_review``. Without ``states``, the
    review states come from the ``actions.json`` that is in the directory, so
    that a second call keeps the decisions of the user. With ``write=False``
    the function writes nothing and returns the data only.

    The directory must exist. Each file is private to the user. The patch
    keeps the bytes of the diffs: the line ends do not change.
    """
    base = Path(directory)
    if not base.is_dir():
        raise DreamError(f"The directory for the review does not exist: {base}")
    if states is None:
        states = read_states(base)
    data, report, patch = build_review(info, validation, states=states, **options)
    if write:
        # The manifest comes last. A process that stops earlier leaves the old manifest.
        _write_private(base / PATCH_FILE, patch.encode("utf-8", "surrogatepass"))
        _write_private(base / REPORT_FILE, report.encode("utf-8", "surrogatepass"))
        _write_private(base / MANIFEST_FILE, _json_bytes(data))
    return ReviewFiles(
        report=base / REPORT_FILE,
        manifest=base / MANIFEST_FILE,
        patch=base / PATCH_FILE,
        result=data["result"],
        data=data,
        report_text=report,
        patch_text=patch,
        written=write,
    )


# ----- the decisions of the user


def decide(
    states: Mapping[str, str],
    actions: Sequence[Mapping[str, Any]],
    approve: Iterable[str] = (),
    reject: Iterable[str] = (),
) -> dict[str, str]:
    """Return the review states after the approvals and the rejections of the user.

    ``actions`` are the validated actions or the actions of the manifest. An
    unknown identifier, an identifier in the two lists, or an approval of a
    recommendation raises ``UsageError``. The tool cannot apply a
    recommendation, thus the user cannot approve one.
    """
    approve, reject = list(approve), list(reject)
    known = {action["action_id"]: action for action in actions}
    unknown = [identifier for identifier in approve + reject if identifier not in known]
    if unknown:
        raise UsageError("The run has no action with the identifier: " + ", ".join(sorted(set(unknown))))
    both = sorted(set(approve) & set(reject))
    if both:
        raise UsageError("An action cannot be approved and rejected in one call: " + ", ".join(both))
    not_applicable = [
        identifier
        for identifier in approve
        if not known[identifier].get("applicable") or known[identifier].get("kind") == validation_module.KIND_RECOMMEND
    ]
    if not_applicable:
        raise UsageError(
            "The tool does not apply a recommendation, thus you cannot approve it: " + ", ".join(not_applicable)
        )
    result = {identifier: state for identifier, state in states.items() if identifier in known}
    result.update({identifier: STATE_APPROVED for identifier in approve})
    result.update({identifier: STATE_REJECTED for identifier in reject})
    return result


# ----- a run of the engine


def store_validation(run: Any, validation: Any, *, result: str | None = None, estimate: Any = None) -> Path:
    """Keep the validation result of a run in ``validation.json`` in the run directory.

    The file lets a later call write the review again. ``result`` and
    ``estimate`` are kept with it. The file can hold text of the repository.
    It is private to the user.
    """
    validated, rejected = _validation_parts(validation)
    result = result_kind(result, validated)
    if estimate is None and run.has_artifact(engine.SNAPSHOT):
        estimate = _mapping(run.read_artifact(engine.SNAPSHOT)).get("estimate")
    path = Path(run.directory) / VALIDATION_FILE
    data = {
        "review_version": REVIEW_VERSION,
        "result": result,
        "estimate": dict(estimate) if isinstance(estimate, Mapping) else None,
        "validation": {"validated": validated, "rejected": rejected},
    }
    _write_private(path, _json_bytes(data))
    return path


def _failure_text(run: Any, state: str) -> str:
    errors = [
        f"phase {row['phase']}: {row['error']}"
        for row in run.store.list_phases(run.run_id)
        if row.get("error")
    ]
    text = f"The run is in the state '{state}'."
    return text + (" " + " ".join(_short(error, _MAX_INLINE) for error in errors) if errors else "")


def review_run(
    run: Any,
    validation: Any = None,
    *,
    result: str | None = None,
    estimate: Any = None,
    approve: Iterable[str] = (),
    reject: Iterable[str] = (),
    write: bool = True,
    now: datetime | None = None,
) -> ReviewFiles:
    """Write the review of a run (``dream.engine.Run``) into its directory.

    With ``validation``, the function keeps it in ``validation.json`` first.
    Without it, the function reads ``validation.json``. A run that failed
    needs no validation: its report states the result ``processing failed``.
    A run that is not complete raises ``DreamError``.

    ``approve`` and ``reject`` are action identifiers. They change the review
    states in ``actions.json``. With ``write=False`` nothing changes.
    """
    info = dict(run.manifest())
    state = run.state
    info["state"] = state
    if validation is not None:
        if write:
            store_validation(run, validation, result=result, estimate=estimate)
        stored: Mapping[str, Any] = {"validation": validation, "result": result, "estimate": estimate}
    else:
        stored = _mapping(_read_json(Path(run.directory) / VALIDATION_FILE))
    failure = ""
    if state in _FAILED_RUN_STATES:
        failure = _failure_text(run, state)
    elif stored.get("validation") is None:
        raise DreamError(
            f"The run {run.run_id} has no validated result. Its state is '{state}'. "
            "A review is possible when the run is ready for review."
        )
    validated, _ = _validation_parts(stored.get("validation"))
    states = decide(read_states(run.directory), validated, approve, reject)
    exclusions: Any = ()
    if run.has_artifact(engine.SNAPSHOT):
        exclusions = _mapping(_mapping(run.read_artifact(engine.SNAPSHOT)).get("prepare")).get("excluded") or ()
    return write_review(
        run.directory,
        info,
        stored.get("validation"),
        result=PROCESSING_FAILED if failure else stored.get("result"),
        failure=failure,
        exclusions=exclusions,
        critique_findings=(
            finding for _, output in phases.parsed_outputs(run, phases.CRITIQUE)
            for finding in output["findings"]
        ) if run.has_artifact(engine.results_name(phases.CRITIQUE)) else (),
        costs=run.store.list_costs(run.run_id),
        requests=run.store.list_requests(run.run_id),
        estimate=stored.get("estimate"),
        states=states,
        write=write,
        now=now,
    )
