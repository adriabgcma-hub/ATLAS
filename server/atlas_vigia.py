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
        import thermal
        snapshot = thermal.snapshot()
        value = (snapshot.get("cpu") or {}).get("max_c")
        if value is not None:
            data["temperature"] = value
    except Exception:
        pass
    services = _service_probes()
    if services:
        data["services"] = services
    return data


def compose_briefing(events, now, tz, hub, backup, actions) -> str:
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
    lines.append("")
    relay = hub.get("relay", "desconocido")
    lines.append(f"Relay: {'activo' if relay == 'active' else relay}.")
    if hub.get("temperature") is not None:
        lines.append(f"Temperatura: {hub['temperature']:.1f} °C.")
    services = hub.get("services") or {}
    if services:
        lines.append("Servicios: " + ", ".join(
            f"{name} {state}" for name, state in sorted(services.items())) + ".")
    if backup:
        lines.append(f"Backup: {backup.get('kind')} "
                     f"({str(backup.get('at', ''))[:10]}).")
    else:
        lines.append("Backup: sin backup registrado.")
    if actions:
        lines.append("Últimas 24 h: " + ", ".join(
            f"{value} {name}" for name, value in sorted(actions.items())) + ".")
    text = "\n".join(lines)
    return text[:4000]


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
        self.next_poll = 0.0
        self.next_discover = 0.0
        self.backoff = Backoff(cfg["reminders"]["pollMinutes"] * 60)
        self._stop = threading.Event()
        self.ssh_group = WindowGroup(cfg["hub"]["ssh"]["coalesceSeconds"])
        self.sudo_group = WindowGroup(60)
        self._failed_ssh: dict[str, list[float]] = {}

    # -- journal ---------------------------------------------------------
    def handle_entry(self, entry: dict) -> None:
        cursor = entry.get("__CURSOR")
        if cursor:
            self.state.meta_set("journal_cursor", cursor)
        for event in parse_journal_entry(entry):
            payload = event["payload"]
            now = time.monotonic()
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
            if kind.startswith("backup."):
                self.state.meta_set("last_backup", {
                    "kind": kind, "at": event.get("at"), **payload})
            self._dispatch({"kind": kind, "payload": payload,
                            "at": event.get("at")})
            path.unlink(missing_ok=True)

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
        text = compose_briefing(
            self.events, now, self.tz, hub_snapshot(),
            self.state.meta_get("last_backup"),
            self.state.actions(local.date().isoformat()))
        self.notifier.send_all(text)
        self.state.mark(key)

    # -- bucle -----------------------------------------------------------
    def run(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self.stop())
        signal.signal(signal.SIGINT, lambda *_: self.stop())
        thread = threading.Thread(target=self._journal_loop, daemon=True)
        thread.start()
        self.state.purge()
        while not self._stop.wait(20):
            self.process_inbox()
            self.flush_groups()
            now = self.clock()
            if time.monotonic() >= self.next_poll:
                self.poll_calendar(now)
            self.fire_reminders(now)
            self.maybe_briefing(now)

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
