"""Cliente CalDAV mínimo para iCloud (solo stdlib, sin dependencias).

Lee calendarios y eventos próximos. Sin escritura en v1 (llegará con las
tools). Autenticación Basic con Apple ID + contraseña de app.

Flujo: principal → calendar-home-set → colecciones VCALENDAR → REPORT con
filtro de tiempo (+ expansión de recurrencias del lado servidor).
"""

from __future__ import annotations

import base64
import datetime
import os
import time
import urllib.error
import urllib.parse
import zoneinfo
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
import xml.etree.ElementTree as ET

DAV = "{DAV:}"
CALDAV = "{urn:ietf:params:xml:ns:caldav}"

def _absolute(base: str, href: str) -> str:
    """Resuelve hrefs CalDAV. Absolutos, tal cual; los que empiezan por "/"
    son relativos al origen (esquema+host), no a la ruta del base: Nextcloud
    devuelve "/remote.php/dav/..." y CALDAV_URL ya lleva esa ruta."""
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if href.startswith("/"):
        parsed = urllib.parse.urlsplit(base)
        return f"{parsed.scheme}://{parsed.netloc}{href}"
    return base + href


def _is_trashbin(calendar: dict) -> bool:
    """El trashbin de Nextcloud se anuncia como calendario pero no es uno."""
    return str(calendar.get("id", "")).rstrip("/").endswith("/trashbin")


def caldav_base() -> str:
    """Base CalDAV: CALDAV_URL si está definida; iCloud por defecto."""
    return os.environ.get("CALDAV_URL", "").strip() or "https://caldav.icloud.com"


MAX_EVENTS_PER_CALENDAR = 50
# `upcoming` consulta los calendarios en paralelo: sin presupuesto global
# puede tardar minutos (p. ej. el trashbin de Nextcloud) y colgar al cliente.
# Se acota cada petición, el total y cuántos REPORT van a la vez.
UPCOMING_DEADLINE_S = 20.0
FETCH_TIMEOUT_S = 6.0
REPORT_TIMEOUT_S = 10.0
REPORT_WORKERS = 4

USER_AGENT = "AtlasRelay/3"


class CalDAVError(Exception):
    """Fallo contra el servidor CalDAV (mensaje seguro, sin secretos)."""


def _auth_header(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


def _request(url: str, method: str, username: str, password: str,
              body: str | None, depth: str | None = None,
              timeout: int = 20, retries: int = 3) -> bytes:
    data = body.encode("utf-8") if body is not None else None
    last_exc = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", _auth_header(username, password))
        req.add_header("User-Agent", USER_AGENT)
        if data is not None:
            req.add_header("Content-Type", "application/xml; charset=utf-8")
            req.add_header("Content-Length", str(len(data)))
        if depth is not None:
            req.add_header("Depth", depth)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise CalDAVError("credenciales rechazadas") from exc
            if exc.code == 403:
                last_exc = exc
                if attempt + 1 < retries:
                    wait = 5 * (2 ** attempt)
                    time.sleep(wait)
                    continue
                raise CalDAVError("limitado por iCloud, reintentar") from exc
            if exc.code == 404:
                raise CalDAVError("recurso no encontrado") from exc
            raise CalDAVError(f"http_{exc.code}") from exc
        except Exception as exc:
            raise CalDAVError(f"red ({type(exc).__name__})") from exc
    raise CalDAVError("limitado por iCloud, reintentar") from last_exc



def _hrefs(multistatus: bytes) -> list[str]:
    items = []
    try:
        root = ET.fromstring(multistatus)
    except ET.ParseError:
        return items
    for response in root.findall(f"{DAV}response"):
        href = response.findtext(f"{DAV}href")
        if href:
            items.append(href)
    return items


def _prop(xml: bytes, *path: str) -> str | None:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    node = root
    for tag in path:
        node = node.find(f".//{tag}")
        if node is None:
            return None
    return node.text


class CalDAVClient:
    """Conexión autenticada a un servidor CalDAV (iCloud por defecto)."""

    def __init__(self, username: str, password: str,
                 base_url: str | None = None) -> None:
        self.username = username
        self.password = password
        # La base se resuelve al construir: cambiar CALDAV_URL exige reiniciar
        # el cliente (el relay lo hace al reiniciarse).
        self.base = (base_url or caldav_base()).rstrip("/")
        self.well_known = self.base + "/.well-known/caldav"
        self.home_set = ""
        self.calendars: list[dict] = []
        self.components: dict[str, set[str]] = {}

    def _call(self, url: str, method: str, body: str | None = None,
              depth: str | None = None, timeout: float = 20,
              retries: int = 3) -> bytes:
        return _request(url, method, self.username, self.password, body, depth,
                        timeout=timeout, retries=retries)

    def _call_get(self, url: str, timeout: float = 20) -> str:
        """GET de un recurso (evento .ics). Devuelve el texto."""
        req = urllib.request.Request(url, method="GET")
        req.add_header("Authorization", _auth_header(self.username, self.password))
        req.add_header("User-Agent", USER_AGENT)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise CalDAVError(f"http_{exc.code}") from exc
        except Exception as exc:
            raise CalDAVError(f"red ({type(exc).__name__})") from exc

    def _calendar_report(self, cal_url: str, start: str, end: str,
                         timeout: float, expand: bool = False) -> list[dict]:
        """Eventos de un calendario que solapan [start, end] en una petición.

        El servidor filtra por rango y devuelve los cuerpos (calendar-data),
        evitando el PROPFIND + GET por evento, muy lento en Nextcloud.
        `expand=True` pide al servidor expandir recurrencias (RFC 4791): cada
        instancia vuelve como un VEVENT con RECURRENCE-ID.
        """
        data = (f'<C:calendar-data><C:expand start="{start}" end="{end}" />'
                "</C:calendar-data>"
                if expand else "<C:calendar-data />")
        body = f"""<?xml version="1.0" encoding="utf-8" ?>
        <C:calendar-query xmlns:D="DAV:" xmlns:C="{CALDAV.strip('{}')}">
          <D:prop><D:getetag />{data}</D:prop>
          <C:filter><C:comp-filter name="VCALENDAR">
            <C:comp-filter name="VEVENT">
              <C:time-range start="{start}" end="{end}" />
            </C:comp-filter>
          </C:comp-filter></C:filter>
        </C:calendar-query>"""
        listing = self._call(cal_url, "REPORT", body, depth="1",
                             timeout=timeout, retries=1)
        try:
            tree = ET.fromstring(listing)
        except ET.ParseError as exc:
            raise CalDAVError("respuesta REPORT ilegible") from exc
        events: list[dict] = []
        for response in tree.findall(f"{DAV}response"):
            data = response.findtext(f".//{CALDAV}calendar-data")
            if not data:
                continue
            for block in split_vevents(data):
                parsed = parse_vevent(block)
                if parsed:
                    events.append(parsed)
        return events

    def _todo_report(self, cal_url: str, start: str, end: str,
                     timeout: float, expand: bool = False) -> list[dict]:
        data = (f'<C:calendar-data><C:expand start="{start}" end="{end}" />'
                "</C:calendar-data>"
                if expand else "<C:calendar-data />")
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
        try:
            tree = ET.fromstring(listing)
        except ET.ParseError as exc:
            raise CalDAVError("respuesta REPORT ilegible") from exc
        todos: list[dict] = []
        for response in tree.findall(f"{DAV}response"):
            data = response.findtext(f".//{CALDAV}calendar-data")
            if not data:
                continue
            for block in split_vtodos(data):
                parsed = parse_vtodo(block)
                if parsed:
                    todos.append(parsed)
        return todos

    def discover(self) -> list[dict]:
        """Autentica y lista calendarios. Devuelve [{id, name}]."""
        # 1. Principal del usuario actual.
        root = self._call(self.base + "/", "PROPFIND",
                          f"""<?xml version="1.0" encoding="utf-8" ?>
                          <D:propfind xmlns:D="DAV:"><D:prop>
                          <D:current-user-principal /></D:prop></D:propfind>""",
                          depth="0")
        principal = _prop(root, f"{DAV}current-user-principal", f"{DAV}href")
        if not principal:
            raise CalDAVError("sin principal")
        principal_url = _absolute(self.base, principal)
        # 2. Casa de calendarios.
        home_xml = self._call(principal_url, "PROPFIND",
                              f"""<?xml version="1.0" encoding="utf-8" ?>
                              <D:propfind xmlns:D="DAV:"
                              xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop>
                              <C:calendar-home-set /></D:prop></D:propfind>""",
                              depth="0")
        home = _prop(home_xml, f"{CALDAV}calendar-home-set", f"{DAV}href")
        if not home:
            raise CalDAVError("sin calendar-home-set")
        self.home_set = _absolute(self.base, home).rstrip("/") + "/"
        # 3. Colecciones: quedarse con las que son calendarios (VCALENDAR).
        listing = self._call(self.home_set, "PROPFIND",
                             f"""<?xml version="1.0" encoding="utf-8" ?>
                             <D:propfind xmlns:D="DAV:"
                             xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop>
                             <D:displayname /><D:resourcetype />
                             <C:supported-calendar-component-set />
                             </D:prop></D:propfind>""",
                             depth="1")
        calendars = []
        try:
            tree = ET.fromstring(listing)
        except ET.ParseError as exc:
            raise CalDAVError("listado ilegible") from exc
        self.components = {}
        for response in tree.findall(f"{DAV}response"):
            href = response.findtext(f"{DAV}href") or ""
            if href.rstrip("/") == self.home_set.rstrip("/"):
                continue  # la propia casa, no un calendario
            supported = response.find(f".//{CALDAV}supported-calendar-component-set")
            types = set()
            if supported is not None:
                for comp in supported.findall(f"{CALDAV}comp"):
                    if comp.get("name"):
                        types.add(comp.get("name"))
            if types:
                self.components[href] = set(types)
            is_calendar = response.find(f".//{CALDAV}calendar") is not None
            if not is_calendar and types and not (types & {"VEVENT", "VTODO"}):
                continue
            name = response.findtext(f".//{DAV}displayname") or href.strip("/").split("/")[-1]
            # Colecciones de sistema de Apple (scheduling): sin eventos propios.
            if name.strip().casefold() in ("inbox", "outbox", "notification"):
                continue
            calendars.append({"id": href, "name": name})
        self.calendars = calendars
        return calendars

    def upcoming(self, days: int = 7, calendar_id: str | None = None,
                 deadline_s: float = UPCOMING_DEADLINE_S,
                 start: datetime.datetime | None = None,
                 end: datetime.datetime | None = None,
                 expand: bool = False) -> list[dict]:
        """Eventos desde `start` hasta `end` (o desde ahora hasta `days` días).

        Cada calendario se consulta con un REPORT con time-range; si el
        servidor no lo soporta, cae a PROPFIND + GET por evento. Los REPORT se
        lanzan en paralelo (acotado) para no sumar la latencia de todos los
        calendarios. Las recurrencias no se expanden (se devuelve el evento
        base). El presupuesto total (`deadline_s`) acota el recorrido.
        """
        if not self.home_set:
            self.discover()
        if start is None or end is None:
            now = datetime.datetime.now(datetime.timezone.utc)
            start = now
            end = now + datetime.timedelta(days=max(1, min(days, 31)))
        start = start.astimezone(datetime.timezone.utc)
        end = end.astimezone(datetime.timezone.utc)
        if calendar_id is None:
            targets = [c for c in self.calendars if not _is_trashbin(c)]
        else:
            targets = [c for c in self.calendars if c["id"] == calendar_id]
        if not targets:
            return []
        started = time.monotonic()

        def remaining() -> float:
            return deadline_s - (time.monotonic() - started)

        if remaining() <= 1:
            return []
        start_str = start.strftime("%Y%m%dT%H%M%SZ")
        end_str = end.strftime("%Y%m%dT%H%M%SZ")

        def fetch(calendar: dict) -> list[dict]:
            """REPORT con fallback por evento para un calendario."""
            if remaining() <= 1:
                return []
            cal_url = _absolute(self.base, calendar["id"])
            # 1. REPORT con time-range: una petición por calendario. El
            #    PROPFIND + GET por evento multiplica la latencia (Nextcloud).
            try:
                reported = self._calendar_report(
                    cal_url, start_str, end_str,
                    timeout=max(1.0, min(REPORT_TIMEOUT_S, remaining())),
                    expand=expand)
            except CalDAVError:
                reported = None
            if reported is not None:
                for parsed in reported:
                    parsed["calendar"] = calendar["name"]
                return reported
            # 2. Fallback PROPFIND + GET (servidores sin calendar-query).
            prop_body = """<?xml version="1.0" encoding="utf-8" ?>
            <D:propfind xmlns:D="DAV:"><D:prop><D:getetag /></D:prop></D:propfind>"""
            try:
                listing = self._call(
                    cal_url, "PROPFIND", prop_body, depth="1",
                    timeout=max(1.0, min(FETCH_TIMEOUT_S, remaining())),
                    retries=1)
            except CalDAVError:
                return []
            try:
                tree = ET.fromstring(listing)
            except ET.ParseError:
                return []
            ics_hrefs = [r.findtext(f"{DAV}href") or ""
                         for r in tree.findall(f"{DAV}response")
                         if (r.findtext(f"{DAV}href") or "").endswith(".ics")]
            ics_hrefs = ics_hrefs[:MAX_EVENTS_PER_CALENDAR]
            if not ics_hrefs:
                return []

            pool = ThreadPoolExecutor(max_workers=8)
            futures = [
                pool.submit(self._call_get, _absolute(self.base, href),
                            timeout=max(1.0, min(FETCH_TIMEOUT_S, remaining())))
                for href in ics_hrefs
            ]
            results: list[str | None] = []
            try:
                for future in as_completed(futures, timeout=max(0.1, remaining())):
                    try:
                        results.append(future.result())
                    except CalDAVError:
                        results.append(None)
            except TimeoutError:
                pass
            finally:
                # No esperar a los que sigan vivos: su propio timeout los corta.
                pool.shutdown(wait=False, cancel_futures=True)
            events: list[dict] = []
            for ics_data in results:
                if not ics_data:
                    continue
                for block in split_vevents(ics_data):
                    parsed = parse_vevent(block)
                    if parsed:
                        parsed["calendar"] = calendar["name"]
                        events.append(parsed)
            return events

        events: list[dict] = []
        pool = ThreadPoolExecutor(max_workers=min(REPORT_WORKERS, len(targets)))
        futures = [pool.submit(fetch, calendar) for calendar in targets]
        try:
            for future in as_completed(futures, timeout=max(0.1, remaining())):
                try:
                    events.extend(future.result())
                except CalDAVError:
                    continue
        except TimeoutError:
            pass
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        # Filtro final por fecha de inicio dentro del rango (misma semántica
        # de siempre; el REPORT ya acota en el servidor).
        filtered = []
        for e in events:
            start = e.get("start", "")
            if not start:
                continue
            # Normalizar: si es solo fecha (sin T), añadir T000000Z
            if "T" not in start:
                start += "T000000Z"
            if start < start_str[:8] + "T000000Z":
                continue
            if start > end_str:
                continue
            filtered.append(e)
        filtered.sort(key=lambda e: e.get("start") or "")
        return filtered

    def todos(self, calendars: list[str] | None = None,
              days_back: int = 14, days_ahead: int = 7,
              deadline_s: float = 10.0) -> list[dict]:
        """Recordatorios (VTODO) abiertos en el rango pedido.

        Solo consulta calendarios que anuncian VTODO; si el servidor no lo
        anuncia, usa los nombres indicados o los que se llaman
        Recordatorios/Reminders. Un REPORT por calendario, con un reintento
        sin `expand` si el servidor rechaza la expansión.
        """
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
        targets = [c for c in targets if not _is_trashbin(c)]
        now = datetime.datetime.now(datetime.timezone.utc)
        start = now - datetime.timedelta(days=max(1, days_back))
        end = now + datetime.timedelta(days=max(1, days_ahead))
        start_s = start.strftime("%Y%m%dT%H%M%SZ")
        end_s = end.strftime("%Y%m%dT%H%M%SZ")
        started = time.monotonic()
        start_day = start.strftime("%Y%m%d")
        end_day = end.strftime("%Y%m%d")
        out: list[dict] = []
        for calendar in targets:
            remaining = deadline_s - (time.monotonic() - started)
            if remaining <= 1:
                break
            url = _absolute(self.base, calendar["id"])
            try:
                items = self._todo_report(
                    url, start_s, end_s,
                    timeout=min(10.0, remaining), expand=True)
            except CalDAVError:
                try:
                    items = self._todo_report(
                        url, start_s, end_s,
                        timeout=min(10.0, remaining))
                except CalDAVError:
                    continue
            for item in items:
                raw = item.get("due") or item.get("start")
                if not raw or not start_day <= raw[:8] <= end_day:
                    continue
                item["calendar"] = calendar["name"]
                out.append(item)
        out.sort(key=lambda item: item.get("due") or item.get("start") or "")
        return out

    def collection_url(self, calendar_id: str) -> str:
        """URL de la colección (redescubre si el id no está en caché)."""
        matches = [c for c in self.calendars if c["id"] == calendar_id]
        if not matches:
            self.discover()
            matches = [c for c in self.calendars if c["id"] == calendar_id]
        if not matches:
            raise CalDAVError("calendario desconocido")
        return _absolute(self.base, matches[0]["id"]).rstrip("/") + "/"

    def _calendar_url(self, calendar_id: str) -> str:
        return self.collection_url(calendar_id)

    def find_event_url(self, calendar_id: str, uid: str) -> str | None:
        """URL del evento con ese UID (match exacto en cliente)."""
        base = self._calendar_url(calendar_id)
        prop_body = """<?xml version="1.0" encoding="utf-8" ?>
        <D:propfind xmlns:D="DAV:"><D:prop><D:getetag /></D:prop></D:propfind>"""
        try:
            listing = self._call(base, "PROPFIND", prop_body, depth="1")
        except CalDAVError:
            return None
        try:
            root = ET.fromstring(listing)
        except ET.ParseError:
            return None
        for response in root.findall(f"{DAV}response"):
            href = response.findtext(f"{DAV}href") or ""
            if not href.endswith(".ics"):
                continue
            event_url = _absolute(self.base, href)
            try:
                ics_data = self._call_get(event_url)
            except CalDAVError:
                continue
            for block in split_vevents(ics_data):
                parsed = parse_vevent(block)
                if parsed and parsed.get("uid") == uid:
                    return event_url
        return None

    def get_event(self, url: str) -> str:
        req = urllib.request.Request(url, method="GET")
        req.add_header("Authorization", _auth_header(self.username, self.password))
        req.add_header("User-Agent", USER_AGENT)
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                return response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise CalDAVError(f"http_{exc.code}") from exc
        except Exception as exc:
            raise CalDAVError(f"red ({type(exc).__name__})") from exc

    def put_event(self, url: str, ics: str, new: bool = False) -> None:
        data = ics.encode("utf-8")
        req = urllib.request.Request(url, data=data, method="PUT")
        req.add_header("Authorization", _auth_header(self.username, self.password))
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Content-Type", "text/calendar; charset=utf-8")
        req.add_header("Content-Length", str(len(data)))
        if new:
            req.add_header("If-None-Match", "*")
        try:
            with urllib.request.urlopen(req, timeout=20):
                pass
        except urllib.error.HTTPError as exc:
            if exc.code == 412:
                raise CalDAVError("ya existe") from exc
            raise CalDAVError(f"http_{exc.code}") from exc
        except Exception as exc:
            raise CalDAVError(f"red ({type(exc).__name__})") from exc

    def delete_event(self, url: str) -> None:
        req = urllib.request.Request(url, method="DELETE")
        req.add_header("Authorization", _auth_header(self.username, self.password))
        req.add_header("User-Agent", USER_AGENT)
        try:
            with urllib.request.urlopen(req, timeout=20):
                pass
        except urllib.error.HTTPError as exc:
            raise CalDAVError(f"http_{exc.code}") from exc
        except Exception as exc:
            raise CalDAVError(f"red ({type(exc).__name__})") from exc


def parse_icalendar(multistatus: bytes) -> list[dict]:
    """Extrae VEVENTs de una respuesta REPORT (tolerante, solo campos útiles)."""
    try:
        root = ET.fromstring(multistatus)
    except ET.ParseError:
        return []
    events = []
    for response in root.findall(f"{DAV}response"):
        data = response.findtext(f".//{CALDAV}calendar-data")
        if not data:
            continue
        for vevent in split_vevents(data):
            parsed = parse_vevent(vevent)
            if parsed:
                events.append(parsed)
    return events


def parse_icalendar_single(ical: str) -> list[dict]:
    """Extrae VEVENTs de un bloque calendar-data (sin envoltura multistatus)."""
    events = []
    for block in split_vevents(ical):
        parsed = parse_vevent(block)
        if parsed:
            events.append(parsed)
    return events


def split_vevents(ical: str) -> list[str]:
    # Desplegado de líneas (espacio inicial = continuación).
    unfolded = []
    for line in ical.replace("\r\n", "\n").split("\n"):
        if line[:1] in (" ", "\t") and unfolded:
            unfolded[-1] += line[1:]
        else:
            unfolded.append(line)
    blocks, current = [], []
    inside = False
    for line in unfolded:
        if line == "BEGIN:VEVENT":
            inside, current = True, []
        elif line == "END:VEVENT" and inside:
            blocks.append(current)
            inside = False
        elif inside:
            current.append(line)
    return ["\n".join(block) for block in blocks]


def parse_vevent(block: str) -> dict | None:
    fields: dict[str, str] = {}
    params: dict[str, str] = {}
    for line in block.split("\n"):
        if ":" not in line:
            continue
        name, _, value = line.partition(":")
        key = name.split(";")[0]
        if key in ("UID", "SUMMARY", "DTSTART", "DTEND", "STATUS", "LOCATION",
                   "RECURRENCE-ID"):
            fields[key.lower().replace("-", "_")] = value.strip()
            params[key.lower().replace("-", "_")] = name[len(key):]
    if "uid" not in fields:
        return None
    return {
        "uid": fields.get("uid", ""),
        "summary": fields.get("summary", "(sin título)"),
        "start": fields.get("dtstart", ""),
        "start_params": params.get("dtstart", ""),
        "end": fields.get("dtend", ""),
        "end_params": params.get("dtend", ""),
        "status": fields.get("status", ""),
        "location": fields.get("location", ""),
        "recurrence_id": fields.get("recurrence_id", ""),
        "recurrence_params": params.get("recurrence_id", ""),
    }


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


def resolve_datetime(value: str, params: str, target_tz: str):
    """Interpreta un valor DTSTART/DTEND con sus parámetros RFC 5545.

    Devuelve (momento, todo_el_día): un `datetime` aware en `target_tz`, o un
    `date` si el evento es de todo el día (VALUE=DATE). Acepta hora local
    flotante, con TZID o en UTC (sufijo Z).
    """
    if "VALUE=DATE" in params:
        return (datetime.date(int(value[0:4]), int(value[4:6]),
                              int(value[6:8])), True)
    is_utc = value.endswith("Z")
    raw = value[:15]
    if len(raw) == 13:
        raw += "00"
    moment = datetime.datetime.strptime(raw, "%Y%m%dT%H%M%S")
    if "TZID=" in params:
        tz = zoneinfo.ZoneInfo(params.split("TZID=", 1)[1].split(";", 1)[0])
        moment = moment.replace(tzinfo=tz)
    elif is_utc:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    else:
        moment = moment.replace(tzinfo=zoneinfo.ZoneInfo(target_tz))
    return moment.astimezone(zoneinfo.ZoneInfo(target_tz)), False


def _escape(text: str) -> str:
    """Escape TEXT según RFC 5545 (el modelo manda texto libre)."""
    return (text.replace("\\", "\\\\").replace("\n", "\\n")
                 .replace(";", "\\;").replace(",", "\\,"))
def parse_vevent_with_url(calendar_data: str, url: str) -> dict | None:
    """Un VEVENT suelto (GET directo) + su URL para actualizar/borrar."""
    for block in split_vevents(calendar_data):
        parsed = parse_vevent(block)
        if parsed:
            parsed["url"] = url
            return parsed
    return None


def _dt_line(prop: str, value: str, timezone: str) -> str:
    """Línea DTSTART/DTEND desde `YYYY-MM-DD` (todo el día) o `YYYY-MM-DDTHH:MM`
    (se interpreta en `timezone` y se guarda en UTC)."""
    import datetime as dt
    import zoneinfo
    if "T" not in value:
        return f"{prop};VALUE=DATE:{value.replace('-', '')}"
    moment = dt.datetime.strptime(value[:16], "%Y-%m-%dT%H:%M")
    moment = moment.replace(tzinfo=zoneinfo.ZoneInfo(timezone))
    return f"{prop}:" + moment.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def patch_vevent(ics: str, summary: str | None = None, start: str | None = None,
                 end: str | None = None, description: str | None = None,
                 location: str | None = None,
                 timezone: str = "Europe/Madrid") -> str | None:
    """Parche textual de un VEVENT (conserva UID y el resto intacto).
    Devuelve el ics modificado o None si no hay VEVENT."""
    lines = []
    for raw in ics.replace("\r\n", "\n").split("\n"):
        lines.append(raw)
    try:
        begin = next(i for i, line in enumerate(lines) if line == "BEGIN:VEVENT")
        finish = next(i for i, line in enumerate(lines) if line == "END:VEVENT")
    except StopIteration:
        return None
    # Trabaja desplegado dentro del bloque.
    block: list[str] = []
    for line in lines[begin + 1:finish]:
        if line[:1] in (" ", "\t") and block:
            block[-1] += line[1:]
        else:
            block.append(line)
    patched: list[str] = []
    seen = set()
    replacements = {
        "SUMMARY": summary, "DESCRIPTION": description, "LOCATION": location,
    }
    if start:
        replacements["DTSTART"] = _dt_line("DTSTART", start, timezone)
        raw_dtstart = True
    else:
        raw_dtstart = False
    if end:
        replacements["DTEND"] = _dt_line("DTEND", end, timezone)
        raw_dtend = True
    else:
        raw_dtend = False
    for line in block:
        key = line.split(";")[0].split(":")[0]
        if key in ("SUMMARY", "DESCRIPTION", "LOCATION") and replacements.get(key):
            if key in seen:
                continue
            seen.add(key)
            patched.append(f"{key}:{_escape(replacements[key])}")
        elif key == "DTSTART" and raw_dtstart:
            if key in seen:
                continue
            seen.add(key)
            patched.append(replacements["DTSTART"])
        elif key == "DTEND" and raw_dtend:
            if key in seen:
                continue
            seen.add(key)
            patched.append(replacements["DTEND"])
        else:
            patched.append(line)
    return "\r\n".join(lines[:begin + 1] + patched + lines[finish:])


def build_vevent(uid: str, summary: str, start: str, end: str | None = None,
                 description: str = "", location: str = "",
                 timezone: str = "Europe/Madrid") -> str:
    """Construye un VEVENT. `start`/`end`: `YYYY-MM-DD` (todo el día) o
    `YYYY-MM-DDTHH:MM` (se interpreta en `timezone` y se guarda en UTC).
    Si no se indica `end`, se asume una duración de 1 hora."""
    import datetime as dt
    import zoneinfo
    all_day = "T" not in start
    if all_day:
        dtstart = f"DTSTART;VALUE=DATE:{start.replace('-', '')}"
        dtend = ""
        if end:
            dtend = f"\r\nDTEND;VALUE=DATE:{end.replace('-', '')}"
        else:
            # Todo el día sin end: añadir un día
            parts = start.split("-")
            y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
            next_day = dt.date(y, m, d) + dt.timedelta(days=1)
            dtend = f"\r\nDTEND;VALUE=DATE:{next_day.strftime('%Y%m%d')}"
    else:
        zone = zoneinfo.ZoneInfo(timezone)
        start_dt = dt.datetime.strptime(start[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=zone)
        start_utc = start_dt.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dtstart = f"DTSTART:{start_utc}"
        dtend = ""
        if end and "T" in end:
            end_dt = dt.datetime.strptime(end[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=zone)
            dtend = "\r\nDTEND:" + end_dt.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        else:
            # Sin end: asumir 1 hora de duración
            end_dt = start_dt + dt.timedelta(hours=1)
            dtend = "\r\nDTEND:" + end_dt.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Atlas//Atlas//ES",
        "BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}", dtstart + dtend,
        f"SUMMARY:{_escape(summary)}",
    ]
    if description:
        lines.append(f"DESCRIPTION:{_escape(description)}")
    if location:
        lines.append(f"LOCATION:{_escape(location)}")
    lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    # Plegado a 75 octetos por línea (RFC 5545).
    raw = "\r\n".join(lines)
    folded = []
    for line in raw.split("\r\n"):
        encoded = line.encode("utf-8")
        while len(encoded) > 75:
            cut = 75
            while cut > 0 and (encoded[cut] & 0xC0) == 0x80:
                cut -= 1
            folded.append(encoded[:cut].decode("utf-8"))
            encoded = b" " + encoded[cut:]
        folded.append(encoded.decode("utf-8"))
    return "\r\n".join(folded)
