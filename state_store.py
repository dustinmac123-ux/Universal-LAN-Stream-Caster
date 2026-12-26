#!/usr/bin/env python3
"""
Persistent JSON state store for History, Favorites, and Up Next Queue.
Stored in ~/.config/universal-lan-caster/state.json.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

DEFAULT_STATE_PATH = Path.home() / ".config" / "universal-lan-caster" / "state.json"
MAX_HISTORY = 50
MAX_FAVORITES = 200
MAX_QUEUE = 100


class StateStore:
    def __init__(self, path: Path = DEFAULT_STATE_PATH) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._state: dict[str, list[dict[str, Any]]] = {
            "history": [],
            "favorites": [],
            "queue": [],
            "media_folders": [],
            "media_library": [],
        }
        self._load()

    def _load(self) -> None:
        try:
            if self.path.is_file():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for key in ("history", "favorites", "queue", "media_folders", "media_library"):
                        if isinstance(data.get(key), list):
                            self._state[key] = data[key]
        except Exception:
            pass

    def _save_locked(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    def snapshot(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            return {
                "history": list(self._state["history"]),
                "favorites": list(self._state["favorites"]),
                "queue": list(self._state["queue"]),
            }

    def add_history(
        self,
        title: str,
        url: str,
        kind: str = "web",
        device_type: str = "roku",
        source: str = "",
    ) -> dict[str, Any]:
        item = {
            "id": uuid.uuid4().hex[:10],
            "title": (title or "Untitled")[:160],
            "url": url,
            "kind": kind,  # "web" | "local" | "direct"
            "device_type": device_type,
            "source": source,
            "ts": int(time.time()),
        }
        with self._lock:
            # Deduplicate identical recent URL
            self._state["history"] = [
                h for h in self._state["history"] if h.get("url") != url
            ]
            self._state["history"].insert(0, item)
            self._state["history"] = self._state["history"][:MAX_HISTORY]
            self._save_locked()
        return item

    def clear_history(self) -> None:
        with self._lock:
            self._state["history"] = []
            self._save_locked()

    def add_favorite(self, title: str, url: str, kind: str = "web") -> dict[str, Any]:
        item = {
            "id": uuid.uuid4().hex[:10],
            "title": (title or url)[:160],
            "url": url,
            "kind": kind,
            "ts": int(time.time()),
        }
        with self._lock:
            self._state["favorites"] = [
                f for f in self._state["favorites"] if f.get("url") != url
            ]
            self._state["favorites"].insert(0, item)
            self._state["favorites"] = self._state["favorites"][:MAX_FAVORITES]
            self._save_locked()
        return item

    def remove_favorite(self, item_id: str) -> None:
        with self._lock:
            self._state["favorites"] = [
                f for f in self._state["favorites"] if f.get("id") != item_id
            ]
            self._save_locked()

    def add_queue(self, title: str, url: str, kind: str = "web") -> dict[str, Any]:
        item = {
            "id": uuid.uuid4().hex[:10],
            "title": (title or url)[:160],
            "url": url,
            "kind": kind,
            "ts": int(time.time()),
        }
        with self._lock:
            self._state["queue"].append(item)
            self._state["queue"] = self._state["queue"][:MAX_QUEUE]
            self._save_locked()
        return item

    def pop_queue(self) -> dict[str, Any] | None:
        with self._lock:
            if not self._state["queue"]:
                return None
            item = self._state["queue"].pop(0)
            self._save_locked()
            return item

    def remove_queue(self, item_id: str) -> None:
        with self._lock:
            self._state["queue"] = [
                q for q in self._state["queue"] if q.get("id") != item_id
            ]
            self._save_locked()

    def clear_queue(self) -> None:
        with self._lock:
            self._state["queue"] = []
            self._save_locked()

    # --- Local Media Folders & Scanned Library ---

    def get_media_folders(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._state["media_folders"])

    def add_media_folder(self, path: str, label: str = "") -> list[dict[str, Any]]:
        norm = str(Path(path).expanduser().resolve())
        name = label.strip() or Path(norm).name or norm
        with self._lock:
            self._state["media_folders"] = [
                f for f in self._state["media_folders"] if f.get("path") != norm
            ]
            self._state["media_folders"].append({"path": norm, "label": name})
            self._save_locked()
            return list(self._state["media_folders"])

    def remove_media_folder(self, path: str) -> list[dict[str, Any]]:
        with self._lock:
            self._state["media_folders"] = [
                f for f in self._state["media_folders"] if f.get("path") != path
            ]
            self._save_locked()
            return list(self._state["media_folders"])

    def get_media_library(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._state["media_library"])

    def set_media_library(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        with self._lock:
            self._state["media_library"] = items[:3000]
            self._save_locked()
            return list(self._state["media_library"])
