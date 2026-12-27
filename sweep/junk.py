"""Junk / cache / temp-file cleaner (Revo's "Junk Cleaner" analogue).

Each category has a scan function (size + file count) and a clean function.
User-space categories clean directly; system categories run fixed, audited
commands through pkexec. Nothing outside the defined roots is ever touched.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import time
from dataclasses import dataclass, field

HOME = os.path.expanduser("~")
DAY_MS = 86_400


def _dir_stats(path: str, older_than_s: float | None = None,
               patterns: tuple[str, ...] | None = None,
               cap: int = 300_000) -> tuple[int, int]:
    """(bytes, count) of regular files under path; optional age/pattern filter."""
    total = 0
    count = 0
    cutoff = time.time() - older_than_s if older_than_s else None
    rx = re.compile("|".join(re.escape(p) for p in patterns)) if patterns else None
    for dirpath, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            p = os.path.join(dirpath, name)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if cutoff is not None and st.st_mtime >= cutoff:
                continue
            if rx is not None and not rx.search(name):
                continue
            total += st.st_size
            count += 1
            if count >= cap:
                return total, count
    return total, count


def _empty_dir_contents(path: str) -> int:
    """Delete everything inside path (keeps path itself). Returns bytes freed."""
    freed = 0
    if not os.path.isdir(path):
        return 0
    for name in os.listdir(path):
        p = os.path.join(path, name)
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                size, _ = _dir_stats(p)
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    size = os.lstat(p).st_size
                except OSError:
                    size = 0
                os.unlink(p)
            freed += size
        except OSError:
            continue
    return freed


def _run(cmd: list[str], log=print) -> tuple[bool, str]:
    log("$ " + " ".join(cmd))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    out = (proc.stdout + proc.stderr).strip()
    if out:
        for line in out.splitlines():
            log(line)
    return proc.returncode == 0, out


def _pkexec(cmd: list[str], log=print) -> tuple[bool, str]:
    if not shutil.which("pkexec"):
        return False, "pkexec not available"
    return _run(["pkexec"] + cmd, log)


def _journal_bytes() -> int:
    try:
        proc = subprocess.run(["journalctl", "--disk-usage"],
                              capture_output=True, text=True, timeout=60)
        m = re.search(r"take up\s+([\d.]+)\s*([KMGT]?i?B?)", proc.stdout)
        if not m:
            return 0
        value = float(m.group(1))
        unit = m.group(2).upper().rstrip("B").rstrip("I") or "B"
        factor = {"B": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3,
                  "T": 1024 ** 4}.get(unit, 1)
        return int(value * factor)
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0


# --- category implementations ----------------------------------------------

def scan_user_cache() -> tuple[int, int]:
    return _dir_stats(os.path.join(HOME, ".cache"))


def clean_user_cache(log=print) -> int:
    return _empty_dir_contents(os.path.join(HOME, ".cache"))


def scan_thumbnails() -> tuple[int, int]:
    return _dir_stats(os.path.join(HOME, ".cache", "thumbnails"))


def clean_thumbnails(log=print) -> int:
    return _empty_dir_contents(os.path.join(HOME, ".cache", "thumbnails"))


def scan_trash() -> tuple[int, int]:
    base = os.path.join(HOME, ".local", "share", "Trash")
    total = count = 0
    for sub in ("files", "info"):
        b, c = _dir_stats(os.path.join(base, sub))
        total += b
        count += c
    return total, count


def clean_trash(log=print) -> int:
    base = os.path.join(HOME, ".local", "share", "Trash")
    freed = 0
    for sub in ("files", "info"):
        freed += _empty_dir_contents(os.path.join(base, sub))
    return freed


def scan_pip_cache() -> tuple[int, int]:
    return _dir_stats(os.path.join(HOME, ".cache", "pip"))


def clean_pip_cache(log=print) -> int:
    return _empty_dir_contents(os.path.join(HOME, ".cache", "pip"))


def scan_tmp() -> tuple[int, int]:
    total = count = 0
    for root in ("/tmp", "/var/tmp"):
        b, c = _dir_stats(root, older_than_s=DAY_MS)
        total += b
        count += c
    return total, count


def clean_tmp(log=print) -> int:
    # Only regular files older than 24h, plus empty dirs older than 24h.
    # -xdev keeps find on one filesystem; sockets/locks are untouched.
    freed = 0
    for root in ("/tmp", "/var/tmp"):
        b, _c = _dir_stats(root, older_than_s=DAY_MS)
        freed += b
        _run(["find", root, "-xdev", "-type", "f", "-mmin", "+1440",
              "-delete"], log)
        _run(["find", root, "-xdev", "-mindepth", "1", "-type", "d",
              "-empty", "-mmin", "+1440", "-delete"], log)
    return freed


def scan_dnf_cache() -> tuple[int, int]:
    total = count = 0
    for path in ("/var/cache/dnf", "/var/cache/libdnf5"):
        b, c = _dir_stats(path)
        total += b
        count += c
    return total, count


def clean_dnf_cache(log=print) -> int:
    before, _ = scan_dnf_cache()
    _pkexec(["dnf", "clean", "all"], log)
    after, _ = scan_dnf_cache()
    return max(0, before - after)


def scan_journal() -> tuple[int, int]:
    b = _journal_bytes()
    return b, (1 if b else 0)


def clean_journal(log=print) -> int:
    before = _journal_bytes()
    _pkexec(["journalctl", "--vacuum-size=100M"], log)
    after = _journal_bytes()
    return max(0, before - after)


def scan_coredumps() -> tuple[int, int]:
    return _dir_stats("/var/lib/systemd/coredump")


def clean_coredumps(log=print) -> int:
    before, _ = scan_coredumps()
    _pkexec(["sh", "-c", "find /var/lib/systemd/coredump -type f -delete"], log)
    after, _ = scan_coredumps()
    return max(0, before - after)


def scan_abrt() -> tuple[int, int]:
    return _dir_stats("/var/spool/abrt")


def clean_abrt(log=print) -> int:
    before, _ = scan_abrt()
    _pkexec(["sh", "-c", "find /var/spool/abrt -mindepth 1 -delete"], log)
    after, _ = scan_abrt()
    return max(0, before - after)


def scan_old_logs() -> tuple[int, int]:
    return _dir_stats("/var/log", older_than_s=7 * DAY_MS,
                      patterns=("*.gz", "*.old", "*.1", "*.xz"))


def clean_old_logs(log=print) -> int:
    before, _ = scan_old_logs()
    _pkexec(["sh", "-c",
             r"find /var/log -type f \( -name '*.gz' -o -name '*.old' "
             r"-o -name '*.xz' \) -mmin +10080 -delete"], log)
    after, _ = scan_old_logs()
    return max(0, before - after)


# --- registry ----------------------------------------------------------------

@dataclass
class JunkCategory:
    id: str
    label: str
    detail: str
    admin: bool
    scan: object          # callable -> (bytes, count)
    clean: object         # callable(log) -> freed bytes

    def scan_safe(self) -> tuple[int, int]:
        try:
            return self.scan()
        except Exception:
            return 0, 0


CATEGORIES: list[JunkCategory] = [
    JunkCategory("user_cache", "User cache (~/.cache)",
                 "Caches of your applications; they rebuild automatically.",
                 False, scan_user_cache, clean_user_cache),
    JunkCategory("thumbnails", "Thumbnail cache",
                 "~/.cache/thumbnails — image preview cache.",
                 False, scan_thumbnails, clean_thumbnails),
    JunkCategory("trash", "Trash",
                 "~/.local/share/Trash — permanently empty the bin.",
                 False, scan_trash, clean_trash),
    JunkCategory("pip", "pip cache",
                 "~/.cache/pip — downloaded Python packages.",
                 False, scan_pip_cache, clean_pip_cache),
    JunkCategory("tmp", "Old temp files (/tmp, /var/tmp)",
                 "Regular files not modified in the last 24 hours.",
                 False, scan_tmp, clean_tmp),
    JunkCategory("dnf", "DNF package cache",
                 "/var/cache/dnf + /var/cache/libdnf5 — downloaded RPM packages.",
                 True, scan_dnf_cache, clean_dnf_cache),
    JunkCategory("journal", "System journal logs",
                 "systemd journal, vacuumed down to 100 MB.",
                 True, scan_journal, clean_journal),
    JunkCategory("coredumps", "Core dumps",
                 "/var/lib/systemd/coredump — crash dump files.",
                 True, scan_coredumps, clean_coredumps),
    JunkCategory("abrt", "ABRT crash reports",
                 "/var/spool/abrt — Fedora crash reporting spool.",
                 True, scan_abrt, clean_abrt),
    JunkCategory("oldlogs", "Rotated system logs",
                 "/var/log — *.gz/*.old/*.xz older than 7 days.",
                 True, scan_old_logs, clean_old_logs),
]


def human_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"