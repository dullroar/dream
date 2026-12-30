"""The command `dream doctor`: examine the configuration, the credentials, the sources and the installation.

The command prints one line for each check. Each line starts with `ok`, `warn` or `fail`.
With `--json`, the command prints a list of objects with the keys `section`, `name`, `status`
and `detail`. The exit code is 1 when one check or more has the status `fail`. If not, it is 0.

The command makes no network call and no model call. It writes no file. It reads the API key
variable only to learn if it is set. It never prints the value.

An installed skill has the text `SKILL_MARKER` in its `SKILL.md`. A `SKILL.md` with the name of a
product skill and without this text is a file of a different owner: a name conflict.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from dream import adapters, policy, pricing, repo_identity, userdirs
from dream.adapters.base import SourceContext
from dream.config import (
    CONFIG_FILE_NAME, PROVIDERS, REPO_CONFIG_FILE_NAME, Config, apply_file, for_clone, load_config, merge_repo_config,
)
from dream.errors import EXIT_FAILED, EXIT_OK, DreamError
from dream.providers import anthropic as anthropic_provider
from dream.providers import openai as openai_provider
from dream.records import Coverage
from dream.repo_identity import RepoIdentity
from dream.state import DB_NAME

OK = "ok"
WARN = "warn"
FAIL = "fail"
STATUSES = (OK, WARN, FAIL)

MINIMUM_PYTHON = (3, 11)

# The sections, in the sequence of the output.
SECTION_PYTHON = "python"
SECTION_CONFIG = "config"
SECTION_MODELS = "models"
SECTION_KEY = "key"
SECTION_PRICING = "pricing"
SECTION_STATE = "state"
SECTION_REPOSITORY = "repository"
SECTION_ADAPTER = "adapter"
SECTION_SKILLS = "skills"
SECTIONS = (
    SECTION_PYTHON,
    SECTION_CONFIG,
    SECTION_MODELS,
    SECTION_KEY,
    SECTION_PRICING,
    SECTION_STATE,
    SECTION_REPOSITORY,
    SECTION_ADAPTER,
    SECTION_SKILLS,
)

# The environment variable that holds the API key of each provider.
KEY_VARIABLES: dict[str, str] = {
    "openai": openai_provider.KEY_VARIABLE,
    "anthropic": anthropic_provider.KEY_VARIABLE,
}

REASON_NOT_IMPLEMENTED = "adapter not implemented"

# The product skills, and the text that the installer puts in each `SKILL.md` that it writes.
SKILL_NAMES = ("dream", "dream-now", "dream-kickoff")
SKILL_FILE_NAME = "SKILL.md"
SKILL_MARKER = "dream-installer-marker"

# The user skill directories, relative to the home directory. The value is true when a product
# skill is expected there. `.copilot/skills` is optional: Copilot also reads `.agents/skills`.
SKILL_DIRECTORIES: tuple[tuple[str, bool], ...] = (
    (".claude/skills", True),
    (".agents/skills", True),
    (".copilot/skills", False),
)

_COVERAGE_STATUS = {"complete": OK, "partial": WARN, "unavailable": OK, "disabled": OK, "failed": FAIL}
_MARKER_READ_BYTES = 1_000_000


@dataclass(frozen=True)
class Check:
    """The result of one check."""

    section: str
    name: str
    status: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return dataclasses.asdict(self)

    def line(self) -> str:
        return f"{self.status:<4}  {self.section}: {self.name}: {self.detail}"


def configure(parser: argparse.ArgumentParser) -> None:
    """Add the options of this command. It has only the options of all commands."""


def user_home() -> Path:
    """The home directory that holds the agent stores and the user skill directories."""
    return Path.home()


# ----- the checks


def _check_python(version: tuple[int, ...]) -> list[Check]:
    text = ".".join(str(part) for part in version[:3])
    wanted = ".".join(str(part) for part in MINIMUM_PYTHON)
    if tuple(version[:2]) >= MINIMUM_PYTHON:
        return [Check(SECTION_PYTHON, "version", OK, f"{text} (minimum {wanted})")]
    return [Check(SECTION_PYTHON, "version", FAIL, f"{text} is too old. The minimum is {wanted}.")]


def _check_config(config: Config) -> tuple[Config, list[Check]]:
    """Load the user configuration again. Return the configuration to use and the result."""
    path = userdirs.config_dir() / CONFIG_FILE_NAME
    try:
        loaded = load_config(path)
    except DreamError as exc:
        return config, [Check(SECTION_CONFIG, "file", FAIL, f"{exc} ({path})")]
    if path.exists():
        return loaded, [Check(SECTION_CONFIG, "file", OK, f"loaded {path}")]
    return loaded, [Check(SECTION_CONFIG, "file", OK, f"no file {path}. The defaults apply.")]


def _check_models(config: Config) -> list[Check]:
    checks = []
    for name in ("provider", "extraction", "consolidation"):
        value = getattr(config.models, name).strip()
        if value:
            checks.append(Check(SECTION_MODELS, name, OK, value))
        else:
            checks.append(
                Check(SECTION_MODELS, name, FAIL, f"not set. Set 'models.{name}' in {CONFIG_FILE_NAME}.")
            )
    return checks


def _check_key(config: Config, environ: Mapping[str, str]) -> list[Check]:
    """Tell if the key variable is set. The value never goes into a result."""
    provider = config.models.provider.strip()
    checks = []
    for name in PROVIDERS:
        variable = KEY_VARIABLES.get(name)
        if variable is None or (provider and name != provider):
            continue
        is_set = bool(environ.get(variable, "").strip())
        if is_set:
            checks.append(Check(SECTION_KEY, variable, OK, "set"))
        elif provider:
            checks.append(Check(SECTION_KEY, variable, FAIL, f"not set. The provider '{name}' needs this variable."))
        else:
            checks.append(Check(SECTION_KEY, variable, WARN, "not set"))
    return checks


def _check_pricing(config: Config) -> list[Check]:
    try:
        table = pricing.load_table()
    except DreamError as exc:
        return [Check(SECTION_PRICING, "table", FAIL, str(exc))]
    checks = [Check(SECTION_PRICING, "table", OK, f"{len(table.entries())} models in {table.path}")]
    provider = config.models.provider.strip()
    models = dict.fromkeys(
        value.strip() for value in (config.models.extraction, config.models.consolidation) if value.strip()
    )
    if not provider or not models:
        checks.append(Check(SECTION_PRICING, "models", WARN, "the provider or the models are not set. No price to examine."))
        return checks
    for model in models:
        entry = table.models.get((provider, model))
        if entry is None:
            checks.append(
                Check(
                    SECTION_PRICING,
                    model,
                    FAIL,
                    f"the model is not in the price table for the provider '{provider}'. "
                    f"Add it to a file {pricing.PRICING_FILE_NAME} in the configuration directory.",
                )
            )
        else:
            checks.append(Check(SECTION_PRICING, model, OK, f"prices of {entry.date} in {entry.currency}"))
    return checks


def _mode_problem(path: Path) -> str:
    """Return a text if other users can use the path (POSIX only). If not, return an empty text."""
    if os.name != "posix":
        return ""
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        return f"other users have access (mode {mode:04o})"
    return ""


def _check_state() -> list[Check]:
    directory = userdirs.state_dir()
    try:
        if not directory.exists():
            return [Check(SECTION_STATE, "directory", OK, f"{directory} does not exist. The first run creates it.")]
        if not directory.is_dir():
            return [Check(SECTION_STATE, "directory", FAIL, f"{directory} is not a directory")]
        if not os.access(directory, os.R_OK | os.W_OK | os.X_OK):
            return [Check(SECTION_STATE, "directory", FAIL, f"{directory}: this user cannot read and write the directory")]
        problem = _mode_problem(directory)
        if problem:
            checks = [Check(SECTION_STATE, "directory", WARN, f"{directory}: {problem}. The correct mode is 0700.")]
        else:
            checks = [Check(SECTION_STATE, "directory", OK, f"{directory} is private to this user")]
        database = directory / DB_NAME
        if database.is_file():
            problem = _mode_problem(database)
            if problem:
                checks.append(Check(SECTION_STATE, DB_NAME, WARN, f"{problem}. The correct mode is 0600."))
            else:
                checks.append(Check(SECTION_STATE, DB_NAME, OK, "private to this user"))
        return checks
    except OSError as exc:
        return [Check(SECTION_STATE, "directory", FAIL, f"{directory}: {exc.strerror or exc}")]


def _check_repository(repo: Path, config: Config) -> tuple[RepoIdentity | None, Config, list[Check]]:
    """Find the repository. Return the identity, the configuration in effect and the result."""
    try:
        identity = repo_identity.resolve(repo)
    except DreamError as exc:
        return None, config, [Check(SECTION_REPOSITORY, "root", FAIL, str(exc))]
    checks = [Check(SECTION_REPOSITORY, "root", OK, str(identity.root))]

    try:
        config = for_clone(config, identity.clone_id)
        names = ", ".join(config.apply.allowed_paths) or "memory only"
        checks.append(Check(SECTION_REPOSITORY, "documents", OK,
                            f"{names}. Clone override: {apply_file(identity.clone_id)}"))
    except DreamError as exc:
        checks.append(Check(SECTION_REPOSITORY, "documents", FAIL, str(exc)))

    try:
        config, warnings = merge_repo_config(config, identity.root / REPO_CONFIG_FILE_NAME)
    except DreamError as exc:
        checks.append(Check(SECTION_REPOSITORY, REPO_CONFIG_FILE_NAME, FAIL, str(exc)))
    else:
        for warning in warnings:
            checks.append(Check(SECTION_REPOSITORY, REPO_CONFIG_FILE_NAME, WARN, warning))

    provider = config.models.provider.strip()
    try:
        entry = policy.find(identity.clone_id)
    except DreamError as exc:
        checks.append(Check(SECTION_REPOSITORY, "authorization", FAIL, str(exc)))
        return identity, config, checks
    if entry is None:
        detail = "not authorized. No data can leave the machine. To authorize, run 'dream authorize'."
        checks.append(Check(SECTION_REPOSITORY, "authorization", WARN, detail))
    else:
        detail = (
            f"authorized on {entry.date} for: {', '.join(entry.providers) or 'no provider'}; "
            f"classification: {entry.classification}; "
            f"transcripts: {'permitted' if policy.SOURCE_TRANSCRIPTS in entry.sources else 'not permitted'}"
        )
        if provider and provider not in entry.providers:
            detail += f". The configured provider '{provider}' is not authorized."
            checks.append(Check(SECTION_REPOSITORY, "authorization", WARN, detail))
        else:
            checks.append(Check(SECTION_REPOSITORY, "authorization", OK, detail))
    return identity, config, checks


def _coverage_detail(report: Coverage) -> str:
    parts = [report.status]
    if report.status in ("complete", "partial"):
        parts.append(f"found {report.found}, read {report.read}, excluded {report.excluded}")
    if report.format_version:
        parts.append(f"format {report.format_version}")
    if report.reason:
        parts.append(report.reason)
    return "; ".join(parts)


def _source_permitted(module: str, config: Config) -> bool:
    """False when the configuration turns off the one source of this adapter module."""
    key = {"git_history": "git"}.get(module, module)
    return bool(getattr(config.sources, key, True))


def _check_adapters(identity: RepoIdentity | None, config: Config, home: Path) -> list[Check]:
    """Report each adapter with its coverage for this repository, and the adapters that do not exist."""
    found, missing = adapters.load_adapters()
    checks = []
    for module in adapters.ADAPTER_MODULES:
        if module in missing or module not in found:
            checks.append(Check(SECTION_ADAPTER, module, WARN, f"unavailable; {REASON_NOT_IMPLEMENTED}"))
            continue
        if identity is None:
            checks.append(Check(SECTION_ADAPTER, module, WARN, "no repository. The coverage is not known."))
            continue
        if not _source_permitted(module, config):
            checks.append(Check(SECTION_ADAPTER, module, OK, "disabled; the configuration turns this source off"))
            continue
        context = SourceContext(repo=identity, config=config, home=home, watermark=None)
        try:
            _records, report, _watermark = found[module].collect(context)
        except (DreamError, OSError, ValueError) as exc:
            checks.append(Check(SECTION_ADAPTER, module, FAIL, f"failed; the adapter failed: {exc}"))
            continue
        checks.append(Check(SECTION_ADAPTER, module, _COVERAGE_STATUS.get(report.status, FAIL), _coverage_detail(report)))
    for module in missing:
        if module not in adapters.ADAPTER_MODULES:
            checks.append(Check(SECTION_ADAPTER, module, WARN, f"unavailable; {REASON_NOT_IMPLEMENTED}"))
    return checks


def _has_marker(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            data = handle.read(_MARKER_READ_BYTES)
    except OSError:
        return False
    return SKILL_MARKER.encode("ascii") in data


def _check_skills(home: Path) -> list[Check]:
    """Report the installed skill files in each user skill directory, and each name conflict."""
    checks = []
    for relative, expected in SKILL_DIRECTORIES:
        directory = home.joinpath(*relative.split("/"))
        label = f"~/{relative}"
        ours: list[str] = []
        conflicts: list[str] = []
        try:
            folders = sorted(item for item in directory.iterdir() if item.is_dir()) if directory.is_dir() else []
        except OSError as exc:
            checks.append(Check(SECTION_SKILLS, label, WARN, f"cannot read the directory: {exc.strerror or exc}"))
            continue
        for folder in folders:
            skill_file = folder / SKILL_FILE_NAME
            if not skill_file.is_file():
                continue
            if _has_marker(skill_file):
                ours.append(folder.name)
            elif folder.name in SKILL_NAMES:
                conflicts.append(folder.name)
        for name in ours:
            checks.append(Check(SECTION_SKILLS, f"{label}/{name}", OK, f"installed ({SKILL_FILE_NAME})"))
        for name in conflicts:
            detail = (
                f"name conflict: {SKILL_FILE_NAME} is not a file of this tool. The installer does not replace it. "
                "Install the skills with a different name."
            )
            checks.append(Check(SECTION_SKILLS, f"{label}/{name}", WARN, detail))
        if not ours and not conflicts:
            status = WARN if expected else OK
            optional = "" if expected else " This directory is optional."
            checks.append(Check(SECTION_SKILLS, label, status, f"no skill of this tool is installed.{optional}"))
    return checks


def run_checks(
    repo: Path,
    config: Config,
    *,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    python_version: tuple[int, ...] | None = None,
) -> list[Check]:
    """Do all checks and return the results, in the sequence of `SECTIONS`.

    The function makes no network call and writes no file.
    """
    home = Path(home) if home is not None else user_home()
    environ = os.environ if environ is None else environ
    version = tuple(sys.version_info[:3]) if python_version is None else tuple(python_version)

    checks = _check_python(version)
    config, config_checks = _check_config(config)
    checks += config_checks
    checks += _check_models(config)
    checks += _check_key(config, environ)
    checks += _check_pricing(config)
    checks += _check_state()
    identity, effective, repository_checks = _check_repository(Path(repo), config)
    checks += repository_checks
    checks += _check_adapters(identity, effective, home)
    checks += _check_skills(home)
    return checks


def exit_code(checks: list[Check]) -> int:
    """1 when a check failed. 0 when all checks are `ok` or `warn`."""
    return EXIT_FAILED if any(check.status == FAIL for check in checks) else EXIT_OK


def run(args: argparse.Namespace, config: Config) -> int:
    checks = run_checks(Path(args.repo), config)
    if getattr(args, "json", False):
        data: list[dict[str, Any]] = [check.to_dict() for check in checks]
        print(json.dumps(data, indent=2))
    else:
        for check in checks:
            print(check.line())
        counts = {status: sum(1 for check in checks if check.status == status) for status in STATUSES}
        print(f"{len(checks)} checks: {counts[OK]} ok, {counts[WARN]} warn, {counts[FAIL]} fail")
    return exit_code(checks)
