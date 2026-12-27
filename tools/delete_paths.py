#!/usr/bin/env python3
"""Root helper: delete a list of paths (one per line) passed as argv[1].

Runs under pkexec. Validates every path against a deny-list, deletes, and
prints a summary line "DONE deleted=N freed=B errors=E" for the caller.
"""

import os
import shutil
import stat
import sys

DENY = {"/", "/home", "/usr", "/etc", "/var", "/opt", "/bin", "/sbin",
        "/lib", "/lib64", "/boot", "/root", "/dev", "/proc", "/sys", "/run"}


def dir_size(path: str) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
    return total


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: delete_paths.py <path-list-file>", file=sys.stderr)
        return 2
    try:
        with open(sys.argv[1], encoding="utf-8") as fh:
            paths = [ln.strip() for ln in fh if ln.strip()]
    except OSError as exc:
        print(f"ERROR reading list: {exc}", file=sys.stderr)
        return 2

    deleted = freed = errors = 0
    for path in paths:
        real = os.path.realpath(path)
        if real in DENY or real == os.path.expanduser("~"):
            print(f"REFUSED {path}")
            errors += 1
            continue
        try:
            if os.path.isdir(real) and not os.path.islink(real):
                size = dir_size(real)
                shutil.rmtree(real)
            else:
                size = os.lstat(real).st_size
                os.unlink(real)
            freed += size
            deleted += 1
            print(f"DELETED {path}")
        except OSError as exc:
            print(f"ERROR {path}: {exc}")
            errors += 1
    print(f"DONE deleted={deleted} freed={freed} errors={errors}")
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())