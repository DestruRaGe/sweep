#!/usr/bin/env python3
"""Root helper: set/clear X-GNOME-Autostart-enabled in a .desktop file.

usage: edit_desktop.py <file.desktop> <on|off>
Runs under pkexec for system autostart entries.
"""

import sys


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[2] not in ("on", "off"):
        print("usage: edit_desktop.py <file.desktop> <on|off>", file=sys.stderr)
        return 2
    path, mode = sys.argv[1], sys.argv[2]
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    key = "X-GNOME-Autostart-enabled"
    out = [ln for ln in lines if not ln.strip().startswith(key + "=")]
    if mode == "off":
        out.append(f"{key}=false")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
    except OSError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    print(f"OK {path} -> {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())