"""Avisos de Atlas: formato, redacción, Telegram y buzón de eventos.

Solo stdlib. No importa atlas_relay para evitar ciclos: el relay lo importa a
él para dejar eventos en el buzón.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

TELEGRAM_API = "https://api.telegram.org"
USER_AGENT = "AtlasVigia/1"
MAX_MESSAGE = 4000
MAX_INBOX = 200

_SECRET_FLAG = re.compile(
    r"(?i)(--?(?:password|passwd|token|secret|api[-_]?key|credential)"
    r"(?:=|\s+))(\S+)")
_SECRET_ASSIGN = re.compile(
    r"(?i)([A-Z0-9_]*(?:PASSWORD|PASSWD|TOKEN|SECRET|API[_-]?KEY|CREDENTIAL)"
    r"[A-Z0-9_]*)=(\S+)")


def redact(text: str, limit: int = 180) -> str:
    cleaned = _SECRET_FLAG.sub(r"\1***", text)
    cleaned = _SECRET_ASSIGN.sub(r"\1=***", cleaned)
    return " ".join(cleaned.split())[:limit]


def load_env(path: str | os.PathLike = ".env") -> None:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError:
        return
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not key or key in os.environ:
            continue
        if "#" in value and not (len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]):
            value = value.split("#", 1)[0].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ[key] = value


def chunk_text(text: str, limit: int = MAX_MESSAGE) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = ""
        current += line
    if current:
        chunks.append(current)
    return chunks


class Notifier:
    def __init__(self, token: str, allowed, *, interval: float = 1.0,
                 burst: int = 5, sender=None, clock=time.monotonic,
                 sleep=time.sleep):
        self.token = token
        self.allowed = [int(item) for item in allowed]
        self.interval = interval
        self.burst = burst
        self.sender = sender or self._http_send
        self.clock = clock
        self.sleep = sleep
        self._budget = float(burst)
        self._stamp = clock()

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.allowed)

    def send_all(self, text: str) -> int:
        if not self.enabled:
            return 0
        sent = 0
        for chat_id in self.allowed:
            if self._send_chat(chat_id, text):
                sent += 1
        return sent

    def _send_chat(self, chat_id: int, text: str) -> bool:
        for chunk in chunk_text(text):
            delivered = False
            for attempt in range(5):
                self._refill()
                if self._budget < 1:
                    self.sleep(self.interval)
                    continue
                self._budget -= 1
                try:
                    self.sender(chat_id, chunk)
                    delivered = True
                    break
                except Exception:
                    if attempt == 4:
                        return False
                    self.sleep(min(2 ** attempt, 8))
            if not delivered:
                return False
        return True

    def _refill(self) -> None:
        now = self.clock()
        elapsed = max(0.0, now - self._stamp)
        self._budget = min(float(self.burst), self._budget + elapsed / self.interval)
        self._stamp = now

    def _http_send(self, chat_id: int, text: str) -> None:
        body = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
        request = urllib.request.Request(
            f"{TELEGRAM_API}/bot{self.token}/sendMessage", data=body,
            headers={"Content-Type": "application/json",
                     "User-Agent": USER_AGENT}, method="POST")
        with urllib.request.urlopen(request, timeout=20) as response:
            reply = json.load(response)
        if not reply.get("ok"):
            raise RuntimeError("telegram_no_ok")


def _human_bytes(value) -> str:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return "tamaño desconocido"
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GiB"


def _human_seconds(value) -> str:
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return "duración desconocida"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def format_event(kind: str, payload: dict) -> str | None:
    data = payload or {}
    if kind == "ssh":
        if data.get("more"):
            return (f"SSH: {data.get('count')} accesos más de "
                    f"{data.get('user')} desde {data.get('ip')}.")
        return f"SSH: {data.get('user')} desde {data.get('ip')} (puerto {data.get('port')})."
    if kind == "ssh_failed":
        return f"SSH: {data.get('count')} intentos fallidos desde {data.get('ip')} en 10 min."
    if kind == "sudo":
        commands = data.get("commands")
        if commands:
            return (f"sudo ({len(commands)}): " + " · ".join(
                redact(str(item)) for item in commands))
        command = redact(str(data.get("command", "")))
        if int(data.get("count", 1)) > 1:
            return f"sudo ({data.get('count')}): {command}"
        return f"sudo: {data.get('user')} → {command}"
    if kind == "backup.ok":
        return (f"Backup completado: {data.get('stamp')} · "
                f"{_human_bytes(data.get('bytes'))} · "
                f"{_human_seconds(data.get('seconds'))}.")
    if kind == "backup.skipped":
        messages = {
            "no_card": "no hay ninguna unidad ATLASBACKUP conectada",
            "two_cards": "hay dos unidades ATLASBACKUP conectadas; deja solo una",
            "bad_device": "ATLASBACKUP resuelve al disco interno",
        }
        reason = str(data.get("reason") or "")
        return f"Backup omitido: {messages.get(reason, reason or 'motivo desconocido')}."
    if kind == "backup.failed":
        return f"Backup FALLIDO: {redact(str(data.get('error') or 'sin detalle'))}"
    if kind == "relay":
        if data.get("action") == "started":
            return "Relay reiniciado (atlas-relay)."
        if data.get("action") == "failed":
            return "Relay FALLÓ (atlas-relay); el watchdog lo vigila."
        return None
    if kind == "watchdog":
        return "Watchdog: el relay se reinició tras fallos."
    if kind == "health.service":
        if data.get("state") == "down":
            return f"Servicio caído: {data.get('name')} (no responde)."
        return f"Servicio recuperado: {data.get('name')}."
    if kind == "atlas.turn_failed":
        return (f"Atlas: turno fallido ({data.get('code')}). "
                f"Canal: {data.get('channel')}.")
    if kind == "atlas.hefesto_unknown":
        return ("Hefesto: la tarea quedó en estado desconocido tras el reinicio; "
                "no se reejecutó.")
    return None


def inbox_dir() -> Path:
    env = os.environ.get("VIGIA_INBOX", "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "temp" / "vigia-inbox"


def _trim_inbox(directory: Path) -> None:
    files = sorted(directory.glob("*.json"))
    for old in files[:max(0, len(files) - MAX_INBOX + 1)]:
        try:
            old.unlink()
        except OSError:
            pass


def _give_to_atlas(path: Path) -> None:
    if os.geteuid() != 0:
        return
    try:
        import grp
        import pwd
        account = pwd.getpwnam("atlas")
        group = grp.getgrnam("atlas")
        os.chown(path, account.pw_uid, group.gr_gid)
    except (KeyError, OSError):
        pass


def emit_vigia_event(kind: str, payload: dict, *,
                     directory: str | os.PathLike | None = None) -> bool:
    try:
        target = Path(directory) if directory else inbox_dir()
        target.mkdir(parents=True, exist_ok=True)
        _trim_inbox(target)
        event = {"kind": kind, "at": datetime.now(timezone.utc).isoformat(),
                 "payload": payload}
        name = f"{time.time_ns()}-{os.getpid()}-{uuid4().hex}.json"
        temporary = target / f".{name}.tmp"
        temporary.write_text(json.dumps(event, ensure_ascii=False),
                             encoding="utf-8")
        final = target / name
        os.replace(temporary, final)
        _give_to_atlas(final)
        return True
    except OSError:
        return False


_FIELDS = {
    "backup.ok": {"stamp": str, "bytes": int, "seconds": int, "dest": str},
    "backup.failed": {"stamp": str, "error": str},
    "backup.skipped": {"reason": str},
}


def _payload_from_env(kind: str) -> dict:
    fields = _FIELDS.get(kind)
    if not fields:
        raise SystemExit(f"kind no soportado: {kind}")
    payload = {}
    for name, caster in fields.items():
        raw = os.environ.get(f"VIGIA_{name.upper()}", "").strip()
        if not raw:
            continue
        try:
            payload[name] = caster(raw)
        except ValueError:
            payload[name] = raw
    return payload


def _main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "emit":
        kind = argv[1]
        ok = emit_vigia_event(kind, _payload_from_env(kind))
        return 0 if ok else 1
    print("uso: atlas_notify.py emit <kind>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
