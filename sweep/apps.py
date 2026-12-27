"""Installed-application backends (RPM/dnf and Flatpak) and uninstall logic."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

RPM_QF = "%{NAME}|%{VERSION}-%{RELEASE}|%{SIZE}|%{GROUP}"


@dataclass
class AppRecord:
    source: str      # "rpm" | "flatpak"
    name: str        # display name
    version: str
    size: int        # installed size in bytes (0 = unknown)
    ref: str         # rpm package name | flatpak app id
    group: str = ""
    installation: str = ""  # flatpak: "user" | "system"

    @property
    def key(self) -> str:
        return f"{self.source}:{self.ref}"


def has(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _flatpak_size(app_id: str, installation: str) -> int:
    """Best-effort size of a flatpak app via du on its install dir."""
    bases = []
    if installation == "user":
        bases.append(os.path.expanduser(f"~/.local/share/flatpak/app/{app_id}"))
    else:
        bases.append(f"/var/lib/flatpak/app/{app_id}")
    total = 0
    for base in bases:
        if os.path.isdir(base):
            try:
                proc = subprocess.run(["du", "-sb", base],
                                      capture_output=True, text=True, timeout=60)
                if proc.returncode == 0 and proc.stdout:
                    total += int(proc.stdout.split()[0])
            except (ValueError, OSError, subprocess.SubprocessError):
                pass
    return total


def list_rpm() -> list[AppRecord]:
    records: list[AppRecord] = []
    try:
        proc = subprocess.run(["rpm", "-qa", f"--queryformat={RPM_QF}\n"],
                              capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        return records
    for line in proc.stdout.splitlines():
        parts = line.split("|")
        if len(parts) < 4:
            continue
        name, version, size, group = parts[0], parts[1], parts[2], parts[3]
        if not name or name.startswith("gpg-pubkey"):
            continue
        try:
            size_b = int(size)
        except ValueError:
            size_b = 0
        records.append(AppRecord("rpm", name, version, size_b, name, group))
    records.sort(key=lambda r: r.name.lower())
    return records


def list_flatpak() -> list[AppRecord]:
    records: list[AppRecord] = []
    try:
        proc = subprocess.run(
            ["flatpak", "list", "--app",
             "--columns=name,application,version,installation,origin"],
            capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return records
    if proc.returncode != 0:
        return records
    for line in proc.stdout.splitlines():
        cols = line.split("\t")
        if len(cols) < 5:
            continue
        name, app_id, version, installation, origin = cols[:5]
        if not app_id:
            continue
        records.append(AppRecord("flatpak", name, version, 0, app_id,
                                 origin, installation))
    # Sizes second (du can be slow); only for the (few) flatpak apps.
    for rec in records:
        rec.size = _flatpak_size(rec.ref, rec.installation)
    records.sort(key=lambda r: r.name.lower())
    return records


def list_apps(with_flatpak: bool = True) -> list[AppRecord]:
    records = list_rpm()
    if with_flatpak and has("flatpak"):
        records.extend(list_flatpak())
    return records


def find_app(records: list[AppRecord], ref: str) -> AppRecord | None:
    for rec in records:
        if rec.ref == ref:
            return rec
    return None


def uninstall_rpm(name: str, log=print) -> tuple[bool, str]:
    """Remove an RPM package. Uses pkexec (GUI polkit prompt) when available."""
    if has("pkexec"):
        cmd = ["pkexec", "dnf", "remove", "-y", name]
    else:
        cmd = ["dnf", "remove", "-y", name]
    return _run_stream(cmd, log)


def uninstall_flatpak(app_id: str, installation: str, log=print) -> tuple[bool, str]:
    """Remove a flatpak app; system installs are retried via pkexec."""
    cmd = ["flatpak", "uninstall", "--noninteractive", app_id]
    ok, out = _run_stream(cmd, log)
    if not ok and installation != "user" and has("pkexec"):
        log(f"Retrying with admin rights for system install of {app_id}...")
        ok, out = _run_stream(["pkexec"] + cmd, log)
    return ok, out


def uninstall_app(rec: AppRecord, log=print) -> tuple[bool, str]:
    if rec.source == "rpm":
        return uninstall_rpm(rec.ref, log)
    return uninstall_flatpak(rec.ref, rec.installation, log)


def _run_stream(cmd: list[str], log=print, timeout: int = 1800) -> tuple[bool, str]:
    """Run a command, streaming its output line by line to `log`."""
    log("$ " + " ".join(cmd))
    chunks: list[str] = []
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1)
    except OSError as exc:
        msg = f"Failed to start {' '.join(cmd)}: {exc}"
        log(msg)
        return False, msg
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            line = line.rstrip("\n")
            chunks.append(line)
            log(line)
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        msg = f"Timed out after {timeout}s"
        log(msg)
        chunks.append(msg)
        return False, "\n".join(chunks)
    except OSError as exc:
        msg = f"Error while running: {exc}"
        log(msg)
        chunks.append(msg)
        return False, "\n".join(chunks)
    out = "\n".join(chunks)
    if proc.returncode != 0:
        log(f"Command exited with code {proc.returncode}")
        return False, out
    return True, out