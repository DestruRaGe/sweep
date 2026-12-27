"""Startup-item manager (Revo's "Startup Apps" analogue).

Sources:
  * XDG autostart entries: ~/.config/autostart (user) and /etc/xdg/autostart (system)
  * systemd user services: ~/.config/systemd/user/*.service
"""

from __future__ import annotations

import configparser
import glob
import os
import shutil
import subprocess
from dataclasses import dataclass

HOME = os.path.expanduser("~")
USER_AUTOSTART = os.path.join(HOME, ".config", "autostart")
SYSTEM_AUTOSTART = "/etc/xdg/autostart"
USER_SYSTEMD = os.path.join(HOME, ".config", "systemd", "user")

TOOLS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "tools")


@dataclass
class StartupItem:
    kind: str        # "xdg-user" | "xdg-system" | "systemd-user"
    name: str
    exec_cmd: str
    path: str
    enabled: bool
    source: str = ""


def _parse_desktop(path: str) -> dict[str, str]:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            cp.read_file(fh)
    except (configparser.Error, OSError):
        return {}
    if "Desktop Entry" not in cp:
        return {}
    return dict(cp["Desktop Entry"])


def _service_exec(path: str) -> str:
    """Extract Exec= from a systemd unit file's [Service] section."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("ExecStart="):
                    return line[len("ExecStart="):]
    except OSError:
        pass
    return ""


def list_items() -> list[StartupItem]:
    items: list[StartupItem] = []
    for pattern, kind, source in (
            (os.path.join(USER_AUTOSTART, "*.desktop"), "xdg-user", "user"),
            (os.path.join(SYSTEM_AUTOSTART, "*.desktop"), "xdg-system", "system")):
        for path in sorted(glob.glob(pattern)):
            entry = _parse_desktop(path)
            if not entry:
                continue
            name = entry.get("Name") or os.path.basename(path)
            hidden = entry.get("Hidden", "false").lower() == "true"
            disabled = entry.get("X-GNOME-Autostart-enabled", "true").lower() == "false"
            items.append(StartupItem(
                kind, name, entry.get("Exec", ""), path,
                enabled=not (hidden or disabled), source=source))
    for path in sorted(glob.glob(os.path.join(USER_SYSTEMD, "*.service"))):
        name = os.path.basename(path)
        enabled = _systemd_enabled(name)
        items.append(StartupItem("systemd-user", name, _service_exec(path),
                                 path, enabled, "systemd user"))
    items.sort(key=lambda i: (i.kind, i.name.lower()))
    return items


def _systemd_enabled(name: str) -> bool:
    try:
        proc = subprocess.run(["systemctl", "--user", "is-enabled", "--quiet", name],
                              capture_output=True, timeout=30)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def set_enabled(item: StartupItem, enabled: bool, log=print) -> bool:
    """Toggle a startup item. Returns True on success."""
    if item.kind in ("xdg-user", "xdg-system"):
        if item.kind == "xdg-user":
            return _write_desktop_flag(item.path, enabled, log)
        # system file: edit via root helper
        if not shutil.which("pkexec"):
            log("pkexec not available — cannot modify system autostart entries.")
            return False
        helper = os.path.join(TOOLS_DIR, "edit_desktop.py")
        ok, out = _run(["pkexec", "python3", helper, item.path,
                        "on" if enabled else "off"], log)
        return ok
    # systemd user service
    action = "enable" if enabled else "disable"
    ok, out = _run(["systemctl", "--user", action, item.path], log)
    return ok


def _write_desktop_flag(path: str, enabled: bool, log=print) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        log(f"Cannot read {path}: {exc}")
        return False
    key = "X-GNOME-Autostart-enabled"
    out_lines = [ln for ln in lines if not ln.strip().startswith(key + "=")]
    if not enabled:
        out_lines.append(f"{key}=false")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out_lines) + "\n")
        log(f"{'Enabled' if enabled else 'Disabled'} {os.path.basename(path)}")
        return True
    except OSError as exc:
        log(f"Cannot write {path}: {exc}")
        return False


def _run(cmd: list[str], log=print) -> tuple[bool, str]:
    log("$ " + " ".join(cmd))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    out = (proc.stdout + proc.stderr).strip()
    for line in out.splitlines():
        log(line)
    return proc.returncode == 0, out