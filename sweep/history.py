"""Action history: a JSON log of uninstalls, deletions and cleanups."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(HOME, ".config", "sweep")
HISTORY_FILE = os.path.join(CONFIG_DIR, "history.json")
MAX_ENTRIES = 500


@dataclass
class HistoryEntry:
    time: float
    kind: str        # uninstall | leftovers | junk | startup
    target: str
    detail: str
    bytes_freed: int = 0

    @property
    def when(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.time))


def _load_raw() -> list[dict]:
    try:
        with open(HISTORY_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return data
    except (OSError, ValueError):
        pass
    return []


def load() -> list[HistoryEntry]:
    entries = []
    for raw in _load_raw():
        try:
            entries.append(HistoryEntry(
                time=float(raw.get("time", 0)),
                kind=str(raw.get("kind", "?")),
                target=str(raw.get("target", "?")),
                detail=str(raw.get("detail", "")),
                bytes_freed=int(raw.get("bytes_freed", 0)),
            ))
        except (TypeError, ValueError):
            continue
    entries.sort(key=lambda e: e.time, reverse=True)
    return entries


def add(kind: str, target: str, detail: str = "", bytes_freed: int = 0) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    entries = _load_raw()
    entries.append({"time": time.time(), "kind": kind, "target": target,
                    "detail": detail, "bytes_freed": bytes_freed})
    entries = entries[-MAX_ENTRIES:]
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as fh:
            json.dump(entries, fh, indent=1)
    except OSError:
        pass


def clear() -> None:
    try:
        os.unlink(HISTORY_FILE)
    except OSError:
        pass


def total_freed() -> int:
    return sum(e.bytes_freed for e in load())