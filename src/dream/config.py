"""Configuration of the tool, and the narrow-only override of a repository.

The user file is `config.toml` in `userdirs.config_dir()`. The user file is trusted.
The repository file is `.dream.toml` at the root of the target repository. It is not trusted.
It can only narrow a value. It can never set the provider, a model, an authorization or
`allow_synchronous_fallback`.
"""
from __future__ import annotations

import dataclasses
import math
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from dream import prose, userdirs
from dream.errors import UsageError

CONFIG_FILE_NAME = "config.toml"
REPO_CONFIG_FILE_NAME = ".dream.toml"
PROVIDERS = ("openai", "anthropic")


@dataclass(frozen=True)
class Models:
    provider: str = ""
    extraction: str = ""
    consolidation: str = ""


@dataclass(frozen=True)
class Sources:
    claude_code: bool = True
    codex: bool = True
    copilot: bool = True
    repository_memory: bool = True
    git: bool = True
    instructions: bool = True
    skills: bool = True


@dataclass(frozen=True)
class Repository:
    memory_directory: str = "memory"
    incremental: bool = True
    include_session_history: bool = True


@dataclass(frozen=True)
class Apply:
    allowed_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class Safety:
    filter_secrets: bool = True
    require_review: bool = True
    auto_commit: bool = False
    auto_push: bool = False
    cross_repository_context: bool = False


@dataclass(frozen=True)
class Budget:
    max_cost_usd: float = 2.0
    skip_unchanged: bool = True
    allow_synchronous_fallback: bool = False


@dataclass(frozen=True)
class Limits:
    max_input_tokens: int = 100000
    max_output_tokens: int = 8000
    max_batch_requests: int = 1000
    max_retries: int = 2


@dataclass(frozen=True)
class Retention:
    artifact_days: int = 30


@dataclass(frozen=True)
class Escalation:
    on_conflict: bool = True
    on_missing_evidence: bool = True
    max_candidates_per_request: int = 20
    high_risk_actions: tuple[str, ...] = ("forget", "reconcile")


@dataclass(frozen=True)
class Config:
    models: Models = field(default_factory=Models)
    sources: Sources = field(default_factory=Sources)
    repository: Repository = field(default_factory=Repository)
    safety: Safety = field(default_factory=Safety)
    budget: Budget = field(default_factory=Budget)
    limits: Limits = field(default_factory=Limits)
    retention: Retention = field(default_factory=Retention)
    escalation: Escalation = field(default_factory=Escalation)
    apply: Apply = field(default_factory=Apply)


# Integer keys that can be zero. All other integer keys must be 1 or more.
_ZERO_ALLOWED = {("limits", "max_retries"), ("retention", "artifact_days")}

# Rules for the repository file. A key with no rule here can never be set by a repository.
#   false_only: the repository can set the value to false.
#   true_only:  the repository can set the value to true.
#   lower:      the repository can make the number smaller.
#   superset:   the repository can add entries to the list.
_FALSE_ONLY, _TRUE_ONLY, _LOWER, _SUPERSET = "false_only", "true_only", "lower", "superset"
_REPO_RULES: dict[tuple[str, str], str] = {
    **{("sources", f.name): _FALSE_ONLY for f in dataclasses.fields(Sources)},
    ("repository", "incremental"): _TRUE_ONLY,
    ("repository", "include_session_history"): _FALSE_ONLY,
    ("safety", "filter_secrets"): _TRUE_ONLY,
    ("safety", "require_review"): _TRUE_ONLY,
    ("safety", "auto_commit"): _FALSE_ONLY,
    ("safety", "auto_push"): _FALSE_ONLY,
    ("safety", "cross_repository_context"): _FALSE_ONLY,
    ("budget", "max_cost_usd"): _LOWER,
    ("budget", "skip_unchanged"): _TRUE_ONLY,
    **{("limits", f.name): _LOWER for f in dataclasses.fields(Limits)},
    ("retention", "artifact_days"): _LOWER,
    ("escalation", "on_conflict"): _TRUE_ONLY,
    ("escalation", "on_missing_evidence"): _TRUE_ONLY,
    ("escalation", "max_candidates_per_request"): _LOWER,
    ("escalation", "high_risk_actions"): _SUPERSET,
}


def default_config() -> Config:
    """Return the configuration that applies when there is no file."""
    return Config()


def _fail(source: str, key: str, problem: str) -> UsageError:
    return UsageError(f"{source}: key '{key}' {problem}")


def _check_value(source: str, section: str, name: str, default: Any, value: Any) -> Any:
    """Check the type and the range of one value. Return the value in its stored form."""
    key = f"{section}.{name}"
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise _fail(source, key, "must be true or false")
        if (section, name) == ("budget", "allow_synchronous_fallback") and value:
            raise _fail(source, key, "must be false: the tool never changes from batch to standard requests")
        return value
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int):
            raise _fail(source, key, "must be an integer")
        minimum = 0 if (section, name) in _ZERO_ALLOWED else 1
        if value < minimum:
            raise _fail(source, key, f"must be {minimum} or more")
        return value
    if isinstance(default, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _fail(source, key, "must be a number")
        if not math.isfinite(value) or value < 0:
            raise _fail(source, key, "must be a finite number, 0 or more")
        return float(value)
    if isinstance(default, tuple):
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise _fail(source, key, "must be a list of strings that are not empty")
        if section == "apply" and any(not (prose.document(p) and prose.eligible(p)) for p in value):
            raise _fail(source, key, "must name exact supported root guides, AGENTS.md or current Markdown under docs/")
        return tuple(dict.fromkeys(value)) if section == "apply" else tuple(value)
    if not isinstance(value, str):
        raise _fail(source, key, "must be a string")
    if (section, name) == ("models", "provider") and value not in ("",) + PROVIDERS:
        raise _fail(source, key, "must be one of: " + ", ".join(PROVIDERS))
    if (section, name) == ("repository", "memory_directory") and not _is_safe_relative(value):
        raise _fail(source, key, "must be a relative path inside the repository")
    return value


def _is_safe_relative(text: str) -> bool:
    if not text or any(c in text for c in "*?[]"):
        return False
    posix, windows = PurePosixPath(text), PureWindowsPath(text)
    if not windows.parts or posix.is_absolute() or windows.is_absolute() or windows.drive or windows.root:
        return False
    return ".." not in posix.parts and ".." not in windows.parts


def _checked_values(data: Any, source: str) -> dict[str, dict[str, Any]]:
    """Check all sections and keys of parsed TOML data. Return only the keys that are present."""
    defaults = Config()
    if not isinstance(data, dict):
        raise UsageError(f"{source}: the file must contain tables")
    result: dict[str, dict[str, Any]] = {}
    for section, table in data.items():
        if section not in {f.name for f in dataclasses.fields(Config)}:
            raise _fail(source, section, "is not a known section")
        if not isinstance(table, dict):
            raise _fail(source, section, "must be a table")
        section_defaults = getattr(defaults, section)
        names = {f.name for f in dataclasses.fields(section_defaults)}
        result[section] = {}
        for name, value in table.items():
            if name not in names:
                raise _fail(source, f"{section}.{name}", "is not a known key")
            result[section][name] = _check_value(source, section, name, getattr(section_defaults, name), value)
    return result


def _replace(config: Config, values: dict[str, dict[str, Any]]) -> Config:
    sections = {
        section: dataclasses.replace(getattr(config, section), **table) for section, table in values.items() if table
    }
    return dataclasses.replace(config, **sections)


def parse_config(data: Any, source: str = CONFIG_FILE_NAME) -> Config:
    """Build a configuration from parsed TOML data of the user. A key that is absent has its default."""
    return _replace(Config(), _checked_values(data, source))


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise UsageError(f"{path.name}: the file is not valid TOML: {exc}") from exc
    except OSError as exc:
        raise UsageError(f"{path.name}: cannot read the file: {exc.strerror or exc}") from exc


def load_config(path: Path | None = None) -> Config:
    """Read the user configuration. A missing file gives the defaults."""
    if path is None:
        path = userdirs.config_dir() / CONFIG_FILE_NAME
    if not path.exists():
        return Config()
    return parse_config(_read_toml(path), path.name)


def apply_file(clone_id: str) -> Path:
    """The same local clone key as the submission policy. Never use a remote name."""
    if not re.fullmatch("[0-9a-f]{64}", clone_id):
        raise UsageError("Invalid clone identifier for document permissions.")
    return userdirs.config_dir() / "apply" / f"{clone_id}.toml"


def for_clone(config: Config, clone_id: str) -> Config:
    """A private list replaces the global list, including when it is empty."""
    path = apply_file(clone_id)
    if path.parent.is_symlink() or path.is_symlink():
        raise UsageError("The document permission file and its folder must not be symbolic links.")
    try:
        path.stat()
    except FileNotFoundError:
        return config
    except OSError as exc:
        raise UsageError(f"Cannot check document permissions: {exc}") from exc
    data = _read_toml(path)
    if set(data) != {"allowed_paths"}:
        raise UsageError(f"{path.name}: expected only allowed_paths in the clone file.")
    scope = parse_config({"apply": data}, path.name).apply
    return dataclasses.replace(config, apply=scope)


def require_models(config: Config) -> None:
    """Raise UsageError when the provider or a model is not set."""
    for name in ("provider", "extraction", "consolidation"):
        if not getattr(config.models, name).strip():
            raise UsageError(
                f"{CONFIG_FILE_NAME}: key 'models.{name}' is not set. Set the provider and the models before a run."
            )


def _narrow(rule: str | None, current: Any, wanted: Any) -> tuple[Any, bool]:
    """Return the value to use and a flag that is true when the repository value was refused."""
    if rule is None:
        return current, True
    if wanted == current:
        return current, False
    if rule == _FALSE_ONLY:
        return (False, False) if wanted is False else (current, True)
    if rule == _TRUE_ONLY:
        return (True, False) if wanted is True else (current, True)
    if rule == _LOWER:
        return (wanted, False) if wanted < current else (current, True)
    if set(current) <= set(wanted):  # _SUPERSET
        added = tuple(item for item in dict.fromkeys(wanted) if item not in current)
        return current + added, False
    return current, True


def merge_repo_config(user_config: Config, repo_config_path: Path) -> tuple[Config, list[str]]:
    """Apply the optional repository file to the user configuration. The repository file can only narrow.

    Return the new configuration and a list of warnings. Each warning names one key that the tool
    did not accept. For such a key the user value stays.
    """
    name = repo_config_path.name
    if repo_config_path.is_symlink():
        return user_config, [f"{name}: the file is a symbolic link. The tool did not read it."]
    if not repo_config_path.is_file():
        return user_config, []
    values = _checked_values(_read_toml(repo_config_path), name)
    warnings: list[str] = []
    accepted: dict[str, dict[str, Any]] = {}
    for section, table in values.items():
        for key, wanted in table.items():
            rule = _REPO_RULES.get((section, key))
            value, refused = _narrow(rule, getattr(getattr(user_config, section), key), wanted)
            if refused:
                reason = "a repository cannot set this key" if rule is None else "a repository can only narrow this value"
                warnings.append(f"{name}: key '{section}.{key}' is ignored: {reason}. The user value stays.")
            else:
                accepted.setdefault(section, {})[key] = value
    return _replace(user_config, accepted), warnings
