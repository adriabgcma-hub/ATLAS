"""Atlas Vigía: avisos proactivos del hub y del calendario."""

from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from datetime import time as dt_time
from pathlib import Path
from zoneinfo import ZoneInfo

import atlas_caldav
import atlas_notify
import thermal

DEFAULTS = {
    "reminders": {
        "enabled": True, "offsets": [30], "pollMinutes": 10,
        "quiet": ["23:00", "07:00"], "calendars": [], "lateGraceMinutes": 5,
    },
    "briefing": {
        "enabled": True, "at": "07:30",
        "weekly": {"enabled": True, "weekday": "friday", "at": "18:00"},
    },
    "todos": {
        "enabled": True, "calendars": [], "advanceMinutes": 10,
        "lateGraceMinutes": 10, "overdueDays": 14, "maxItems": 5,
        "respectQuiet": True,
    },
    "hub": {
        "ssh": {"enabled": True, "coalesceSeconds": 60, "failedBurst": 0},
        "sudo": {"enabled": True, "nonInteractive": "grouped"},
        "backup": {
            "enabled": True,
            "notifySkipped": True,
            "rotation": {
                "enabled": True, "weekday": "sunday", "at": "10:00",
                "units": ["USB", "SD"], "anchor": "2026-12-06",
            },
        },
        "relay": {"enabled": True},
        "health": {
            "enabled": True, "intervalMinutes": 5, "services": True,
            "diskFreeGb": 20, "ramUsedPct": 90,
            "diskChecks": 2, "ramChecks": 3,
        },
    },
    "atlas": {"turnFailures": True, "hefestoUnknown": True, "respectQuiet": True},
}

WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
    "lunes": 0, "martes": 1, "miercoles": 2, "miércoles": 2,
    "jueves": 3, "viernes": 4, "sabado": 5, "sábado": 5, "domingo": 6,
}
WEEKDAY_ES = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
SKIP_TEXT = {
    "no_card": "no había ninguna unidad ATLASBACKUP",
    "two_cards": "había dos unidades ATLASBACKUP conectadas",
    "bad_device": "ATLASBACKUP resolvía al disco interno",
}
_BACKUP_PREFIX = re.compile(r"^\[atlas-backup \d{2}:\d{2}:\d{2}\]\s*")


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
    weekly = cfg["briefing"].get("weekly")
    if not isinstance(weekly, dict):
        raise ConfigError("briefing.weekly debe ser un objeto")
    _parse_hhmm(weekly.get("at", "18:00"))
    weekly_day = str(weekly.get("weekday", "friday")).casefold()
    if weekly_day not in WEEKDAYS:
        raise ConfigError(f"briefing.weekly.weekday inválido: {weekly_day!r}")
    todos = cfg["todos"]
    if not isinstance(todos, dict):
        raise ConfigError("todos debe ser un objeto")
    todo_calendars = todos.get("calendars", [])
    if not isinstance(todo_calendars, list) or not all(
            isinstance(name, str) and name.strip() for name in todo_calendars):
        raise ConfigError("todos.calendars debe ser una lista de nombres")
    for key, low, high in (("advanceMinutes", 0, 1440),
                           ("lateGraceMinutes", 0, 120),
                           ("overdueDays", 1, 365),
                           ("maxItems", 1, 20)):
        value = todos.get(key)
        if isinstance(value, bool) or not isinstance(value, int) \
                or not low <= value <= high:
            raise ConfigError(f"todos.{key} debe estar entre {low} y {high}")
    health = cfg["hub"].get("health")
    if not isinstance(health, dict):
        raise ConfigError("hub.health debe ser un objeto")
    interval = health.get("intervalMinutes")
    if isinstance(interval, bool) or not isinstance(interval, int) \
            or not 1 <= interval <= 60:
        raise ConfigError("hub.health.intervalMinutes debe estar entre 1 y 60")
    disk_gb = health.get("diskFreeGb")
    if isinstance(disk_gb, bool) or not isinstance(disk_gb, (int, float)) \
            or disk_gb <= 0:
        raise ConfigError("hub.health.diskFreeGb debe ser positivo")
    ram = health.get("ramUsedPct")
    if isinstance(ram, bool) or not isinstance(ram, (int, float)) \
            or not 1 <= ram <= 100:
        raise ConfigError("hub.health.ramUsedPct debe estar entre 1 y 100")
    for key in ("diskChecks", "ramChecks"):
        value = health.get(key)
        if isinstance(value, bool) or not isinstance(value, int) \
                or not 1 <= value <= 10:
            raise ConfigError(f"hub.health.{key} debe estar entre 1 y 10")
    for quiet in cfg["reminders"]["quiet"]:
        _parse_hhmm(quiet)
    offsets = cfg["reminders"]["offsets"]
    if not isinstance(offsets, list) or not offsets \
            or not all(isinstance(v, int) and 1 <= v <= 1440 for v in offsets):
        raise ConfigError("reminders.offsets debe ser una lista de 1..1440")
    poll = cfg["reminders"]["pollMinutes"]
    if not isinstance(poll, int) or not 1 <= poll <= 120:
        raise ConfigError("reminders.pollMinutes debe estar entre 1 y 120")
    rotation = cfg["hub"]["backup"].get("rotation")
    if rotation is not None:
        if not isinstance(rotation, dict):
            raise ConfigError("hub.backup.rotation debe ser un objeto")
        _parse_hhmm(rotation.get("at", "10:00"))
        weekday = str(rotation.get("weekday", "sunday")).casefold()
        if weekday not in WEEKDAYS:
            raise ConfigError(
                f"hub.backup.rotation.weekday inválido: {weekday!r}")
        units = rotation.get("units", ["SD", "USB"])
        if (not isinstance(units, list) or len(units) != 2
                or not all(isinstance(unit, str) and unit.strip()
                           for unit in units)):
            raise ConfigError("hub.backup.rotation.units debe tener 2 nombres")
        try:
            date.fromisoformat(str(rotation.get("anchor", "2026-12-06")))
        except ValueError as exc:
            raise ConfigError(
                "hub.backup.rotation.anchor no es una fecha") from exc
    return cfg


def _parse_iso(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _newer(candidate, current) -> bool:
    left, right = _parse_iso(candidate), _parse_iso(current)
    if left and right:
        return left > right
    return str(candidate or "") > str(current or "")


def _entry_time(entry: dict):
    raw = entry.get("__REALTIME_TIMESTAMP")
    if not raw:
        return None
    try:
        return datetime.fromtimestamp(int(raw) / 1_000_000, timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def classify_backup_line(message: str):
    text = _BACKUP_PREFIX.sub("", str(message)).strip()
    if not text:
        return None
    if "backup completado" in text:
        return "backup.ok", {}
    if "no presente" in text:
        return "backup.skipped", {"reason": "no_card"}
    if "unidades con etiqueta" in text:
        return "backup.skipped", {"reason": "two_cards"}
    if "disco interno" in text:
        return "backup.skipped", {"reason": "bad_device"}
    if text.startswith("ERROR:"):
        return "backup.failed", {"error": text[:180]}
    return None


def parse_backup_journal_history(entries):
    """(último resultado, último OK) a partir de líneas del journal."""
    outcome = None
    last_ok = None
    size = None
    failed_at = None
    for entry in entries:
        message = str(entry.get("MESSAGE") or "")
        unit = str(entry.get("_SYSTEMD_UNIT") or entry.get("UNIT") or "")
        if message.startswith("Failed ") and unit == "atlas-backup.service":
            failed_at = _entry_time(entry)
            continue
        if message.startswith("[atlas-backup") and \
                "tamaño del backup:" in message:
            size = message.rsplit("tamaño del backup:", 1)[-1].strip()
            continue
        result = classify_backup_line(message)
        if not result:
            continue
        moment = _entry_time(entry)
        if moment is None:
            continue
        kind, payload = result
        if kind == "backup.ok" and size:
            payload["size_text"] = size
        size = None
        item = {"kind": kind, "at": moment.isoformat(), **payload}
        outcome = item
        if kind == "backup.ok":
            last_ok = item
    if failed_at:
        generic = {"kind": "backup.failed", "at": failed_at.isoformat(),
                   "error": "la unidad atlas-backup falló"}
        if outcome is None:
            outcome = generic
        else:
            outcome_at = _parse_iso(outcome["at"])
            specific = (outcome.get("kind") == "backup.failed"
                        and outcome_at is not None
                        and (failed_at - outcome_at).total_seconds() <= 300)
            if not specific:
                outcome = generic
    return outcome, last_ok


def parse_backup_journal(entries) -> dict | None:
    return parse_backup_journal_history(entries)[0]


def backup_next_run():
    try:
        proc = subprocess.run(
            ["systemctl", "list-timers", "atlas-backup.timer",
             "--output=json", "--no-pager"],
            capture_output=True, text=True, timeout=10)
        items = json.loads(proc.stdout or "[]")
        if items and items[0].get("next"):
            return datetime.fromtimestamp(
                int(items[0]["next"]) / 1_000_000, timezone.utc)
    except (OSError, ValueError, KeyError, TypeError,
            subprocess.TimeoutExpired):
        pass
    return None


def backup_card_present(path: str = "/dev/disk/by-label/ATLASBACKUP") -> bool:
    try:
        return Path(path).exists()
    except OSError:
        return False


def rotation_units(rotation: dict, day: date) -> tuple[str, str]:
    anchor = date.fromisoformat(str(rotation.get("anchor", "2026-12-06")))
    units = list(rotation.get("units") or ["SD", "USB"])
    index = ((day - anchor).days // 7) % 2
    return units[index], units[1 - index]


def rotation_today(cfg: dict, local_date: date):
    backup = cfg["hub"]["backup"]
    rotation = backup.get("rotation") or {}
    if not backup.get("enabled", True) or not rotation.get("enabled", True):
        return None
    weekday = WEEKDAYS.get(str(rotation.get("weekday", "sunday")).casefold())
    if weekday != local_date.weekday():
        return None
    connect, take = rotation_units(rotation, local_date)
    return connect, take, str(rotation.get("at", "10:00"))


def _fmt_moment(moment: datetime, tz: str) -> str:
    local = moment.astimezone(ZoneInfo(tz))
    return f"{WEEKDAY_ES[local.weekday()]} {local:%d/%m %H:%M}"


def _age_text(moment: datetime, now: datetime, tz: str) -> str:
    zone = ZoneInfo(tz)
    days = (now.astimezone(zone).date() - moment.astimezone(zone).date()).days
    if days <= 0:
        return "hoy"
    if days == 1:
        return "ayer"
    return f"hace {days} días"


def backup_status_lines(backup, now, tz, *, next_backup=None,
                        card_present=None, last_ok=None) -> list[str]:
    lines = []
    if backup and backup.get("kind"):
        kind = str(backup.get("kind"))
        at = _parse_iso(backup.get("at"))
        when = _fmt_moment(at, tz) if at else "?"
        age = _age_text(at, now, tz) if at else ""
        if kind == "backup.ok":
            size = backup.get("size_text")
            detail = f" · {size}" if size else ""
            status = f"Backup: OK el {when}{detail} ({age})"
        elif kind == "backup.failed":
            error = str(backup.get("error") or "sin detalle")
            status = f"Backup: FALLÓ el {when} ({age}) — {error}"
        elif kind == "backup.skipped":
            reason = SKIP_TEXT.get(str(backup.get("reason")),
                                   "motivo desconocido")
            status = f"Backup: OMITIDO el {when} ({age}) — {reason}"
        else:
            status = f"Backup: {kind} el {when} ({age})"
        if next_backup:
            status += f" · próximo {_fmt_moment(next_backup, tz)}"
        lines.append(status + ".")
    else:
        status = "Backup: sin datos en el journal"
        if next_backup:
            status += f" · próximo {_fmt_moment(next_backup, tz)}"
        lines.append(status + ".")
    if card_present is True:
        lines.append("Unidad ATLASBACKUP conectada.")
    elif card_present is False:
        lines.append("Unidad ATLASBACKUP no conectada; conéctala antes del "
                     "próximo backup.")
    last_ok_at = _parse_iso(last_ok.get("at")) if last_ok else None
    if backup and backup.get("kind") == "backup.ok":
        ok_at = _parse_iso(backup.get("at"))
        if ok_at and (last_ok_at is None or ok_at > last_ok_at):
            last_ok_at = ok_at
    if last_ok_at:
        days = (now.astimezone(ZoneInfo(tz)).date()
                - last_ok_at.astimezone(ZoneInfo(tz)).date()).days
        if days > 8:
            lines.append(f"⚠️ Sin backup correcto desde hace {days} días.")
    elif backup:
        lines.append("⚠️ No consta ningún backup correcto en el journal.")
    return lines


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


_SSH_OK = re.compile(
    r"Accepted \S+ for (?P<user>\S+) from (?P<ip>\S+) port (?P<port>\d+)")
_SSH_FAIL = re.compile(
    r"Failed \S+ for (?:invalid user )?(?P<user>\S+) from (?P<ip>\S+)")
_SUDO_LINE = re.compile(
    r"^(?P<user>\S+) : TTY=(?P<tty>\S+) ; PWD=.*? ; USER=(?P<target>\S+) ; "
    r"COMMAND=(?P<command>.*)$")


def parse_journal_entry(entry: dict) -> list[dict]:
    unit = str(entry.get("_SYSTEMD_UNIT") or entry.get("UNIT") or "")
    ident = str(entry.get("SYSLOG_IDENTIFIER") or "")
    message = str(entry.get("MESSAGE") or "")
    cursor = entry.get("__CURSOR")
    if ident == "sudo":
        match = _SUDO_LINE.match(message)
        if not match:
            return []
        return [{"kind": "sudo", "journal_cursor": cursor, "payload": {
            "user": match.group("user"), "target": match.group("target"),
            "command": match.group("command"),
            "interactive": match.group("tty") not in ("unknown", "-"),
        }}]
    if unit == "ssh.service" or ident == "sshd":
        match = _SSH_OK.search(message)
        if match:
            return [{"kind": "ssh", "journal_cursor": cursor, "payload": {
                "user": match.group("user"), "ip": match.group("ip"),
                "port": int(match.group("port")),
            }}]
        failed = _SSH_FAIL.search(message)
        if failed:
            return [{"kind": "ssh_failed", "journal_cursor": cursor,
                     "payload": {"user": failed.group("user"),
                                 "ip": failed.group("ip")}}]
        return []
    if ident == "systemd" and unit:
        for prefix, action in (("Started ", "started"), ("Stopped ", "stopped"),
                               ("Failed ", "failed")):
            if not message.startswith(prefix):
                continue
            if unit == "atlas-relay.service":
                return [{"kind": "relay", "journal_cursor": cursor,
                         "payload": {"action": action}}]
            if unit == "atlas-backup.service" and action == "failed":
                return [{"kind": "backup.failed", "journal_cursor": cursor,
                         "payload": {"error": "la unidad atlas-backup falló"}}]
            return []
    if unit == "atlas-health.service" and ("reinici" in message.lower()
                                           or "restart" in message.lower()):
        return [{"kind": "watchdog", "journal_cursor": cursor, "payload": {}}]
    return []


class WindowGroup:
    def __init__(self, seconds: int, clock=time.monotonic):
        self.seconds = seconds
        self.clock = clock
        self.items: dict[str, dict] = {}

    def add(self, key: str, event: dict, *,
            already_sent: bool = False) -> bool:
        """True si es el primer evento de la ventana.

        `already_sent=True` cuando el llamante ya entregó ese primer evento
        (SSH): la ventana solo cuenta los accesos adicionales.
        """
        if key not in self.items:
            command = event.get("payload", {}).get("command")
            self.items[key] = {"event": event,
                               "count": 0 if already_sent else 1,
                               "commands": [command] if command else [],
                               "first": self.clock()}
            return True
        bucket = self.items[key]
        bucket["event"] = event
        bucket["count"] += 1
        command = event.get("payload", {}).get("command")
        if command:
            bucket.setdefault("commands", []).append(command)
        return False

    def flush(self) -> list[dict]:
        now = self.clock()
        out = []
        for key, bucket in list(self.items.items()):
            if now - bucket["first"] < self.seconds:
                continue
            if bucket["count"] > 0:
                event = json.loads(json.dumps(bucket["event"]))
                event.setdefault("payload", {})["count"] = bucket["count"]
                event["payload"]["more"] = True
                if bucket.get("commands"):
                    event["payload"]["commands"] = list(bucket["commands"])
                out.append(event)
            del self.items[key]
        return out


def quiet_ranges(quiet: list[str]) -> list[tuple[dt_time, dt_time]]:
    ranges = []
    for value in quiet:
        hour, minute = _parse_hhmm(value)
        ranges.append(dt_time(hour, minute))
    if len(ranges) == 2:
        return [(ranges[0], ranges[1])]
    return []


def in_quiet(moment: datetime.datetime, ranges) -> bool:
    if not ranges:
        return False
    local = moment.timetz().replace(tzinfo=None)
    start, end = ranges[0]
    if start <= end:
        return start <= local < end
    return local >= start or local < end


def reminder_key(event: dict, offset: int, start_utc: str) -> str:
    return (f"reminder:{event.get('calendar', '')}:{event.get('uid', '')}:"
            f"{event.get('recurrence_id', '')}:{start_utc}:{offset}")


def plan_reminders(events, now, offsets, quiet, seen, late_grace_minutes,
                   tz="Europe/Madrid"):
    ranges = quiet_ranges(quiet) if quiet else []
    zone = ZoneInfo(tz)
    local_now = now.astimezone(zone)
    out = []
    for item in events:
        if str(item.get("status", "")).upper() == "CANCELLED":
            continue
        try:
            moment, all_day = atlas_caldav.resolve_datetime(
                item.get("start", ""), item.get("start_params", ""), tz)
        except (ValueError, KeyError):
            continue
        if all_day or not isinstance(moment, datetime):
            continue
        start_local = moment.astimezone(zone)
        for offset in offsets:
            due = start_local - timedelta(minutes=offset)
            if due > local_now:
                continue
            if start_local <= local_now + timedelta(
                    minutes=late_grace_minutes):
                continue
            key = reminder_key(item, offset, moment.astimezone(
                timezone.utc).isoformat())
            if key in seen:
                continue
            if in_quiet(due, ranges):
                continue
            out.append({"key": key, "event": item, "offset": offset,
                        "start": start_local, "due": due})
    return out


def format_reminder(item: dict, start: datetime,
                    offset: int) -> str:
    title = item.get("summary") or "(sin título)"
    calendar = item.get("calendar") or ""
    suffix = f" — {calendar}" if calendar else ""
    return (f"En {offset} min: {title}{suffix}, "
            f"{start.strftime('%H:%M')}.")


def open_todos(todos):
    return [item for item in todos or []
            if str(item.get("status", "")).upper()
            not in ("COMPLETED", "CANCELLED")
            and not item.get("completed")]


def _todo_moment(item, tz):
    value = item.get("due") or item.get("start")
    params = (item.get("due_params") if item.get("due")
              else item.get("start_params"))
    if not value:
        return None, True
    return atlas_caldav.resolve_datetime(value, params or "", tz)


def plan_todo_alerts(todos, now, advance, late_grace, quiet, seen,
                     tz="Europe/Madrid"):
    ranges = quiet_ranges(quiet) if quiet else []
    zone = ZoneInfo(tz)
    local_now = now.astimezone(zone)
    out = []
    for item in open_todos(todos):
        try:
            moment, all_day = _todo_moment(item, tz)
        except (ValueError, KeyError):
            continue
        if all_day or not isinstance(moment, datetime):
            continue
        due = moment.astimezone(zone)
        if local_now < due - timedelta(minutes=advance):
            continue
        if local_now > due + timedelta(minutes=late_grace):
            continue
        key = (f"todo:{item.get('uid', '')}:"
               f"{moment.astimezone(timezone.utc).isoformat()}:{advance}")
        if key in seen or in_quiet(due, ranges):
            continue
        out.append({"key": key, "todo": item, "due": due,
                    "late": local_now > due})
    return out


def format_todo_alert(item, due, late):
    title = item.get("summary") or "(sin título)"
    verb = "venció" if late else "vence"
    return f"Recordatorio: «{title}» {verb} a las {due.strftime('%H:%M')}."


def _clip_title(title, limit=60):
    return title if len(title) <= limit else title[:limit - 1] + "…"


def todo_summary_lines(todos, now, tz, overdue_days, max_items):
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    today, overdue = [], []
    for item in open_todos(todos):
        try:
            moment, all_day = _todo_moment(item, tz)
        except (ValueError, KeyError):
            continue
        if moment is None:
            continue
        day = moment if all_day else moment.astimezone(zone).date()
        if isinstance(day, datetime):
            day = day.date()
        if day == local.date():
            today.append((item, moment))
        elif local.date() - timedelta(days=overdue_days) <= day < local.date():
            overdue.append((item, moment))
    if not today and not overdue:
        return []
    parts = []
    if today:
        titles = [_clip_title(item.get("summary") or "(sin título)")
                  for item, _ in today[:max_items]]
        extra = len(today) - len(titles)
        body = ", ".join(titles) + (f" +{extra} más" if extra else "")
        parts.append(f"{len(today)} para hoy ({body})")
    if overdue:
        titles = [_clip_title(item.get("summary") or "(sin título)")
                  for item, _ in overdue[:max_items]]
        extra = len(overdue) - len(titles)
        body = ", ".join(titles) + (f" +{extra} más" if extra else "")
        label = "atrasado" if len(overdue) == 1 else "atrasados"
        parts.append(f"{len(overdue)} {label} ({body})")
    return ["Recordatorios: " + " · ".join(parts) + "."]


def _service_probes() -> dict:
    services = {}
    raw = os.environ.get("PANEL_SERVICE_PROBES", "")
    for chunk in raw.split(","):
        if "=" not in chunk:
            continue
        name, url = chunk.split("=", 1)
        name, url = name.strip(), url.strip()
        if not name or not url:
            continue
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                services[name] = "up" if response.status < 500 else "down"
        except urllib.error.HTTPError as exc:
            services[name] = "up" if exc.code < 500 else "down"
        except Exception:
            services[name] = "down"
    return services


def hub_snapshot() -> dict:
    data = {}
    try:
        result = subprocess.run(
            ["systemctl", "is-active", "atlas-relay.service"],
            capture_output=True, text=True, timeout=5)
        data["relay"] = result.stdout.strip() or "desconocido"
    except Exception:
        data["relay"] = "desconocido"
    try:
        snapshot = thermal.snapshot()
        value = (snapshot.get("cpu") or {}).get("max_c")
        if value is not None:
            data["temperature"] = value
    except Exception:
        pass
    try:
        resources = thermal.resources()
        if resources.get("disk_free_b") is not None:
            data["disk_free_gb"] = resources["disk_free_b"] / 1e9
        if resources.get("mem_used_pct") is not None:
            data["ram_used_pct"] = resources["mem_used_pct"]
    except Exception:
        pass
    services = _service_probes()
    if services:
        data["services"] = services
    return data


def compose_briefing(events, now, tz, hub, backup, actions, *,
                     last_ok=None, next_backup=None, card_present=None,
                     rotation=None, todos=None, health_flags=None,
                     todo_overdue_days=14, todo_max_items=5) -> str:
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    lines = [f"Atlas — resumen del {local.strftime('%d/%m/%Y')}", ""]
    today = []
    for item in events:
        try:
            moment, all_day = atlas_caldav.resolve_datetime(
                item.get("start", ""), item.get("start_params", ""), tz)
        except (ValueError, KeyError):
            continue
        if all_day:
            if isinstance(moment, date) and moment == local.date():
                today.append((None, item))
        elif isinstance(moment, datetime) \
                and moment.astimezone(zone).date() == local.date():
            today.append((moment.astimezone(zone), item))
    if today:
        today.sort(key=lambda pair: (pair[0] is not None,
                                     pair[0] or datetime.min))
        lines.append("Agenda:")
        for moment, item in today:
            title = item.get("summary") or "(sin título)"
            calendar = item.get("calendar") or ""
            stamp = moment.strftime("%H:%M") if moment else "Todo el día"
            suffix = f" — {calendar}" if calendar else ""
            lines.append(f"- {stamp} · {title}{suffix}")
    else:
        lines.append("Agenda: Sin eventos hoy.")
    lines.extend(todo_summary_lines(
        todos or [], now, tz, todo_overdue_days, todo_max_items))
    lines.append("")
    lines.extend(backup_status_lines(
        backup, now, tz, next_backup=next_backup,
        card_present=card_present, last_ok=last_ok))
    health = []
    relay = hub.get("relay", "desconocido")
    health.append("relay " + ("activo" if relay == "active" else relay))
    if hub.get("temperature") is not None:
        health.append(f"temperatura {hub['temperature']:.1f} °C")
    services = hub.get("services") or {}
    if services:
        health.append(", ".join(
            f"{name} {state}" for name, state in sorted(services.items())))
    if hub.get("disk_free_gb") is not None:
        health.append(f"disco {hub['disk_free_gb']:.0f} GB libres")
    if hub.get("ram_used_pct") is not None:
        health.append(f"RAM {hub['ram_used_pct']} %")
    lines.append("Salud: " + " · ".join(health) + ".")
    flags = health_flags or {}
    if flags.get("disk_low") and hub.get("disk_free_gb") is not None:
        lines.append(
            f"⚠️ Disco bajo: {hub['disk_free_gb']:.0f} GB libres "
            f"(umbral {flags.get('disk_threshold_gb', 20):g}).")
    if flags.get("ram_high") and hub.get("ram_used_pct") is not None:
        lines.append(
            f"⚠️ RAM alta: {hub['ram_used_pct']} % "
            f"(umbral {flags.get('ram_threshold_pct', 90):g}).")
    if rotation:
        connect, take, at = rotation
        local = now.astimezone(ZoneInfo(tz))
        hour, minute = _parse_hhmm(at)
        if (local.hour, local.minute) < (hour, minute):
            lines.append(f"Rotación hoy a las {at}: conecta la unidad "
                         f"{connect} y llévate la {take}.")
    pending = {name: value for name, value in (actions or {}).items() if value}
    if pending:
        lines.append("Últimas 24 h: " + ", ".join(
            f"{value} {name}" for name, value in sorted(pending.items())) + ".")
    text = "\n".join(lines)
    return text[:4000]


def compose_weekly(events, todos, now, tz, hub, backup, actions,
                   thermal_max, *, last_ok=None, next_backup=None,
                   card_present=None) -> str:
    zone = ZoneInfo(tz)
    local = now.astimezone(zone)
    first = local.date()
    last = first + timedelta(days=6)
    lines = [f"Atlas — resumen semanal "
             f"({first.strftime('%d/%m')}–{last.strftime('%d/%m')})", ""]
    if events is None:
        lines.append("Agenda: no disponible.")
    else:
        groups: dict[date, list] = {}
        for item in events:
            try:
                moment, all_day = atlas_caldav.resolve_datetime(
                    item.get("start", ""), item.get("start_params", ""), tz)
            except (ValueError, KeyError):
                continue
            day = moment if all_day else moment.astimezone(zone).date()
            if isinstance(day, datetime):
                day = day.date()
            if first <= day <= last:
                groups.setdefault(day, []).append((moment, item))
        if groups:
            lines.append("Agenda de la semana:")
            for day in sorted(groups):
                entries = groups[day]
                entries.sort(key=lambda pair: (
                    pair[0].timestamp() if isinstance(pair[0], datetime) else 0))
                parts = []
                for moment, item in entries:
                    title = item.get("summary") or "(sin título)"
                    if isinstance(moment, datetime):
                        parts.append(
                            f"{moment.astimezone(zone).strftime('%H:%M')} "
                            f"{title}")
                    else:
                        parts.append(title)
                lines.append(
                    f"· {WEEKDAY_ES[day.weekday()]} {day.strftime('%d')}: "
                    + " · ".join(parts))
        else:
            lines.append("Agenda: sin eventos.")
    week_count = overdue_count = 0
    for item in open_todos(todos):
        try:
            moment, all_day = _todo_moment(item, tz)
        except (ValueError, KeyError):
            continue
        if moment is None:
            continue
        day = moment if all_day else moment.astimezone(zone).date()
        if isinstance(day, datetime):
            day = day.date()
        if first <= day <= last:
            week_count += 1
        elif day < first:
            overdue_count += 1
    if week_count or overdue_count:
        parts = []
        if week_count:
            parts.append(f"{week_count} esta semana")
        if overdue_count:
            label = "atrasado" if overdue_count == 1 else "atrasados"
            parts.append(f"{overdue_count} {label}")
        lines.append("Recordatorios: " + " · ".join(parts) + ".")
    lines.extend(backup_status_lines(
        backup, now, tz, next_backup=next_backup,
        card_present=card_present, last_ok=last_ok))
    health = []
    services = (hub or {}).get("services") or {}
    if services:
        down = [name for name, state in sorted(services.items())
                if state != "up"]
        health.append("servicios: " + ", ".join(down) + " down"
                      if down else "servicios al día")
    if (hub or {}).get("disk_free_gb") is not None:
        health.append(f"disco {hub['disk_free_gb']:.0f} GB")
    if (hub or {}).get("ram_used_pct") is not None:
        health.append(f"RAM {hub['ram_used_pct']} %")
    if thermal_max is not None:
        health.append(f"temperatura máx. {thermal_max:.0f} °C")
    if health:
        lines.append("Salud: " + " · ".join(health) + ".")
    pending = {name: value for name, value in (actions or {}).items() if value}
    if pending:
        labels = {"relay_restarts": "reinicios del relay"}
        order = {"ssh": 0, "sudo": 1, "relay_restarts": 2}
        lines.append("Acciones: " + " · ".join(
            f"{value} {labels.get(name, name)}"
            for name, value in sorted(
                pending.items(), key=lambda pair: order.get(pair[0], 9))) + ".")
    text = "\n".join(lines)
    if len(text) > 4000:
        text = text[:3960].rsplit("\n", 1)[0] + "\n… (resumen recortado)"
    return text


class Backoff:
    def __init__(self, base_seconds: int, maximum: int = 3600):
        self.base = base_seconds
        self.maximum = maximum
        self.failures = 0
        self.entered = False
        self.recovered = False

    def failure(self) -> int:
        self.failures += 1
        delay = min(self.base * (2 ** (self.failures - 1)), self.maximum)
        self.entered = self.failures == 1
        return delay

    def reset(self) -> None:
        self.recovered = self.failures > 0
        self.failures = 0
        self.entered = False


class Vigia:
    def __init__(self, cfg, state, notifier, *, client=None, inbox=None,
                 tz="Europe/Madrid", clock=None):
        self.cfg = cfg
        self.state = state
        self.notifier = notifier
        self.client = client
        self.inbox = Path(inbox) if inbox else atlas_notify.inbox_dir()
        self.tz = tz
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.events: list[dict] = []
        self.events_at = 0.0
        self.todos: list[dict] = []
        self.todos_at = 0.0
        self.next_poll = 0.0
        self.next_todos = 0.0
        self.next_health = 0.0
        self.next_discover = 0.0
        self._todo_failures = 0
        self._todo_fail_notified = False
        self.backoff = Backoff(cfg["reminders"]["pollMinutes"] * 60)
        self._stop = threading.Event()
        self.ssh_group = WindowGroup(cfg["hub"]["ssh"]["coalesceSeconds"])
        self.sudo_group = WindowGroup(60)
        self._failed_ssh: dict[str, list[float]] = {}
        self._last_backup_alert: float | None = None

    # -- journal ---------------------------------------------------------
    def handle_entry(self, entry: dict) -> None:
        cursor = entry.get("__CURSOR")
        if cursor:
            self.state.meta_set("journal_cursor", cursor)
        for event in parse_journal_entry(entry):
            payload = event["payload"]
            now = time.monotonic()
            if event["kind"].startswith("backup."):
                self._dispatch_backup(event)
                continue
            if event["kind"] == "ssh":
                day = self.clock().astimezone(
                    ZoneInfo(self.tz)).date().isoformat()
                self.state.bump_action(day, "ssh")
                if self.cfg["hub"]["ssh"]["enabled"]:
                    if self.ssh_group.add(payload["ip"], event,
                                          already_sent=True):
                        self._dispatch(event)
                continue
            if event["kind"] == "ssh_failed":
                burst = int(self.cfg["hub"]["ssh"].get("failedBurst", 0))
                if burst > 0:
                    seen = self._failed_ssh.setdefault(payload["ip"], [])
                    seen.append(now)
                    self._failed_ssh[payload["ip"]] = [
                        stamp for stamp in seen if now - stamp <= 600]
                    if len(self._failed_ssh[payload["ip"]]) == burst:
                        event["payload"]["count"] = burst
                        self._dispatch(event)
                        self._failed_ssh[payload["ip"]].clear()
                continue
            if event["kind"] == "sudo":
                if not self.cfg["hub"]["sudo"]["enabled"]:
                    continue
                day = self.clock().astimezone(
                    ZoneInfo(self.tz)).date().isoformat()
                self.state.bump_action(day, "sudo")
                if payload["interactive"]:
                    self._dispatch(event)
                else:
                    self.sudo_group.add("sudo", event)
                continue
            if event["kind"] == "relay":
                day = self.clock().astimezone(
                    ZoneInfo(self.tz)).date().isoformat()
                self.state.bump_action(day, "relay_restarts")
            self._dispatch(event)

    def flush_groups(self) -> None:
        for event in self.ssh_group.flush() + self.sudo_group.flush():
            self._dispatch(event)

    # -- buzón -----------------------------------------------------------
    def process_inbox(self) -> None:
        if not self.inbox.exists():
            return
        for path in sorted(self.inbox.glob("*.json")):
            try:
                if time.time() - path.stat().st_mtime > 7 * 86400:
                    path.unlink(missing_ok=True)
                    continue
                event = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                path.unlink(missing_ok=True)
                continue
            event_id = event.get("id")
            if event_id:
                if self.state.event_seen(str(event_id)):
                    path.unlink(missing_ok=True)
                    continue
                self.state.mark_event(str(event_id))
            kind = str(event.get("kind", ""))
            payload = event.get("payload") or {}
            dispatch = {"kind": kind, "payload": payload,
                        "at": event.get("at")}
            if kind.startswith("backup."):
                self._record_backup(kind, event.get("at"), payload)
                self._dispatch_backup(dispatch)
            else:
                self._dispatch(dispatch)
            path.unlink(missing_ok=True)

    def _record_backup(self, kind, at, payload) -> None:
        at = at or datetime.now(timezone.utc).isoformat()
        current = self.state.meta_get("last_backup")
        if current and not _newer(at, current.get("at")):
            return
        self.state.meta_set("last_backup",
                            {"kind": kind, "at": at, **payload})
        if kind == "backup.ok":
            self._record_last_ok(at, payload)

    def _record_last_ok(self, at, payload) -> None:
        ok = self.state.meta_get("last_backup_ok")
        if ok and not _newer(at, ok.get("at")):
            return
        self.state.meta_set("last_backup_ok",
                            {"kind": "backup.ok", "at": at, **payload})

    def _backup_alerts(self, kind) -> bool:
        cfg = self.cfg["hub"]["backup"]
        if not cfg.get("enabled", True):
            return False
        if kind == "backup.skipped" and not cfg.get("notifySkipped", True):
            return False
        return True

    def _dispatch_backup(self, event) -> None:
        if not self._backup_alerts(event["kind"]):
            return
        now = time.monotonic()
        if self._last_backup_alert is not None \
                and now - self._last_backup_alert < 300:
            return
        self._last_backup_alert = now
        self._dispatch(event)

    def _dispatch(self, event: dict) -> None:
        kind = event["kind"]
        text = atlas_notify.format_event(kind, event.get("payload") or {})
        if text is None:
            return
        if kind.startswith("atlas.") and self.cfg["atlas"].get("respectQuiet"):
            local = self.clock().astimezone(ZoneInfo(self.tz))
            ranges = quiet_ranges(self.cfg["reminders"]["quiet"])
            if in_quiet(local, ranges):
                day = local.date().isoformat()
                self.state.bump_action(day, "atlas_silenciado")
                return
        self.notifier.send_all(text)

    # -- calendario y planificador --------------------------------------
    def poll_calendar(self, now=None) -> None:
        if not self.client or not self.cfg["reminders"]["enabled"]:
            return
        now = now or self.clock()
        try:
            if time.monotonic() >= self.next_discover:
                self.client.home_set = ""
                self.next_discover = time.monotonic() + 6 * 3600
            events = self.client.upcoming(
                start=now, end=now + timedelta(hours=48), expand=True)
            wanted = {str(name).casefold()
                      for name in self.cfg["reminders"]["calendars"]}
            if wanted:
                events = [item for item in events
                          if str(item.get("calendar", "")).casefold() in wanted]
            self.events = events
            self.events_at = time.monotonic()
            if self.backoff.failures:
                self.backoff.reset()
                self.notifier.send_all("Calendario: lectura recuperada.")
            self.next_poll = time.monotonic() + \
                self.cfg["reminders"]["pollMinutes"] * 60
        except Exception as exc:
            delay = self.backoff.failure()
            self.next_poll = time.monotonic() + delay
            if self.backoff.entered:
                self.notifier.send_all(
                    f"Calendario: iCloud no responde ({exc}); "
                    f"recordatorios en pausa hasta {delay // 60} min.")

    def poll_todos(self, now=None) -> None:
        cfg = self.cfg["todos"]
        if not self.client or not cfg.get("enabled", True):
            return
        now = now or self.clock()
        interval = self.cfg["reminders"]["pollMinutes"] * 60
        try:
            items = self.client.todos(
                calendars=cfg.get("calendars") or [],
                days_back=cfg.get("overdueDays", 14), days_ahead=7,
                deadline_s=10.0)
            recurring = [item for item in items if item.get("rrule")]
            self.todos = open_todos(
                [item for item in items if not item.get("rrule")])
            self.todos_at = time.monotonic()
            self.next_todos = time.monotonic() + interval
            self._todo_failures = 0
            self._todo_fail_notified = False
            if recurring and not self.state.meta_get("todos:rrule_notice"):
                self.notifier.send_all(
                    f"Recordatorios recurrentes: {len(recurring)} omitidos "
                    "(el servidor no los expande).")
                self.state.meta_set("todos:rrule_notice", now.isoformat())
        except Exception:
            self._todo_failures += 1
            self.next_todos = time.monotonic() + interval
            if self._todo_failures >= 3 and not self._todo_fail_notified:
                self.notifier.send_all(
                    "Recordatorios: no se pudieron leer (CalDAV).")
                self._todo_fail_notified = True

    def fire_reminders(self, now=None) -> None:
        if not self.events:
            return
        now = now or self.clock()
        items = plan_reminders(
            self.events, now, self.cfg["reminders"]["offsets"],
            self.cfg["reminders"]["quiet"], set(),
            self.cfg["reminders"]["lateGraceMinutes"], self.tz)
        for item in items:
            if self.state.seen(item["key"]):
                continue
            self.notifier.send_all(format_reminder(
                item["event"], item["start"], item["offset"]))
            self.state.mark(item["key"])

    def fire_todo_alerts(self, now=None) -> None:
        cfg = self.cfg["todos"]
        if not self.client or not cfg.get("enabled", True) or not self.todos:
            return
        now = now or self.clock()
        quiet = (self.cfg["reminders"]["quiet"]
                 if cfg.get("respectQuiet", True) else [])
        items = plan_todo_alerts(
            self.todos, now, cfg.get("advanceMinutes", 10),
            cfg.get("lateGraceMinutes", 10), quiet, set(), self.tz)
        for item in items:
            if self.state.seen(item["key"]):
                continue
            self.notifier.send_all(
                format_todo_alert(item["todo"], item["due"], item["late"]))
            self.state.mark(item["key"])

    def _health_counter(self, name, active, checks, flag_key):
        count_key = f"health:{name}_count"
        count = int(self.state.meta_get(count_key, 0) or 0)
        count = count + 1 if active else 0
        self.state.meta_set(count_key, count)
        if count >= checks:
            self.state.meta_set(flag_key, True)
        elif count == 0:
            self.state.meta_set(flag_key, False)

    def health_check(self, now=None) -> None:
        cfg = self.cfg["hub"]["health"]
        if not cfg.get("enabled", True):
            return
        now = now or self.clock()
        if cfg.get("services", True):
            current = _service_probes()
            previous = self.state.meta_get("health:services")
            if previous is not None:
                for name, status in current.items():
                    before = previous.get(name)
                    if before is None or before == status:
                        continue
                    self._dispatch({"kind": "health.service", "payload": {
                        "name": name, "state": status}})
            if current:
                self.state.meta_set("health:services", current)
        try:
            resources = thermal.resources()
        except Exception:
            resources = {}
        free = resources.get("disk_free_b")
        self._health_counter(
            "disk", free is not None and free < cfg.get("diskFreeGb", 20) * 1e9,
            cfg.get("diskChecks", 2), "health:disk_low")
        ram = resources.get("mem_used_pct")
        self._health_counter(
            "ram", ram is not None and ram > cfg.get("ramUsedPct", 90),
            cfg.get("ramChecks", 3), "health:ram_high")

    def maybe_health(self, now=None) -> None:
        cfg = self.cfg["hub"]["health"]
        if not cfg.get("enabled", True):
            return
        if time.monotonic() < self.next_health:
            return
        self.next_health = time.monotonic() + \
            cfg.get("intervalMinutes", 5) * 60
        self.health_check(now)

    def maybe_briefing(self, now=None) -> None:
        if not self.cfg["briefing"]["enabled"]:
            return
        now = now or self.clock()
        local = now.astimezone(ZoneInfo(self.tz))
        hour, minute = _parse_hhmm(self.cfg["briefing"]["at"])
        if (local.hour, local.minute) < (hour, minute):
            return
        key = f"briefing:{local.date().isoformat()}"
        if self.state.seen(key):
            return
        if not self.events or time.monotonic() - self.events_at > 900:
            self.poll_calendar(now)
        if self.cfg["todos"].get("enabled", True) and \
                (not self.todos_at or time.monotonic() - self.todos_at > 900):
            self.poll_todos(now)
        todos = self.todos if self.cfg["todos"].get("enabled", True) else []
        health_cfg = self.cfg["hub"]["health"]
        health_flags = None
        if health_cfg.get("enabled", True):
            health_flags = {
                "disk_low": bool(self.state.meta_get("health:disk_low")),
                "ram_high": bool(self.state.meta_get("health:ram_high")),
                "disk_threshold_gb": health_cfg.get("diskFreeGb", 20),
                "ram_threshold_pct": health_cfg.get("ramUsedPct", 90),
            }
        text = compose_briefing(
            self.events, now, self.tz, hub_snapshot(),
            self.state.meta_get("last_backup"),
            self.state.actions(local.date().isoformat()),
            last_ok=self.state.meta_get("last_backup_ok"),
            next_backup=backup_next_run(),
            card_present=backup_card_present(),
            rotation=rotation_today(self.cfg, local.date()),
            todos=todos,
            todo_overdue_days=self.cfg["todos"].get("overdueDays", 14),
            todo_max_items=self.cfg["todos"].get("maxItems", 5),
            health_flags=health_flags)
        self.notifier.send_all(text)
        self.state.mark(key)

    def maybe_rotation(self, now=None) -> None:
        backup = self.cfg["hub"]["backup"]
        rotation = backup.get("rotation") or {}
        if not backup.get("enabled", True) \
                or not rotation.get("enabled", True):
            return
        now = now or self.clock()
        local = now.astimezone(ZoneInfo(self.tz))
        weekday = WEEKDAYS.get(
            str(rotation.get("weekday", "sunday")).casefold())
        if weekday != local.weekday():
            return
        hour, minute = _parse_hhmm(rotation.get("at", "10:00"))
        if (local.hour, local.minute) < (hour, minute):
            return
        ranges = quiet_ranges(self.cfg["reminders"]["quiet"])
        if in_quiet(local, ranges):
            return
        key = f"rotation:{local.date().isoformat()}"
        if self.state.seen(key):
            return
        connect, take = rotation_units(rotation, local.date())
        last = self.state.meta_get("last_backup") or {}
        at = _parse_iso(last.get("at"))
        same_day = bool(at) and \
            at.astimezone(ZoneInfo(self.tz)).date() == local.date()
        next_date = (local.date() + timedelta(days=7)).strftime("%d/%m")
        if same_day and last.get("kind") == "backup.failed":
            text = ("Backup: el de esta madrugada falló. No cambies de "
                    "unidad todavía; revisa `journalctl -u atlas-backup` y "
                    "reintenta la copia.")
        elif same_day and last.get("kind") == "backup.skipped":
            reason = SKIP_TEXT.get(str(last.get("reason")),
                                   "motivo desconocido")
            text = (f"Backup: el de esta madrugada se omitió — {reason}.\n"
                    f"Rotación: conecta la unidad {connect} para el próximo "
                    f"domingo; la copia se hará en ella.")
        else:
            lines = ["Backup — rotación de unidades"]
            if same_day and last.get("kind") == "backup.ok":
                lines.append(
                    f"La copia de esta madrugada se hizo en la unidad {take}.")
                lines.append(f"• Conecta la unidad {connect}.")
                lines.append(f"• Llévate la {take} (la que acaba de usarse).")
            else:
                lines.append(
                    f"Conecta la unidad {connect} y llévate la {take}.")
            lines.append("")
            lines.append(f"La próxima copia del domingo {next_date} se hará "
                         f"en la unidad {connect}.")
            text = "\n".join(lines)
        self.notifier.send_all(text)
        self.state.mark(key)

    def _thermal_max(self):
        try:
            points = thermal.history(168)
        except Exception:
            return None
        values = []
        for point in points:
            for key in ("pkg", "pch"):
                value = point.get(key)
                if isinstance(value, (int, float)):
                    values.append(value)
        return max(values) if values else None

    def maybe_weekly(self, now=None) -> None:
        weekly = self.cfg["briefing"].get("weekly") or {}
        if not weekly.get("enabled", True):
            return
        now = now or self.clock()
        local = now.astimezone(ZoneInfo(self.tz))
        weekday = WEEKDAYS.get(
            str(weekly.get("weekday", "friday")).casefold())
        if weekday != local.weekday():
            return
        hour, minute = _parse_hhmm(weekly.get("at", "18:00"))
        if (local.hour, local.minute) < (hour, minute):
            return
        key = f"weekly:{local.date().isoformat()}"
        if self.state.seen(key):
            return
        events = None
        if self.client:
            try:
                events = self.client.upcoming(
                    start=now, end=now + timedelta(days=7), expand=True)
            except Exception:
                events = None
        if self.client and self.cfg["todos"].get("enabled", True) and \
                (not self.todos_at
                 or time.monotonic() - self.todos_at > 900):
            self.poll_todos(now)
        actions = {}
        for offset in range(7):
            day = (local.date() - timedelta(days=offset)).isoformat()
            for name, value in self.state.actions(day).items():
                actions[name] = actions.get(name, 0) + int(value)
        text = compose_weekly(
            events,
            self.todos if self.cfg["todos"].get("enabled", True) else [],
            now, self.tz, hub_snapshot(),
            self.state.meta_get("last_backup"), actions,
            self._thermal_max(),
            last_ok=self.state.meta_get("last_backup_ok"),
            next_backup=backup_next_run(),
            card_present=backup_card_present())
        self.notifier.send_all(text)
        self.state.mark(key)

    def seed_backup(self) -> None:
        try:
            proc = subprocess.run(
                ["journalctl", "-u", "atlas-backup.service", "-o", "json",
                 "--since", "-120 days", "--no-pager"],
                capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return
        entries = []
        for line in proc.stdout.splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
        outcome, last_ok = parse_backup_journal_history(entries)
        if last_ok:
            payload = {key: value for key, value in last_ok.items()
                       if key not in ("kind", "at")}
            self._record_last_ok(last_ok["at"], payload)
        if outcome:
            payload = {key: value for key, value in outcome.items()
                       if key not in ("kind", "at")}
            self._record_backup(outcome["kind"], outcome["at"], payload)

    # -- bucle -----------------------------------------------------------
    def run(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self.stop())
        signal.signal(signal.SIGINT, lambda *_: self.stop())
        thread = threading.Thread(target=self._journal_loop, daemon=True)
        thread.start()
        self.state.purge()
        self.seed_backup()
        while not self._stop.wait(20):
            self.process_inbox()
            self.flush_groups()
            now = self.clock()
            if time.monotonic() >= self.next_poll:
                self.poll_calendar(now)
            if time.monotonic() >= self.next_todos:
                self.poll_todos(now)
            self.fire_reminders(now)
            self.fire_todo_alerts(now)
            self.maybe_health(now)
            self.maybe_briefing(now)
            self.maybe_rotation(now)
            self.maybe_weekly(now)

    def stop(self) -> None:
        self._stop.set()

    def _journal_loop(self) -> None:
        base = ["journalctl", "-f", "-o", "json", "-u", "ssh.service",
                "-u", "atlas-relay.service", "-u", "atlas-backup.service",
                "-u", "atlas-health.service", "-t", "sudo"]
        while not self._stop.is_set():
            cursor = self.state.meta_get("journal_cursor")
            cmd = base + (["--after-cursor", cursor] if cursor else ["-n", "0"])
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                        text=True)
            except OSError:
                self._stop.wait(10)
                continue
            try:
                for line in proc.stdout:
                    if self._stop.is_set():
                        break
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    try:
                        self.handle_entry(entry)
                    except Exception:
                        continue
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            # Un cursor inválido hace salir a journalctl con error: se
            # descarta para reanudar desde ahora. Una parada limpia lo conserva.
            if proc.returncode not in (0, -15, 143):
                self.state.meta_set("journal_cursor", "")
            self._stop.wait(5)


def notifier_from_env() -> atlas_notify.Notifier:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    allowed = []
    for chunk in os.environ.get("TELEGRAM_ALLOWED_USER_IDS", "").replace(
            ";", ",").split(","):
        if chunk.strip().isdigit():
            allowed.append(int(chunk.strip()))
    return atlas_notify.Notifier(token, allowed)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    atlas_notify.load_env(Path(__file__).resolve().parent.parent / ".env")
    notifier = notifier_from_env()
    if "--self-test" in args:
        return 0 if notifier.send_all("Atlas Vigía: prueba de aviso.") else 1
    if "--inject" in args:
        index = args.index("--inject")
        kind = args[index + 1]
        payload = json.loads(args[index + 2]) if len(args) > index + 2 else {}
        return 0 if atlas_notify.emit_vigia_event(kind, payload) else 1
    try:
        cfg = load_config(os.environ.get("VIGIA_CONFIG",
                                         "/opt/atlas/vigia.json"))
    except ConfigError as exc:
        print(f"configuración inválida: {exc}", file=sys.stderr)
        return 1
    state = StateDB(os.environ.get(
        "VIGIA_STATE", "/var/lib/atlas-vigia/vigia.db"))
    client = None
    if os.environ.get("CALDAV_USERNAME") and \
            os.environ.get("CALDAV_APP_PASSWORD"):
        client = atlas_caldav.CalDAVClient(
            os.environ["CALDAV_USERNAME"],
            os.environ["CALDAV_APP_PASSWORD"])
    tz = os.environ.get("RELAY_TIMEZONE", "").strip() or "Europe/Madrid"
    Vigia(cfg, state, notifier, client=client, tz=tz).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
