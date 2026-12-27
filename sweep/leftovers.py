"""Leftover scanning: name-based traces, snapshot monitoring, hunter search.

This is the Linux analogue of Revo's leftover scanner / monitor mode:
  * derive match tokens from a program's name
  * scan well-known config/data/cache locations for traces
  * optionally snapshot user dirs before an uninstall and diff afterwards
    to catch files the uninstaller touched but never removed
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass, field

# Roots scanned for leftovers (expanded at use time).
USER_ROOTS = [
    "~/.config",
    "~/.local/share",
    "~/.local/lib",
    "~/.local/state",
    "~/.cache",
    "~/.var/app",   # flatpak sandbox data (kept after `flatpak uninstall`)
]
SYSTEM_ROOTS = [
    "/etc",
    "/var/lib",
    "/var/log",
    "/usr/share",
    "/usr/lib",
    "/usr/libexec",
    "/opt",
]
# Roots used by the "monitor" snapshot (kept small-ish for speed).
SNAPSHOT_ROOTS = USER_ROOTS + ["/etc", "/var/lib"]

SCAN_ENTRY_CAP = 200_000      # max entries visited in one deep scan
DIR_SIZE_CAP = 60_000         # max entries walked when computing a dir size
SNAPSHOT_CAP = 150_000        # max entries in one snapshot

_SEG_RE = re.compile(r"[-_.+ ]+")


@dataclass
class Leftover:
    path: str
    size: int = 0
    is_system: bool = False
    score: int = 0        # 3 exact, 2 segment, 1 loose substring
    reason: str = "name"  # name | changed | recent


@dataclass
class ScanResult:
    items: list[Leftover] = field(default_factory=list)
    truncated: bool = False
    errors: list[str] = field(default_factory=list)

    @property
    def total_size(self) -> int:
        return sum(i.size for i in self.items)


def tokens_for(name: str, app_id: str = "") -> set[str]:
    """Match tokens derived from a program name / flatpak id."""
    tokens: set[str] = set()
    for src in (name, app_id):
        if not src:
            continue
        low = src.lower()
        if len(low) >= 3:
            tokens.add(low)
        for part in _SEG_RE.split(low):
            if len(part) >= 3:
                tokens.add(part)
        # flatpak ids: last segment is usually the program name
        if app_id and "." in app_id:
            last = app_id.rsplit(".", 1)[-1].lower()
            if len(last) >= 3:
                tokens.add(last)
    return tokens


def match_score(basename_lc: str, tokens: set[str]) -> int:
    """3 = exact name, 2 = name appears as a delimited segment, 1 = substring."""
    if basename_lc in tokens:
        return 3
    segments = _SEG_RE.split(basename_lc)
    for tok in tokens:
        if tok in segments:
            return 2
        if len(tok) >= 4 and tok in basename_lc:
            return 1
    return 0


def is_under_home(path: str) -> bool:
    home = os.path.expanduser("~")
    return path == home or path.startswith(home + os.sep)


def dir_size(path: str, cap: int = DIR_SIZE_CAP) -> tuple[int, bool]:
    """Total size of regular files under path (no symlink following)."""
    total = 0
    count = 0
    for dirpath, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
                count += 1
                if count >= cap:
                    return total, True
    return total, False


def _score_entries(root: str, tokens: set[str], min_score: int,
                   deep: bool, cap: int,
                   items: list[Leftover], errors: list[str]) -> bool:
    """Scan one root; returns False if the entry cap was hit."""
    is_system = not is_under_home(root)
    try:
        entries = list(os.scandir(root))
    except OSError as exc:
        errors.append(f"{root}: {exc}")
        return True
    visited = 0
    for entry in entries:
        visited += 1
        score = match_score(entry.name.lower(), tokens)
        if score >= min_score:
            try:
                if entry.is_dir(follow_symlinks=False):
                    size, _trunc = dir_size(entry.path)
                else:
                    size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                size = 0
            items.append(Leftover(entry.path, size, is_system, score, "name"))
        if visited >= cap:
            return False
    if not deep:
        return True
    # Deep walk: prune into subdirectories that did not match.
    stack = [e.path for e in entries
             if e.is_dir(follow_symlinks=False)
             and match_score(e.name.lower(), tokens) < min_score]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    visited += 1
                    if visited >= cap:
                        return False
                    score = match_score(entry.name.lower(), tokens)
                    if score >= min_score:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                size, _trunc = dir_size(entry.path, cap=20_000)
                            else:
                                size = entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            size = 0
                        items.append(Leftover(entry.path, size, is_system,
                                              score, "name"))
                    elif entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
        except OSError:
            continue
    return True


def scan_by_name(tokens: set[str], roots: list[str], deep: bool = False,
                 min_score: int = 2, cap: int = SCAN_ENTRY_CAP) -> ScanResult:
    """Find leftover files/dirs whose names match the tokens."""
    result = ScanResult()
    seen: set[str] = set()
    for root in roots:
        root = os.path.expanduser(root)
        if not os.path.isdir(root):
            continue
        ok = _score_entries(root, tokens, min_score, deep, cap,
                            result.items, result.errors)
        if not ok:
            result.truncated = True
    # Deduplicate (a match inside another matched dir is redundant).
    unique: list[Leftover] = []
    covered: list[str] = []
    for item in sorted(result.items, key=lambda i: i.path):
        if any(item.path.startswith(c + os.sep) or item.path == c for c in covered):
            continue
        unique.append(item)
        covered.append(item.path)
    result.items = unique
    return result


def snapshot(roots: list[str] | None = None, cap: int = SNAPSHOT_CAP) -> dict[str, tuple[int, int]]:
    """Map path -> (mtime_ns, size) for files under the given roots."""
    snap: dict[str, tuple[int, int]] = {}
    count = 0
    for root in roots or SNAPSHOT_ROOTS:
        root = os.path.expanduser(root)
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root, followlinks=False):
            for name in files:
                path = os.path.join(dirpath, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                snap[path] = (st.st_mtime_ns, st.st_size)
                count += 1
                if count >= cap:
                    return snap
    return snap


def diff_snapshots(before: dict[str, tuple[int, int]],
                   after: dict[str, tuple[int, int]]) -> list[Leftover]:
    """Files created or modified between two snapshots (monitor mode)."""
    changed: list[Leftover] = []
    for path, (mtime, size) in after.items():
        old = before.get(path)
        if old is None or old != (mtime, size):
            try:
                real = os.path.getsize(path)
            except OSError:
                real = size
            changed.append(Leftover(path, real, not is_under_home(path),
                                    0, "changed"))
    return changed


def recent_files(roots: list[str] | None = None,
                 seconds: int = 180) -> list[Leftover]:
    """Files under user roots modified within the last `seconds`."""
    cutoff = time.time() - seconds
    out: list[Leftover] = []
    for root in roots or USER_ROOTS:
        root = os.path.expanduser(root)
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root, followlinks=False):
            for name in files:
                path = os.path.join(dirpath, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and st.st_mtime >= cutoff:
                    out.append(Leftover(path, st.st_size, False, 0, "recent"))
    return out


# --- deletion helpers -------------------------------------------------------

# Exact paths that must never be deleted (their contents may be, e.g. /etc/foo).
DENY_PATHS = {"/", "/home", "/usr", "/etc", "/var", "/opt", "/bin",
              "/sbin", "/lib", "/lib64", "/boot", "/root", "/dev", "/proc",
              "/sys", "/run"}


def is_deletable(path: str) -> bool:
    """Safety guard: refuse to delete roots or anything ambiguous."""
    path = os.path.realpath(os.path.expanduser(path))
    if path in DENY_PATHS:
        return False
    if path == os.path.expanduser("~"):
        return False
    # Never delete the sweep project itself or its history/config dirs.
    project = os.path.realpath(os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".."))
    if path == project or path.startswith(project + os.sep):
        return False
    return True


def delete_paths(paths: list[str], log=print) -> tuple[int, int, int]:
    """Delete files/dirs. User paths directly, system paths via pkexec.

    Returns (deleted_count, freed_bytes, error_count).
    """
    user_paths = [p for p in paths if is_under_home(p)]
    system_paths = [p for p in paths if not is_under_home(p)]
    freed = 0
    deleted = 0
    errors = 0
    for path in user_paths:
        if not is_deletable(path):
            log(f"Refused (safety): {path}")
            errors += 1
            continue
        try:
            size, _ = dir_size(path) if os.path.isdir(path) else (
                os.lstat(path).st_size, False)
            if os.path.isdir(path) and not os.path.islink(path):
                _rmtree(path)
            else:
                os.unlink(path)
            freed += size
            deleted += 1
            log(f"Deleted {path}")
        except OSError as exc:
            log(f"Failed to delete {path}: {exc}")
            errors += 1
    if system_paths:
        ok, freed_sys, del_sys, err_sys = _delete_system(system_paths, log)
        deleted += del_sys
        freed += freed_sys
        errors += err_sys
    return deleted, freed, errors


def _rmtree(path: str) -> None:
    shutil.rmtree(path, ignore_errors=False)


def _delete_system(paths: list[str], log=print) -> tuple[bool, int, int, int]:
    """Delete system paths through a root helper script (pkexec)."""
    if not paths:
        return True, 0, 0, 0
    if not shutil.which("pkexec"):
        log("pkexec not available — cannot delete system paths without root.")
        return False, 0, 0, len(paths)
    helper = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "tools", "delete_paths.py")
    if not os.path.isfile(helper):
        log(f"Helper script missing: {helper}")
        return False, 0, 0, len(paths)
    fd, listfile = tempfile.mkstemp(prefix="sweep-del-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(paths))
        log(f"$ pkexec python3 {helper} {listfile}")
        proc = subprocess.run(["pkexec", "python3", helper, listfile],
                              capture_output=True, text=True, timeout=900)
        for line in proc.stdout.splitlines():
            log(line)
        for line in proc.stderr.splitlines():
            log(line)
        # Parse summary line emitted by the helper: "DONE deleted=N freed=B errors=E"
        deleted = freed = errors = 0
        for line in proc.stdout.splitlines():
            if line.startswith("DONE "):
                for part in line.split()[1:]:
                    key, _, val = part.partition("=")
                    if key == "deleted":
                        deleted = int(val)
                    elif key == "freed":
                        freed = int(val)
                    elif key == "errors":
                        errors = int(val)
        if proc.returncode != 0 and deleted == 0:
            return False, 0, 0, len(paths)
        return True, freed, deleted, errors
    finally:
        try:
            os.unlink(listfile)
        except OSError:
            pass


