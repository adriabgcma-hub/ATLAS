# Atlas Vigía Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** añadir un servicio independiente del relay que envíe por Telegram recordatorios del calendario de Apple, resumen diario, avisos de SSH/`sudo`/backup/relay y seguimiento de fallos de Atlas y Hefesto.

**Architecture:** un único proceso `atlas-vigia` (usuario `atlas`, lectura de journal) con tres responsabilidades: seguir el journal, planificar recordatorios y procesar un buzón de ficheros JSON que escriben el relay y el backup. Una librería compartida `atlas_notify.py` centraliza Telegram, redacción, deduplicación y rate limit. El estado vive en SQLite. No hay puertos nuevos ni dependencias nuevas.

**Tech Stack:** Python 3 (stdlib: `sqlite3`, `urllib`, `subprocess`, `zoneinfo`, `json`), systemd, bash, CalDAV existente (`server/atlas_caldav.py`).

**Spec:** `docs/superpowers/specs/2026-12-03-atlas-vigia-design.md`

## Global Constraints

- Solo stdlib en `server/`; no añadir dependencias ni bindings.
- Mensajes solo a los IDs de `TELEGRAM_ALLOWED_USER_IDS`; nunca secretos en logs, estado ni mensajes.
- Sin puertos nuevos, sin `sudo` en la Vigía, sin `shell=True`.
- Fechas en UTC en estado; formato local con `RELAY_TIMEZONE` (defecto `Europe/Madrid`).
- Tests nuevos con `unittest`; no ejecutar las suites completas del servidor (decisión del usuario). Ejecutar solo los tests nuevos y comprobaciones dirigidas.
- **Commits:** este repo exige permiso explícito del usuario. En cada paso de commit, si no hay permiso, para y pídelo. No hagas push ni despliegues sin permiso.
- **Servidor:** instalar la unidad y ejecutar `set-icloud-env.sh` son operaciones sobre `atlas-hub`; requieren confirmación explícita antes de ejecutarlas.
- No tocar el protocolo de Hefesto ni sus permisos; la Vigía solo recibe eventos del relay.

## Before you start

- [ ] Lee el spec completo.
- [ ] `git status --short` debe estar limpio o solo con el spec/plan sin commitear; conserva cambios ajenos.
- [ ] Confirma que `python3 --version` es ≥ 3.11.

---

### Task 1: Librería compartida de avisos (`atlas_notify.py`)

**Files:**
- Create: `server/atlas_notify.py`
- Test: `server/test_atlas_notify.py`

**Interfaces:**
- Produces:
  - `load_env(path: str | Path = ".env") -> None`
  - `redact(text: str, limit: int = 180) -> str`
  - `chunk_text(text: str, limit: int = 4000) -> list[str]`
  - `class Notifier(token: str, allowed, *, interval=1.0, burst=5, sender=None, clock=time.monotonic, sleep=time.sleep)` con `enabled` y `send_all(text) -> int`
  - `format_event(kind: str, payload: dict) -> str | None`
  - `emit_vigia_event(kind: str, payload: dict, *, directory=None) -> bool`
  - CLI: `python3 server/atlas_notify.py emit <kind>` leyendo `VIGIA_<CAMPO>` del entorno.

- [ ] **Step 1: Write the failing tests**

```python
# server/test_atlas_notify.py
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import atlas_notify


class RedactTests(unittest.TestCase):
    def test_oculta_bandera_y_asignacion(self):
        out = atlas_notify.redact(
            "sudo --password hunter2 API_KEY=abc123 echo hola")
        self.assertNotIn("hunter2", out)
        self.assertNotIn("abc123", out)
        self.assertIn("echo hola", out)

    def test_recorta(self):
        self.assertLessEqual(len(atlas_notify.redact("x" * 500)), 180)


class ChunkTests(unittest.TestCase):
    def test_parte_por_lineas(self):
        text = "\n".join(["a" * 30, "b" * 30])
        chunks = atlas_notify.chunk_text(text, limit=35)
        self.assertTrue(all(len(c) <= 35 for c in chunks))
        self.assertEqual("".join(chunks), text)


class NotifierTests(unittest.TestCase):
    def make(self, allowed=(1,)):
        sent, sleeps = [], []
        now = [0.0]
        notifier = atlas_notify.Notifier(
            "token", allowed, burst=5, interval=1.0,
            sender=lambda chat, text: sent.append((chat, text)),
            clock=lambda: now[0],
            sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)))
        return notifier, sent, sleeps

    def test_envia_a_todos_los_ids(self):
        notifier, sent, _ = self.make(allowed=(1, 2))
        self.assertEqual(notifier.send_all("hola"), 2)
        self.assertEqual(sent, [(1, "hola"), (2, "hola")])

    def test_sin_token_no_envia(self):
        notifier = atlas_notify.Notifier("", [1])
        self.assertFalse(notifier.enabled)
        self.assertEqual(notifier.send_all("hola"), 0)

    def test_espera_cuando_agota_la_rafaga(self):
        sent, sleeps = [], []
        now = [0.0]
        notifier = atlas_notify.Notifier(
            "t", [1], burst=1, interval=1.0,
            sender=lambda chat, text: sent.append(text),
            clock=lambda: now[0],
            sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)))
        notifier.send_all("a")
        notifier.send_all("b")
        self.assertEqual(sent, ["a", "b"])
        self.assertEqual(len(sleeps), 1)


class FormatTests(unittest.TestCase):
    def test_ssh_y_sudo(self):
        self.assertIn("SSH: adria desde 10.0.0.2",
                      atlas_notify.format_event(
                          "ssh", {"user": "adria", "ip": "10.0.0.2", "port": 22}))
        self.assertIn("2 accesos más", atlas_notify.format_event(
            "ssh", {"user": "adria", "ip": "10.0.0.2", "count": 2,
                    "more": True}))
        sudo = atlas_notify.format_event(
            "sudo", {"user": "adria", "command": "systemctl restart atlas-relay"})
        self.assertIn("systemctl restart atlas-relay", sudo)

    def test_backup_y_eventos_de_atlas(self):
        text = atlas_notify.format_event(
            "backup.ok", {"stamp": "2026-12-06_031201",
                          "bytes": 251658240, "seconds": 72})
        self.assertIn("Backup completado", text)
        self.assertIn("240", text)
        self.assertIsNone(atlas_notify.format_event(
            "backup.skipped", {"reason": "no_card"}))
        self.assertIn("turno fallido", atlas_notify.format_event(
            "atlas.turn_failed", {"code": "http_429", "channel": "telegram"}))


class EmitTests(unittest.TestCase):
    def test_escribe_json_atomico(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(atlas_notify.emit_vigia_event(
                "backup.ok", {"stamp": "s", "bytes": 1, "seconds": 1},
                directory=tmp))
            files = list(Path(tmp).glob("*.json"))
            self.assertEqual(len(files), 1)
            data = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(data["kind"], "backup.ok")
            self.assertIn("at", data)

    def test_recorta_el_buzon(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(atlas_notify, "MAX_INBOX", 2):
            for index in range(5):
                atlas_notify.emit_vigia_event(
                    "backup.ok", {"stamp": str(index)}, directory=tmp)
            self.assertEqual(len(list(Path(tmp).glob("*.json"))), 2)


class PayloadTests(unittest.TestCase):
    def test_lee_y_conviente_enteros(self):
        env = {"VIGIA_STAMP": "s", "VIGIA_BYTES": "10",
               "VIGIA_SECONDS": "2", "VIGIA_DEST": "/mnt/x"}
        with mock.patch.dict(os.environ, env, clear=False):
            payload = atlas_notify._payload_from_env("backup.ok")
        self.assertEqual(payload["bytes"], 10)
        self.assertEqual(payload["seconds"], 2)


class EnvTests(unittest.TestCase):
    def test_no_pisa_lo_ya_definido(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("A=1\nB=2\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"A": "9"}, clear=False):
                atlas_notify.load_env(path)
            self.assertEqual(os.environ["A"], "9")
            self.assertEqual(os.environ["B"], "2")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s server -p 'test_atlas_notify.py' -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'atlas_notify'`.

- [ ] **Step 3: Write minimal implementation**

```python
# server/atlas_notify.py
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
        command = redact(str(data.get("command", "")))
        if int(data.get("count", 1)) > 1:
            return f"sudo ({data.get('count')}): {command}"
        return f"sudo: {data.get('user')} → {command}"
    if kind == "backup.ok":
        return (f"Backup completado: {data.get('stamp')} · "
                f"{_human_bytes(data.get('bytes'))} · "
                f"{_human_seconds(data.get('seconds'))}.")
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s server -p 'test_atlas_notify.py' -v`
Expected: all tests PASS.

- [ ] **Step 5: Commit (requiere permiso explícito)**

```bash
git add server/atlas_notify.py server/test_atlas_notify.py
git commit -m "feat(vigia): librería de avisos, redacción y buzón"
```

---

### Task 2: CalDAV con recurrencias expandidas

**Files:**
- Modify: `server/atlas_caldav.py:164-195` (`_calendar_report`), `:253-257` (`upcoming`), `:521-543` (`parse_vevent`)
- Test: `server/test_caldav_expand.py`

**Interfaces:**
- Produces:
  - `_calendar_report(cal_url, start, end, timeout, expand: bool = False)`
  - `upcoming(..., expand: bool = False)`
  - `parse_vevent()` añade `recurrence_id` y `recurrence_params`.

- [ ] **Step 1: Write the failing tests**

```python
# server/test_caldav_expand.py
import unittest

import atlas_caldav


class ExpandTests(unittest.TestCase):
    def test_report_con_expand_anade_elemento(self):
        client = atlas_caldav.CalDAVClient("u", "p", base_url="http://hub/dav")
        bodies = []

        def fake_call(url, method, body=None, depth=None, timeout=20, retries=3):
            bodies.append(body)
            return (b'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
                    b'xmlns:c="urn:ietf:params:xml:ns:caldav"></d:multistatus>')

        client._call = fake_call
        client._calendar_report("http://hub/dav/cal/", "20260101T000000Z",
                                "20260103T000000Z", timeout=5, expand=True)
        self.assertIn("<C:expand", bodies[0])

    def test_recurrence_id_se_parsea(self):
        parsed = atlas_caldav.parse_vevent(
            "UID:x\n"
            "RECURRENCE-ID;TZID=Europe/Madrid:20261109T103000\n"
            "DTSTART;TZID=Europe/Madrid:20261109T103000\n"
            "SUMMARY:Clase\n")
        self.assertEqual(parsed["recurrence_id"], "20261109T103000")
        self.assertIn("Europe/Madrid", parsed["recurrence_params"])
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s server -p 'test_caldav_expand.py' -v`
Expected: FAIL (`unexpected keyword argument 'expand'` / `KeyError`).

- [ ] **Step 3: Implement**

En `_calendar_report`, cambia la firma y el cuerpo:

```python
    def _calendar_report(self, cal_url: str, start: str, end: str,
                         timeout: float, expand: bool = False) -> list[dict]:
        data = (f'<C:calendar-data><C:expand start="{start}" end="{end}" />'
                "</C:calendar-data>" if expand else "<C:calendar-data />")
        body = f"""<?xml version="1.0" encoding="utf-8" ?>
        <C:calendar-query xmlns:D="DAV:" xmlns:C="{CALDAV.strip('{}')}">
          <D:prop><D:getetag />{data}</D:prop>
          <C:filter><C:comp-filter name="VCALENDAR">
            <C:comp-filter name="VEVENT">
              <C:time-range start="{start}" end="{end}" />
            </C:comp-filter>
          </C:comp-filter></C:filter>
        </C:calendar-query>"""
```

En `upcoming`, añade `expand: bool = False` y pásalo en `fetch`:

```python
                reported = self._calendar_report(
                    cal_url, start_str, end_str,
                    timeout=max(1.0, min(REPORT_TIMEOUT_S, remaining())),
                    expand=expand)
```

En `parse_vevent`, incluye los campos:

```python
        if key in ("UID", "SUMMARY", "DTSTART", "DTEND", "STATUS", "LOCATION",
                   "RECURRENCE-ID"):
            fields[key.lower().replace("-", "_")] = value.strip()
            params[key.lower().replace("-", "_")] = name[len(key):]
```

y devuélvelos:

```python
        "recurrence_id": fields.get("recurrence_id", ""),
        "recurrence_params": params.get("recurrence_id", ""),
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s server -p 'test_caldav_expand.py' -v`
Expected: PASS. Comprueba que no rompe las pruebas existentes de CalDAV:
`python3 -m unittest discover -s server -p 'test_caldav_upcoming.py' -v`.

- [ ] **Step 5: Commit (requiere permiso)**

```bash
git add server/atlas_caldav.py server/test_caldav_expand.py
git commit -m "feat(caldav): expande recurrencias para recordatorios"
```

---

### Task 3: Configuración y estado de la Vigía

**Files:**
- Create: `server/atlas_vigia.py` (solo config + estado en esta tarea)
- Test: `server/test_atlas_vigia_state.py`

**Interfaces:**
- Produces:
  - `ConfigError`
  - `load_config(path: str) -> dict`
  - `class StateDB(path)` con `seen(key)`, `mark(key)`, `purge(days=30)`, `meta_get(key, default=None)`, `meta_set(key, value)`, `bump_action(date, name)`, `actions(date)`, `close()`.

- [ ] **Step 1: Write the failing tests**

```python
# server/test_atlas_vigia_state.py
import json
import tempfile
import unittest
from pathlib import Path

import atlas_vigia


class ConfigTests(unittest.TestCase):
    def test_defaults_si_no_hay_fichero(self):
        cfg = atlas_vigia.load_config("/no/existe/vigia.json")
        self.assertEqual(cfg["reminders"]["offsets"], [30])
        self.assertEqual(cfg["briefing"]["at"], "07:30")

    def test_rechaza_hora_invalida(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vigia.json"
            path.write_text(json.dumps({"briefing": {"at": "25:99"}}))
            with self.assertRaises(atlas_vigia.ConfigError):
                atlas_vigia.load_config(str(path))


class StateTests(unittest.TestCase):
    def test_dedupe_y_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "vigia.db"))
            self.assertFalse(state.seen("k"))
            state.mark("k")
            self.assertTrue(state.seen("k"))
            state.meta_set("last_backup", {"kind": "backup.ok"})
            self.assertEqual(state.meta_get("last_backup")["kind"], "backup.ok")
            state.close()

    def test_contadores_por_dia(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "vigia.db"))
            state.bump_action("2026-12-03", "ssh")
            state.bump_action("2026-12-03", "ssh")
            state.bump_action("2026-12-03", "sudo")
            self.assertEqual(state.actions("2026-12-03"),
                             {"ssh": 2, "sudo": 1})
            state.close()

    def test_idempotencia_de_eventos(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "vigia.db"))
            self.assertFalse(state.event_seen("evt-1"))
            state.mark_event("evt-1")
            self.assertTrue(state.event_seen("evt-1"))
            state.close()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_state.py' -v`
Expected: FAIL (`No module named 'atlas_vigia'`).

- [ ] **Step 3: Implement config and state**

```python
# server/atlas_vigia.py (primera parte)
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_state.py' -v`
Expected: PASS.

- [ ] **Step 5: Commit (requiere permiso)**

```bash
git add server/atlas_vigia.py server/test_atlas_vigia_state.py
git commit -m "feat(vigia): configuración y estado SQLite"
```

---

### Task 4: Parsers de journal y agrupación

**Files:**
- Modify: `server/atlas_vigia.py` (añadir funciones puras)
- Test: `server/test_atlas_vigia_journal.py`

**Interfaces:**
- Produces:
  - `parse_journal_entry(entry: dict) -> list[dict]` con eventos `{"kind", "payload", "journal_cursor"}`
  - `class WindowGroup(seconds, clock=time.monotonic)` con `add(key, event)` y `flush() -> list[dict]`.

- [ ] **Step 1: Write the failing tests**

```python
# server/test_atlas_vigia_journal.py
import unittest

import atlas_vigia


class SshTests(unittest.TestCase):
    def test_login_aceptado(self):
        events = atlas_vigia.parse_journal_entry({
            "_SYSTEMD_UNIT": "ssh.service", "SYSLOG_IDENTIFIER": "sshd",
            "MESSAGE": "Accepted publickey for adria_admin from 10.0.0.5 "
                       "port 5522 ssh2: ED25519 SHA256:abc",
            "__CURSOR": "c1",
        })
        self.assertEqual(events[0]["kind"], "ssh")
        self.assertEqual(events[0]["payload"]["user"], "adria_admin")
        self.assertEqual(events[0]["payload"]["ip"], "10.0.0.5")
        self.assertEqual(events[0]["journal_cursor"], "c1")


class SudoTests(unittest.TestCase):
    def test_interactivo_y_no_interactivo(self):
        interactive = atlas_vigia.parse_journal_entry({
            "SYSLOG_IDENTIFIER": "sudo",
            "MESSAGE": "adria_admin : TTY=pts/0 ; PWD=/home/adria_admin ; "
                       "USER=root ; COMMAND=/usr/bin/systemctl restart atlas-relay",
        })[0]
        self.assertEqual(interactive["kind"], "sudo")
        self.assertTrue(interactive["payload"]["interactive"])
        self.assertEqual(interactive["payload"]["command"],
                         "/usr/bin/systemctl restart atlas-relay")

        background = atlas_vigia.parse_journal_entry({
            "SYSLOG_IDENTIFIER": "sudo",
            "MESSAGE": "adria_admin : TTY=unknown ; PWD=/opt/atlas/repo ; "
                       "USER=atlas ; COMMAND=/usr/bin/git pull",
        })[0]
        self.assertFalse(background["payload"]["interactive"])


class UnitTests(unittest.TestCase):
    def test_relay_iniciado(self):
        events = atlas_vigia.parse_journal_entry({
            "_SYSTEMD_UNIT": "atlas-relay.service",
            "SYSLOG_IDENTIFIER": "systemd",
            "MESSAGE": "Started ATLAS relay (cerebro HTTP + Telegram, solo stdlib).",
        })
        self.assertEqual(events[0]["kind"], "relay")
        self.assertEqual(events[0]["payload"]["action"], "started")

    def test_watchdog(self):
        events = atlas_vigia.parse_journal_entry({
            "_SYSTEMD_UNIT": "atlas-health.service",
            "SYSLOG_IDENTIFIER": "atlas-healthcheck",
            "MESSAGE": "relay reiniciado",
        })
        self.assertEqual(events[0]["kind"], "watchdog")


class WindowTests(unittest.TestCase):
    def test_agrupa_y_vacia(self):
        now = [0.0]
        group = atlas_vigia.WindowGroup(60, clock=lambda: now[0])
        self.assertTrue(group.add("ip", {"kind": "sudo", "payload": {"ip": "1"}}))
        self.assertFalse(group.add("ip", {"kind": "sudo", "payload": {"ip": "1"}}))
        self.assertFalse(group.add("ip", {"kind": "sudo", "payload": {"ip": "1"}}))
        self.assertEqual(group.flush(), [])
        now[0] = 61.0
        flushed = group.flush()
        self.assertEqual(len(flushed), 1)
        self.assertEqual(flushed[0]["payload"]["count"], 3)
        self.assertTrue(flushed[0]["payload"]["more"])
        self.assertEqual(group.flush(), [])

    def test_si_el_primero_ya_se_envio_solo_cuenta_los_extra(self):
        now = [0.0]
        group = atlas_vigia.WindowGroup(60, clock=lambda: now[0])
        self.assertTrue(group.add("ip", {"kind": "ssh", "payload": {"ip": "1"}},
                                  already_sent=True))
        self.assertFalse(group.add("ip", {"kind": "ssh", "payload": {"ip": "1"}}))
        now[0] = 61.0
        flushed = group.flush()
        self.assertEqual(flushed[0]["payload"]["count"], 1)
        self.assertTrue(flushed[0]["payload"]["more"])
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_journal.py' -v`
Expected: FAIL (`parse_journal_entry` no existe).

- [ ] **Step 3: Implement**

```python
# añadir a server/atlas_vigia.py
import re

_SSH_OK = re.compile(
    r"Accepted \S+ for (?P<user>\S+) from (?P<ip>\S+) port (?P<port>\d+)")
_SSH_FAIL = re.compile(r"Failed \S+ for (?:invalid user )?(?P<user>\S+) from (?P<ip>\S+)")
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
            return [{"kind": "ssh_failed", "journal_cursor": cursor, "payload": {
                "user": failed.group("user"), "ip": failed.group("ip"),
            }}]
        return []
    if ident == "systemd" and unit:
        for prefix, action in (("Started ", "started"), ("Stopped ", "stopped"),
                               ("Failed ", "failed")):
            if message.startswith(prefix):
                if unit == "atlas-relay.service":
                    return [{"kind": "relay", "journal_cursor": cursor,
                             "payload": {"action": action}}]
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
            self.items[key] = {"event": event,
                               "count": 0 if already_sent else 1,
                               "first": self.clock()}
            return True
        bucket = self.items[key]
        bucket["event"] = event
        bucket["count"] += 1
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
                out.append(event)
            del self.items[key]
        return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_journal.py' -v`
Expected: PASS.

- [ ] **Step 5: Commit (requiere permiso)**

```bash
git add server/atlas_vigia.py server/test_atlas_vigia_journal.py
git commit -m "feat(vigia): parsers de journal y agrupación"
```

---

### Task 5: Planificador de recordatorios

**Files:**
- Modify: `server/atlas_vigia.py`
- Test: `server/test_atlas_vigia_reminders.py`

**Interfaces:**
- Consumes: `atlas_caldav.resolve_datetime(value, params, tz)` → `(moment, all_day)`.
- Produces:
  - `quiet_ranges(cfg, tz)` → lista de `(hora_inicio, hora_fin, inicio, fin)` para hoy.
  - `in_quiet(moment, ranges) -> bool`
  - `plan_reminders(events, now, offsets, quiet, seen, late_grace_minutes) -> list[dict]`
  - `format_reminder(event, start, offset) -> str`

- [ ] **Step 1: Write the failing tests**

```python
# server/test_atlas_vigia_reminders.py
import datetime
import unittest
from zoneinfo import ZoneInfo

import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


def event(uid, start, summary="Clase"):
    return {"uid": uid, "summary": summary, "calendar": "Eventos",
            "start": start, "start_params": ";TZID=Europe/Madrid",
            "recurrence_id": "", "status": ""}


class PlannerTests(unittest.TestCase):
    def test_recordatorio_en_ventana(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        items = atlas_vigia.plan_reminders(
            [event("a", "20261103T093000")], now, [30], [], set(), 5)
        self.assertEqual(len(items), 1)
        self.assertIn("En 30 min", atlas_vigia.format_reminder(
            items[0]["event"], items[0]["start"], 30))

    def test_no_repite_ni_avisa_en_silencio(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        quiet = [(datetime.time(8, 0), datetime.time(10, 0))]
        self.assertEqual(atlas_vigia.plan_reminders(
            [event("a", "20261103T093000")], now, [30], quiet, set(), 5), [])
        self.assertEqual(atlas_vigia.plan_reminders(
            [event("a", "20261103T093000")], now, [30], [], {"k"}, 5), [])

    def test_todo_el_dia_no_avisa(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        all_day = event("a", "20261103")
        all_day["start_params"] = ";VALUE=DATE"
        self.assertEqual(atlas_vigia.plan_reminders(
            [all_day], now, [30], [], set(), 5), [])

    def test_evento_tarde_se_avisa_si_queda_tiempo(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        items = atlas_vigia.plan_reminders(
            [event("a", "20261103T091000")], now, [30], [], set(), 5)
        self.assertEqual(len(items), 1)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_reminders.py' -v`
Expected: FAIL (funciones no existen).

- [ ] **Step 3: Implement**

```python
# añadir a server/atlas_vigia.py
import atlas_caldav

_Q = "quiet"


def quiet_ranges(quiet: list[str]) -> list[tuple[datetime.time, datetime.time]]:
    ranges = []
    for value in quiet:
        hour, minute = _parse_hhmm(value)
        ranges.append((datetime.time(hour, minute), None))
    if len(ranges) == 2:
        return [(ranges[0][0], ranges[1][0])]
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
    return (f"reminder:{event.get('calendar','')}:{event.get('uid','')}:"
            f"{event.get('recurrence_id','')}:{start_utc}:{offset}")


def plan_reminders(events, now, offsets, quiet, seen, late_grace_minutes,
                   tz="Europe/Madrid"):
    ranges = quiet_ranges(quiet) if quiet else []
    zone = ZoneInfo(tz)
    local_now = now.astimezone(zone)
    out = []
    for item in events:
        if item.get("status", "").upper() == "CANCELLED":
            continue
        moment, all_day = atlas_caldav.resolve_datetime(
            item.get("start", ""), item.get("start_params", ""),
            tz)
        if all_day or not isinstance(moment, datetime.datetime):
            continue
        start_local = moment.astimezone(zone)
        for offset in offsets:
            due = start_local - datetime.timedelta(minutes=offset)
            if due > local_now:
                continue
            if start_local <= local_now + datetime.timedelta(
                    minutes=late_grace_minutes):
                continue
            key = reminder_key(item, offset, moment.astimezone(
                datetime.timezone.utc).isoformat())
            if key in seen:
                continue
            if in_quiet(due, ranges):
                continue
            out.append({"key": key, "event": item, "offset": offset,
                        "start": start_local, "due": due})
    return out


def format_reminder(item: dict, start: datetime.datetime,
                    offset: int) -> str:
    title = item.get("summary") or "(sin título)"
    calendar = item.get("calendar") or ""
    suffix = f" — {calendar}" if calendar else ""
    return (f"En {offset} min: {title}{suffix}, "
            f"{start.strftime('%H:%M')}.")
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_reminders.py' -v`
Expected: PASS.

- [ ] **Step 5: Commit (requiere permiso)**

```bash
git add server/atlas_vigia.py server/test_atlas_vigia_reminders.py
git commit -m "feat(vigia): planificador de recordatorios"
```

---

### Task 6: Resumen diario

**Files:**
- Modify: `server/atlas_vigia.py`
- Test: `server/test_atlas_vigia_briefing.py`

**Interfaces:**
- Produces:
  - `compose_briefing(events, now, tz, hub, backup, actions) -> str`
  - `hub_snapshot() -> dict` (usa `systemctl is-active` y `thermal.snapshot()`; nunca lanza).

- [ ] **Step 1: Write the failing tests**

```python
# server/test_atlas_vigia_briefing.py
import datetime
import unittest
from zoneinfo import ZoneInfo

import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


class BriefingTests(unittest.TestCase):
    def test_incluye_agenda_salud_y_backup(self):
        now = datetime.datetime(2026, 12, 3, 7, 30, tzinfo=TZ)
        events = [{"uid": "a", "summary": "Dentista", "calendar": "Casa",
                   "start": "20261203T103000",
                   "start_params": ";TZID=Europe/Madrid", "status": ""}]
        text = atlas_vigia.compose_briefing(
            events, now, "Europe/Madrid",
            {"relay": "active", "temperature": 47.5,
             "services": {"nextcloud": "up", "jellyfin": "down"}},
            {"kind": "backup.ok", "at": "2026-12-01T03:00:00+00:00"},
            {"ssh": 2, "sudo": 1})
        self.assertIn("Dentista", text)
        self.assertIn("10:30", text)
        self.assertIn("Relay: activo", text)
        self.assertIn("Servicios: jellyfin down, nextcloud up", text)
        self.assertIn("Backup", text)

    def test_sin_eventos_lo_dice(self):
        now = datetime.datetime(2026, 12, 3, 7, 30, tzinfo=TZ)
        text = atlas_vigia.compose_briefing(
            [], now, "Europe/Madrid", {}, None, {})
        self.assertIn("Sin eventos", text)
        self.assertIn("sin backup registrado", text)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_briefing.py' -v`
Expected: FAIL.

- [ ] **Step 3: Implement**

```python
# añadir a server/atlas_vigia.py
import subprocess
import urllib.error
import urllib.request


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
        moment, all_day = atlas_caldav.resolve_datetime(
            item.get("start", ""), item.get("start_params", ""), tz)
        if all_day:
            if isinstance(moment, datetime.date) and moment == local.date():
                today.append((None, item))
        elif isinstance(moment, datetime.datetime) \
                and moment.astimezone(zone).date() == local.date():
            today.append((moment.astimezone(zone), item))
    if today:
        today.sort(key=lambda pair: (pair[0] is not None,
                                     pair[0] or datetime.datetime.min))
        lines.append("Agenda:")
        for moment, item in today:
            title = item.get("summary") or "(sin título)"
            calendar = item.get("calendar") or ""
            stamp = moment.strftime("%H:%M") if moment else "Todo el día"
            suffix = f" — {calendar}" if calendar else ""
            lines.append(f"- {stamp} · {title}{suffix}")
    else:
        lines.append("Agenda: sin eventos hoy.")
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_briefing.py' -v`
Expected: PASS.

- [ ] **Step 5: Commit (requiere permiso)**

```bash
git add server/atlas_vigia.py server/test_atlas_vigia_briefing.py
git commit -m "feat(vigia): resumen diario"
```

---

### Task 7: Servicio: journal, buzón, planificador y CLI

**Files:**
- Modify: `server/atlas_vigia.py`
- Create: `deploy/server/atlas-vigia.service`
- Create: `deploy/server/vigia.example.json`
- Test: `server/test_atlas_vigia_service.py`

**Interfaces:**
- Produces:
  - `class Backoff(base_seconds)` con `failure() -> int`, `reset()`, `entered`, `recovered`.
  - `class Vigia(cfg, state, notifier, *, client=None, clock=None)` con `run()`, `stop()`, `process_inbox()`, `poll_calendar(now)`, `fire_reminders(now)`, `maybe_briefing(now)`.
  - CLI `--self-test` e `--inject <kind> <json>`.

- [ ] **Step 1: Write the failing tests**

```python
# server/test_atlas_vigia_service.py
import datetime
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send_all(self, text):
        self.sent.append(text)
        return 1


class BackoffTests(unittest.TestCase):
    def test_duplica_hasta_el_tope(self):
        backoff = atlas_vigia.Backoff(600)
        self.assertEqual(backoff.failure(), 600)
        self.assertEqual(backoff.failure(), 1200)
        self.assertEqual(backoff.failure(), 2400)
        self.assertEqual(backoff.failure(), 3600)
        self.assertEqual(backoff.failure(), 3600)
        self.assertTrue(backoff.entered)
        backoff.reset()
        self.assertTrue(backoff.recovered)


class InboxTests(unittest.TestCase):
    def test_procesa_backup_y_actualiza_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            notifier = FakeNotifier()
            cfg = atlas_vigia.load_config("/no/existe")
            inbox = Path(tmp) / "inbox"
            inbox.mkdir()
            (inbox / "e1.json").write_text(json.dumps({
                "kind": "backup.ok", "at": "2026-12-01T03:00:00+00:00",
                "payload": {"stamp": "s", "bytes": 1024, "seconds": 5}}))
            vigia = atlas_vigia.Vigia(cfg, state, notifier, inbox=inbox)
            vigia.process_inbox()
            self.assertIn("Backup completado", notifier.sent[0])
            self.assertEqual(state.meta_get("last_backup")["kind"], "backup.ok")
            self.assertFalse((inbox / "e1.json").exists())
            state.close()


class BriefingOnceTests(unittest.TestCase):
    def test_envia_una_vez_al_dia(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            notifier = FakeNotifier()
            cfg = atlas_vigia.load_config("/no/existe")
            vigia = atlas_vigia.Vigia(
                cfg, state, notifier, tz="Europe/Madrid",
                clock=lambda: datetime.datetime(2026, 12, 3, 7, 31,
                                                tzinfo=TZ))
            vigia.maybe_briefing()
            vigia.maybe_briefing()
            self.assertEqual(len(notifier.sent), 1)
            self.assertIn("resumen del 03/12/2026", notifier.sent[0])
            state.close()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_service.py' -v`
Expected: FAIL (`Backoff`/`Vigia` no existen).

- [ ] **Step 3: Implement the service**

```python
# añadir a server/atlas_vigia.py
import signal
import subprocess
import sys

import atlas_notify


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
        self.clock = clock or (lambda: datetime.datetime.now(timezone.utc))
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
                start=now, end=now + datetime.timedelta(hours=48), expand=True)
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
        if not self.events:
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
                    self.handle_entry(entry)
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
    cfg = load_config(os.environ.get("VIGIA_CONFIG", "/opt/atlas/vigia.json"))
    state = StateDB(os.environ.get(
        "VIGIA_STATE", "/var/lib/atlas-vigia/vigia.db"))
    client = None
    if os.environ.get("CALDAV_USERNAME") and \
            os.environ.get("CALDAV_APP_PASSWORD"):
        import atlas_caldav
        client = atlas_caldav.CalDAVClient(
            os.environ["CALDAV_USERNAME"],
            os.environ["CALDAV_APP_PASSWORD"])
    tz = os.environ.get("RELAY_TIMEZONE", "").strip() or "Europe/Madrid"
    Vigia(cfg, state, notifier, client=client, tz=tz).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

Unidad y configuración de ejemplo:

```ini
# deploy/server/atlas-vigia.service
[Unit]
Description=Atlas Vigía (avisos proactivos)
Documentation=file:/opt/atlas/repo/docs/atlas-hub.md
After=network-online.target
Wants=network-online.target

[Service]
User=atlas
Group=atlas
SupplementaryGroups=systemd-journal
WorkingDirectory=/opt/atlas/repo
ExecStart=/usr/bin/python3 /opt/atlas/repo/server/atlas_vigia.py
Restart=always
RestartSec=5
RuntimeDirectory=atlas-vigia
RuntimeDirectoryMode=0750
StateDirectory=atlas-vigia
StateDirectoryMode=0750
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=true
PrivateTmp=yes
ReadWritePaths=/opt/atlas/repo/temp /var/lib/atlas-vigia /run/atlas-vigia
MemoryMax=128M
TasksMax=32

[Install]
WantedBy=multi-user.target
```

```json
{
  "reminders": {
    "enabled": true,
    "offsets": [30],
    "pollMinutes": 10,
    "quiet": ["23:00", "07:00"],
    "calendars": [],
    "lateGraceMinutes": 5
  },
  "briefing": {"enabled": true, "at": "07:30"},
  "hub": {
    "ssh": {"enabled": true, "coalesceSeconds": 60, "failedBurst": 0},
    "sudo": {"enabled": true, "nonInteractive": "grouped"},
    "backup": {"enabled": true, "notifySkipped": false},
    "relay": {"enabled": true}
  },
  "atlas": {"turnFailures": true, "hefestoUnknown": true, "respectQuiet": true}
}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_service.py' -v`
Expected: PASS. Revisa también que `python3 -m py_compile server/atlas_vigia.py` no da errores.

- [ ] **Step 5: Commit (requiere permiso)**

```bash
git add server/atlas_vigia.py server/test_atlas_vigia_service.py \
  deploy/server/atlas-vigia.service deploy/server/vigia.example.json
git commit -m "feat(vigia): servicio, journal, buzón y planificador"
```

---

### Task 8: Eventos desde el backup

**Files:**
- Modify: `deploy/server/atlas-backup.sh`
- Test: verificación manual con `bash -n` y el CLI `emit`.

**Interfaces:**
- Consumes: `emit <kind>` de `server/atlas_notify.py`, variables `VIGIA_STAMP`, `VIGIA_BYTES`, `VIGIA_SECONDS`, `VIGIA_DEST`, `VIGIA_ERROR`, `VIGIA_REASON`.
- Produces: eventos `backup.ok`, `backup.failed`, `backup.skipped`.

- [ ] **Step 1: Añade el emisor y el trap**

Cerca de `log()`, **sustituye la función `log()` existente** por esta versión
(que además guarda la última línea para el aviso de fallo):

```bash
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NOTIFY="$REPO_ROOT/server/atlas_notify.py"
LAST_LINE=""
EVENT_KIND=""
SKIP_REASON=""
SIZE=0

log() { LAST_LINE="$*"; echo "[atlas-backup $(date +%H:%M:%S)] $*"; }

emit_event() {
  local kind="$1"
  [ -f "$NOTIFY" ] || return 0
  VIGIA_INBOX="${VIGIA_INBOX:-$REPO_ROOT/temp/vigia-inbox}" \
  VIGIA_STAMP="${STAMP:-}" VIGIA_BYTES="${SIZE:-0}" \
  VIGIA_SECONDS="${SECONDS:-0}" VIGIA_DEST="${DEST:-}" \
  VIGIA_ERROR="$LAST_LINE" VIGIA_REASON="${SKIP_REASON:-}" \
  /usr/bin/python3 "$NOTIFY" emit "$kind" >/dev/null 2>&1 || true
}

finish() {
  local code=$?
  [ -n "$EVENT_KIND" ] || {
    if [ "$code" -eq 0 ]; then EVENT_KIND="backup.ok"; else EVENT_KIND="backup.failed"; fi
  }
  emit_event "$EVENT_KIND"
  exit "$code"
}
trap finish EXIT
```

Sustituye las salidas tempranas:

```bash
  log "unidad $LABEL no presente; nada que hacer"
  EVENT_KIND="backup.skipped"; SKIP_REASON="no_card"
  exit 0
...
  log "ERROR: ${#DEVS[@]} unidades con etiqueta $LABEL (${DEVS[*]}); deja solo una"
  EVENT_KIND="backup.skipped"; SKIP_REASON="two_cards"
  exit 1
...
  log "ERROR: $LABEL resuelve al disco interno ($SRC); aborto"
  EVENT_KIND="backup.skipped"; SKIP_REASON="bad_device"
  [ "$OWN_MOUNT" = 1 ] && umount "$MP"
  exit 1
```

Antes de `sync`, calcula el tamaño:

```bash
SIZE=$(du -sb "$DEST" | cut -f1)
log "tamaño del backup: $(du -sh "$DEST" | cut -f1)"
```

- [ ] **Step 2: Verifica sintaxis y emisión**

```bash
bash -n deploy/server/atlas-backup.sh
VIGIA_STAMP=test VIGIA_BYTES=1024 VIGIA_SECONDS=5 VIGIA_DEST=/tmp/x \
  python3 server/atlas_notify.py emit backup.ok
ls temp/vigia-inbox/*.json | tail -1 | xargs cat
```
Expected: JSON con `"kind": "backup.ok"` y `bytes` entero. Borra el fichero de prueba con `rm temp/vigia-inbox/*.json` (es tu propio artefacto).

- [ ] **Step 3: Commit (requiere permiso)**

```bash
git add deploy/server/atlas-backup.sh
git commit -m "feat(backup): publica resultado en el buzón de la Vigía"
```

---

### Task 9: Eventos desde el relay

**Files:**
- Modify: `server/atlas_relay.py` (import, `_emit_vigia`, `_complete`, `_hefesto_finish`, `_delegate`)
- Test: `server/test_atlas_vigia_relay.py`

**Interfaces:**
- Consumes: `atlas_notify.emit_vigia_event`.
- Produces: eventos `atlas.turn_failed` y `atlas.hefesto_unknown` en `temp/vigia-inbox`.

- [ ] **Step 1: Write the failing tests**

```python
# server/test_atlas_vigia_relay.py
import tempfile
import time
import unittest
from unittest import mock

import atlas_relay


def make_brain(data_dir):
    cfg = {
        "token": "", "allowed": set(), "groq_keys": [],
        "groq_model": atlas_relay.DEFAULT_GROQ_MODEL,
        "groq_temperature": 0.7, "timezone": "Europe/Madrid",
        "caldav_user": "", "caldav_password": "",
        "editable": set(), "editable_names": [],
        "host": "127.0.0.1", "port": 8765,
        "data_dir": data_dir, "cors_origin": "",
    }
    return atlas_relay.Brain(cfg)


class RelayEventTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-vigia-relay-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.session = self.brain._active()

    def test_turno_fallido_emite_evento(self):
        job = {"request_id": "req-1", "session_id": self.session["id"],
               "source": "local", "chat_id": None,
               "deadline": time.monotonic() + 60}
        with mock.patch.object(atlas_relay.atlas_notify,
                               "emit_vigia_event") as emit:
            self.brain._complete("req-1", job, "", "http_429")
        emit.assert_called_once()
        self.assertEqual(emit.call_args.args[0], "atlas.turn_failed")

    def test_hefesto_desconocido_emite_evento(self):
        entry = {"invocation_id": "inv-1",
                 "session_id": self.session["id"], "task_id": "tsk-1",
                 "chat_id": None}
        with mock.patch.object(atlas_relay.atlas_notify,
                               "emit_vigia_event") as emit:
            self.brain._hefesto_finish(entry, "unknown", None)
        emit.assert_called_once()
        self.assertEqual(emit.call_args.args[0], "atlas.hefesto_unknown")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_relay.py' -v`
Expected: FAIL (`assert_called_once` falla).

- [ ] **Step 3: Implement**

Añade el import junto a los demás módulos del servidor:

```python
import atlas_notify
```

Añade el helper en `Brain` (por ejemplo, antes de `_complete`):

```python
    def _emit_vigia(self, kind: str, payload: dict) -> None:
        inbox = os.path.join(os.path.dirname(self.cfg["data_dir"]),
                             "vigia-inbox")
        atlas_notify.emit_vigia_event(kind, payload, directory=inbox)
```

En `_complete`, después de `self._remember(...)` y fuera del bloque `with
self.lock`, antes del envío a Telegram:

```python
        if error is not None:
            self._emit_vigia("atlas.turn_failed", {
                "requestId": request_id,
                "channel": job.get("source", "local"),
                "code": error,
            })
```

En `_hefesto_finish`, antes del `with self.lock`:

```python
        if state == "unknown":
            self._emit_vigia("atlas.hefesto_unknown", {
                "taskId": entry.get("task_id", ""),
                "toolId": entry.get("tool_id", "hefesto.echo"),
            })
```

En `_delegate`, al crear la entrada de delegación, añade el tool id:

```python
            self._delegations[invocation_id] = {
                "invocation_id": invocation_id,
                "request_id": job["request_id"],
                "session_id": job["session_id"],
                "task_id": submission["taskId"],
                "tool_id": "hefesto.echo",
                "source": job.get("source", "local"),
                "chat_id": job.get("chat_id"),
            }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest discover -s server -p 'test_atlas_vigia_relay.py' -v`
Expected: PASS. Comprueba que no rompe delegación:
`python3 -m unittest discover -s server -p 'test_hefesto_delegation.py' -v`.

- [ ] **Step 5: Commit (requiere permiso)**

```bash
git add server/atlas_relay.py server/test_atlas_vigia_relay.py
git commit -m "feat(relay): publica fallos y tareas desconocidas a la Vigía"
```

---

### Task 10: Despliegue y documentación

**Files:**
- Create: `scripts/deploy-vigia.sh`
- Modify: `docs/atlas-hub.md`, `docs/relay-api.md`, `docs/implementation-plan.md`

- [ ] **Step 1: Write the deploy script**

```bash
#!/usr/bin/env bash
# Instala atlas-vigia.service en atlas-hub. Ejecuta antes:
#   ./scripts/deploy-relay.sh
# Requiere la contraseña de adria_admin (sudo interactivo).
set -euo pipefail

DEPLOY_HOST="${ATLAS_DEPLOY_HOST:-atlas-hub}"
REMOTE="adria_admin@${DEPLOY_HOST}"
RELAY_REPO="/opt/atlas/repo"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

cd "$REPO_ROOT"
[ -f deploy/server/atlas-vigia.service ] || {
  echo "⚠️  Falta deploy/server/atlas-vigia.service"; exit 1; }

if ! ssh -o BatchMode=yes "$REMOTE" \
    "test -f $RELAY_REPO/server/atlas_vigia.py"; then
  echo "⚠️  El repo desplegado no tiene atlas_vigia.py."
  echo "   Despliega primero: ./scripts/deploy-relay.sh"
  exit 1
fi

echo "→ Copiando unidad a $REMOTE:/tmp..."
scp -q deploy/server/atlas-vigia.service "$REMOTE:/tmp/"

echo "→ Instalando y activando (pedirá la contraseña de adria_admin)..."
ssh -t "$REMOTE" "
  set -e
  sudo install -m 644 -o root -g root /tmp/atlas-vigia.service /etc/systemd/system/
  rm -f /tmp/atlas-vigia.service
  sudo install -d -o atlas -g atlas -m 700 $RELAY_REPO/temp/vigia-inbox
  if [ ! -f /opt/atlas/vigia.json ]; then
    sudo install -m 600 -o atlas -g atlas \
      $RELAY_REPO/deploy/server/vigia.example.json /opt/atlas/vigia.json
  fi
  sudo systemctl daemon-reload
  sudo systemctl enable --now atlas-vigia.service
  sleep 2
  systemctl is-active atlas-vigia.service
  sudo -u atlas /usr/bin/python3 $RELAY_REPO/server/atlas_vigia.py --self-test
  echo '--- estado ---'
  systemctl status atlas-vigia.service --no-pager --lines=8 || true
"

echo "✅ Vigía instalada. Logs: ssh $REMOTE \"journalctl -u atlas-vigia -f\""
```

- [ ] **Step 2: Document**

Añade a `docs/atlas-hub.md` una sección «Atlas Vigía» con: servicio, fichero
`/opt/atlas/vigia.json`, variables reutilizadas, comandos (`systemctl status
atlas-vigia`, `journalctl -u atlas-vigia`), y que no escucha puertos.
Actualiza `docs/relay-api.md` con `VIGIA_INBOX` y la fuente CalDAV Apple.
Añade la fase a `docs/implementation-plan.md`.

- [ ] **Step 3: Verify**

```bash
bash -n scripts/deploy-vigia.sh
git diff --check
```

- [ ] **Step 4: Commit (requiere permiso)**

```bash
git add scripts/deploy-vigia.sh docs/atlas-hub.md docs/relay-api.md \
  docs/implementation-plan.md
git commit -m "docs(vigia): despliegue y manual del servicio"
```

---

### Task 11: Volver al calendario de Apple (operación)

**Files:**
- Create: `deploy/atlas-hub/set-icloud-env.sh`
- Modify: `docs/atlas-hub.md` (§4 y §12), `docs/implementation-plan.md`

- [ ] **Step 1: Write the script**

```bash
#!/usr/bin/env bash
# Apunta el relay al calendario de Apple (iCloud) y valida con UN PROPFIND.
# Ejecutar como root en atlas-hub: sudo bash set-icloud-env.sh
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "ejecuta con sudo" >&2; exit 1; }
ENV=/opt/atlas/repo/.env
[ -f "$ENV" ] || { echo "no existe $ENV" >&2; exit 1; }

read -r -p "Apple ID: " APPLE_ID
read -r -s -p "Contraseña de aplicación de iCloud: " APPLE_PASS
echo
APPLE_ID=$(printf '%s' "$APPLE_ID" | tr -d '\r\n\033')
APPLE_PASS=$(printf '%s' "$APPLE_PASS" | tr -d '\r\n\033')
APPLE_ID=${APPLE_ID#\[200~}; APPLE_ID=${APPLE_ID%\[201~}
APPLE_PASS=${APPLE_PASS#\[200~}; APPLE_PASS=${APPLE_PASS%\[201~}
[ -n "$APPLE_ID" ] && [ -n "$APPLE_PASS" ] || {
  echo "Apple ID o contraseña vacíos" >&2; exit 1; }

echo "== validando credenciales (una sola petición) =="
code=$(curl -s -o /dev/null -w '%{http_code}' \
  -u "${APPLE_ID}:${APPLE_PASS}" -X PROPFIND -H 'Depth: 0' \
  'https://caldav.icloud.com/' || true)
if [ "$code" != "207" ]; then
  echo "ERROR: iCloud respondió HTTP $code (se esperaba 207)." >&2
  echo "No se ha guardado nada." >&2
  exit 1
fi
echo "credenciales OK"

tmp=$(mktemp)
grep -vE '^(CALDAV_URL|CALDAV_USERNAME|CALDAV_APP_PASSWORD|CALDAV_EDIT_CALENDARS)=' \
  "$ENV" > "$tmp" || true
{
  echo "CALDAV_URL=https://caldav.icloud.com"
  echo "CALDAV_USERNAME=${APPLE_ID}"
  echo "CALDAV_APP_PASSWORD=${APPLE_PASS}"
  echo "CALDAV_EDIT_CALENDARS=Exámenes,Eventos,Horario,Deberes"
} >> "$tmp"
install -m 600 -o atlas -g atlas "$tmp" "$ENV"
rm -f "$tmp"

systemctl restart atlas-relay
sleep 3
systemctl is-active atlas-relay
curl -s -m 5 "http://$(hostname -I | awk '{print $1}'):8765/v1/health"
echo
```

- [ ] **Step 2: Document and verify syntax**

```bash
bash -n deploy/atlas-hub/set-icloud-env.sh
git diff --check
```

Documenta en `docs/atlas-hub.md` que la fuente vuelve a ser Apple y que el
script pide la contraseña de aplicación en el hub.

- [ ] **Step 3: Execute (requiere la contraseña y permiso explícito)**

Cuando el usuario tenga la contraseña de aplicación:

```bash
scp deploy/atlas-hub/set-icloud-env.sh atlas-hub:/tmp/
ssh -t atlas-hub 'sudo bash /tmp/set-icloud-env.sh && rm -f /tmp/set-icloud-env.sh'
```

Después, **una sola** comprobación:

```bash
curl -s "http://atlas-hub.local:8765/v1/calendar/calendars" | head -c 400
```

- [ ] **Step 4: Commit (requiere permiso)**

```bash
git add deploy/atlas-hub/set-icloud-env.sh docs/atlas-hub.md docs/implementation-plan.md
git commit -m "feat(caldav): vuelve a leer el calendario de Apple"
```

---

### Task 12: Verificación en vivo (solo con permiso)

**Files:** ninguno; comprobaciones sobre `atlas-hub`.

**Todas las acciones de este bloque tocan el servidor y requieren confirmación
explícita del usuario antes de ejecutarlas.**

- [ ] **Step 1: Self-test**

```bash
ssh -t atlas-hub 'sudo -u atlas /usr/bin/python3 \
  /opt/atlas/repo/server/atlas_vigia.py --self-test'
```
Expected: llega un mensaje «Atlas Vigía: prueba de aviso.» a Telegram.

- [ ] **Step 2: SSH real**

Desde el Mac: `ssh atlas-hub true`.
Expected: un único aviso «SSH: adria_admin desde …» en menos de 15 s. Repite
dos veces seguidas y comprueba que los extra se agrupan.

- [ ] **Step 3: `sudo` interactivo**

```bash
ssh -t atlas-hub 'sudo systemctl is-active atlas-relay'
```
Expected: aviso `sudo: adria_admin → systemctl is-active atlas-relay` (sin
secretos). Para el agrupado no interactivo, ejecuta dos comandos seguidos por
`ssh` sin `-t` y comprueba un único mensaje con contador.

- [ ] **Step 4: Reinicio del relay**

```bash
ssh -t atlas-hub 'sudo systemctl restart atlas-relay && systemctl is-active atlas-relay'
```
Expected: aviso de reinicio y la Vigía sigue activa (`systemctl is-active
atlas-vigia`).

- [ ] **Step 5: Evento de backup inyectado**

```bash
ssh atlas-hub 'sudo -u atlas /usr/bin/python3 \
  /opt/atlas/repo/server/atlas_vigia.py --inject backup.ok \
  "{\"stamp\":\"prueba\",\"bytes\":1048576,\"seconds\":5}"'
```
Expected: aviso «Backup completado: prueba · 1.0 MiB · 5 s.» y el resumen
diario lo refleja.

- [ ] **Step 6: Reinicio de la Vigía sin duplicados**

```bash
ssh -t atlas-hub 'sudo systemctl restart atlas-vigia && sleep 3 && \
  systemctl is-active atlas-vigia'
```
Expected: no se repiten avisos ya enviados; el cursor de journal se conserva.

- [ ] **Step 7: Auditoría al terminar**

En el hub: `systemctl status atlas-vigia --no-pager`, `journalctl -u
atlas-vigia -n 30`, memoria del proceso (<128 MB según `MemoryMax`) y `ss
-ltnp` sin puertos nuevos. En el Mac: sin procesos `atlas_vigia` ni Vite.

- [ ] **Step 8: Calendario Apple (tras Task 11)**

Con la contraseña de aplicación ya aplicada, **una** llamada:

```bash
curl -s 'http://atlas-hub.local:8765/v1/calendar/calendars' | head -c 400
```

Expected: lista de calendarios de Apple. No repetir para no martillear iCloud.

---

## Verification checklist (after all tasks, before deploy)

- [ ] `python3 -m unittest discover -s server -p 'test_atlas_*.py' -v` → PASS.
- [ ] `python3 -m unittest discover -s server -p 'test_caldav_*.py' -v` → PASS.
- [ ] `python3 -m py_compile server/atlas_notify.py server/atlas_vigia.py server/atlas_caldav.py server/atlas_relay.py` → OK.
- [ ] `bash -n deploy/server/atlas-backup.sh scripts/deploy-vigia.sh deploy/atlas-hub/set-icloud-env.sh` → OK.
- [ ] `git diff --check` → limpio.
- [ ] No quedan procesos de prueba vivos (`ps`/`pgrep` de `atlas_vigia` en el Mac: ninguno).
- [ ] Despliegue y operaciones del hub **solo con permiso explícito** del usuario.
