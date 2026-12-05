# Proactividad 2.0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Añadir recordatorios VTODO de Apple, salud del hub, resumen semanal y afinado de avisos a la Vigía.

**Architecture:** El cliente CalDAV gana lectura de VTODO y el proceso `atlas-vigia` gana un planificador de recordatorios, comprobaciones de servicios/recursos, un resumen semanal y formatos nuevos. Todo es stdlib y comparte el estado SQLite existente.

**Tech Stack:** Python 3 stdlib, unittest, SQLite, CalDAV (Apple iCloud), systemd.

**Spec:** `docs/superpowers/specs/2026-12-04-proactividad-2-design.md`

## Global Constraints

- Sin dependencias nuevas; solo stdlib.
- Sin secretos ni títulos de recordatorios en SQLite o logs.
- No tocar archivos ajenos a esta fase; conservar cualquier cambio sin commitear.
- Commits y despliegues solo con permiso explícito del usuario.
- Español en mensajes y documentación.
- Límite de 4000 caracteres por mensaje.
- Silencio 23:00–07:00 solo para recordatorios y `atlas.*`.
- iCloud: un REPORT VTODO por calendario cada 10 min; sin ráfagas.

---

### Task 1: Parseo VTODO en CalDAV

**Files:**
- Modify: `server/atlas_caldav.py` (tras `split_vevents`/`parse_vevent`)
- Test: `server/test_caldav_vtodo.py`

**Interfaces:**
- Produces: `split_vtodos(ical: str) -> list[str]`, `parse_vtodo(block: str) -> dict | None` con `uid`, `summary`, `due`, `due_params`, `start`, `start_params`, `status`, `completed`, `priority`, `recurrence_id`, `recurrence_params`, `rrule`.

- [x] **Step 1: Escribir tests de parseo**

```python
import unittest
from atlas_caldav import parse_vtodo, split_vtodos

VTODO = """BEGIN:VCALENDAR
BEGIN:VTODO
UID:r1
SUMMARY:Llamar al dentista
DUE;TZID=Europe/Madrid:20261205T173000
STATUS:NEEDS-ACTION
PRIORITY:5
END:VTODO
END:VCALENDAR
"""

class VTodoParseTests(unittest.TestCase):
    def test_parsea_campos(self):
        items = split_vtodos(VTODO)
        self.assertEqual(len(items), 1)
        todo = parse_vtodo(items[0])
        self.assertEqual(todo["uid"], "r1")
        self.assertEqual(todo["summary"], "Llamar al dentista")
        self.assertEqual(todo["due"], "20261205T173000")
        self.assertIn("TZID=Europe/Madrid", todo["due_params"])
        self.assertEqual(todo["status"], "NEEDS-ACTION")

    def test_sin_uid_se_ignora(self):
        self.assertIsNone(parse_vtodo("SUMMARY:Sin uid"))

    def test_despliega_lineas_y_lee_rrule(self):
        ical = ("BEGIN:VTODO\nUID:r2\nSUMMARY:Regar\n plants\n"
                "DUE;VALUE=DATE:20261206\nRRULE:FREQ=WEEKLY\nEND:VTODO\n")
        todo = parse_vtodo(split_vtodos(ical)[0])
        self.assertEqual(todo["summary"], "Regarplants")
        self.assertEqual(todo["rrule"], "FREQ=WEEKLY")
```

- [x] **Step 2: Ejecutar y ver fallo**

Run: `cd server && python3 -m unittest test_caldav_vtodo -v`
Expected: FAIL (`split_vtodos` no existe).

- [x] **Step 3: Implementar**

```python
def split_vtodos(ical: str) -> list[str]:
    unfolded = []
    for line in ical.replace("\r\n", "\n").split("\n"):
        if line[:1] in (" ", "\t") and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    blocks, current = [], []
    inside = False
    for line in unfolded:
        if line == "BEGIN:VTODO":
            inside, current = True, []
        elif line == "END:VTODO" and inside:
            blocks.append(current)
            inside = False
        elif inside:
            current.append(line)
    return ["\n".join(block) for block in blocks]


def parse_vtodo(block: str) -> dict | None:
    fields: dict[str, str] = {}
    params: dict[str, str] = {}
    for line in block.split("\n"):
        if ":" not in line:
            continue
        name, _, value = line.partition(":")
        key = name.split(";")[0]
        if key in ("UID", "SUMMARY", "DUE", "DTSTART", "STATUS", "COMPLETED",
                   "PRIORITY", "RECURRENCE-ID", "RRULE"):
            norm = key.lower().replace("-", "_")
            fields[norm] = value.strip()
            params[norm] = name[len(key):]
    if "uid" not in fields:
        return None
    return {
        "uid": fields.get("uid", ""),
        "summary": fields.get("summary", ""),
        "due": fields.get("due", ""),
        "due_params": params.get("due", ""),
        "start": fields.get("dtstart", ""),
        "start_params": params.get("dtstart", ""),
        "status": fields.get("status", ""),
        "completed": fields.get("completed", ""),
        "priority": fields.get("priority", ""),
        "recurrence_id": fields.get("recurrence_id", ""),
        "recurrence_params": params.get("recurrence_id", ""),
        "rrule": fields.get("rrule", ""),
    }
```

- [x] **Step 4: Verificar**

Run: `cd server && python3 -m unittest test_caldav_vtodo -v`
Expected: PASS.

---

### Task 2: Descubrir componentes y leer VTODO

**Files:**
- Modify: `server/atlas_caldav.py` (`__init__`, `discover`, `_todo_report`, `todos`)
- Test: `server/test_caldav_vtodo.py`

**Interfaces:**
- Consumes: `split_vtodos`, `parse_vtodo`.
- Produces: `CalDAVClient.components: dict[str, set[str]]` y `todos(calendars=None, days_back=14, days_ahead=7, deadline_s=10.0) -> list[dict]`.

- [x] **Step 1: Tests de selección y fallback**

```python
import datetime
from unittest import mock
from atlas_caldav import CalDAVClient, CalDAVError


def report(ics):
    return ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
            'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response>'
            f'<d:propstat><d:prop><c:calendar-data>{ics}</c:calendar-data>'
            '</d:prop></d:propstat></d:response></d:multistatus>').encode()


class TodosTests(unittest.TestCase):
    def client(self):
        c = CalDAVClient("u", "p", base_url="http://hub/dav")
        c.home_set = "http://hub/dav/calendars/u/"
        c.calendars = [
            {"id": "/dav/calendars/u/recordatorios/", "name": "Recordatorios"},
            {"id": "/dav/calendars/u/personal/", "name": "Personal"},
        ]
        c.components = {
            "/dav/calendars/u/recordatorios/": {"VTODO"},
            "/dav/calendars/u/personal/": {"VEVENT"},
        }
        return c

    def test_solo_calendarios_vtodo(self):
        c = self.client()
        calls = []
        def fake(url, method, body=None, depth=None, timeout=20, retries=3):
            calls.append(url)
            return report("BEGIN:VTODO\nUID:t1\nSUMMARY:Hoy\n"
                          "DUE:20261205T170000Z\nEND:VTODO\n")
        c._call = fake
        items = c.todos()
        self.assertEqual([t["uid"] for t in items], ["t1"])
        self.assertTrue(all("recordatorios" in url for url in calls))

    def test_fallback_sin_expand(self):
        c = self.client()
        seen = []
        def fake(url, method, body=None, depth=None, timeout=20, retries=3):
            seen.append("expand" in body)
            if "expand" in body:
                raise CalDAVError("400")
            return report("BEGIN:VTODO\nUID:t1\nSUMMARY:Hoy\n"
                          "DUE:20261205T170000Z\nEND:VTODO\n")
        c._call = fake
        self.assertEqual(len(c.todos()), 1)
        self.assertEqual(seen, [True, False])

    def test_sin_componentes_usa_nombre(self):
        c = self.client()
        c.components = {}
        c.calendars = [
            {"id": "/dav/calendars/u/reminders/", "name": "Reminders"},
            {"id": "/dav/calendars/u/personal/", "name": "Personal"},
        ]
        calls = []
        c._call = lambda url, *a, **k: calls.append(url) or report(
            "BEGIN:VTODO\nUID:t1\nDUE:20261205T170000Z\nEND:VTODO\n")
        c.todos()
        self.assertTrue(any("reminders" in url for url in calls))
        self.assertFalse(any("personal" in url for url in calls))
```

- [x] **Step 2: Ver fallo**

Run: `cd server && python3 -m unittest test_caldav_vtodo -v`
Expected: FAIL (`components`/`todos` no existen).

- [x] **Step 3: Implementar**

En `__init__`: `self.components: dict[str, set[str]] = {}`.

En `discover()`:
- añadir `<C:supported-calendar-component-set />` al PROPFIND de colecciones;
- guardar `self.components[href] = set(types)` cuando haya `types`;
- no descartar calendarios solo-VTODO:
```python
if not is_calendar and types and not (types & {"VEVENT", "VTODO"}):
    continue
```

Añadir:
```python
def _todo_report(self, cal_url, start, end, timeout, expand=False):
    data = (f'<C:calendar-data><C:expand start="{start}" end="{end}" />'
            "</C:calendar-data>" if expand else "<C:calendar-data />")
    body = f"""<?xml version="1.0" encoding="utf-8" ?>
    <C:calendar-query xmlns:D="DAV:" xmlns:C="{CALDAV.strip('{}')}">
      <D:prop><D:getetag />{data}</D:prop>
      <C:filter><C:comp-filter name="VCALENDAR">
        <C:comp-filter name="VTODO">
          <C:time-range start="{start}" end="{end}" />
        </C:comp-filter>
      </C:comp-filter></C:filter>
    </C:calendar-query>"""
    listing = self._call(cal_url, "REPORT", body, depth="1",
                         timeout=timeout, retries=1)
    tree = ET.fromstring(listing)
    out = []
    for response in tree.findall(f"{DAV}response"):
        data = response.findtext(f".//{CALDAV}calendar-data")
        if not data:
            continue
        for block in split_vtodos(data):
            parsed = parse_vtodo(block)
            if parsed:
                out.append(parsed)
    return out
```

`todos()`:
```python
def todos(self, calendars=None, days_back=14, days_ahead=7,
          deadline_s=10.0) -> list[dict]:
    if not self.home_set:
        self.discover()
    requested = {str(name).casefold() for name in (calendars or [])}
    if requested:
        targets = [c for c in self.calendars
                   if str(c.get("name", "")).casefold() in requested]
    else:
        targets = [c for c in self.calendars
                   if "VTODO" in self.components.get(c["id"], set())]
        if not targets:
            targets = [c for c in self.calendars if any(
                token in str(c.get("name", "")).casefold()
                for token in ("recordatorios", "reminders"))]
    now = datetime.datetime.now(datetime.timezone.utc)
    start = (now - datetime.timedelta(days=max(1, days_back)))
    end = now + datetime.timedelta(days=max(1, days_ahead))
    start_s = start.strftime("%Y%m%dT%H%M%SZ")
    end_s = end.strftime("%Y%m%dT%H%M%SZ")
    started = time.monotonic()
    out = []
    for calendar in targets:
        remaining = deadline_s - (time.monotonic() - started)
        if remaining <= 1:
            break
        url = _absolute(self.base, calendar["id"])
        try:
            items = self._todo_report(url, start_s, end_s,
                                      timeout=min(10.0, remaining), expand=True)
        except CalDAVError:
            try:
                items = self._todo_report(url, start_s, end_s,
                                          timeout=min(10.0, remaining))
            except CalDAVError:
                continue
        for item in items:
            item["calendar"] = calendar["name"]
            out.append(item)
    out.sort(key=lambda item: item.get("due") or item.get("start") or "")
    return out
```

- [x] **Step 4: Verificar**

Run: `cd server && python3 -m unittest test_caldav_vtodo -v`
Expected: PASS.

---

### Task 3: Configuración y estado nuevos

**Files:**
- Modify: `server/atlas_vigia.py` (`DEFAULTS`, `load_config`)
- Test: `server/test_atlas_vigia_config.py`

- [x] **Step 1: Tests de configuración**

```python
import json
import tempfile
import unittest
from pathlib import Path
import atlas_vigia


class ConfigTests(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v.json"
            path.write_text(json.dumps(data))
            return atlas_vigia.load_config(str(path))

    def test_defaults_nuevos(self):
        cfg = self.load({})
        self.assertTrue(cfg["todos"]["enabled"])
        self.assertEqual(cfg["todos"]["advanceMinutes"], 10)
        self.assertEqual(cfg["hub"]["health"]["intervalMinutes"], 5)
        self.assertEqual(cfg["briefing"]["weekly"]["weekday"], "friday")

    def test_rechaza_hora_semanal(self):
        with self.assertRaises(atlas_vigia.ConfigError):
            self.load({"briefing": {"weekly": {"at": "25:00"}}})

    def test_rechaza_umbral_ram(self):
        with self.assertRaises(atlas_vigia.ConfigError):
            self.load({"hub": {"health": {"ramUsedPct": 150}}})
```

- [x] **Step 2: Ver fallo**

Run: `cd server && python3 -m unittest test_atlas_vigia_config -v`
Expected: FAIL.

- [x] **Step 3: Implementar defaults y validación**

Añadir a `DEFAULTS` las secciones exactas del spec §9 y validar en `load_config`:
- `todos`: `enabled` bool; `calendars` lista de strings; `advanceMinutes` 0..1440; `lateGraceMinutes` 0..120; `overdueDays` 1..365; `maxItems` 1..20; `respectQuiet` bool.
- `briefing.weekly`: `enabled` bool; `weekday` en `WEEKDAYS`; `at` con `_parse_hhmm`.
- `hub.health`: `intervalMinutes` 1..60; `diskFreeGb` > 0; `ramUsedPct` 1..100; `diskChecks`/`ramChecks` 1..10.

- [x] **Step 4: Verificar**

Run: `cd server && python3 -m unittest test_atlas_vigia_config -v`
Expected: PASS.

---

### Task 4: Planificador y formato de recordatorios

**Files:**
- Modify: `server/atlas_vigia.py` (junto a `plan_reminders`)
- Test: `server/test_atlas_vigia_todos.py`

**Interfaces:**
- Produces: `plan_todo_alerts(todos, now, advance, late_grace, quiet, seen, tz="Europe/Madrid")`, `format_todo_alert(todo, due, late)`, `open_todos(todos)`, `todo_summary_lines(todos, now, tz, overdue_days, max_items)`.

- [x] **Step 1: Tests**

```python
import datetime
import unittest
from zoneinfo import ZoneInfo
import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


def todo(uid="t1", due="20261205T173000", summary="Dentista", params=";TZID=Europe/Madrid"):
    return {"uid": uid, "summary": summary, "due": due,
            "due_params": params, "start": "", "start_params": "",
            "status": "", "completed": "", "rrule": "",
            "calendar": "Recordatorios"}


class TodoPlannerTests(unittest.TestCase):
    def test_avisa_diez_minutos_antes(self):
        now = datetime.datetime(2026, 12, 5, 17, 20, tzinfo=TZ)
        items = atlas_vigia.plan_todo_alerts([todo()], now, 10, 10, [], set())
        self.assertEqual(len(items), 1)
        self.assertIn("vence a las 17:30", atlas_vigia.format_todo_alert(
            items[0]["todo"], items[0]["due"], items[0]["late"]))

    def test_no_avisa_todo_el_dia(self):
        now = datetime.datetime(2026, 12, 5, 9, 0, tzinfo=TZ)
        self.assertEqual(atlas_vigia.plan_todo_alerts(
            [todo(due="20261205", params=";VALUE=DATE")],
            now, 10, 10, [], set()), [])

    def test_respeta_silencio(self):
        now = datetime.datetime(2026, 12, 5, 23, 5, tzinfo=TZ)
        self.assertEqual(atlas_vigia.plan_todo_alerts(
            [todo(due="20261205T231000")], now, 10, 10,
            ["23:00", "07:00"], set()), [])

    def test_completado_no_avisa(self):
        item = todo()
        item["status"] = "COMPLETED"
        now = datetime.datetime(2026, 12, 5, 17, 20, tzinfo=TZ)
        self.assertEqual(atlas_vigia.plan_todo_alerts(
            [item], now, 10, 10, [], set()), [])

    def test_resumen_hoy_y_atrasado(self):
        now = datetime.datetime(2026, 12, 5, 10, 0, tzinfo=TZ)
        items = [todo("a", "20261205T170000"), todo("b", "20261204T170000")]
        line = atlas_vigia.todo_summary_lines(
            items, now, "Europe/Madrid", 14, 5)[0]
        self.assertIn("1 para hoy (Dentista)", line)
        self.assertIn("1 atrasado (Dentista)", line)
```

- [x] **Step 2: Ver fallo**

Run: `cd server && python3 -m unittest test_atlas_vigia_todos -v`
Expected: FAIL.

- [x] **Step 3: Implementar**

```python
def open_todos(todos):
    return [item for item in todos or []
            if str(item.get("status", "")).upper()
            not in ("COMPLETED", "CANCELLED")
            and not item.get("completed")]


def _todo_moment(item, tz):
    value = item.get("due") or item.get("start")
    params = item.get("due_params") if item.get("due") else item.get("start_params")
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
        key = f"todo:{item.get('uid', '')}:{moment.astimezone(timezone.utc).isoformat()}:{advance}"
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
```

- [x] **Step 4: Verificar**

Run: `cd server && python3 -m unittest test_atlas_vigia_todos -v`
Expected: PASS.

---

### Task 5: Sondeo, avisos y resumen de recordatorios

**Files:**
- Modify: `server/atlas_vigia.py` (`Vigia.__init__`, `poll_todos`, `fire_todo_alerts`, `run`, `compose_briefing`, `maybe_briefing`)
- Test: `server/test_atlas_vigia_todos.py`

- [x] **Step 1: Tests de integración**

```python
class FakeClient:
    def __init__(self, items):
        self.items = items
        self.calls = []

    def todos(self, **kwargs):
        self.calls.append(kwargs)
        return list(self.items)


class TodoServiceTests(unittest.TestCase):
    def make(self, items, now):
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = atlas_vigia.StateDB(str(Path(tmp.name) / "v.db"))
        self.addCleanup(state.close)
        cfg = atlas_vigia.load_config("/no/existe")
        notifier = FakeNotifier()
        client = FakeClient(items)
        vigia = atlas_vigia.Vigia(
            cfg, state, notifier, client=client, tz="Europe/Madrid",
            clock=lambda: now)
        return vigia, state, notifier, client

    def test_poll_omite_recurrentes_y_avisa_una_vez(self):
        now = datetime.datetime(2026, 12, 5, 17, 20, tzinfo=TZ)
        recurring = todo("r", "20261205T173000")
        recurring["rrule"] = "FREQ=WEEKLY"
        normal = todo("n", "20261205T173000")
        vigia, state, notifier, client = self.make([recurring, normal], now)
        vigia.poll_todos(now)
        self.assertEqual([item["uid"] for item in vigia.todos], ["n"])
        vigia.fire_todo_alerts(now)
        vigia.fire_todo_alerts(now)
        self.assertEqual(len(notifier.sent), 1)
        state.close()

    def test_resumen_incluye_recordatorios(self):
        now = datetime.datetime(2026, 12, 5, 7, 30, tzinfo=TZ)
        vigia, state, notifier, client = self.make([todo()], now)
        vigia.todos = [todo(due="20261205T170000")]
        text = atlas_vigia.compose_briefing(
            [], now, "Europe/Madrid", {"relay": "active"}, None, {},
            todos=vigia.todos)
        self.assertIn("Recordatorios: 1 para hoy (Dentista)", text)
        state.close()
```

- [x] **Step 2: Ver fallo**

Run: `cd server && python3 -m unittest test_atlas_vigia_todos -v`
Expected: FAIL.

- [x] **Step 3: Implementar**

- `__init__`: `self.todos=[]`, `self.todos_at=0.0`, `self.next_todos=0.0`, `self._todo_failures=0`, `self._todo_fail_notified=False`.
- `poll_todos(now=None)`:
  - si no hay cliente o `todos.enabled` → return;
  - `items = client.todos(calendars=..., days_back=overdueDays, days_ahead=7, deadline_s=10)`;
  - separar recurrentes (`rrule`) y enviar una vez `Recordatorios recurrentes: N omitidos (el servidor no los expande).` guardando `todos:rrule_notice`;
  - `self.todos = open_todos(normales)`, `self.todos_at=monotonic()`, resetea fallos;
  - `next_todos = monotonic() + pollMinutes*60`;
  - en error: `_todo_failures += 1`; a los 3, aviso único; `next_todos` al siguiente ciclo.
- `fire_todo_alerts(now)` usa `plan_todo_alerts` con cfg y `state.seen`/`mark`.
- `run`: tras `poll_calendar`, `if monotonic() >= self.next_todos: poll_todos(now)`; luego `fire_todo_alerts(now)`.
- `compose_briefing` acepta `todos=None, health_flags=None`; inserta `todo_summary_lines(...)` después de la agenda.
- `maybe_briefing` pasa `todos=self.todos` y `health_flags` desde `state.meta_get`.

- [x] **Step 4: Verificar**

Run: `cd server && python3 -m unittest test_atlas_vigia_todos -v`
Expected: PASS.

---

### Task 6: Salud del hub y formato `health.service`

**Files:**
- Modify: `server/atlas_notify.py`, `server/atlas_vigia.py` (`hub_snapshot`, `health_check`, `maybe_health`, `run`, `compose_briefing`)
- Test: `server/test_atlas_vigia_health.py`, `server/test_atlas_notify.py`

- [x] **Step 1: Tests**

```python
import datetime
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo
import atlas_notify
import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


class HealthTests(unittest.TestCase):
    def test_formato_servicio(self):
        self.assertEqual(atlas_notify.format_event(
            "health.service", {"name": "nextcloud", "state": "down"}),
            "Servicio caído: nextcloud (no responde).")
        self.assertEqual(atlas_notify.format_event(
            "health.service", {"name": "nextcloud", "state": "up"}),
            "Servicio recuperado: nextcloud.")

    def test_primera_lectura_no_avisa_y_transiciona(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            cfg = atlas_vigia.load_config("/no/existe")
            notifier = FakeNotifier()
            vigia = atlas_vigia.Vigia(cfg, state, notifier)
            with mock.patch.object(atlas_vigia, "_service_probes",
                                   return_value={"nextcloud": "down"}):
                vigia.health_check(datetime.datetime(2026, 12, 5, 12, tzinfo=TZ))
                self.assertEqual(notifier.sent, [])
                vigia.health_check(datetime.datetime(2026, 12, 5, 12, 5, tzinfo=TZ))
                self.assertEqual(len(notifier.sent), 0)
            with mock.patch.object(atlas_vigia, "_service_probes",
                                   return_value={"nextcloud": "up"}):
                vigia.health_check(datetime.datetime(2026, 12, 5, 12, 10, tzinfo=TZ))
            self.assertIn("recuperado", notifier.sent[-1])
            state.close()

    def test_disco_bajo_tras_dos_lecturas(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            cfg = atlas_vigia.load_config("/no/existe")
            vigia = atlas_vigia.Vigia(cfg, state, FakeNotifier())
            resources = {"disk_free_b": 10_000_000_000, "mem_used_pct": 50}
            with mock.patch.object(atlas_vigia.thermal, "resources",
                                   return_value=resources):
                vigia.health_check(datetime.datetime(2026, 12, 5, 12, tzinfo=TZ))
                self.assertFalse(state.meta_get("health:disk_low"))
                vigia.health_check(datetime.datetime(2026, 12, 5, 12, 5, tzinfo=TZ))
            self.assertTrue(state.meta_get("health:disk_low"))
            state.close()
```

- [x] **Step 2: Ver fallo**

Run: `cd server && python3 -m unittest test_atlas_vigia_health -v`
Expected: FAIL.

- [x] **Step 3: Implementar**

- `atlas_notify.format_event`:
```python
if kind == "health.service":
    if data.get("state") == "down":
        return f"Servicio caído: {data.get('name')} (no responde)."
    return f"Servicio recuperado: {data.get('name')}."
```
- `hub_snapshot` importa `thermal` una vez y añade `disk_free_gb`, `ram_used_pct` desde `thermal.resources()`.
- `health_check(now)`:
  - servicios: primera lectura guarda `health:services` sin avisar; transiciones envían `health.service`;
  - disco/RAM: contadores y flags; sin mensajes.
- `maybe_health(now)` con `next_health` y `intervalMinutes`.
- `run` llama `maybe_health(now)`.
- `compose_briefing` sustituye las líneas Relay/Temperatura/Servicios por una línea `Salud:` con relay, temperatura, servicios, disco y RAM; añade `⚠️` si los flags están activos.

- [x] **Step 4: Verificar**

Run: `cd server && python3 -m unittest test_atlas_vigia_health test_atlas_notify -v`
Expected: PASS.

---

### Task 7: Resumen semanal

**Files:**
- Modify: `server/atlas_vigia.py` (`compose_weekly`, `maybe_weekly`, `run`)
- Test: `server/test_atlas_vigia_weekly.py`

- [x] **Step 1: Tests**

```python
import datetime
import unittest
from zoneinfo import ZoneInfo
import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


class WeeklyTests(unittest.TestCase):
    def test_contenido(self):
        now = datetime.datetime(2026, 12, 4, 18, 0, tzinfo=TZ)
        events = [{"uid": "e", "summary": "Cena", "calendar": "Casa",
                   "start": "20261204T200000",
                   "start_params": ";TZID=Europe/Madrid", "status": ""}]
        todos = [{"uid": "t", "summary": "Comprar", "due": "20261206T100000",
                  "due_params": ";TZID=Europe/Madrid", "status": "",
                  "completed": "", "rrule": ""}]
        text = atlas_vigia.compose_weekly(
            events, todos, now, "Europe/Madrid",
            {"relay": "active", "services": {"nextcloud": "up"},
             "disk_free_gb": 45, "ram_used_pct": 62},
            {"kind": "backup.ok", "at": "2026-11-29T02:37:00+00:00",
             "size_text": "251M"},
            {"ssh": 12, "sudo": 4, "relay_restarts": 2}, 63.0)
        self.assertIn("resumen semanal", text)
        self.assertIn("Cena", text)
        self.assertIn("Backup: OK", text)
        self.assertIn("12 ssh", text)
        self.assertIn("temperatura máx. 63", text)

    def test_sin_agenda_lo_dice(self):
        now = datetime.datetime(2026, 12, 4, 18, 0, tzinfo=TZ)
        text = atlas_vigia.compose_weekly(
            None, [], now, "Europe/Madrid", {}, None, {}, None)
        self.assertIn("Agenda: no disponible", text)
```

- [x] **Step 2: Ver fallo**

Run: `cd server && python3 -m unittest test_atlas_vigia_weekly -v`
Expected: FAIL.

- [x] **Step 3: Implementar**

`compose_weekly(events, todos, now, tz, hub, backup, actions, thermal_max, *, last_ok=None, next_backup=None, card_present=None)`:
- cabecera con rango de 7 días;
- agenda agrupada por día (`· vie 04: 20:00 Cena`), `None` → `Agenda: no disponible.`;
- conteo de recordatorios de la semana y atrasados;
- `backup_status_lines` existente;
- salud (servicios al día o lista, disco, RAM, térmica);
- acciones sumadas, omitiendo ceros;
- recorte a 4000.

`maybe_weekly(now)`:
- lee `briefing.weekly`; comprueba día/hora; clave `weekly:<fecha>` en `sent`;
- si faltan eventos o están viejos, llama a `client.upcoming(start=now, end=now+7d, expand=True)` con try/except (`None` si falla);
- si los todos están viejos (>15 min), `poll_todos(now)`;
- suma `state.actions(día)` de los últimos 7 días;
- máximo térmico con `thermal.history(168)` (campos `pkg`/`pch`).

`run` llama `maybe_weekly(now)`.

- [x] **Step 4: Verificar**

Run: `cd server && python3 -m unittest test_atlas_vigia_weekly -v`
Expected: PASS.

---

### Task 8: Afinado, configuración de ejemplo y documentación

**Files:**
- Modify: `deploy/server/vigia.example.json`, `docs/atlas-hub.md`, `docs/implementation-plan.md`, `docs/implementation-plan.md`, `docs/implemented.md`, spec §13/§15.
- Test: suite completa.

- [x] **Step 1: Actualizar ejemplo**

Copiar el bloque del spec §9 (`todos`, `briefing.weekly`, `hub.health`).

- [x] **Step 2: Afinar resumen**

- Orden: agenda → recordatorios → backup → salud → rotación → acciones.
- Omitir "Últimas 24 h" si todos los contadores son 0.
- No imprimir categorías con 0.

- [x] **Step 3: Documentar**

- `docs/atlas-hub.md` §Atlas Vigía: VTODO, salud, semanal, claves de estado y configuración.
- `docs/implementation-plan.md`: marcar Proactividad 2.0.
- `docs/implemented.md`: entrada nueva cuando se autorice el commit.
- Spec: reflejar que la config existente se completa con defaults (no hace falta migrar) y que la limpieza documental ya se hizo.

- [x] **Step 4: Verificación completa**

Run:
```bash
cd server && python3 -m unittest discover -s . -p 'test_*.py'
python3 -m py_compile server/atlas_caldav.py server/atlas_vigia.py \
  server/atlas_notify.py
git diff --check
```
Expected: todo verde; sin dependencias nuevas.

---

## Self-Review

- Cobertura: VTODO (tareas 1–2 y 4–5), salud (6), semanal (7), afinado (8).
- Tipos: `todos()` devuelve dicts con `due`/`due_params`; el planificador usa exactamente esos nombres.
- Sin placeholders: cada tarea incluye tests y código.
- Riesgo: `DUE` con `VALUE=DATE` no genera aviso puntual; queda en el resumen.
