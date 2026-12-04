"""Atlas Vigía: avisos proactivos del hub y del calendario."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

DEFAULTS = {
    "reminders": {
        "enabled": True, "offsets": [30], "pollMinutes": 10,
        "quiet": ["23:00", "07:00"], "calendars": [], "lateGraceMinutes": 5,
    },
    "briefing": {"enabled": True, "at": "07:30"},
    "hub": {
        "ssh": {"enabled": True, "coalesceSeconds": 60, "failedBurst": 0},
        "sudo": {"enabled": True, "nonInteractive": "grouped"},
        "backup": {"enabled": True, "notifySkipped": False},
        "relay": {"enabled": True},
    },
    "atlas": {"turnFailures": True, "hefestoUnknown": True, "respectQuiet": True},
}


class ConfigError(Exception):
    pass


def _merge(base: dict, overrides: dict) -> dict:
    result = {key: (dict(value) if isinstance(value, dict) else value)
              for key, value in base.items()}
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def _parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hour, minute = str(value).split(":")
        hour, minute = int(hour), int(minute)
    except (ValueError, AttributeError) as exc:
        raise ConfigError(f"hora inválida: {value!r}") from exc
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ConfigError(f"hora fuera de rango: {value!r}")
    return hour, minute


def load_config(path: str) -> dict:
    data = {}
    if os.path.exists(path):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ConfigError(f"JSON inválido: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError("la configuración debe ser un objeto")
    cfg = _merge(DEFAULTS, data)
    _parse_hhmm(cfg["briefing"]["at"])
    for quiet in cfg["reminders"]["quiet"]:
        _parse_hhmm(quiet)
    offsets = cfg["reminders"]["offsets"]
    if not isinstance(offsets, list) or not offsets \
            or not all(isinstance(v, int) and 1 <= v <= 1440 for v in offsets):
        raise ConfigError("reminders.offsets debe ser una lista de 1..1440")
    poll = cfg["reminders"]["pollMinutes"]
    if not isinstance(poll, int) or not 1 <= poll <= 120:
        raise ConfigError("reminders.pollMinutes debe estar entre 1 y 120")
    return cfg


SCHEMA = """
CREATE TABLE IF NOT EXISTS sent (
  key TEXT PRIMARY KEY, sent_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events_seen (
  id TEXT PRIMARY KEY, at TEXT NOT NULL);
"""


class StateDB:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def seen(self, key: str) -> bool:
        with self.lock:
            row = self.conn.execute(
                "SELECT 1 FROM sent WHERE key = ?", (key,)).fetchone()
        return row is not None

    def mark(self, key: str) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO sent(key, sent_at) VALUES (?, ?)",
                (key, datetime.now(timezone.utc).isoformat()))
            self.conn.commit()

    def purge(self, days: int = 30) -> None:
        cutoff = (datetime.now(timezone.utc)
                  - timedelta(days=days)).isoformat()
        with self.lock:
            self.conn.execute("DELETE FROM sent WHERE sent_at < ?", (cutoff,))
            self.conn.execute("DELETE FROM events_seen WHERE at < ?", (cutoff,))
            self.conn.commit()

    def meta_get(self, key: str, default=None):
        with self.lock:
            row = self.conn.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row[0])
        except ValueError:
            return default

    def meta_set(self, key: str, value) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (key, json.dumps(value, ensure_ascii=False)))
            self.conn.commit()

    def bump_action(self, day: str, name: str) -> None:
        counts = self.meta_get(f"actions:{day}", {}) or {}
        counts[name] = int(counts.get(name, 0)) + 1
        self.meta_set(f"actions:{day}", counts)

    def actions(self, day: str) -> dict:
        return self.meta_get(f"actions:{day}", {}) or {}

    def event_seen(self, event_id: str) -> bool:
        with self.lock:
            row = self.conn.execute(
                "SELECT 1 FROM events_seen WHERE id = ?", (event_id,)).fetchone()
        return row is not None

    def mark_event(self, event_id: str) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO events_seen(id, at) VALUES (?, ?)",
                (event_id, datetime.now(timezone.utc).isoformat()))
            self.conn.commit()

    def close(self) -> None:
        with self.lock:
            self.conn.close()
