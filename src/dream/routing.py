"""Escalation routing: which model gets one group of candidates.

The configuration names two models. ``models.extraction`` is the economy
model. ``models.consolidation`` is the stronger model. The extract phase uses
the economy model. In the consolidate phase, a group of candidates goes to the
stronger model only when ``needs_stronger_model`` is true. If the two names
are the same, all groups use that model.

The decision is deterministic. It uses only the candidates, the evidence
identifiers that the tool knows, and the section ``escalation`` of the
configuration. No model output chooses a model: the operation of a candidate
is one value of a fixed list, and the tool compares it with the configuration.

The four criteria:

- conflict: the group has a conflict between sources. See ``has_conflict``.
- missing evidence: a candidate has no evidence identifier that resolves.
- size: the group has more candidates than
  ``escalation.max_candidates_per_request``.
- action risk: a candidate proposes an operation that is in
  ``escalation.high_risk_actions``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from dream.config import Config

REASON_CONFLICT = "conflict"
REASON_MISSING_EVIDENCE = "missing_evidence"
REASON_SIZE = "size"
REASON_HIGH_RISK = "high_risk_action"

# An operation that reports a difference between two sources.
CONFLICT_OPERATIONS = frozenset({"reconcile", "synchronize"})

# Two operations that cannot both be correct for the same material.
OPPOSITE_OPERATIONS = (("remember", "forget"), ("promote", "demote"))


@dataclass(frozen=True)
class CandidateGroup:
    """One group of candidate observations for one consolidate request.

    ``known_evidence_ids`` has the evidence identifiers that the tool sent or
    can send. None means that the caller does not know them. In that
    condition only a candidate with no identifier at all has missing evidence.
    ``targets`` has the paths of the shared memory that the group is about.
    """

    candidates: tuple[Mapping[str, Any], ...]
    known_evidence_ids: frozenset[str] | None = None
    targets: tuple[str, ...] = ()


def as_group(candidate_group: CandidateGroup | Iterable[Mapping[str, Any]]) -> CandidateGroup:
    """Return the argument as a ``CandidateGroup``. A list of candidates is also correct."""
    if isinstance(candidate_group, CandidateGroup):
        return candidate_group
    return CandidateGroup(tuple(candidate_group))


def evidence_ids_of(candidate: Mapping[str, Any]) -> list[str]:
    """Return the evidence identifiers of a candidate. A value of a wrong type gives no identifier."""
    value = candidate.get("evidence_ids") if isinstance(candidate, Mapping) else None
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value if isinstance(item, str) and item]


def _operations(group: CandidateGroup) -> list[str]:
    result = []
    for candidate in group.candidates:
        operation = candidate.get("operation") if isinstance(candidate, Mapping) else None
        if isinstance(operation, str):
            result.append(operation)
    return result


def has_conflict(candidate_group: CandidateGroup | Iterable[Mapping[str, Any]]) -> bool:
    """Return true when the group has a conflict between sources.

    There is a conflict when a candidate has an operation of
    ``CONFLICT_OPERATIONS``, or when two candidates of the group have
    operations that are opposite (see ``OPPOSITE_OPERATIONS``). The candidates
    of one group are about the same target or the same evidence.
    """
    operations = set(_operations(as_group(candidate_group)))
    if operations & CONFLICT_OPERATIONS:
        return True
    return any(left in operations and right in operations for left, right in OPPOSITE_OPERATIONS)


def has_missing_evidence(candidate_group: CandidateGroup | Iterable[Mapping[str, Any]]) -> bool:
    """Return true when a candidate has no evidence identifier that resolves."""
    group = as_group(candidate_group)
    for candidate in group.candidates:
        ids = evidence_ids_of(candidate)
        if group.known_evidence_ids is not None:
            ids = [item for item in ids if item in group.known_evidence_ids]
        if not ids:
            return True
    return False


def escalation_reasons(
    candidate_group: CandidateGroup | Iterable[Mapping[str, Any]], config: Config
) -> tuple[str, ...]:
    """Return the criteria that the group meets, in a fixed order. No criterion gives an empty tuple.

    The result does not depend on the models of the configuration.
    """
    group = as_group(candidate_group)
    rules = config.escalation
    reasons = []
    if rules.on_conflict and has_conflict(group):
        reasons.append(REASON_CONFLICT)
    if rules.on_missing_evidence and has_missing_evidence(group):
        reasons.append(REASON_MISSING_EVIDENCE)
    if len(group.candidates) > rules.max_candidates_per_request:
        reasons.append(REASON_SIZE)
    if set(_operations(group)) & set(rules.high_risk_actions):
        reasons.append(REASON_HIGH_RISK)
    return tuple(reasons)


def same_model_for_all_phases(config: Config) -> bool:
    """Return true when the configuration gives the same model for all phases."""
    return config.models.extraction == config.models.consolidation


def needs_stronger_model(
    candidate_group: CandidateGroup | Iterable[Mapping[str, Any]], config: Config
) -> bool:
    """Return true when the group must go to the stronger model.

    The function is deterministic. It is true when the group has a conflict
    between sources, a candidate with no evidence identifier that resolves,
    more candidates than ``max_candidates_per_request``, or a proposed
    operation in ``high_risk_actions``. If the configuration gives the same
    model for all phases, there is no stronger model and the result is false.
    """
    if same_model_for_all_phases(config):
        return False
    return bool(escalation_reasons(candidate_group, config))


def model_for_group(candidate_group: CandidateGroup | Iterable[Mapping[str, Any]], config: Config) -> str:
    """Return the model of the consolidate request of the group."""
    if needs_stronger_model(candidate_group, config):
        return config.models.consolidation
    return config.models.extraction


def model_for_phase(phase: str, config: Config) -> str:
    """Return the model of a phase that has one model for all its requests.

    The extract phase uses the economy model. The critique phase is a review,
    so it uses the stronger model. The consolidate phase has a model for each
    group: use ``model_for_group``.
    """
    if phase == "extract":
        return config.models.extraction
    if phase == "critique":
        return config.models.consolidation
    raise ValueError(f"the phase {phase!r} does not have one model for all requests")


def models_of(config: Config) -> Sequence[str]:
    """Return the different models of the configuration, the economy model first."""
    return tuple(dict.fromkeys((config.models.extraction, config.models.consolidation)))
