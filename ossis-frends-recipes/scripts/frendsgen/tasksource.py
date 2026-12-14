"""Read a Frends Task's C# source live from its public repository.

Nothing is bundled: the repository is shallow-cloned into a cache outside the
skill folder (`$FRENDS_TASK_CACHE`, default `~/.cache/frends-task-source`),
the project whose `FrendsTaskMetadata.json` names the Task is found, and its
`.cs` files are read at the version asked for. `FRENDS_TASK_OFFLINE=1`
forbids network access; then only what is already cached is used.

Where the repository is: the Task's page on docs.frends.com links it
(`/tasks/tasks/<system>/<method>.md`). Package names do not map cleanly to
repositories (`Frends.CSV.ConvertToJSON` is not in `Frends.CSV`), so pass the
link; `Frends.<System>` under FrendsPlatform is only the fallback guess.
"""

import json
import os
import re
import subprocess
from typing import Dict, Optional, Tuple

from .ir import SpecError

ORG = "https://github.com/FrendsPlatform"


def cache_dir() -> str:
    d = os.environ.get("FRENDS_TASK_CACHE") or os.path.join(
        os.path.expanduser("~"), ".cache", "frends-task-source")
    os.makedirs(d, exist_ok=True)
    return d


def offline() -> bool:
    return os.environ.get("FRENDS_TASK_OFFLINE", "") not in ("", "0", "false")


def _git(args, cwd=None, check=True) -> str:
    env = dict(os.environ, GIT_LFS_SKIP_SMUDGE="1", GIT_TERMINAL_PROMPT="0")
    r = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True,
                       env=env, timeout=600)
    if check and r.returncode != 0:
        raise SpecError(f"git {' '.join(args[:2])} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def repo_url(task_id: str, source: Optional[str]) -> str:
    """A docs page link (`.../tree/main/<folder>`), a repo URL or a local clone
    -> what `checkout` takes."""
    if source and os.path.isdir(os.path.expanduser(source)):
        return os.path.abspath(os.path.expanduser(source))
    if source:
        m = re.match(r"(https://github\.com/[^/]+/[^/#?]+)", source.strip())
        if not m:
            raise SpecError(f"{task_id}: source {source!r} is not a github.com URL")
        return m.group(1).removesuffix(".git")
    parts = task_id.split(".")
    if len(parts) < 3:
        raise SpecError(f"{task_id!r} is not a Task id like Frends.System.Action")
    return f"{ORG}/{parts[0]}.{parts[1]}"


def checkout(url: str) -> str:
    """Shallow clone (or reuse) `url` in the cache; returns the local path.
    A local clone is used where it is, as it is."""
    if os.path.isdir(url):
        if not os.path.isdir(os.path.join(url, ".git")):
            raise SpecError(f"{url} is not a git clone")
        return url
    name = "__".join(url.rstrip("/").split("/")[-2:])
    path = os.path.join(cache_dir(), name)
    if os.path.isdir(os.path.join(path, ".git")):
        return path
    if offline():
        raise SpecError(f"{url} is not cached and FRENDS_TASK_OFFLINE forbids "
                        f"fetching it")
    _git(["clone", "-q", "--depth", "1", url, path])
    return path


def _metadata_files(repo: str, rev: str):
    out = _git(["ls-tree", "-r", "--name-only", rev], cwd=repo)
    return [p for p in out.splitlines() if p.endswith("FrendsTaskMetadata.json")]


def find_project(repo: str, task_id: str, rev: str = "HEAD") -> Tuple[str, str]:
    """-> (project folder, TaskMethod) for the Task whose metadata names it."""
    candidates = []
    for meta in _metadata_files(repo, rev):
        try:
            doc = json.loads(_git(["show", f"{rev}:{meta}"], cwd=repo).lstrip("﻿"))
        except (ValueError, SpecError):
            continue
        folder = os.path.dirname(meta)
        for t in doc.get("Tasks") or []:
            tm = t.get("TaskMethod") or ""
            candidates.append((folder, tm))
            if os.path.basename(folder) == task_id or tm.startswith(task_id + "."):
                return folder, tm
    names = sorted({os.path.basename(f) for f, _ in candidates})
    raise SpecError(f"{task_id}: no project in this repository declares it "
                    f"(FrendsTaskMetadata.json). Projects here: {names}")


def _version_at(repo: str, folder: str, rev: str) -> Optional[str]:
    out = _git(["ls-tree", "--name-only", rev, folder + "/"], cwd=repo, check=False)
    for p in out.splitlines():
        if p.endswith(".csproj"):
            txt = _git(["show", f"{rev}:{p}"], cwd=repo, check=False)
            m = re.search(r"<Version>\s*([^<\s]+)\s*</Version>", txt)
            if m:
                return m.group(1)
    return None


def _commits_for_version(repo: str, folder: str, version: str):
    """(newest, first) commit at which the project's csproj says `version`.
    Parameters sometimes change between them without a version bump, and
    public packages have been built from either end."""
    for depth in (200, 2000):
        if not offline() and os.path.isfile(os.path.join(repo, ".git", "shallow")):
            _git(["fetch", "-q", f"--depth={depth}", "origin"], cwd=repo, check=False)
        log = _git(["log", "--format=%H", "HEAD", "--", folder], cwd=repo, check=False)
        newest = first = None
        for commit in log.split():          # newest first
            if _version_at(repo, folder, commit) == version:
                newest = newest or commit
                first = commit
            elif newest:
                break
        if newest:
            return newest, first
        if offline():
            break
    return None, None


def read(task_id: str, version: Optional[str] = None,
         source: Optional[str] = None) -> Dict[str, object]:
    """-> {files, task_method, version, commit, url, note}. With `version`,
    the source at that version when the history has it, else the newest with
    a note saying so."""
    url = repo_url(task_id, source)
    repo = checkout(url)
    folder, task_method = find_project(repo, task_id)
    rev, first, note = "HEAD", None, None
    have = _version_at(repo, folder, "HEAD")
    if version and have != version:
        commit, first = _commits_for_version(repo, folder, version)
        if commit:
            rev = commit
            folder, task_method = find_project(repo, task_id, rev)
        else:
            note = (f"{task_id}: version {version} not found in the history; "
                    f"read {have} instead. Check its parameters against the Task's "
                    f"changelog.")
    files = _cs_files(repo, folder, rev)
    commit = _git(["rev-parse", rev], cwd=repo).strip()
    first_files = (_cs_files(repo, folder, first)
                   if first and first != commit else None)
    return {"files": files, "first_files": first_files, "task_method": task_method,
            "version": _version_at(repo, folder, rev), "commit": commit,
            "url": url, "note": note}


def _cs_files(repo: str, folder: str, rev: str) -> Dict[str, str]:
    files = {}
    listing = _git(["ls-tree", "-r", "--name-only", rev, folder + "/"], cwd=repo)
    for p in listing.splitlines():
        low = p.lower()
        if low.endswith(".cs") and "/obj/" not in low and "/bin/" not in low \
                and ".tests/" not in low and "/tests/" not in low:
            files[p] = _git(["show", f"{rev}:{p}"], cwd=repo)
    return files
