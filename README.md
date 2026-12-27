# Sweep — Revo-style uninstaller & cleaner for Linux

A Linux counterpart to **Revo Uninstaller** (Windows): uninstall programs
completely, hunt down leftover files, clean caches and temp files, manage
startup items, and keep a history of everything it did.

Built with Python 3 + GTK4 (PyGObject) — no third-party dependencies, works
on Fedora (and any distro with GTK4). CPU-only; it never touches the GPU.

## Features (and their Revo equivalents)

| Sweep | Revo Uninstaller |
|---|---|
| **Uninstall** tab: list of RPM/dnf + Flatpak programs, uninstall with one click | Uninstaller with installed-program list |
| Leftover scan after uninstall (name-based trace search) | Leftover scanner (Moderate/Advanced) |
| **Deep scan + monitor**: snapshots user dirs before/after uninstall and diffs them to catch files the uninstaller touched but never removed | Real-time monitoring of system changes |
| **Hunter** tab: search any program name (installed or not) across chosen roots, incl. loose matches | App Scanner / Hunter mode, Forced Uninstall |
| **Junk Cleaner** tab: user cache, thumbnails, trash, pip cache, old temp files, DNF cache, journal logs, core dumps, ABRT reports, rotated system logs | Junk Cleaner / browser & system cache cleaning |
| **Startup** tab: XDG autostart entries + systemd user services, toggle on/off | Startup manager / Autorun manager |
| **History** tab: log of every uninstall, deletion and cleanup with bytes freed | Uninstall History / Logs |

## Run it

```bash
cd /home/steva/Documents/LocalAI/sweep
python3 sweep.py            # GUI
python3 sweep.py --tab 3    # open directly on a tab (0=Uninstall 1=Hunter
                            #   2=Junk 3=Startup 4=History)
```

Inside the GUI: **Alt+1..5** jumps to a tab, **Alt+←/→** cycles tabs.

The app ships with its own dark theme (icon tabs with an active-tab accent
bar, card-style rows, styled buttons/entries/switches, activity spinner in
the status bar, live action log).

Or install it into your app grid (shows up as "Sweep"):

```bash
./install-desktop.sh
```

### CLI (no display needed, good for scripting)

```bash
python3 -m sweep.cli list --search discord
python3 -m sweep.cli leftovers discord --deep
python3 -m sweep.cli uninstall discord          # asks for confirmation
python3 -m sweep.cli junk-scan
python3 -m sweep.cli junk-clean user_cache,thumbnails
python3 -m sweep.cli startup
python3 -m sweep.cli history
```

## How uninstall + leftover removal works

1. You pick a program and click **Uninstall** (RPM via `pkexec dnf remove`,
   Flatpak via `flatpak uninstall`; system Flatpaks retry with pkexec).
2. Sweep derives match tokens from the program name (e.g. `Brave` →
   `brave`, `com.brave.Browser` → `brave`, `browser`) and scans the usual
   leftover locations: `~/.config`, `~/.local/{share,lib,state}`, `~/.cache`,
   `/etc`, `/var/{lib,log}`, `/usr/{share,lib,libexec}`, `/opt`.
3. Results are shown as a checklist with sizes — **nothing is deleted unless
   you check it and confirm**.
4. **Deep scan + monitor** additionally snapshots your user directories and
   `/etc` + `/var/lib` before the uninstall, diffs them afterwards, and also
   lists files modified in the last 3 minutes — catching leftovers whose names
   don't contain the program name.

## Safety

- Deletions are always **manual**: you tick items, confirm a dialog, done.
- A deny-list refuses to delete roots (`/`, `/etc`, `/var`, your home, …) —
  only specific files/dirs found by a scan can be removed.
- The Sweep project directory itself can never be deleted.
- System paths are removed through an audited helper
  (`tools/delete_paths.py`) via `pkexec`, so you see and approve the password
  prompt; user paths are deleted directly.
- Junk cleaning only touches the defined category roots (caches, trash,
  /tmp files older than 24h, …). Temp-file cleaning skips anything newer than
  24 hours and never follows mounts (`-xdev`).
- Everything is written to the History tab (`~/.config/sweep/history.json`).

## Files

```
sweep.py               launcher (GUI)
sweep/
  ui.py                GTK4 interface (5 tabs)
  apps.py              RPM/Flatpak listing + uninstall
  leftovers.py         leftover scanner, snapshot monitor, hunter search
  junk.py              junk categories (scan/clean)
  startup.py           startup items (XDG autostart, systemd user)
  history.py           action history log
  cli.py               command-line interface
tools/
  delete_paths.py      pkexec helper: delete a validated list of paths
  edit_desktop.py      pkexec helper: toggle autostart flag in a .desktop
install-desktop.sh     adds Sweep to your app grid
sweep.desktop          desktop entry template
```

## Notes / limitations

- RPM uninstall uses `dnf remove -y`; protected packages (kernels) will be
  refused by dnf itself — that's expected.
- Flatpak sizes are computed with `du` on first load (a second or two).
- The monitor snapshot caps at 150k entries and scans cap at 200k entries to
  stay fast on big systems; truncated scans are flagged in the UI.
- Browser-profile cleaning is intentionally **not** included (that's
  territory for browser settings / extensions) — clean `~/.cache` for the
  rest.