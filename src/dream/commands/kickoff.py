"""Read local evidence for a repository kickoff. No model calls or Git writes."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from dream import repo_identity
from dream.config import Config
from dream.errors import DreamError, UsageError


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base", help="Local ref to use as the review base. Default: origin/HEAD.")
    parser.add_argument("--verify", action="store_true", help="Check a committed kickoff branch before publication.")


def _git(root: Path, *args: str, optional: bool = False) -> str:
    result = repo_identity._run_git(root, "-c", "core.fsmonitor=false", *args)
    if result.returncode:
        if optional:
            return ""
        raise DreamError(f"Git {args[0]} failed (exit {result.returncode}).")
    return result.stdout


def _items(value: str) -> list[str]:
    return [part for part in value.split("\0") if part]


def _base(root: Path, explicit: str | None) -> tuple[str, str]:
    ref = explicit or _git(root, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", optional=True).strip()
    if ref and (
        ref.startswith("-") or repo_identity._run_git(root, "check-ref-format", "--allow-onelevel", ref).returncode
    ):
        raise UsageError("Use a Git ref name for --base, not a revision expression.")
    if not ref:
        # Do not infer a default when both names exist.
        refs = [
            name for name in ("refs/remotes/origin/main", "refs/remotes/origin/master", "refs/heads/main", "refs/heads/master")
            if _git(root, "show-ref", "--verify", "--hash", name, optional=True)
        ]
        if refs and len({name.rsplit("/", 1)[-1] for name in refs}) == 1:
            ref = refs[0]
    sha = _git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}", optional=True).strip() if ref else ""
    if explicit and not sha:
        raise UsageError("The requested kickoff base ref does not resolve to a commit.")
    return ref if sha else "", sha


def _paths(root: Path, head: str) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {
        key: [] for key in ("instructions", "memory", "docs", "skills", "checks", "format", "source", "archive", "other", "nonregular")
    }
    # List the committed snapshot. Do not traverse submodules, symlinks or untracked files.
    for item in _items(_git(root, "ls-tree", "-rz", "--full-tree", head)):
        meta, _, name = item.partition("\t")
        mode = meta.split()[0]
        path = Path(name)
        parts = path.parts
        lower = path.name.lower()
        if mode not in ("100644", "100755"):
            kind = "nonregular"
        elif parts[:2] == ("plans", "archive"):
            kind = "archive"
        elif lower in ("agents.md", "claude.md", "copilot-instructions.md"):
            kind = "instructions"
        elif parts[0] == "memory":
            kind = "memory"
        elif lower == "skill.md":
            kind = "skills"
        elif lower in (
            ".editorconfig", "pyproject.toml", "ruff.toml", ".ruff.toml", ".pre-commit-config.yaml",
            ".clang-format", "rustfmt.toml", "prettier.config.js", ".prettierrc", "biome.json",
        ):
            kind = "format"
        elif parts[0] in ("tests", "scripts") or parts[:2] == (".github", "workflows"):
            kind = "checks"
        elif parts[0] == "docs" or path.suffix.lower() in (".md", ".rst", ".adoc"):
            kind = "docs"
        elif path.suffix.lower() in (".py", ".js", ".ts", ".rs", ".go", ".cs", ".java", ".c", ".h", ".cpp", ".rb", ".sh"):
            kind = "source"
        else:
            kind = "other"
        groups[kind].append(name)
    return {key: sorted(values) for key, values in groups.items()}


def _branches(root: Path, base: str) -> list[dict[str, Any]]:
    args = ["for-each-ref", "--format=%(refname)%09%(objectname)%09%(upstream)%09%(upstream:track)",
            "refs/heads", "refs/remotes"]
    display = _git(root, *args)
    reachable = set(_git(root, "for-each-ref", f"--merged={base}", "--format=%(refname)", "refs/heads", "refs/remotes").splitlines()) if base else set()
    # Only report occupancy, not filesystem paths.
    occupied = {
        row.removeprefix("branch ") for row in _items(_git(root, "worktree", "list", "--porcelain", "-z"))
        if row.startswith("branch ")
    }
    result = []
    for row in display.splitlines():
        ref, oid, upstream, tracking = row.split("\t", 3)
        if ref.endswith("/HEAD") and ref.startswith("refs/remotes/"):
            continue
        result.append({
            "ref": ref, "head": oid, "upstream": upstream or None, "upstream_gone": tracking == "[gone]",
            "checked_out": ref in occupied, "ancestor_of_cached_base": (ref in reachable) if base else None,
        })
    return result


def inventory(path: Path, base: str | None) -> dict[str, Any]:
    identity = repo_identity.resolve(path)
    if not identity.head:
        raise UsageError("Kickoff needs at least one commit.")
    ref, sha = _base(identity.root, base)
    dirty = bool(_git(identity.root, "status", "--porcelain=v1", "-z", "--untracked-files=all"))
    distance = None
    if sha:
        counts = _git(identity.root, "rev-list", "--left-right", "--count", f"{sha}...{identity.head}").split()
        distance = {"behind": int(counts[0]), "ahead": int(counts[1])}
    return {
        "version": 1, "head": identity.head, "branch": identity.branch or None, "dirty": dirty,
        "base_ref": ref or None, "base_head": sha or None, "distance": distance,
        "paths": _paths(identity.root, identity.head),
        "refs": _branches(identity.root, sha),
        "limits": "Local Git evidence only. Refresh the remote and check PRs before calling any branch obsolete.",
    }


def verify(path: Path, data: dict[str, Any]) -> dict[str, Any]:
    identity = repo_identity.resolve(path)
    root = identity.root
    issues = []
    base = data["base_head"]
    base_ref = data["base_ref"] or ""
    changed: list[str] = []
    protected = {"main", "master", base_ref.rsplit("/", 1)[-1]}
    distance = data["distance"] or {}
    if identity.head != data["head"] or identity.branch != data["branch"]:
        issues.append("The branch changed during the audit. Run verify again.")
    if data["dirty"]:
        issues.append("The worktree has uncommitted changes.")
    if not identity.branch or identity.branch in protected or base_ref == f"refs/heads/{identity.branch}":
        issues.append("Use a separate kickoff branch.")
    if not base:
        issues.append("No review base is known. Use --base with a local ref.")
    else:
        if distance.get("behind"):
            issues.append("The branch does not include the cached base tip.")
        if not distance.get("ahead"):
            issues.append("There are no kickoff commits to publish.")
        # Use immutable commit IDs from this snapshot for all comparisons.
        args = (base, data["head"], "--")
        changed = _items(_git(root, "diff", "--no-ext-diff", "--name-only", "-z", *args))
        if not changed:
            issues.append("The kickoff branch has no net file changes.")
        if repo_identity._run_git(root, "diff", "--no-ext-diff", "--check", *args).returncode:
            issues.append("git diff --check did not pass.")
    return {"passed": not issues, "issues": issues, "changed_paths": sorted(changed),
            "scope": "Git preflight only. Repository tests, content review and remote state are separate checks."}


def run(args: argparse.Namespace, config: Config) -> int:
    if args.run or args.max_cost_usd is not None or args.full_audit:
        raise UsageError("Kickoff does not use a Dream run ID, a provider budget or --full-audit.")
    data = inventory(args.repo, args.base)
    if args.verify:
        data["verify"] = verify(args.repo, data)
    if args.json:
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        print(f"HEAD: {data['head'][:12]} on {data['branch'] or '(detached)'}")
        print(f"Base: {data['base_ref'] or '(unknown)'}")
        print("Worktree: " + ("dirty" if data["dirty"] else "clean"))
        for category, names in data["paths"].items():
            print(f"{category}: {len(names)}")
        print(f"Branch refs: {len(data['refs'])}. Use --json for the full inventory.")
        print(data["limits"])
        if args.verify:
            print(data["verify"]["scope"])
            for issue in data["verify"]["issues"]:
                print(issue)
    return 1 if args.verify and not data["verify"]["passed"] else 0
