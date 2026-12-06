"""Isolated, authenticated Hefesto v9 journal (echo, read-only, write, apps, keyboard, media, windows, system, terminal, capture and open_url tools) and HTTPS listener."""

from __future__ import annotations

import hashlib
import json
import re
import socket
import sqlite3
import ssl
import threading
import time
import unicodedata
import urllib.parse
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from types import MappingProxyType
MAX_BODY_BYTES = 128 * 1024
LEASE_SECONDS = 15
INVOCATION_SECONDS = 15
CONNECTION_TIMEOUT = 3.0
REQUEST_DEADLINE = 5.0
SWEEP_MIN_INTERVAL_S = 5.0
_ID = re.compile(r"[A-Za-z0-9_-]{1,80}\Z", re.ASCII)
_FINGERPRINT = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_PREFIX = "/v1/hefesto/"
_MEDIA_ACTIONS = ("volume_up", "volume_down", "volume_set", "mute", "brightness_up",
                  "brightness_down", "play_pause", "next", "previous")
_MEDIA_COUNT_ACTIONS = ("volume_up", "volume_down", "brightness_up", "brightness_down")
_WINDOW_ACTIONS = ("list_windows", "move_window", "resize_window", "focus_window")
_WINDOW_PLACES = ("left", "right", "center", "maximize")
_WINDOW_SCREENS = ("main", "secondary", "retina")
_SYSTEM_ACTIONS = ("os", "disk", "uptime", "memory", "cpu", "battery",
                   "network", "volumes", "processes")
_TERMINAL_ROOTS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
_TERMINAL_ALLOWED = frozenset((
    "date", "echo", "hostname", "ps", "pwd", "sleep", "test", "df",
    "true", "false", "uname", "whoami", "id", "groups", "uptime",
    "sw_vers", "vm_stat", "cal", "seq", "bc", "printf", "yes",
))
_MAX_TERMINAL_ARGS = 32
_MAX_TERMINAL_ARG_BYTES = 1024
_MAX_TERMINAL_BYTES = 4096
_CAPTURE_TARGETS = ("screen",)
_WINDOW_KEYS = {
    "list_windows": {"action", "app"},
    "move_window": {"action", "app", "title", "index", "x", "y", "place", "screen"},
    "resize_window": {"action", "app", "title", "index", "width", "height"},
    "focus_window": {"action", "app", "title", "index"},
}
_MAX_WINDOWS = 30
_FIELDS = {
    "register": {"instanceId"},
    "heartbeat": {"instanceId"},
    "control": {"action", "expectedGeneration"},
    "outcome": {"invocationId"},
    "submit": {"submissionId", "requestId", "sessionId", "taskId", "toolId", "arguments"},
    "next": {"instanceId", "generation"},
    "result": {"instanceId", "generation", "invocationId", "output"},
}


def _is_id(value):
    return type(value) is str and _ID.fullmatch(value) is not None


@dataclass(frozen=True)
class Peer:
    role: str
    device_id: str

    def __post_init__(self):
        if type(self.role) is not str or self.role not in ("device", "controller") or not _is_id(self.device_id):
            raise ValueError("invalid_peer")


class _Rejected(Exception):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status


def _error(code):
    return {"protocolVersion": 9, "error": code}


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _constant(_value):
    raise ValueError("invalid_json")


def _decode(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise _Rejected("invalid_json") from None


def load_peers(path):
    """Load a fingerprint -> Peer registry; never disclose configuration contents."""
    try:
        with open(path, "rb") as source:
            value = _decode(source.read())
        if type(value) is not dict:
            raise ValueError
        peers = {}
        for fingerprint, record in value.items():
            if not _FINGERPRINT.fullmatch(fingerprint):
                raise ValueError
            if type(record) is not dict or set(record) != {"role", "deviceId"}:
                raise ValueError
            peers[fingerprint] = Peer(record["role"], record["deviceId"])
        return peers
    except Exception:
        raise ValueError("invalid_peer_registry") from None


def _validate_path(value):
    if type(value) is not str:
        raise _Rejected("invalid_path")
    try:
        if not value.startswith("/") or "\x00" in value or len(value.encode("utf-8")) > 1024:
            raise _Rejected("invalid_path")
    except UnicodeError:
        raise _Rejected("invalid_path") from None


def _validate_terminal(args):
    """Argv directo: sin shell, sin `.`/`..`, raíz permitida y sin elevación."""
    if not set(args) <= {"program", "args"} or set(args) != {"program", "args"}:
        raise _Rejected("bad_argument", 400)
    program, extra = args["program"], args["args"]
    if type(program) is not str or type(extra) is not list:
        raise _Rejected("bad_argument", 400)
    try:
        encoded = program.encode("utf-8")
    except UnicodeError:
        raise _Rejected("bad_argument", 400) from None
    if (not program.startswith("/") or "\x00" in program
            or len(encoded) > 1024 or len(extra) > _MAX_TERMINAL_ARGS):
        raise _Rejected("bad_argument", 400)
    parts = program.split("/")
    if any(part in (".", "..") for part in parts):
        raise _Rejected("bad_argument", 400)
    if not any(program == root or program.startswith(root + "/")
               for root in _TERMINAL_ROOTS):
        raise _Rejected("bad_argument", 400)
    name = program.rsplit("/", 1)[-1]
    if name not in _TERMINAL_ALLOWED:
        raise _Rejected("bad_argument", 400)
    total = len(encoded)
    for value in extra:
        if type(value) is not str:
            raise _Rejected("bad_argument", 400)
        try:
            size = len(value.encode("utf-8"))
        except UnicodeError:
            raise _Rejected("bad_argument", 400) from None
        if size > _MAX_TERMINAL_ARG_BYTES or "\x00" in value:
            raise _Rejected("bad_argument", 400)
        total += size
    if total > _MAX_TERMINAL_BYTES:
        raise _Rejected("bad_argument", 400)


def _text_output(value):
    return type(value) is dict and set(value) == {"text"} and type(value["text"]) is str


def _apps_output(value):
    """Shape of the hefesto.apps LIST result: {"apps": [{name, bundleId, running}]}.

    Sin contenido de usuario: solo identificadores de app acotados; el cuerpo
    completo ya esta limitado por MAX_BODY_BYTES y cada cadena por 256 bytes.
    """
    if type(value) is not dict or set(value) != {"apps"} or type(value["apps"]) is not list:
        return False
    for app in value["apps"]:
        if type(app) is not dict or set(app) != {"name", "bundleId", "running"}:
            return False
        if type(app["running"]) is not bool:
            return False
        for key in ("name", "bundleId"):
            if type(app[key]) is not str:
                return False
            try:
                if len(app[key].encode("utf-8")) > 256:
                    return False
            except UnicodeError:
                return False
    return True


def _windows_output(value):
    """Shape of the hefesto.windows LIST result: {"windows": [{app, title, ...}]}.

    Como maximo `_MAX_WINDOWS` ventanas estandar, con claves exactas y tipos
    estrictos (bool no vale como int): cadenas de app/titulo acotadas a 256
    bytes UTF-8 y geometria dentro de los rangos del wire.
    """
    if type(value) is not dict or set(value) != {"windows"} or type(value["windows"]) is not list:
        return False
    if len(value["windows"]) > _MAX_WINDOWS:
        return False
    for window in value["windows"]:
        if type(window) is not dict or set(window) != {
                "app", "title", "x", "y", "width", "height", "focused", "minimized"}:
            return False
        if type(window["focused"]) is not bool or type(window["minimized"]) is not bool:
            return False
        for key in ("app", "title"):
            if type(window[key]) is not str:
                return False
            try:
                if len(window[key].encode("utf-8")) > 256:
                    return False
            except UnicodeError:
                return False
        for key in ("x", "y"):
            if type(window[key]) is not int or not -20000 <= window[key] <= 20000:
                return False
        for key in ("width", "height"):
            if type(window[key]) is not int or not 100 <= window[key] <= 10000:
                return False
    return True


def _validate(method, path, raw):
    if type(raw) is not bytes:
        raise _Rejected("invalid_body")
    if len(raw) > MAX_BODY_BYTES:
        raise _Rejected("body_too_large", 413)
    if type(path) is not str or not path.startswith(_PREFIX):
        raise _Rejected("not_found", 404)
    operation = path[len(_PREFIX):]
    if operation not in _FIELDS and operation != "status":
        raise _Rejected("not_found", 404)
    if method != ("GET" if operation == "status" else "POST"):
        raise _Rejected("method_not_allowed", 405)
    if operation == "status":
        if raw:
            raise _Rejected("invalid_body")
        return operation, {}
    body = _decode(raw)
    if type(body) is not dict or set(body) != _FIELDS[operation] | {"protocolVersion"}:
        raise _Rejected("invalid_fields")
    if type(body["protocolVersion"]) is not int or body["protocolVersion"] != 9:
        raise _Rejected("invalid_version")
    for key in ("instanceId", "submissionId", "requestId", "sessionId", "taskId", "invocationId"):
        if key in body and not _is_id(body[key]):
            raise _Rejected("invalid_id")
    for key in ("generation", "expectedGeneration"):
        if key in body and (type(body[key]) is not int or not 0 <= body[key] <= 2**63 - 1):
            raise _Rejected("invalid_generation")
    if operation == "control" and (type(body["action"]) is not str or body["action"] not in ("resume", "abort")):
        raise _Rejected("invalid_action")
    if operation == "submit" and body["toolId"] not in (
            "hefesto.echo", "hefesto.list_dir", "hefesto.read_file",
            "hefesto.write_file", "hefesto.rename", "hefesto.file_info", "hefesto.apps",
            "hefesto.keyboard", "hefesto.media", "hefesto.windows", "hefesto.system",
            "hefesto.terminal", "hefesto.capture", "hefesto.open_url"):
        raise _Rejected("unsupported_tool")
    if operation == "submit":
        args = body["arguments"]
        if type(args) is not dict:
            raise _Rejected("invalid_fields")
        if body["toolId"] == "hefesto.echo":
            if set(args) != {"text"} or type(args["text"]) is not str:
                raise _Rejected("invalid_text")
            try:
                if len(args["text"].encode("utf-8")) > 256:
                    raise _Rejected("invalid_text")
            except UnicodeError:
                raise _Rejected("invalid_text") from None
        elif body["toolId"] == "hefesto.write_file":
            if set(args) != {"path", "content", "expectedHash"}:
                raise _Rejected("invalid_fields")
            _validate_path(args["path"])
            if type(args["content"]) is not str:
                raise _Rejected("invalid_text")
            try:
                if "\x00" in args["content"] or len(args["content"].encode("utf-8")) > 16 * 1024:
                    raise _Rejected("invalid_text")
            except UnicodeError:
                raise _Rejected("invalid_text") from None
            expected = args["expectedHash"]
            if expected is not None and (type(expected) is not str
                                         or len(expected) != 64
                                         or any(c not in "0123456789abcdef" for c in expected)):
                raise _Rejected("invalid_hash")
        elif body["toolId"] == "hefesto.rename":
            if set(args) != {"from", "to"}:
                raise _Rejected("invalid_fields")
            _validate_path(args["from"])
            _validate_path(args["to"])
        elif body["toolId"] == "hefesto.apps":
            # Set de claves cerrado: una clave extra (en particular "content")
            # se colaria por el encauzamiento de `_contents` del submit y filtraria
            # el cuerpo al persistir contentBytes/contentSha256. Apps nunca lleva
            # contenido de usuario.
            if not set(args) <= {"action", "name", "bundleId", "query"}:
                raise _Rejected("bad_argument", 400)
            action = args.get("action")
            if action not in ("open", "close", "list"):
                raise _Rejected("bad_action", 400)
            for key in ("name", "bundleId", "query"):
                if key in args and (type(args[key]) is not str or len(args[key]) > 256):
                    raise _Rejected("bad_argument", 400)
            if action in ("open", "close") and not (args.get("name") or args.get("bundleId")):
                raise _Rejected("missing_target", 400)
        elif body["toolId"] == "hefesto.keyboard":
            if not set(args) <= {"action", "text", "combo"}:
                raise _Rejected("bad_argument", 400)
            action = args.get("action")
            if action not in ("type", "combo"):
                raise _Rejected("bad_action", 400)
            if action == "type":
                text = args.get("text")
                if type(text) is not str or not text:
                    raise _Rejected("missing_text", 400)
                try:
                    if (len(text.encode("utf-8")) > 4096
                            or any(unicodedata.category(c) == "Cc" for c in text)):
                        raise _Rejected("invalid_text", 400)
                except UnicodeError:
                    raise _Rejected("invalid_text", 400) from None
            else:
                combo = args.get("combo")
                if type(combo) is not str or not combo:
                    raise _Rejected("missing_combo", 400)
                try:
                    if len(combo.encode("utf-8")) > 64:
                        raise _Rejected("invalid_combo", 400)
                except UnicodeError:
                    raise _Rejected("invalid_combo", 400) from None
        elif body["toolId"] == "hefesto.media":
            if not set(args) <= {"action", "count", "level"}:
                raise _Rejected("bad_argument", 400)
            action = args.get("action")
            if action not in _MEDIA_ACTIONS:
                raise _Rejected("bad_action", 400)
            if "count" in args:
                count = args["count"]
                if type(count) is not int or not 1 <= count <= 10:
                    raise _Rejected("bad_count", 400)
                if action not in _MEDIA_COUNT_ACTIONS:
                    raise _Rejected("bad_count", 400)
            if "level" in args:
                level = args["level"]
                if type(level) is not int or not 0 <= level <= 100:
                    raise _Rejected("bad_level", 400)
                if action != "volume_set":
                    raise _Rejected("bad_level", 400)
            elif action == "volume_set":
                raise _Rejected("bad_level", 400)
        elif body["toolId"] == "hefesto.windows":
            action = args.get("action")
            if action not in _WINDOW_ACTIONS:
                raise _Rejected("bad_action", 400)
            if not set(args) <= _WINDOW_KEYS[action]:
                raise _Rejected("bad_argument", 400)
            if action != "list_windows":
                app = args.get("app")
                if type(app) is not str or not app.strip() or len(app) > 256:
                    raise _Rejected("bad_argument", 400)
            if "title" in args and (type(args["title"]) is not str or len(args["title"]) > 256):
                raise _Rejected("bad_argument", 400)
            if "index" in args and (type(args["index"]) is not int or not 1 <= args["index"] <= 99):
                raise _Rejected("bad_argument", 400)
            for key in ("x", "y"):
                if key in args and (type(args[key]) is not int or not -20000 <= args[key] <= 20000):
                    raise _Rejected("bad_argument", 400)
            for key in ("width", "height"):
                if key in args and (type(args[key]) is not int or not 100 <= args[key] <= 10000):
                    raise _Rejected("bad_argument", 400)
            if "place" in args and args["place"] not in _WINDOW_PLACES:
                raise _Rejected("bad_argument", 400)
            if "screen" in args:
                if args["screen"] not in _WINDOW_SCREENS:
                    raise _Rejected("bad_argument", 400)
                if "x" in args or "y" in args:
                    raise _Rejected("bad_argument", 400)
            if (action == "move_window" and "place" not in args
                    and "screen" not in args
                    and ("x" not in args or "y" not in args)):
                raise _Rejected("bad_argument", 400)
        elif body["toolId"] == "hefesto.system":
            action = args.get("action")
            if action not in _SYSTEM_ACTIONS:
                raise _Rejected("bad_action", 400)
            if set(args) != {"action"}:
                raise _Rejected("bad_argument", 400)
        elif body["toolId"] == "hefesto.terminal":
            _validate_terminal(args)
        elif body["toolId"] == "hefesto.capture":
            target = args.get("target")
            if target not in _CAPTURE_TARGETS:
                raise _Rejected("bad_action", 400)
            if set(args) != {"target"}:
                raise _Rejected("bad_argument", 400)
        elif body["toolId"] == "hefesto.open_url":
            if set(args) != {"url"} or type(args["url"]) is not str:
                raise _Rejected("bad_argument", 400)
            try:
                encoded = args["url"].encode("utf-8")
            except UnicodeError:
                raise _Rejected("bad_url", 400) from None
            if len(encoded) > 2048:
                raise _Rejected("bad_url", 400)
            parsed = urllib.parse.urlsplit(args["url"])
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise _Rejected("bad_url", 400)
        else:
            if set(args) != {"path"}:
                raise _Rejected("invalid_fields")
            _validate_path(args["path"])
    if "output" in body:
        value = body["output"]
        if type(value) is dict and set(value) == {"text"} and type(value["text"]) is str:
            try:
                if len(value["text"].encode("utf-8")) > 64 * 1024:
                    raise _Rejected("invalid_text")
            except UnicodeError:
                raise _Rejected("invalid_text") from None
        elif (type(value) is dict and set(value) == {"exists", "size", "sha256"}
              and type(value["exists"]) is bool):
            size, digest = value["size"], value["sha256"]
            ok_size = (size is None) if not value["exists"] else (
                type(size) is int and 0 <= size <= 2**63 - 1)
            ok_hash = (digest is None) if not value["exists"] else (
                type(digest) is str and len(digest) == 64
                and all(c in "0123456789abcdef" for c in digest))
            if not ok_size or not ok_hash:
                raise _Rejected("invalid_output")
        elif _apps_output(value):
            pass
        elif _windows_output(value):
            pass
        else:
            raise _Rejected("invalid_output")
    return operation, body


_SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    device_id TEXT PRIMARY KEY,
    instance_id TEXT,
    generation INTEGER NOT NULL DEFAULT 0,
    suspended INTEGER NOT NULL DEFAULT 1,
    lease_mono REAL
);
CREATE TABLE IF NOT EXISTS used_instances (
    device_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    PRIMARY KEY (device_id, instance_id)
);
CREATE TABLE IF NOT EXISTS invocations (
    invocation_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    submission_id TEXT NOT NULL,
    submission TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    text TEXT NOT NULL,
    expires_ms INTEGER NOT NULL,
    deadline_mono REAL NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending','dispatched','succeeded','cancelled','expired','unknown')),
    output_text TEXT,
    UNIQUE (device_id, submission_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_invocation
    ON invocations(device_id) WHERE state IN ('pending', 'dispatched');
"""


class Journal:
    """One caller-owned journal per database; all operations are serialized."""

    def __init__(self, path, *, monotonic=time.monotonic, wall_time=time.time):
        self._lock = threading.RLock()
        self._last_sweep = float("-inf")  # el primer dispatch siempre barre
        self._monotonic = monotonic
        self._wall_time = wall_time
        self._contents = {}
        self._db = None
        try:
            self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.executescript(_SCHEMA)
            self._db.execute("BEGIN IMMEDIATE")
            # Una invocacion con efecto pendiente no se entregó y su contenido
            # ya no existe (solo vivía en memoria): queda `unknown`, nunca se
            # reenvía. `hefesto.apps` (open/close) también es un efecto: aunque
            # sus argumentos si persisten, no se reejecuta tras un reinicio.
            # `hefesto.windows` incluye `list_windows`: por precaución, toda
            # invocación en vuelo queda `unknown` y no se reentrega.
            side_effects = ("hefesto.write_file", "hefesto.apps", "hefesto.keyboard",
                            "hefesto.media", "hefesto.windows", "hefesto.system",
                            "hefesto.terminal", "hefesto.capture", "hefesto.open_url")
            pending_effects = [
                row["invocation_id"]
                for row in self._db.execute(
                    "SELECT invocation_id, submission FROM invocations WHERE state='pending'").fetchall()
                if json.loads(row["submission"])["toolId"] in side_effects
            ]
            self._db.executemany("UPDATE invocations SET state='unknown' WHERE invocation_id=?",
                                 [(invocation_id,) for invocation_id in pending_effects])
            self._db.execute("UPDATE invocations SET state='cancelled' WHERE state='pending'")
            self._db.execute("UPDATE invocations SET state='unknown' WHERE state='dispatched'")
            self._db.execute("""UPDATE devices SET generation=generation + (instance_id IS NOT NULL),
                             instance_id=NULL, lease_mono=NULL, suspended=1""")
            self._db.execute("COMMIT")
        except Exception:
            self.close()
            raise ValueError("journal_unavailable") from None

    def close(self):
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def dispatch(self, peer: Peer, method: str, path: str, body: bytes = b"") -> tuple[int, dict]:
        """Return (HTTP status, JSON object). The caller authenticates Peer via TLS."""
        if type(peer) is not Peer:
            return 403, _error("unauthorized_peer")
        with self._lock:
            if self._db is None:
                return 503, _error("journal_unavailable")
            try:
                self._db.execute("BEGIN IMMEDIATE")
                now, wall = self._monotonic(), self._wall_time()
                if now - self._last_sweep >= SWEEP_MIN_INTERVAL_S:
                    self._sweep(now, wall)
                    self._last_sweep = now
                try:
                    operation, data = _validate(method, path, body)
                    if ((operation in ("register", "heartbeat", "next", "result") and peer.role != "device")
                            or (operation in ("submit", "outcome") and peer.role != "controller")):
                        raise _Rejected("forbidden", 403)
                    self._db.execute("INSERT OR IGNORE INTO devices(device_id) VALUES (?)", (peer.device_id,))
                    response = self._operate(peer, operation, data, now, wall)
                    result = (200, response)
                except _Rejected as exc:
                    result = (exc.status, _error(exc.code))
                self._db.execute("COMMIT")
                return result
            except Exception:
                if self._db.in_transaction:
                    self._db.rollback()
                return 503, _error("journal_unavailable")

    def _cancel_active(self, device_id):
        ids = [row["invocation_id"] for row in self._db.execute(
            "SELECT invocation_id FROM invocations WHERE device_id=? AND state IN ('pending','dispatched')",
            (device_id,)).fetchall()]
        self._db.execute("""UPDATE invocations SET state=CASE state
                         WHEN 'pending' THEN 'cancelled' ELSE 'unknown' END
                         WHERE device_id=? AND state IN ('pending','dispatched')""", (device_id,))
        for invocation_id in ids:
            self._contents.pop(invocation_id, None)

    def _sweep(self, now, wall):
        for device in self._db.execute(
                "SELECT device_id FROM devices WHERE instance_id IS NOT NULL AND lease_mono<=?", (now,)).fetchall():
            self._cancel_active(device["device_id"])
            self._db.execute("""UPDATE devices SET instance_id=NULL, lease_mono=NULL,
                             generation=generation+1, suspended=1 WHERE device_id=?""", (device["device_id"],))
        expired = [row["invocation_id"] for row in self._db.execute(
            "SELECT invocation_id FROM invocations WHERE state IN ('pending','dispatched') "
            "AND (deadline_mono<=? OR expires_ms<=?)", (now, wall * 1000)).fetchall()]
        self._db.execute("""UPDATE invocations SET state=CASE state
                         WHEN 'pending' THEN 'expired' ELSE 'unknown' END
                         WHERE state IN ('pending','dispatched') AND (deadline_mono<=? OR expires_ms<=?)""",
                         (now, wall * 1000))
        for invocation_id in expired:
            self._contents.pop(invocation_id, None)

    def _device(self, device_id):
        return self._db.execute("SELECT * FROM devices WHERE device_id=?", (device_id,)).fetchone()

    def _active(self, device_id):
        return self._db.execute("SELECT * FROM invocations WHERE device_id=? AND state IN ('pending','dispatched')",
                                (device_id,)).fetchone()

    def _status(self, device_id):
        device, active = self._device(device_id), self._active(device_id)
        return {"protocolVersion": 9, "deviceId": device_id, "instanceId": device["instance_id"],
                "generation": device["generation"], "suspended": bool(device["suspended"]),
                "online": device["instance_id"] is not None,
                "activeInvocationId": active["invocation_id"] if active else None}

    @staticmethod
    def _ack(invocation):
        return {"protocolVersion": 9, "invocationId": invocation["invocation_id"], "state": invocation["state"]}

    @staticmethod
    def _live(device, instance=None, generation=None, *, ready=False):
        if device["instance_id"] is None:
            raise _Rejected("device_offline", 409)
        if instance is not None and instance != device["instance_id"]:
            raise _Rejected("instance_mismatch", 409)
        if generation is not None and generation != device["generation"]:
            raise _Rejected("stale_generation", 409)
        if ready and device["suspended"]:
            raise _Rejected("device_suspended", 409)

    def _operate(self, peer, operation, data, now, wall):
        device_id = peer.device_id
        device = self._device(device_id)
        if operation == "status":
            return self._status(device_id)
        if operation == "register":
            instance = data["instanceId"]
            if device["instance_id"] == instance:
                # Only heartbeat renews a live registration's lease.
                return self._status(device_id)
            if device["instance_id"] is not None:
                raise _Rejected("instance_conflict", 409)
            if self._db.execute("SELECT 1 FROM used_instances WHERE device_id=? AND instance_id=?",
                                (device_id, instance)).fetchone():
                raise _Rejected("instance_invalidated", 409)
            self._db.execute("INSERT INTO used_instances VALUES (?,?)", (device_id, instance))
            self._db.execute("""UPDATE devices SET instance_id=?, generation=generation+1,
                             suspended=1, lease_mono=? WHERE device_id=?""", (instance, now + LEASE_SECONDS, device_id))
            return self._status(device_id)
        if operation == "heartbeat":
            self._live(device, data["instanceId"])
            self._db.execute("UPDATE devices SET lease_mono=? WHERE device_id=?", (now + LEASE_SECONDS, device_id))
            return self._status(device_id)
        if operation == "control":
            if data["expectedGeneration"] != device["generation"]:
                raise _Rejected("stale_generation", 409)
            if data["action"] == "resume":
                self._live(device)
                if not device["suspended"]:
                    return self._status(device_id)
            self._cancel_active(device_id)
            self._db.execute("UPDATE devices SET suspended=?, generation=generation+1 WHERE device_id=?",
                             (int(data["action"] == "abort"), device_id))
            return self._status(device_id)
        if operation == "submit":
            arguments = data["arguments"]
            redacted = {key: value for key, value in data.items() if key != "arguments"}
            hidden = {"content"}
            if data["toolId"] == "hefesto.keyboard":
                hidden.add("text")
            if data["toolId"] == "hefesto.terminal":
                hidden.update(("program", "args"))
            if data["toolId"] == "hefesto.open_url":
                # La URL puede llevar tokens o parámetros privados: no se
                # persiste; vive solo en memoria hasta el `next`.
                hidden.add("url")
            redacted["arguments"] = {key: value for key, value in arguments.items()
                                     if key not in hidden}
            if "content" in arguments:
                encoded_content = arguments["content"].encode("utf-8")
                redacted["arguments"]["contentBytes"] = len(encoded_content)
                redacted["arguments"]["contentSha256"] = hashlib.sha256(encoded_content).hexdigest()
            if data["toolId"] == "hefesto.keyboard" and "text" in arguments:
                encoded_text = arguments["text"].encode("utf-8")
                redacted["arguments"]["textBytes"] = len(encoded_text)
                redacted["arguments"]["textSha256"] = hashlib.sha256(encoded_text).hexdigest()
            if data["toolId"] == "hefesto.terminal":
                command = "\x00".join(
                    [arguments["program"], *arguments["args"]]).encode("utf-8")
                redacted["arguments"]["commandBytes"] = len(command)
                redacted["arguments"]["commandSha256"] = hashlib.sha256(command).hexdigest()
            submission = json.dumps(redacted, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            previous = self._db.execute("SELECT * FROM invocations WHERE device_id=? AND submission_id=?",
                                        (device_id, data["submissionId"])).fetchone()
            if previous is not None:
                if submission != previous["submission"]:
                    raise _Rejected("submission_conflict", 409)
                return self._ack(previous)
            self._live(device, ready=True)
            if self._active(device_id) is not None:
                raise _Rejected("device_busy", 409)
            invocation_id = uuid.uuid4().hex
            stored_text = ("" if data["toolId"] == "hefesto.keyboard"
                           else data["arguments"].get("text", ""))
            self._db.execute("""INSERT INTO invocations
                             (invocation_id, device_id, submission_id, submission, instance_id, generation,
                              request_id, session_id, task_id, text, expires_ms, deadline_mono, state)
                             VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'pending')""",
                             (invocation_id, device_id, data["submissionId"], submission, device["instance_id"],
                              device["generation"], data["requestId"], data["sessionId"], data["taskId"],
                              stored_text, int(wall * 1000) + INVOCATION_SECONDS * 1000,
                              now + INVOCATION_SECONDS))
            if ("content" in data["arguments"] or data["toolId"] == "hefesto.keyboard"
                    or data["toolId"] == "hefesto.terminal"
                    or data["toolId"] == "hefesto.open_url"):
                self._contents[invocation_id] = data["arguments"]
            return {"protocolVersion": 9, "invocationId": invocation_id, "state": "pending"}
        if operation == "outcome":
            invocation = self._db.execute(
                "SELECT * FROM invocations WHERE invocation_id=? AND device_id=?",
                (data["invocationId"], device_id)).fetchone()
            if invocation is None:
                raise _Rejected("invocation_not_found", 404)
            output = None
            if invocation["output_text"] is not None:
                try:
                    output = json.loads(invocation["output_text"])
                except ValueError:
                    output = {"text": invocation["output_text"]}
            return {"protocolVersion": 9, "invocationId": invocation["invocation_id"],
                    "state": invocation["state"], "output": output}
        if operation == "next":
            self._live(device, data["instanceId"], data["generation"], ready=True)
            active = self._active(device_id)
            invocation = None
            if active is not None:
                submitted = json.loads(active["submission"])
                arguments = submitted["arguments"]
                if submitted["toolId"] in ("hefesto.write_file", "hefesto.keyboard",
                                           "hefesto.terminal", "hefesto.open_url"):
                    # El contenido no persiste: si el proceso se reinició entre
                    # submit y next, la escritura queda `unknown` y no se entrega.
                    arguments = self._contents.get(active["invocation_id"])
                    if arguments is None:
                        self._db.execute(
                            "UPDATE invocations SET state='unknown' WHERE invocation_id=?",
                            (active["invocation_id"],))
                        return {"protocolVersion": 9, "invocation": None}
                self._db.execute("UPDATE invocations SET state='dispatched' WHERE invocation_id=?",
                                 (active["invocation_id"],))
                invocation = {"protocolVersion": 9, "invocationId": active["invocation_id"],
                              "requestId": active["request_id"], "sessionId": active["session_id"],
                              "taskId": active["task_id"], "deviceId": device_id,
                              "instanceId": active["instance_id"], "generation": active["generation"],
                              "toolId": submitted["toolId"], "arguments": arguments,
                              "expiresAtUnixMs": active["expires_ms"]}
            return {"protocolVersion": 9, "invocation": invocation}
        invocation = self._db.execute("SELECT * FROM invocations WHERE invocation_id=? AND device_id=?",
                                      (data["invocationId"], device_id)).fetchone()
        if invocation is None:
            raise _Rejected("invocation_not_found", 404)
        if data["instanceId"] != invocation["instance_id"]:
            raise _Rejected("instance_mismatch", 409)
        if data["generation"] != invocation["generation"]:
            raise _Rejected("stale_generation", 409)
        submitted = json.loads(invocation["submission"])
        tool = submitted["toolId"]
        output = data["output"]
        if tool == "hefesto.file_info":
            # La info puede degradar a texto cuando el dispositivo rechaza la
            # ruta o el archivo; el relay lo interpreta como error del plan.
            info_shape = set(output) == {"exists", "size", "sha256"}
            text_shape = set(output) == {"text"} and type(output["text"]) is str
            if not (info_shape or text_shape):
                raise _Rejected("invalid_output")
        elif tool == "hefesto.apps":
            # open/close devuelven texto; list puede devolver el formato
            # estructurado de apps. No se exige la forma apps para open/close.
            if not (_text_output(output) or _apps_output(output)):
                raise _Rejected("invalid_output")
        elif tool == "hefesto.windows":
            # list_windows devuelve `{windows:[...]}`; move/resize/focus y los
            # rechazos del dispositivo devuelven texto estable.
            if not (_text_output(output) or _windows_output(output)):
                raise _Rejected("invalid_output")
        elif set(output) != {"text"}:
            raise _Rejected("invalid_text")
        if tool == "hefesto.echo" and output["text"] != invocation["text"]:
            raise _Rejected("result_conflict", 409)
        # Mismo JSON canónico que se persiste, o un reintento tras ACK perdido
        # compararía formatos distintos y daría conflicto.
        canonical = json.dumps(output, sort_keys=True, separators=(",", ":"))
        # A committed success survives ACK loss, expiry, abort and relay restart.
        if invocation["state"] == "succeeded":
            if canonical != invocation["output_text"]:
                raise _Rejected("result_conflict", 409)
            return self._ack(invocation)
        if invocation["state"] != "dispatched":
            raise _Rejected("invocation_not_dispatched", 409)
        self._live(device, data["instanceId"], data["generation"], ready=True)
        self._db.execute("UPDATE invocations SET state='succeeded', output_text=? WHERE invocation_id=?",
                         (canonical, invocation["invocation_id"]))
        self._contents.pop(invocation["invocation_id"], None)
        return {"protocolVersion": 9, "invocationId": invocation["invocation_id"], "state": "succeeded"}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self._send(code, _error("invalid_http_request"))

    def handle_expect_100(self):
        self._send(400, _error("invalid_http_framing"))
        return False

    def _send(self, status, value):
        self.close_connection = True
        raw = json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        self.send_response_only(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def parse_request(self):
        if not super().parse_request():
            return False
        names = [name.lower() for name in self.headers.keys()]
        if (self.request_version not in ("HTTP/1.0", "HTTP/1.1")
                or len(names) != len(set(names))
                or any(name in self.headers for name in ("Transfer-Encoding", "Trailer", "Expect", "Upgrade"))
                or any("\r" in value or "\n" in value for value in self.headers.values())
                or self.headers.defects
                or (self.request_version == "HTTP/1.1" and not self.headers.get("Host"))):
            self._send(400, _error("invalid_http_framing"))
            return False
        # BaseHTTPRequestHandler normalizes // paths; require an exact origin-form target.
        if self.requestline.split()[1] != self.path:
            self._send(400, _error("invalid_http_framing"))
            return False
        return True

    def _handle(self):
        try:
            peer = getattr(self.connection, "peer", None)
            if peer is None:
                raise _Rejected("unauthorized_peer", 403)
            length = self.headers.get("Content-Length")
            if length is not None and (not re.fullmatch(r"[0-9]+", length, re.ASCII)):
                raise _Rejected("invalid_http_framing")
            if length is not None and (len(length) > 6 or int(length) > MAX_BODY_BYTES):
                raise _Rejected("body_too_large", 413)
            if self.command == "GET":
                if length is not None and int(length) != 0:
                    raise _Rejected("invalid_body")
                raw = b""
            else:
                if length is None:
                    raise _Rejected("length_required", 411)
                if (self.headers.get_content_type() != "application/json"
                        or self.headers.get_content_charset("utf-8") != "utf-8"):
                    raise _Rejected("invalid_content_type", 415)
                raw = self.rfile.read(int(length))
                if len(raw) != int(length):
                    raise _Rejected("invalid_body")
            status, value = self.server.journal.dispatch(peer, self.command, self.path, raw)
        except _Rejected as exc:
            status, value = exc.status, _error(exc.code)
        except TimeoutError:
            status, value = 408, _error("request_timeout")
        self._send(status, value)

    do_GET = _handle
    do_POST = _handle


class _Server(ThreadingMixIn, HTTPServer):
    daemon_threads = False
    block_on_close = True
    request_queue_size = 32

    def __init__(self, address, journal, peers, context):
        self.journal = journal
        self.peers = MappingProxyType(dict(peers))
        self._context = context
        self._connections = {}
        self._connections_lock = threading.Lock()
        self._closing = False
        self._slots = threading.BoundedSemaphore(32)
        self._watchdog = None
        self._watchdog_stop = threading.Event()
        self.request_deadline = REQUEST_DEADLINE
        super().__init__(address, _Handler)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            request.close()

    def process_request_thread(self, request, client_address):
        connection = request
        try:
            with self._connections_lock:
                if self._closing:
                    return
                request.settimeout(CONNECTION_TIMEOUT)
                connection = self._context.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
                self._connections[connection] = time.monotonic() + self.request_deadline
                self._start_watchdog_locked()
            connection.do_handshake()
            certificate = connection.getpeercert(binary_form=True)
            peer = self.peers.get(hashlib.sha256(certificate).hexdigest()) if certificate else None
            if peer is None:
                # Unlisted identities are dropped before any HTTP byte is read or written.
                return
            connection.peer = peer
            super().process_request_thread(connection, client_address)
        except (OSError, ValueError):
            pass
        finally:
            with self._connections_lock:
                self._connections.pop(connection, None)
            connection.close()
            request.close()
            self._slots.release()

    def _start_watchdog_locked(self):
        if self._watchdog is None:
            self._watchdog = threading.Thread(target=self._watch, name="hefesto-deadline", daemon=True)
            self._watchdog.start()

    def _watch(self):
        # Per-operation socket timeouts cannot bound a trickle inside one TLS record;
        # an absolute deadline closes the socket no matter how bytes are paced.
        while not self._watchdog_stop.wait(0.2):
            now = time.monotonic()
            with self._connections_lock:
                expired = [connection for connection, deadline in self._connections.items() if deadline <= now]
            for connection in expired:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def handle_error(self, request, client_address):
        pass

    def server_close(self):
        with self._connections_lock:
            self._closing = True
            connections = list(self._connections)
            watchdog = self._watchdog
        for connection in connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self._watchdog_stop.set()
        if watchdog is not None:
            watchdog.join(timeout=2)
        super().server_close()


def create_server(address, journal, peers, *, certfile, keyfile, cafile):
    """Bind an mTLS listener; caller owns serving, shutdown, close and journal."""
    try:
        if type(peers) is not dict or any(type(key) is not str or not _FINGERPRINT.fullmatch(key)
                                          or type(value) is not Peer for key, value in peers.items()):
            raise ValueError
        if not certfile or not keyfile or not cafile:
            raise ValueError
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(cafile=cafile)
        context.load_cert_chain(certfile=certfile, keyfile=keyfile, password=lambda: b"")
    except Exception:
        raise ValueError("tls_configuration_error") from None
    try:
        return _Server(address, journal, peers, context)
    except Exception:
        raise ValueError("server_unavailable") from None
