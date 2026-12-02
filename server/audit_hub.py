#!/usr/bin/env python3
"""Auditoría de solo lectura del hub ATLAS desde el Mac.

Comprueba los endpoints del relay, sus contratos de error, el panel web, CORS,
la salud térmica y los recursos, y busca fugas de secretos en las respuestas.
Resuelve el nombre con IPv4 primero: mDNS anuncia `atlas-hub.local` como IPv6
link-local, que no responde (el relay solo escucha IPv4).

Uso:
    python3 server/audit_hub.py [--host atlas-hub.local] [--port 8765]
                                [--timeout 6]

Salida: una línea por comprobación con `[OK]`, `[WARN]` o `[FAIL]`.
Código de salida 0 si no hay ningún FAIL; 1 si lo hay.
"""

from __future__ import annotations

import argparse
import http.client
import json
import re
import socket
import sys
import time
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone

OK, WARN, FAIL = "OK", "WARN", "FAIL"

DEFAULT_HOST = "atlas-hub.local"
DEFAULT_PORT = 8765
SLOW_MS = 2500
MAX_AGE_S = 300

EXPECTED_ACTIVE = (
    "ssh.service",
    "ufw.service",
    "atlas-relay.service",
    "atlas-thermal.service",
    "mbpfan.service",
    "tailscaled.service",
)

TOKEN_RE = re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")
SECRET_MARKERS = ("TELEGRAM_BOT_TOKEN", "MARIADB_PASSWORD", "CALDAV_PASSWORD")


@dataclass
class Result:
    status: str
    name: str
    detail: str = ""


# ---------------------------------------------------------------- resolución


def ipv4_first(infos: list) -> list:
    """Reordena resultados de getaddrinfo con las IPv4 delante."""
    v4 = [info for info in infos if info[0] == socket.AF_INET]
    v6 = [info for info in infos if info[0] == socket.AF_INET6]
    return v4 + v6


def resolve(host: str, port: int) -> list:
    return ipv4_first(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))


# ------------------------------------------------------------------- cliente


class Client:
    """HTTP mínimo que fija el Host original pero conecta a la IPv4 elegida."""

    def __init__(self, host: str, port: int, timeout: float = 6.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        infos = resolve(host, port)
        if not infos:
            raise OSError(f"no se pudo resolver {host}")
        self.address = infos[0][4][0]

    def request(self, method: str, path: str, body: bytes | None = None,
                headers: dict | None = None,
                timeout: float | None = None) -> tuple[int, dict, bytes, float]:
        sent = {"Host": f"{self.host}:{self.port}", "Accept": "application/json"}
        if headers:
            sent.update(headers)
        started = time.monotonic()
        conn = http.client.HTTPConnection(self.address, self.port,
                                          timeout=timeout or self.timeout)
        try:
            conn.request(method, path, body=body, headers=sent)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data, \
                (time.monotonic() - started) * 1000
        finally:
            conn.close()

    def get(self, path: str, headers: dict | None = None,
            timeout: float | None = None):
        return self.request("GET", path, None, headers, timeout)

    def post_json(self, path: str, payload: dict, timeout: float | None = None):
        body = json.dumps(payload).encode()
        return self.request("POST", path, body,
                            {"Content-Type": "application/json"}, timeout)


def parse_json(data: bytes):
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def freshness(value: str | None, now: datetime | None = None) -> float | None:
    """Edad en segundos de un timestamp ISO UTC, o None si no se entiende."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return (now - parsed).total_seconds()


def secret_hits(text: str) -> list[str]:
    hits: list[str] = []
    if TOKEN_RE.search(text):
        hits.append("token de bot")
    for marker in SECRET_MARKERS:
        if marker in text:
            hits.append(marker)
    return hits


# ------------------------------------------------------------- evaluadores


def evaluate_health(payload: dict) -> list[Result]:
    out: list[Result] = []
    if payload.get("ok") is not True:
        return [Result(FAIL, "health", "respuesta sin ok=true")]
    out.append(Result(OK, "health", "ok"))
    telegram = payload.get("telegram")
    if telegram != "enabled":
        out.append(Result(WARN, "health.telegram", f"estado {telegram!r}"))
    llm = payload.get("llm")
    if llm not in ("groq", "stub"):
        out.append(Result(WARN, "health.llm", f"proveedor {llm!r}"))
    elif llm == "stub":
        out.append(Result(WARN, "health.llm", "modo stub (sin claves)"))
    return out


def evaluate_system(payload: dict, now: datetime | None = None) -> list[Result]:
    out: list[Result] = []
    units = {u.get("unit"): u.get("active") for u in payload.get("units") or []}
    for unit in EXPECTED_ACTIVE:
        state = units.get(unit)
        if state == "active":
            out.append(Result(OK, f"unit {unit}", "active"))
        elif state is None:
            out.append(Result(FAIL, f"unit {unit}", "no aparece en el snapshot"))
        else:
            out.append(Result(FAIL, f"unit {unit}", str(state)))

    for service in payload.get("services") or []:
        name = service.get("name", "?")
        if service.get("up"):
            out.append(Result(OK, f"service {name}", "up"))
        else:
            out.append(Result(WARN, f"service {name}", "sin respuesta"))

    res = payload.get("resources") or {}
    mem = res.get("mem_used_pct")
    if isinstance(mem, (int, float)):
        out.append(Result(OK if mem <= 90 else FAIL, "memoria",
                          f"{mem}% usada"))
    disk = res.get("disk_root") or {}
    total, free = disk.get("total"), disk.get("free")
    if isinstance(total, int) and isinstance(free, int) and total > 0:
        pct = 100 * free / total
        status = OK if pct >= 10 else (WARN if pct >= 5 else FAIL)
        out.append(Result(status, "disco",
                          f"{pct:.1f}% libre ({free / 1e9:.1f} GB)"))
    age = freshness(payload.get("generated_at"), now)
    if age is None:
        out.append(Result(WARN, "snapshot", "generated_at ilegible"))
    elif age > MAX_AGE_S:
        out.append(Result(FAIL, "snapshot", f"de {int(age)} s"))
    else:
        out.append(Result(OK, "snapshot", f"de {int(age)} s"))
    return out


def evaluate_thermal(payload: dict) -> list[Result]:
    out: list[Result] = []
    alerts = payload.get("alerts") or {}
    level = alerts.get("level", "sin datos")
    status = {"ok": OK, "warn": WARN, "high": FAIL,
              "critical": FAIL}.get(level, WARN)
    out.append(Result(status, "thermal.level", str(level)))
    if alerts.get("services_stopped"):
        out.append(Result(WARN, "thermal.servicios", "detenidos por temperatura"))
    pkg = (payload.get("cpu") or {}).get("package_c")
    if isinstance(pkg, (int, float)):
        status = OK if pkg < 65 else (WARN if pkg < 75 else FAIL)
        out.append(Result(status, "thermal.cpu", f"{pkg:.1f} °C"))
    rpm = (payload.get("fan") or {}).get("rpm")
    if isinstance(rpm, int):
        out.append(Result(OK if rpm >= 1000 else WARN, "thermal.ventilador",
                          f"{rpm} RPM"))
    return out


def evaluate_history(payload: dict, now: datetime | None = None) -> list[Result]:
    points = payload.get("points") or []
    if not points:
        return [Result(FAIL, "thermal.history", "sin puntos")]
    stamps = [p.get("ts") for p in points if isinstance(p.get("ts"), int)]
    if not stamps:
        return [Result(WARN, "thermal.history", f"{len(points)} puntos sin ts")]
    now_ts = (now or datetime.now(timezone.utc)).timestamp()
    age = now_ts - max(stamps)
    status = OK if age <= 600 else WARN
    return [Result(status, "thermal.history",
                   f"{len(points)} puntos, último hace {int(age)} s")]


def evaluate_hub(payload: dict) -> list[Result]:
    missing = [key for key in ("thermal", "system") if key not in payload]
    if payload.get("ok") is not True or missing:
        return [Result(FAIL, "hub", f"faltan {missing or 'ok=true'}")]
    return [Result(OK, "hub", "thermal + system")]


def evaluate_session(payload: dict) -> list[Result]:
    session = payload.get("session")
    if not isinstance(session, dict):
        return [Result(FAIL, "session", "sin objeto session")]
    state = session.get("state", "?")
    return [Result(OK, "session", f"estado {state}")]


def evaluate_logs(payload: dict) -> list[Result]:
    lines = payload.get("lines")
    total = payload.get("total")
    if not isinstance(lines, list) or not isinstance(total, int):
        return [Result(FAIL, "logs", "forma inesperada")]
    return [Result(OK, "logs", f"{len(lines)} de {total} líneas")]


def evaluate_calendar(payload: dict) -> list[Result]:
    events = payload.get("events")
    if not isinstance(events, list):
        return [Result(FAIL, "calendar", "sin lista de eventos")]
    return [Result(OK, "calendar", f"{len(events)} eventos en 1 día")]


# ------------------------------------------------------------------ auditoría


def endpoint_check(client: Client, name: str, path: str,
                   evaluator=None) -> tuple[list[Result], str]:
    try:
        status, _, data, ms = client.get(path)
    except OSError as exc:
        return [Result(FAIL, name, f"error de red: {exc}")], ""
    text = data.decode("utf-8", "replace")
    if status != 200:
        return [Result(FAIL, name, f"HTTP {status}")], text
    payload = parse_json(data)
    if payload is None:
        return [Result(FAIL, name, "JSON inválido")], text
    out = [Result(OK, name, f"{ms:.0f} ms")]
    if ms > SLOW_MS:
        out.append(Result(WARN, f"{name}.latencia", f"{ms:.0f} ms"))
    if evaluator is not None:
        out.extend(evaluator(payload))
    return out, text


def error_contract(client: Client, name: str, method: str, path: str,
                   body: dict | None, code: int, error: str) -> Result:
    try:
        if method == "GET":
            status, _, data, _ = client.get(path)
        else:
            status, _, data, _ = client.post_json(path, body or {})
    except OSError as exc:
        return Result(FAIL, name, f"error de red: {exc}")
    payload = parse_json(data) or {}
    if status == code and payload.get("error") == error:
        return Result(OK, name, f"{code} {error}")
    return Result(FAIL, name, f"esperaba {code} {error}, "
                              f"vino {status} {payload.get('error')!r}")


def calendar_check(client: Client) -> list[Result]:
    """La agenda recorre CalDAV; se le da más margen que al resto."""
    try:
        status, _, data, ms = client.get("/v1/calendar/upcoming?days=1",
                                         timeout=25)
    except OSError as exc:
        return [Result(FAIL, "calendar", f"error de red: {exc}")]
    payload = parse_json(data) or {}
    if status == 200:
        out = evaluate_calendar(payload)
        if ms > 5000:
            out.append(Result(WARN, "calendar.latencia", f"{ms:.0f} ms"))
        return out
    error = payload.get("error")
    if error == "calendar_not_configured":
        return [Result(WARN, "calendar", "no configurado")]
    if error == "calendar_upstream":
        return [Result(WARN, "calendar", "CalDAV sin respuesta")]
    return [Result(FAIL, "calendar", f"HTTP {status} {error!r}")]


def cors_check(client: Client, origin: str, expected: bool) -> Result:
    try:
        status, headers, _, _ = client.request(
            "OPTIONS", "/v1/health", headers={"Origin": origin,
                                              "Access-Control-Request-Method": "GET"})
    except OSError as exc:
        return Result(FAIL, f"cors {origin}", f"error de red: {exc}")
    allowed = headers.get("Access-Control-Allow-Origin")
    ok = (allowed == origin) if expected else allowed is None
    return Result(OK if ok else FAIL, f"cors {origin}",
                  "permitido" if allowed else "sin cabecera")


def panel_check(client: Client) -> tuple[list[Result], str]:
    try:
        status, headers, data, ms = client.get("/panel/")
    except OSError as exc:
        return [Result(FAIL, "panel", f"error de red: {exc}")], ""
    text = data.decode("utf-8", "replace")
    if status != 200:
        return [Result(FAIL, "panel", f"HTTP {status}")], text
    if "text/html" not in headers.get("Content-Type", ""):
        return [Result(FAIL, "panel", "no es HTML")], text
    out = [Result(OK, "panel", f"index {ms:.0f} ms")]
    assets = re.findall(r'(?:src|href)="([^"]+\.(?:js|css))"', text)
    for asset in assets[:2]:
        path = asset if asset.startswith("/panel") else "/panel/" + asset.lstrip("./")
        try:
            a_status, _, _, a_ms = client.get(path)
        except OSError as exc:
            out.append(Result(FAIL, f"panel {asset}", f"error: {exc}"))
            continue
        out.append(Result(OK if a_status == 200 else FAIL, f"panel {asset}",
                          f"HTTP {a_status} · {a_ms:.0f} ms"))
    return out, text


def run(host: str, port: int, timeout: float) -> list[Result]:
    client = Client(host, port, timeout)
    results: list[Result] = []
    bodies: list[str] = []

    for name, path, evaluator in (
        ("health", "/v1/health", evaluate_health),
        ("system", "/v1/system", evaluate_system),
        ("thermal", "/v1/thermal", evaluate_thermal),
        ("thermal.history", "/v1/thermal/history?hours=24", evaluate_history),
        ("hub", "/v1/hub", evaluate_hub),
        ("session", "/v1/session", evaluate_session),
        ("logs", "/v1/logs?tail=5", evaluate_logs),
    ):
        got, text = endpoint_check(client, name, path, evaluator)
        results.extend(got)
        if text:
            bodies.append(text)

    results.extend(calendar_check(client))

    results.append(error_contract(client, "contract.hours=0", "GET",
                                  "/v1/thermal/history?hours=0", None, 400,
                                  "bad_hours"))
    results.append(error_contract(client, "contract.hours=abc", "GET",
                                  "/v1/thermal/history?hours=abc", None, 400,
                                  "bad_hours"))
    results.append(error_contract(client, "contract.tail=0", "GET",
                                  "/v1/logs?tail=0", None, 400, "bad_tail"))
    results.append(error_contract(client, "contract.not_found", "GET",
                                  "/v1/nope", None, 404, "not_found"))
    results.append(error_contract(client, "contract.kind", "POST",
                                  "/v1/system/asks", {"kind": "audit"}, 400,
                                  "bad_kind"))
    results.append(error_contract(client, "contract.empty", "POST",
                                  "/v1/send", {"content": " "}, 400,
                                  "empty_message"))

    results.append(cors_check(client, "http://localhost:5173", expected=True))
    results.append(cors_check(client, "http://audit.invalid", expected=False))

    got, text = panel_check(client)
    results.extend(got)
    if text:
        bodies.append(text)

    hits = sorted({hit for body in bodies for hit in secret_hits(body)})
    if hits:
        results.append(Result(FAIL, "secretos", ", ".join(hits)))
    else:
        results.append(Result(OK, "secretos", "sin tokens ni marcadores"))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Auditoría del hub Atlas")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--timeout", type=float, default=6.0)
    args = parser.parse_args(argv)

    try:
        results = run(args.host, args.port, args.timeout)
    except OSError as exc:
        print(f"[FAIL] conexión: {exc}")
        return 1

    for res in results:
        line = f"[{res.status:4}] {res.name}"
        if res.detail:
            line += f" — {res.detail}"
        print(line)
    counts = {s: sum(1 for r in results if r.status == s) for s in (OK, WARN, FAIL)}
    print(f"\nresumen: {counts[OK]} OK · {counts[WARN]} WARN · {counts[FAIL]} FAIL")
    return 0 if counts[FAIL] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
