"""Read local evidence for a repository kickoff. No model calls or Git writes."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from dream import prose, repo_identity, userdirs
from dream.config import Config
from dream.errors import DreamError, UsageError


KICKOFF_VERSION = 2
_TRAILER_KEY = "Dream-Kickoff"
_OID = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
_MARKER = re.compile(rf"v([1-9][0-9]*) audited=({_OID}) tree=({_OID})")
_TRAILERS = f"%(trailers:key={_TRAILER_KEY},valueonly,unfold)"
_GREP = f"^{_TRAILER_KEY}:"


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base", help="Local ref to use as the review base. Default: origin/HEAD.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true", help="Check a committed kickoff branch before publication.")
    mode.add_argument("--marker", action="store_true", help="Print the commit trailer and PR marker for the base.")
    mode.add_argument("--record-clean", action="store_true", help="Record a clean audit in local Dream state.")


def _git(root: Path, *args: str, optional: bool = False) -> str:
    result = repo_identity.run_git(root, "-c", "core.fsmonitor=false", *args)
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
        ref.startswith("-") or repo_identity.run_git(root, "check-ref-format", "--allow-onelevel", ref).returncode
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


def _tree(root: Path, commit: str) -> str:
    return _git(root, "rev-parse", f"{commit}^{{tree}}").strip()


def _marker(sha: str, tree: str) -> dict[str, str]:
    trailer = f"{_TRAILER_KEY}: v{KICKOFF_VERSION} audited={sha} tree={tree}"
    visible = f"Dream kickoff run. Audited `{sha[:12]}`."
    return {"trailer": trailer, "pr_body": f"<!-- {trailer} -->\n{visible}"}


def _clean_path(identity: repo_identity.RepoIdentity) -> Path:
    return userdirs.state_dir() / "kickoff" / f"{identity.clone_id}.json"


def _read_clean(identity: repo_identity.RepoIdentity) -> tuple[int, str, str] | None:
    try:
        raw = json.loads(_clean_path(identity).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    except OSError as exc:
        raise DreamError(f"Cannot read the local clean kickoff record: {exc}") from exc
    if not isinstance(raw, dict):
        return None
    version, commit, tree = raw.get("version"), raw.get("commit"), raw.get("tree")
    if type(version) is int and all(isinstance(oid, str) and re.fullmatch(_OID, oid) for oid in (commit, tree)):
        return version, commit, tree
    return None


def _record_clean(identity: repo_identity.RepoIdentity, sha: str, tree: str) -> None:
    path = _clean_path(identity)
    temp = None
    try:
        userdirs.ensure_private(path.parent)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            json.dump({"version": KICKOFF_VERSION, "commit": sha, "tree": tree}, handle)
        os.replace(temp, path)
    except OSError as exc:
        raise DreamError(f"Cannot write the local clean kickoff record: {exc}") from exc
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _repeat(identity: repo_identity.RepoIdentity, sha: str, tree: str, full_audit: bool) -> dict[str, Any]:
    def result(proceed, reason, commit=None, state=None):
        return {"proceed": proceed, "reason": reason, "marker_commit": commit,
                "state": state, "overridden": full_audit}

    if full_audit:
        return result(True, "The repeat guard was overridden by --full-audit.")
    if not sha:
        return result(True, "No base tree is known. Resolve the base before auditing.")
    root = identity.root
    old = None
    pending = None
    fmt = f"%H%x00%T%x00{_TRAILERS}"
    fields = _git(root, "log", "--all", sha, "--grep=" + _GREP, "-z", "--format=" + fmt).split("\0")
    for commit, commit_tree, trailers in zip(fields[0::3], fields[1::3], fields[2::3]):
        for line in trailers.splitlines():
            match = _MARKER.fullmatch(line)
            if not match or tree not in (commit_tree, match[3]):
                continue
            ancestry = repo_identity.run_git(root, "merge-base", "--is-ancestor", commit, sha)
            if ancestry.returncode not in (0, 1):
                raise DreamError("Cannot check whether the kickoff marker is in the base history.")
            if ancestry.returncode == 0 and tree == commit_tree:
                state = "merged"
            elif ancestry.returncode == 1 and tree == match[3]:
                state = "pending"
            else:
                continue
            version = int(match[1])
            if version < KICKOFF_VERSION:
                old = old or (commit, state)
            elif version == KICKOFF_VERSION:
                if state == "merged":
                    return result(False, "The base tree still matches a merged kickoff.", commit, state)
                pending = pending or commit
    if pending:
        return result(False, "A pending kickoff already audited this base tree.", pending, "pending")
    clean = _read_clean(identity)
    if clean and clean[2] == tree:
        if clean[0] == KICKOFF_VERSION:
            return result(False, "A local clean audit already covered this base tree.", clean[1], None)
        if clean[0] < KICKOFF_VERSION:
            old = old or (clean[1], None)
    if old:
        return result(True, "The matching audit used an older kickoff version.", *old)
    return result(True, "No matching kickoff marker or clean audit was found.")


def inventory(path: Path, base: str | None, *, full_audit: bool = False) -> dict[str, Any]:
    identity = repo_identity.resolve(path)
    if not identity.head:
        raise UsageError("Kickoff needs at least one commit.")
    ref, sha = _base(identity.root, base)
    dirty = bool(_git(identity.root, "status", "--porcelain=v1", "-z", "--untracked-files=all"))
    distance = None
    if sha:
        counts = _git(identity.root, "rev-list", "--left-right", "--count", f"{sha}...{identity.head}").split()
        distance = {"behind": int(counts[0]), "ahead": int(counts[1])}
    tree = _tree(identity.root, sha) if sha else ""
    return {
        "version": KICKOFF_VERSION, "head": identity.head, "branch": identity.branch or None, "dirty": dirty,
        "base_ref": ref or None, "base_head": sha or None, "base_tree": tree or None, "distance": distance,
        "repeat": _repeat(identity, sha, tree, full_audit),
        "paths": _paths(identity.root, identity.head),
        "refs": _branches(identity.root, sha),
        "limits": "Local Git evidence only. Refresh the remote and check PRs before calling any branch obsolete.",
    }


def _scope_issues(root: Path, commit: str) -> list[str]:
    """Check every commit, including both ends of renames and later reversions."""
    fields = _items(_git(root, "diff-tree", "--root", "-m", "-r", "--raw", "-z", "--no-renames",
                         "--no-commit-id", commit, "--"))
    issues = []
    for meta, path in zip(fields[::2], fields[1::2], strict=True):
        old, new = meta.lstrip(":").split()[:2]
        if not prose.eligible(path) or {old, new} - {"100644", "000000"}:
            issues.append(f"Commit {commit[:12]} changes a path or mode outside Dream scope: {path}")
    return issues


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
        expected = _marker(base, data["base_tree"])["trailer"].split(": ", 1)[1]
        for commit in _git(root, "rev-list", f"{base}..{data['head']}").splitlines():
            issues.extend(_scope_issues(root, commit))
            trailers = _git(root, "show", "-s", f"--format={_TRAILERS}", commit)
            if expected not in trailers.splitlines():
                issues.append(f"Commit {commit[:12]} has no matching Dream-Kickoff trailer.")
        # Use immutable commit IDs from this snapshot for all comparisons.
        args = (base, data["head"], "--")
        changed = _items(_git(root, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", *args))
        if not changed:
            issues.append("The kickoff branch has no net file changes.")
        if repo_identity.run_git(root, "diff", "--no-ext-diff", "--check", *args).returncode:
            issues.append("git diff --check did not pass.")
    return {"passed": not issues, "issues": issues, "changed_paths": sorted(changed),
            "scope": "Git preflight only. Repository tests, content review and remote state are separate checks."}


def run(args: argparse.Namespace, config: Config) -> int:
    if args.run or args.max_cost_usd is not None:
        raise UsageError("Kickoff does not use a Dream run ID or a provider budget.")
    data = inventory(args.repo, args.base, full_audit=args.full_audit)
    if args.marker or args.record_clean:
        sha, tree = data["base_head"], data["base_tree"]
        if not sha:
            raise UsageError("No review base is known. Use --base with a local ref.")
        if args.marker:
            marker = _marker(sha, tree)
            print(json.dumps(marker, indent=2) if args.json else f"{marker['trailer']}\n\n{marker['pr_body']}")
        else:
            identity = repo_identity.resolve(args.repo)
            if data["dirty"] or identity.head != data["head"] or _tree(identity.root, identity.head) != tree:
                raise UsageError("Record a clean audit from a clean checkout of the audited base tree.")
            if not args.dry_run:
                _record_clean(identity, sha, tree)
            message = f"{'Would record' if args.dry_run else 'Recorded'} a clean kickoff at {sha[:12]}."
            print(json.dumps({"recorded": not args.dry_run, "base_tree": tree, "message": message}) if args.json else message)
        return 0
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
        print(data["repeat"]["reason"])
        print(data["limits"])
        if args.verify:
            print(data["verify"]["scope"])
            for issue in data["verify"]["issues"]:
                print(issue)
    return 1 if args.verify and not data["verify"]["passed"] else 0
