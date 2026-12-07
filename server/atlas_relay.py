#!/usr/bin/env python3
"""Servidor de Atlas (Fase 3): el cerebro vive aquí, 24/7, app abierta o no.

- Consulta el bot por **polling saliente** (`getUpdates`): nunca abre webhooks,
  no se expone a internet. Responde a Telegram por `sendMessage` directo.
- Dueño único de sesiones e historial (persistidos en disco).
- Llama a Groq con 3 API keys rotativas (`openai/gpt-oss-120b` por defecto) y
  cadena de modelos de respaldo ante 429 (`GROQ_FALLBACK_MODELS`).
  Sin system prompt. Sin streaming en v1.
- Un worker único procesa peticiones en FIFO estricto (Telegram + input local).
- Sirve eventos por HTTP **solo en la red local** para que la app presente
  la conversación cuando está abierta.
- Solo stdlib, sin dependencias. Requiere Python >= 3.11.
- Ejecutar desde la raíz del repo (usa `temp/` para estado, ignorado por Git).

Endpoints (todos JSON, todos solo red local):
  GET  /v1/health               {ok, telegram, llm, pending}
  GET  /v1/events?since=N       {events: [{seq, kind, ...}]} (kind: message|state)
  GET  /v1/session               {sessionId, state, messages} | null
  POST /v1/send    {content, source?} -> {ok, requestId, sessionId}
                   (lo que empieza por "/" es un comando local, sin Groq)
  POST /v1/cancel {requestId}   -> {ok, cancelled}

Variables de entorno (valores solo en `.env` local, nunca en Git):
  TELEGRAM_BOT_TOKEN         Token de @BotFather. Vacío = Telegram desactivado.
  TELEGRAM_ALLOWED_USER_IDS  IDs separados por comas. Solo esos hablan al bot.
  GROQ_API_KEY_1..3          Claves rotativas. Vacías = stub local explícito.
  GROQ_MODEL                 Modelo (defecto openai/gpt-oss-120b).
  GROQ_TEMPERATURE            Temperatura 0..2 (defecto 0.7).
  GROQ_REASONING_EFFORT      low|medium|high (defecto low; ahorra tokens).
  GROQ_MAX_COMPLETION_TOKENS Tope de salida 128..4096 (defecto 600).
  RELAY_TIMEZONE             Zona horaria del contexto (defecto Europe/Madrid).
  RELAY_HOST                 IP de escucha. Vacío = IP LAN autodetectada.
  RELAY_PORT                 Puerto (defecto 8765).
  RELAY_DATA_DIR             Estado en disco (defecto temp/atlas-relay, dentro
                             del directorio de trabajo).
  RELAY_CORS_ORIGIN          Origen CORS (defecto vacío = sin CORS). Solo dev.
  CALDAV_EDIT_CALENDARS      Nombres con permiso de escritura, separados por
                             comas (defecto: Exámenes,Celebraciones,Horario,
                             Deberes). Solo lectura en el resto.

Códigos de salida: 0 ok, 1 fallo en ejecución, 2 error de configuración.
"""

from __future__ import annotations

import ipaddress
import json
import os
import queue
import re
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zoneinfo
from collections import deque
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import NoReturn

import atlas_caldav
import atlas_notify
import hefesto
import system_monitor
import thermal

MAX_CONTENT_LEN = 4000
MAX_BODY_BYTES = 64 * 1024
TELEGRAM_POLL_TIMEOUT_S = 25
TELEGRAM_RETRY_S = 5
GROQ_TIMEOUT_S = 25
OP_TIMEOUT_S = 30
MAX_HISTORY = 6
STORE_HISTORY = 100
DEFAULT_TIMEZONE = "Europe/Madrid"
CAL_CALENDARS_TTL = 300.0

# Sistema fijo (cacheable: no cambia entre llamadas) y contexto variable.
SYSTEM_FIXED = (
    "Eres Atlas, asistente personal en el servidor del usuario. Responde en su "
    "idioma (por defecto español), de usted, cercano, directo y conciso; amplía "
    "solo si lo piden. Si no sabes algo, dilo. Reproduce nombres propios "
    "literalmente y reporta el resultado de las tools sin reinterpretarlo. En "
    "Telegram sé más breve. "
    "Agenda: usa SIEMPRE calendar_read para agenda, eventos o calendario; "
    "hefesto_system es solo para datos técnicos del Mac, nunca para agenda, "
    "apps ni webs. Para abrir algo, decide si es app (hefesto_apps action=open) "
    "o web (hefesto_open_url http/https); si no está claro, pregunta. Si solo "
    "una parte de la petición es ambigua, ejecuta ya las partes claras y "
    "pregunta únicamente por la ambigua. "
    "Pantallas: si piden una pantalla concreta al abrir una app, añade "
    "hefesto_apps.screen (main = la principal, secondary = la segunda, retina = "
    "la de mayor densidad) y, si también indican posición, place; para mover o "
    "colocar una ventana ya abierta usa hefesto_windows action=move con screen. "
    "No afirmes que algo quedó en una pantalla si la herramienta no lo confirma. "
    "Ventanas: hefesto_windows con app tal cual la escriba el usuario (el Mac "
    "tolera erratas); para izquierda/derecha/centrar/maximizar usa place, y x/y "
    "solo con coordenadas. "
    "Atiende la última petición del usuario: si acabas de preguntar una "
    "aclaración y responde con el dato, ejecuta la petición completa que quedó "
    "pendiente (no solo una parte ni una acción anterior). Si pide varias "
    "acciones independientes (por ejemplo abrir dos apps), ejecútalas todas en "
    "el mismo turno con una llamada por acción antes de responder. "
    "Accesibilidad y control del Mac siempre por su "
    "herramienta directa, nunca simulados con teclas; hefesto_keyboard solo si "
    "se pide teclear o pulsar un atajo. "
    "Para varios datos independientes, pide todas las actions en una llamada "
    "(hefesto_system.actions) o varias tool_calls en el mismo turno. Si una "
    "tarea necesita 2+ pasos de terminal o archivos, llama primero a atlas_plan "
    "con la lista exacta y espera la aprobación; no ejecutes esos pasos sueltos. "
    "Para cualquier acción cubierta por una herramienta, llámala directamente: "
    "la confirmación la gestiona el sistema con su tarjeta, no pidas permiso con "
    "palabras. Solo abstente —y dilo— si es extremadamente peligroso e "
    "irreversible y ninguna herramienta lo cubre."
)

_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
          "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
_MESES_CORTOS = ["ene", "feb", "mar", "abr", "may", "jun", "jul",
                 "ago", "sep", "oct", "nov", "dic"]
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
# Cadena de modelos si el principal agota las tres claves con 429.
DEFAULT_GROQ_FALLBACK_MODELS = ("openai/gpt-oss-20b", "qwen/qwen3.8-27b")
GROQ_API = "https://api.groq.com/openai/v1/chat/completions"
TELEGRAM_API = "https://api.telegram.org"
# Groq (vía Cloudflare) rechaza el User-Agent por defecto de urllib con 403.
USER_AGENT = "AtlasRelay/3"

TERMINAL_STATES = {"idle", "cancelled", "completed", "failed"}

CONFIRM_TIMEOUT_S = 300
MAX_TURNS = 8
DEFAULT_REASONING_EFFORT = "low"
DEFAULT_MAX_COMPLETION_TOKENS = 600
PLAN_MIN_STEPS = 2
PLAN_MAX_STEPS = 8
# Pasos que siempre confirman: terminal y operaciones de archivo.
HARD_TOOLS = ("hefesto_list_dir", "hefesto_read_file", "hefesto_write_file",
              "hefesto_rename", "hefesto_terminal")
# Efectos visibles y reversibles: su texto ya sirve como respuesta final.
DIRECT_REPLY_TOOLS = frozenset(("hefesto_open_url", "hefesto_media",
                                "hefesto_keyboard"))
# Varias acciones en la misma petición: no cierres el turno con la primera.
_MULTI_ACTION = re.compile(r"\s(?:y|e|también|además|junto)\s|[;,\n]",
                           re.IGNORECASE)
# Topes de resultado enviado al modelo (el volcado completo vive en el Mac).
RESULT_LIMITS = {"hefesto_capture": 4000, "hefesto_system": 4000,
                 "hefesto_terminal": 4000, "calendar_read": 4000}

# Palabras que cuentan como confirmación explícita desde Telegram (texto libre).
CONFIRM_WORDS = {
    "sí", "si", "sií", "síí", "adelante", "vale", "ok", "okey", "oké",
    "confirmo", "confirmar", "ejecutar", "hazlo", "dále", "dale", "vamos",
    "sí adelante", "si adelante", "confirmado", "acepto", "autorizo",
}
# Palabras que cuentan como denegación explícita desde Telegram.
DENY_WORDS = {
    "no", "no quiero", "no gracias", "cancela", "cancelar", "stop",
    "detener", "parar", "olvídalo", "olvidalo", "déjalo", "dejalo",
    "no ejecutes", "no hacerlo", "deniego", "rechazo",
}

EDITABLE_DEFAULT = "Exámenes,Celebraciones,Horario,Deberes"

# Consultas cerradas del dispositivo (hefesto.system).
_SYSTEM_ACTIONS = ("os", "disk", "uptime", "memory", "cpu", "battery",
                   "network", "volumes", "processes")
_SYSTEM_ACTIONS_TEXT = ("os, disk, uptime, memory, cpu, battery, network, "
                        "volumes o processes")

# Comandos locales (sin Groq). Las claves van en minúsculas y sin parámetros.
COMMAND_ALIASES = {
    "/clear": "clear", "/limpiar": "clear",
    "/help": "help", "/ayuda": "help",
    "/log": "log", "/registro": "log",
    "/cancel": "cancel", "/cancela": "cancel",
    "/hub": "hub", "/estado": "hub",
}
LOG_INTERACTIONS = 5
# Tope del log de ejecución: al llegar a 300 líneas se descartan las más viejas.
MAX_LOG_LINES = 300
_LOG_LOCK = threading.Lock()

# Catálogo de herramientas (ver docs/tools.md). El riesgo decide si la
# ejecución es automática (read) o con confirmación en UI (write).
TOOL_DEFS = [
    {
        "id": "calendar_read",
        "risk": "read",
        "requiresConfirmation": False,
        "description": "Lee eventos próximos; úsala para cualquier pregunta de agenda.",
        "schema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 1, "maximum": 31},
                "calendar": {"type": "string"},
                "period": {"type": "string", "enum": ["next_week"]},
            },
        },
    },
    {
        "id": "calendar_write",
        "risk": "write",
        "requiresConfirmation": False,
        "description": "Crea, actualiza o borra eventos solo en calendarios editables.",
        "schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["create", "update", "delete"]},
                "calendar": {"type": "string"},
                "uid": {"type": "string"},
                "summary": {"type": "string"},
                "start": {"type": "string", "description": "YYYY-MM-DD o YYYY-MM-DDTHH:MM"},
                "end": {"type": "string"},
                "description": {"type": "string"},
                "location": {"type": "string"},
            },
            "required": ["action", "calendar"],
        },
    },
]


HEFESTO_TOOL = {
    "id": "hefesto_echo",
    "risk": "external",
    "requiresConfirmation": False,
    "description": "Encarga una tarea breve a Hefesto; el resultado llega aparte.",
    "schema": {
        "type": "object",
        "properties": {
            "text": {"type": "string",
                     "description": "tarea para Hefesto (máx. 256 bytes)"},
        },
        "required": ["text"],
    },
}


HEFESTO_LIST_TOOL = {
    "id": "hefesto_list_dir",
    "risk": "external",
    "requiresConfirmation": True,
    "description": "Lista un directorio autorizado del Mac (ruta absoluta).",
    "schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string",
                     "description": "ruta absoluta del directorio a listar"},
        },
        "required": ["path"],
    },
}

HEFESTO_READ_TOOL = {
    "id": "hefesto_read_file",
    "risk": "external",
    "requiresConfirmation": True,
    "description": "Lee un archivo de texto autorizado (máx. 16 KiB); el contenido sale del Mac.",
    "schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string",
                     "description": "ruta absoluta del archivo a leer"},
        },
        "required": ["path"],
    },
}

HEFESTO_WRITE_TOOL = {
    "id": "hefesto_write_file",
    "risk": "write",
    "requiresConfirmation": True,
    # El plan (tamaño y hash actuales) se pide dentro de _write_file antes de
    # la tarjeta; _handle_tool_call no debe abrir otra confirmación genérica.
    "planConfirmation": True,
    "description": "Crea o sobrescribe un archivo de texto autorizado (máx. 16 KiB).",
    "schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "ruta absoluta del archivo"},
            "content": {"type": "string", "description": "texto a escribir (máx. 16 KiB)"},
            "mode": {"type": "string", "enum": ["create", "overwrite"],
                     "description": "create falla si existe; overwrite reemplaza"},
        },
        "required": ["path", "content", "mode"],
    },
}

HEFESTO_RENAME_TOOL = {
    "id": "hefesto_rename",
    "risk": "write",
    "requiresConfirmation": True,
    "planConfirmation": True,
    "description": "Mueve o renombra un archivo autorizado; el destino no puede existir.",
    "schema": {
        "type": "object",
        "properties": {
            "from": {"type": "string", "description": "ruta absoluta actual"},
            "to": {"type": "string", "description": "ruta absoluta nueva"},
        },
        "required": ["from", "to"],
    },
}

HEFESTO_APPS_TOOL = {
    "id": "hefesto_apps",
    "risk": "external",
    "requiresConfirmation": False,
    "description": (
        "Abre, cierra suavemente o lista apps del Mac (name o bundleId). "
        "Al abrir, screen coloca la ventana en main, secondary o retina."
    ),
    "schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["open", "close", "list"]},
            "name": {"type": "string"},
            "bundleId": {"type": "string"},
            "query": {"type": "string"},
            "screen": {"type": "string", "enum": ["main", "secondary", "retina"]},
            "place": {"type": "string", "enum": ["left", "right", "center", "maximize"]},
        },
        "required": ["action"],
    },
}

HEFESTO_KEYBOARD_TOOL = {
    "id": "hefesto_keyboard",
    "risk": "external",
    "requiresConfirmation": False,
    "description": "Escribe texto o pulsa un atajo solo si se pide explícitamente.",
    "schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["type", "combo"]},
            "text": {"type": "string"},
            "combo": {"type": "string"},
        },
        "required": ["action"],
    },
}

HEFESTO_MEDIA_TOOL = {
    "id": "hefesto_media",
    "risk": "external",
    "requiresConfirmation": False,
    "description": "Volumen, brillo y reproducción del Mac.",
    "schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string",
                       "enum": ["volume_up", "volume_down", "volume_set", "mute",
                                "brightness_up", "brightness_down", "play_pause",
                                "next", "previous"]},
            "count": {"type": "integer", "minimum": 1, "maximum": 10},
            "level": {"type": "integer", "minimum": 0, "maximum": 100},
        },
        "required": ["action"],
    },
}

# Colocaciones relativas: el dispositivo calcula la geometría de la pantalla
# visible, así el modelo no tiene que inventar coordenadas.
_WINDOW_PLACES = ("left", "right", "center", "maximize")
# Pantallas cerradas: el Mac resuelve el índice real con NSScreen.
_WINDOW_SCREENS = ("main", "secondary", "retina")

HEFESTO_WINDOWS_TOOL = {
    "id": "hefesto_windows",
    "risk": "external",
    "requiresConfirmation": False,
    "description": "Lista, mueve, redimensiona o enfoca ventanas; app tal cual.",
    "schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "move", "resize", "focus"]},
            "app": {"type": "string", "description": "nombre o bundleId"},
            "title": {"type": "string"},
            "index": {"type": "integer", "minimum": 1, "maximum": 99},
            "place": {"type": "string", "enum": list(_WINDOW_PLACES)},
            "screen": {"type": "string", "enum": list(_WINDOW_SCREENS)},
            "x": {"type": "integer", "minimum": -20000, "maximum": 20000},
            "y": {"type": "integer", "minimum": -20000, "maximum": 20000},
            "width": {"type": "integer", "minimum": 100, "maximum": 10000},
            "height": {"type": "integer", "minimum": 100, "maximum": 10000},
        },
        "required": ["action"],
    },
}

HEFESTO_SYSTEM_TOOL = {
    "id": "hefesto_system",
    "risk": "external",
    # Información del sistema: trivial por adaptador, sin tarjeta ni burbuja.
    "requiresConfirmation": False,
    "description": "Datos técnicos del Mac; pide varias actions en una llamada.",
    "schema": {
        "type": "object",
        "properties": {
            "actions": {"type": "array", "items": {"type": "string",
                                                   "enum": list(_SYSTEM_ACTIONS)},
                        "minItems": 1, "maxItems": 6,
                        "description": "consultas de solo lectura"},
        },
        "required": ["actions"],
    },
}

HEFESTO_TERMINAL_TOOL = {
    "id": "hefesto_terminal",
    "risk": "destructive",
    "requiresConfirmation": True,
    # La tarjeta la abre _terminal después de validar, con el comando exacto.
    "planConfirmation": True,
    "description": "Ejecuta un comando de consulta permitido por argv directo, sin shell.",
    "schema": {
        "type": "object",
        "properties": {
            "program": {"type": "string",
                        "description": "ruta absoluta o nombre permitido (p. ej. /bin/pwd)"},
            "args": {"type": "array", "items": {"type": "string"}, "maxItems": 32,
                     "description": "lista de argumentos"},
        },
        "required": ["program", "args"],
    },
}

HEFESTO_CAPTURE_TOOL = {
    "id": "hefesto_capture",
    "risk": "external",
    "requiresConfirmation": False,
    "description": "Captura la pantalla y devuelve el texto reconocido (OCR local).",
    "schema": {
        "type": "object",
        "properties": {
            "target": {"type": "string", "enum": ["screen"],
                       "description": "pantalla completa"},
        },
        "required": ["target"],
    },
}

HEFESTO_OPEN_URL_TOOL = {
    "id": "hefesto_open_url",
    "risk": "external",
    # Como abrir una app: visible y reversible, sin tarjeta previa. La tarjeta
    # de resultado la emite _handle_tool_call al terminar (efecto).
    "requiresConfirmation": False,
    "description": "Abre una URL http/https en el navegador por defecto.",
    "schema": {
        "type": "object",
        "properties": {
            "url": {"type": "string",
                    "description": "URL absoluta http o https (máx. 2048 bytes)"},
        },
        "required": ["url"],
    },
}

ATLAS_PLAN_TOOL = {
    "id": "atlas_plan",
    "risk": "destructive",
    "requiresConfirmation": False,
    "description": "Propón un plan para 2+ pasos de terminal o archivos; espera aprobación.",
    "schema": {
        "type": "object",
        "properties": {
            "steps": {"type": "array", "minItems": PLAN_MIN_STEPS,
                      "maxItems": PLAN_MAX_STEPS,
                      "items": {"type": "object",
                                "properties": {
                                    "tool": {"type": "string",
                                             "enum": list(HARD_TOOLS)},
                                    "arguments": {"type": "object"},
                                },
                                "required": ["tool", "arguments"]}},
        },
        "required": ["steps"],
    },
}

HEFESTO_TOOLS = [HEFESTO_TOOL, HEFESTO_LIST_TOOL, HEFESTO_READ_TOOL,
                 HEFESTO_WRITE_TOOL, HEFESTO_RENAME_TOOL, HEFESTO_APPS_TOOL,
                 HEFESTO_KEYBOARD_TOOL, HEFESTO_MEDIA_TOOL, HEFESTO_WINDOWS_TOOL,
                 HEFESTO_SYSTEM_TOOL, HEFESTO_TERMINAL_TOOL, HEFESTO_CAPTURE_TOOL,
                 HEFESTO_OPEN_URL_TOOL, ATLAS_PLAN_TOOL]

# Traducción de las acciones del modelo a las del wire v7 de ventanas (valores
# distintos de hefesto.apps para que el enum untagged del dispositivo no confunda).
_WINDOWS_WIRE = {"list": "list_windows", "move": "move_window",
                 "resize": "resize_window", "focus": "focus_window"}
_TERMINAL_ROOTS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
# Terminal de consulta: solo binarios fijos de lectura del sistema, nunca
# intérpretes, lectores de archivos, red, persistencia ni configuración.
_TERMINAL_ALLOWED = frozenset((
    "date", "echo", "hostname", "ps", "pwd", "sleep", "test", "df",
    "true", "false", "uname", "whoami", "id", "groups", "uptime",
    "sw_vers", "vm_stat", "cal", "seq", "bc", "printf", "yes",
))
# El modelo a veces omite la ruta; se normaliza a la ruta real de macOS.
_TERMINAL_BIN = frozenset(("date", "echo", "hostname", "ps", "pwd",
                           "sleep", "test", "df"))
_TERMINAL_BARE_PATHS = {
    name: ("/bin/" if name in _TERMINAL_BIN else "/usr/bin/") + name
    for name in _TERMINAL_ALLOWED
}
_MAX_TERMINAL_ARGS = 32
_MAX_TERMINAL_ARG_BYTES = 1024
_MAX_TERMINAL_BYTES = 4096
_CAPTURE_TARGETS = ("screen",)


# Gramática cerrada del atajo (misma que el dispositivo): 1–3 modificadores
# y una tecla del conjunto. Se ancla con fullmatch.
_KEYBOARD_COMBO_RE = re.compile(
    r"(?:(?:cmd|shift|alt|ctrl)\+){1,3}(?:[a-z0-9]|space|return|tab|esc|left|right|up|down|delete)")


def norm_name(name: str) -> str:
    return name.strip().casefold()


def week_bounds(now: datetime):
    """Lunes 00:00 de la semana siguiente a `now` y el lunes de la siguiente."""
    start = now + timedelta(days=7 - now.weekday())
    start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=7)


def events_within(events: list[dict], start: datetime, end: datetime,
                  timezone: str) -> list[dict]:
    """Eventos cuyo inicio resuelto cae en [start, end) (aware datetimes)."""
    out = []
    for event in events:
        value = event.get("start", "")
        if not value:
            continue
        try:
            moment, all_day = atlas_caldav.resolve_datetime(
                value, event.get("start_params", ""), timezone)
        except (ValueError, KeyError):
            continue
        if all_day:
            point = datetime(moment.year, moment.month, moment.day,
                             tzinfo=zoneinfo.ZoneInfo(timezone))
        else:
            point = moment
        if start <= point < end:
            out.append(event)
    out.sort(key=lambda e: e.get("start") or "")
    return out


def format_event_label(event: dict, timezone: str) -> str:
    """Etiqueta compacta con día de la semana, fecha y hora en `timezone`."""
    moment, all_day = atlas_caldav.resolve_datetime(
        event.get("start", ""), event.get("start_params", ""), timezone)
    base = f"{_DIAS[moment.weekday()]} {moment.day} {_MESES_CORTOS[moment.month - 1]}"
    if all_day:
        return f"{base} (todo el día)"
    return f"{base} {moment.strftime('%H:%M')}"


def counted_steps(count) -> bool:
    return type(count) is int and count > 1


def plan_key(arguments: dict) -> str:
    """Huella canónica de los argumentos de un paso del plan."""
    return json.dumps(arguments, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def compose_messages(history: list[dict], context: str) -> list[dict]:
    """Sistema fijo primero y contexto volátil al final (caché de prefijo).

    El bloque con fecha/hora cambia entre peticiones; si fuera delante rompería
    la caché de Groq de todo el prefijo (sistema + tools + historial).
    """
    messages = [{"role": "system", "content": SYSTEM_FIXED}]
    messages.extend(history[-MAX_HISTORY:])
    for index in range(len(messages) - 1, -1, -1):
        if messages[index]["role"] == "user":
            copy = dict(messages[index])
            copy["content"] = f"{copy['content']}\n\n{context}"
            messages[index] = copy
            return messages
    messages.append({"role": "user", "content": context})
    return messages


def direct_reply(calls: list | None, result: str, status: str,
                 request_text: str = "") -> str | None:
    """Respuesta final directa para un único efecto trivial ya ejecutado."""
    if status != "succeeded" or not calls or len(calls) != 1:
        return None
    if request_text and _MULTI_ACTION.search(request_text):
        # La petición encadena acciones: deja que el modelo siga con el resto.
        return None
    function = calls[0].get("function", {}) if isinstance(calls[0], dict) else {}
    name = function.get("name")
    if name not in DIRECT_REPLY_TOOLS:
        return None
    text = str(result or "").strip()
    return text or None


def completion_error_text(error: str | None) -> str:
    """Mensaje útil para errores que antes terminaban con respuesta vacía."""
    if error == "http_429":
        return ("El proveedor de IA está limitado ahora mismo. "
                "Inténtalo de nuevo en un minuto.")
    if error == "max_turns":
        return ("No pude completar la tarea dentro del límite de pasos; "
                "prueba a dividirla en partes.")
    return ""


def cap_tool_result(name: str, result: str) -> str:
    """Recorta el resultado que vuelve al modelo; el completo queda en el Mac."""
    limit = RESULT_LIMITS.get(name)
    text = str(result or "")
    if limit and len(text) > limit:
        return text[:limit] + "\n… (recortado)"
    return text


def normalize_reasoning_effort(value) -> str:
    return value if value in ("low", "medium", "high") else DEFAULT_REASONING_EFFORT


def tool_payload(defs: list[dict] = TOOL_DEFS) -> list[dict]:
    """Catálogo en formato OpenAI function calling para Groq."""
    return [{"type": "function",
             "function": {"name": t["id"], "description": t["description"],
                          "parameters": t["schema"]}} for t in defs]


def log(message: str) -> None:
    print(f"[relay {time.strftime('%H:%M:%S')}] {message}", file=sys.stderr, flush=True)


def _trim_log(path: str) -> None:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return
    if len(lines) <= MAX_LOG_LINES:
        return
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.writelines(lines[-MAX_LOG_LINES:])
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def dlog(brain: "Brain", category: str, message: str, **extra) -> None:
    """Log detallado a archivo + stderr, con timestamp y categoría."""
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    line = f"{ts} [{category}] {message}"
    if extra:
        line += " " + " ".join(f"{k}={v}" for k, v in extra.items())
    try:
        with _LOG_LOCK:
            with open(brain.log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
            _trim_log(brain.log_path)
    except OSError:
        pass
    print(f"[relay {time.strftime('%H:%M:%S')}] {category}: {message}", file=sys.stderr, flush=True)


def tool_log_result(name: str, result: str) -> str:
    """Resultado apto para el log: teclado, ventanas, sistema, terminal y captura
    solo registran longitud."""
    return (f"<{len(result)} chars>"
            if name in ("hefesto_keyboard", "hefesto_windows", "hefesto_system",
                        "hefesto_terminal", "hefesto_capture")
            else result[:200])


TOOL_FAILURE_PREFIXES = (
    "herramienta desconocida", "llamada malformada", "delegación rechazada",
    "Hefesto no está disponible", "calendario no disponible",
    "calendario no editable", "calendario desconocido", "evento no encontrado",
    "evento ilegible", "fecha inválida", "no se pudo", "no permitido",
    "rechazad", "sin foco", "sin permiso", "no aplica", "count fuera",
    "entrada segura", "no disponible",
)


def tool_result_status(result: str) -> str:
    """Estado estable de la tarjeta: no se persiste ni se envía al modelo."""
    text = str(result or "").strip()
    if text.startswith(("cancelada", "caducada")):
        return "cancelled"
    if text.startswith("denegada"):
        return "rejected"
    if text.startswith(TOOL_FAILURE_PREFIXES):
        return "failed"
    return "succeeded"


def should_show_tool_card(name: str, args: dict, status: str) -> bool:
    """Solo tarjetas que aportan: efectos y errores, no lecturas triviales."""
    if status != "succeeded":
        return True
    if name in ("calendar_read", "hefesto_system", "hefesto_list_dir",
                "hefesto_read_file", "atlas_plan"):
        return False
    if name in ("hefesto_apps", "hefesto_windows") and args.get("action") == "list":
        return False
    return True


def tool_card_summary(name: str, args: dict) -> str:
    """Resumen seguro para el chat: sin rutas, contenido ni comandos."""
    if name == "atlas_plan":
        return "Plan"
    if name == "calendar_write":
        action = {"create": "Crear evento", "update": "Modificar evento",
                  "delete": "Borrar evento"}.get(str(args.get("action", "")),
                                                 "Editar calendario")
        calendar = str(args.get("calendar", "")).strip()
        return f"{action} en {calendar}" if calendar else action
    if name == "calendar_read":
        return "Consultar calendario"
    if name == "hefesto_write_file":
        return "Escribir archivo"
    if name == "hefesto_rename":
        return "Mover archivo"
    if name == "hefesto_echo":
        return "Encargo a Hefesto"
    if name == "hefesto_list_dir":
        return "Listar carpeta"
    if name == "hefesto_read_file":
        return "Leer archivo"
    if name == "hefesto_apps":
        action = str(args.get("action", ""))
        app = str(args.get("name") or args.get("bundleId")
                  or args.get("app") or "").strip()
        screen = str(args.get("screen") or "")
        suffix = ""
        if screen:
            suffix = " en la pantalla " + {"main": "principal",
                                           "secondary": "secundaria",
                                           "retina": "retina"}.get(screen, screen)
        if action == "open":
            return f"Abrir {app}{suffix}".strip()
        if action == "close":
            return f"Cerrar {app}".strip()
        return "Listar apps"
    if name == "hefesto_keyboard":
        return ("Pulsar un atajo" if args.get("action") == "combo"
                else "Teclear en la app en primer plano")
    if name == "hefesto_media":
        action = str(args.get("action", ""))
        count = args.get("count", 1)
        extra = f" ({count} pasos)" if type(count) is int and count > 1 else ""
        labels = {
            "volume_up": f"Subir el volumen{extra}",
            "volume_down": f"Bajar el volumen{extra}",
            "volume_set": f"Volumen al {args.get('level', '?')} %",
            "mute": "Silenciar o reactivar el sonido",
            "brightness_up": f"Subir el brillo{extra}",
            "brightness_down": f"Bajar el brillo{extra}",
            "play_pause": "Reproducir o pausar",
            "next": "Pasar a la siguiente pista",
            "previous": "Volver a la pista anterior",
        }
        return labels.get(action, "Multimedia")
    if name == "hefesto_windows":
        action = str(args.get("action", ""))
        app = str(args.get("app", "")).strip() or "la app"
        screen = str(args.get("screen") or "")
        screen_text = ""
        if screen:
            screen_text = " en la pantalla " + {
                "main": "principal", "secondary": "secundaria",
                "retina": "retina"}.get(screen, screen)
        if action == "move" and args.get("place"):
            where = {"left": "a la izquierda", "right": "a la derecha",
                     "center": "al centro", "maximize": "maximizada"}.get(
                         str(args.get("place")), str(args.get("place")))
            return f"Mover la ventana de {app} {where}{screen_text}"
        labels = {
            "move": f"Mover la ventana de {app}{screen_text}",
            "resize": f"Redimensionar la ventana de {app}",
            "focus": f"Traer al frente la ventana de {app}",
            "list": f"Listar ventanas de {app}",
        }
        return labels.get(action, f"Ventanas de {app}")
    if name == "hefesto_system":
        return "Consultar el sistema"
    if name == "hefesto_terminal":
        return "Ejecutar comando"
    if name == "hefesto_capture":
        return "Capturar pantalla y leer texto"
    if name == "hefesto_open_url":
        return "Abrir la web"
    return "Herramienta"


def _terminal_arguments(args: dict):
    """Valida y normaliza `{program, args}` antes de abrir la tarjeta."""
    if set(args) != {"program", "args"}:
        return None, "argumentos inválidos (program y args)"
    program, extra = args["program"], args["args"]
    if type(program) is not str or type(extra) is not list:
        return None, "argumentos inválidos (program y args)"
    if "/" not in program:
        program = _TERMINAL_BARE_PATHS.get(program)
        if program is None:
            return None, "programa no permitido"
    try:
        encoded = program.encode("utf-8")
        sizes = [len(value.encode("utf-8")) for value in extra if type(value) is str]
    except UnicodeError:
        return None, "argumentos inválidos (program y args)"
    if (not program.startswith("/") or "\x00" in program
            or len(encoded) > 1024 or len(extra) > _MAX_TERMINAL_ARGS
            or any(part in (".", "..") for part in program.split("/"))):
        return None, "argumentos inválidos (program y args)"
    if not any(program == root or program.startswith(root + "/")
               for root in _TERMINAL_ROOTS):
        return None, "programa no permitido"
    if program.rsplit("/", 1)[-1] not in _TERMINAL_ALLOWED:
        return None, "programa no permitido"
    if (len(sizes) != len(extra) or any(size > _MAX_TERMINAL_ARG_BYTES or "\x00" in value
                                       for value, size in zip(extra, sizes))
            or len(encoded) + sum(sizes) > _MAX_TERMINAL_BYTES):
        return None, "argumentos inválidos (program y args)"
    return {"program": program, "args": list(extra)}, None


def _terminal_line(program: str, args: list) -> str:
    def quote(value: str) -> str:
        if not value or any(c.isspace() or c in "'\"\\$`" for c in value):
            return f"«{value}»"
        return value
    return " ".join([quote(program), *(quote(value) for value in args)])


def fail_config(message: str) -> NoReturn:
    log(f"config: {message}")
    raise SystemExit(2)


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_id(prefix: str) -> str:
    return f"{prefix}-{os.urandom(8).hex()}"


def one_line(value: str, limit: int) -> str:
    """Texto en una sola línea y acotado (logs y resúmenes de comandos)."""
    text = " ".join(value.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def local_time_label(value: str, timezone_name: str) -> str:
    """`2026-10-26T14:32:00Z` → `26/10 15:32` en la zona configurada."""
    try:
        moment = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
        moment = moment.replace(tzinfo=zoneinfo.ZoneInfo("UTC"))
        return moment.astimezone(zoneinfo.ZoneInfo(timezone_name)).strftime("%d/%m %H:%M")
    except (ValueError, KeyError):
        return value


def read_env() -> dict:
    port_raw = os.environ.get("RELAY_PORT", "8765").strip()
    try:
        port = int(port_raw)
    except ValueError:
        fail_config(f"RELAY_PORT no es un número: {port_raw!r}")
    if not 1 <= port <= 65535:
        fail_config(f"RELAY_PORT fuera de rango: {port}")

    data_dir = os.environ.get("RELAY_DATA_DIR", os.path.join("temp", "atlas-relay"))
    resolved = os.path.realpath(data_dir)
    cwd = os.path.realpath(os.getcwd())
    if resolved != cwd and not resolved.startswith(cwd + os.sep):
        fail_config("RELAY_DATA_DIR debe quedar dentro del directorio de trabajo.")

    allowed: set[int] = set()
    for chunk in os.environ.get("TELEGRAM_ALLOWED_USER_IDS", "").replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if not chunk.isdigit():
            fail_config("TELEGRAM_ALLOWED_USER_IDS lleva un id no numérico.")
        allowed.add(int(chunk))

    groq_keys = []
    for name in ("GROQ_API_KEY_1", "GROQ_API_KEY_2", "GROQ_API_KEY_3"):
        value = os.environ.get(name, "").strip()
        if value:
            groq_keys.append(value)
    model = os.environ.get("GROQ_MODEL", "").strip() or DEFAULT_GROQ_MODEL
    fallback_raw = os.environ.get("GROQ_FALLBACK_MODELS")
    if fallback_raw is None:
        fallback_models = list(DEFAULT_GROQ_FALLBACK_MODELS)
    else:
        fallback_models = [chunk.strip() for chunk in fallback_raw.split(",")
                           if chunk.strip()]
    temp_raw = os.environ.get("GROQ_TEMPERATURE", "0.7").strip()
    try:
        temperature = float(temp_raw)
    except ValueError:
        fail_config(f"GROQ_TEMPERATURE no es un número: {temp_raw!r}")
    if not 0.0 <= temperature <= 2.0:
        fail_config(f"GROQ_TEMPERATURE fuera de rango 0..2: {temp_raw!r}")
    effort_raw = os.environ.get("GROQ_REASONING_EFFORT", "").strip().lower() \
        or DEFAULT_REASONING_EFFORT
    if effort_raw not in ("low", "medium", "high"):
        fail_config(f"GROQ_REASONING_EFFORT inválido: {effort_raw!r} "
                    "(low, medium o high)")
    tokens_raw = os.environ.get("GROQ_MAX_COMPLETION_TOKENS", "").strip()
    try:
        max_tokens = int(tokens_raw) if tokens_raw else DEFAULT_MAX_COMPLETION_TOKENS
    except ValueError:
        fail_config(f"GROQ_MAX_COMPLETION_TOKENS no es un número: {tokens_raw!r}")
    if not 128 <= max_tokens <= 4096:
        fail_config(f"GROQ_MAX_COMPLETION_TOKENS fuera de rango 128..4096: {max_tokens}")
    timezone_name = os.environ.get("RELAY_TIMEZONE", "").strip() or DEFAULT_TIMEZONE
    try:
        zoneinfo.ZoneInfo(timezone_name)
    except Exception:
        fail_config(f"RELAY_TIMEZONE desconocida: {timezone_name!r}")

    editable_names = [chunk.strip() for chunk in
                      os.environ.get("CALDAV_EDIT_CALENDARS",
                                     EDITABLE_DEFAULT).split(",") if chunk.strip()]

    return {
        "token": os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
        "allowed": allowed,
        "groq_keys": groq_keys,
        "groq_model": model,
        "groq_fallback_models": fallback_models,
        "groq_temperature": temperature,
        "groq_reasoning_effort": effort_raw,
        "groq_max_completion_tokens": max_tokens,
        "timezone": timezone_name,
        "caldav_user": os.environ.get("CALDAV_USERNAME", "").strip(),
        "caldav_password": os.environ.get("CALDAV_APP_PASSWORD", "").strip(),
        "editable": {norm_name(name) for name in editable_names},
        "editable_names": editable_names,
        "host": os.environ.get("RELAY_HOST", "").strip(),
        "extra_hosts": [h.strip() for h in
                        os.environ.get("RELAY_EXTRA_HOSTS", "").split(",")
                        if h.strip()],
        "allow_networks": [n.strip() for n in
                           os.environ.get("RELAY_ALLOW_NETWORKS", "").split(",")
                           if n.strip()],
        "port": port,
        "data_dir": resolved,
        "cors_origin": os.environ.get("RELAY_CORS_ORIGIN", "").strip(),
    }


def lan_ip() -> str:
    """IP LAN sin enviar tráfico (connect UDP no transmite)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.1", 1))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def client_allowed(client_ip: str, networks: list) -> bool:
    """True si client_ip es IPv4 y cae dentro de alguna red permitida."""
    try:
        client = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    return isinstance(client, ipaddress.IPv4Address) and any(
        client in n for n in networks)


def atomic_write(path: str, payload: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    os.replace(tmp, path)


class Brain:
    """Dueño único de sesiones, eventos, Groq y Telegram."""

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.lock = threading.Lock()
        # Cursor de claves Groq para repartir el día entre organizaciones.
        self._key_cursor = 0
        self.events: deque[dict] = deque()
        self.seq = 0
        self.jobs: queue.Queue[dict] = queue.Queue()
        self.cancelled: set[str] = set()
        self.sessions: dict = {}
        self.active_id: str | None = None
        self.offset = 0
        self._caldav: atlas_caldav.CalDAVClient | None = None
        self.confirmations: dict = {}
        self._cal_cache: dict = {}
        self._cal_cal_cache: tuple[float, list[dict]] | None = None
        self._cal_lock = threading.Lock()
        # Panel: identidad del bot (getMe) y peticiones en vuelo (cola+activo).
        self.bot_info: dict | None = None
        self.inflight: set[str] = set()
        # Observador del host (lo inyecta main tras crearlo).
        self.sysmon: system_monitor.SystemMonitor | None = None
        # Uso y resultado por petición: alimenta /log (se poda, no se persiste).
        self.usage_by_request: dict[str, dict] = {}
        self.result_by_request: dict[str, str] = {}
        # Logging detallado + consumo de tokens (Groq).
        self.log_path = os.path.join(cfg["data_dir"], "relay.log")
        self.token_usage = {"prompt": 0, "completion": 0, "total": 0,
                            "calls": 0, "by_model": {}}
        # Hefesto: journal/controlador en proceso y delegaciones en vuelo.
        self._hefesto_journal: hefesto.Journal | None = None
        self._hefesto_device: str | None = None
        self._delegations: dict[str, dict] = {}
        self._hefesto_stop: threading.Event | None = None
        self._hefesto_thread: threading.Thread | None = None
        self._load()

    # -- persistencia ----------------------------------------------------
    def _paths(self) -> tuple[str, str]:
        data = self.cfg["data_dir"]
        return (os.path.join(data, "sessions.json"), os.path.join(data, "telegram-offset.json"))

    def _load(self) -> None:
        sessions_path, offset_path = self._paths()
        try:
            with open(sessions_path, encoding="utf-8") as fh:
                data = json.load(fh)
            sessions = data.get("sessions", {})
            if isinstance(sessions, dict):
                self.sessions = sessions
            active = data.get("active_id")
            if isinstance(active, str) and active in self.sessions:
                self.active_id = active
            seq = data.get("seq", 0)
            if isinstance(seq, int) and seq >= 0:
                # El cursor sobrevive al reinicio: los clientes no quedan ciegos.
                self.seq = seq
            # Operaciones a medias murieron con el proceso anterior: a reposo.
            for session in self.sessions.values():
                if session.get("state") not in TERMINAL_STATES:
                    session["state"] = "idle"
        except (OSError, ValueError, AttributeError):
            pass
        try:
            with open(offset_path, encoding="utf-8") as fh:
                value = json.load(fh).get("offset", 0)
            self.offset = int(value) if isinstance(value, int) and value >= 0 else 0
        except (OSError, ValueError, AttributeError):
            pass
        self._delegations = self._load_delegations()

    def _save_sessions(self) -> None:
        sessions_path, _ = self._paths()
        # Poda: activa + 19 recientes (cada /clear crea sesión).
        if len(self.sessions) > 20:
            keep = [self.active_id] + [sid for sid in self.sessions
                                       if sid != self.active_id][-19:]
            self.sessions = {sid: self.sessions[sid] for sid in keep
                             if sid in self.sessions}
        atomic_write(sessions_path, {"sessions": self.sessions,
                                     "active_id": self.active_id,
                                     "seq": self.seq})

    def _save_offset(self) -> None:
        _, offset_path = self._paths()
        atomic_write(offset_path, {"offset": self.offset})

    def _delegations_path(self) -> str:
        return os.path.join(self.cfg["data_dir"], "hefesto-delegations.json")

    def _load_delegations(self) -> dict[str, dict]:
        try:
            with open(self._delegations_path(), encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return {}
            return {key: entry for key, entry in data.items()
                    if isinstance(entry, dict)
                    and isinstance(entry.get("invocation_id"), str)
                    and isinstance(entry.get("session_id"), str)
                    and isinstance(entry.get("task_id"), str)}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save_delegations(self) -> None:
        atomic_write(self._delegations_path(), self._delegations)

    # -- sesiones --------------------------------------------------------
    def _active(self) -> dict:
        if self.active_id is None or self.active_id not in self.sessions:
            session_id = new_id("ses")
            now = utc_now()
            self.sessions[session_id] = {
                "id": session_id, "state": "idle", "messages": [],
                "created_at": now, "updated_at": now,
            }
            self.active_id = session_id
            self._save_sessions()
        return self.sessions[self.active_id]

    def get_snapshot(self) -> dict | None:
        with self.lock:
            if self.active_id is None:
                return None
            session = self.sessions[self.active_id]
            return {"sessionId": session["id"], "state": session["state"],
                    "messages": list(session["messages"])}

    # -- eventos ---------------------------------------------------------
    def _push_event(self, event: dict) -> None:
        self.seq += 1
        event = dict(event)
        event["seq"] = self.seq
        self.events.append(event)
        if len(self.events) > 500:
            self.events.popleft()

    def _push_state(self, session_id: str, request_id: str, state: str,
                    message: str | None = None) -> None:
        event: dict = {"kind": "state", "type": "session.state_changed",
                       "requestId": request_id, "sessionId": session_id,
                       "timestamp": utc_now(), "state": state}
        if message is not None:
            event["message"] = message
        self._push_event(event)

    def _push_message(self, session_id: str, request_id: str, role: str,
                      content: str, source: str) -> None:
        self._push_event({
            "kind": "message", "type": "conversation.message_appended",
            "requestId": request_id, "sessionId": session_id,
            "timestamp": utc_now(), "role": role, "content": content,
            "source": source,
        })

    def _push_tool_result(self, session_id: str, request_id: str, tool_id: str,
                          summary: str, status: str) -> None:
        """Tarjeta efímera para el chat: resumen seguro y estado, sin datos."""
        self._push_event({
            "kind": "tool", "type": "tool.result",
            "requestId": request_id, "sessionId": session_id,
            "timestamp": utc_now(), "toolId": tool_id,
            "summary": summary[:160], "status": status,
        })

    def events_since(self, cursor: int) -> list[dict]:
        with self.lock:
            return [e for e in self.events if e["seq"] > cursor]
    def current_seq(self) -> int:
        with self.lock:
            return self.seq

    # -- calendario (solo lectura en v1) ----------------------------------
    def calendar_status(self) -> str:
        if not self.cfg.get("caldav_user") or not self.cfg.get("caldav_password"):
            return "disabled"
        with self.lock:
            return "enabled" if self._caldav is not None else "standby"

    def _caldav_client(self) -> atlas_caldav.CalDAVClient:
        username = self.cfg.get("caldav_user", "")
        password = self.cfg.get("caldav_password", "")
        if not username or not password:
            raise atlas_caldav.CalDAVError("no configurado")
        with self.lock:
            client = self._caldav
        if client is None:
            client = atlas_caldav.CalDAVClient(username, password)
            client.discover()
            with self.lock:
                self._caldav = client
        return client

    def calendar_calendars(self) -> list[dict]:
        # TTL corto + ejecución en serie: dos peticiones a la vez no duplican
        # los PROPFIND contra iCloud (Apple penaliza las ráfagas).
        with self.lock:
            cached = self._cal_cal_cache
            if cached and time.monotonic() - cached[0] < CAL_CALENDARS_TTL:
                return cached[1]
        with self._cal_lock:
            with self.lock:
                cached = self._cal_cal_cache
                if cached and time.monotonic() - cached[0] < CAL_CALENDARS_TTL:
                    return cached[1]
            try:
                calendars = self._caldav_client().discover()
            except atlas_caldav.CalDAVError:
                with self.lock:
                    self._cal_cal_cache = None
                    self._caldav = None  # redescubrir la próxima vez
                raise
            with self.lock:
                self._cal_cal_cache = (time.monotonic(), calendars)
            return calendars

    def calendar_upcoming(self, days: int,
                          calendar_id: str | None = None,
                          start: datetime | None = None,
                          end: datetime | None = None) -> list[dict]:
        # Caché de 5 min: una pregunta repetida no re-golpea el servidor.
        key = (days, calendar_id, start.isoformat() if start else None,
               end.isoformat() if end else None)
        with self.lock:
            cached = self._cal_cache.get(key)
            if cached and time.time() - cached[0] < 300:
                return cached[1]
        started = time.monotonic()
        try:
            events = self._caldav_client().upcoming(days, calendar_id,
                                                    start=start, end=end)
        except atlas_caldav.CalDAVError:
            with self.lock:
                self._caldav = None
            raise
        dlog(self, "CAL", f"upcoming days={days} events={len(events)} "
                          f"ms={int((time.monotonic() - started) * 1000)}")
        with self.lock:
            self._cal_cache[key] = (time.time(), events)
        return events

    # -- recepción -------------------------------------------------------
    def _remember(self, request_id: str, usage: dict | None = None,
                  result: str | None = None) -> None:
        """Guarda uso/resultado de una petición. Requiere self.lock."""
        if usage is not None:
            self.usage_by_request[request_id] = usage
        if result is not None:
            self.result_by_request[request_id] = result
        for mapping in (self.usage_by_request, self.result_by_request):
            if len(mapping) > 200:
                keep = list(mapping)[-100:]
                snapshot = {key: mapping[key] for key in keep}
                mapping.clear()
                mapping.update(snapshot)

    def _recent_interactions_locked(self) -> list[dict]:
        """Últimas interacciones de todas las sesiones. Requiere self.lock."""
        interactions = []
        for session in self.sessions.values():
            messages = session.get("messages", [])
            for index, message in enumerate(messages):
                if message.get("role") != "user":
                    continue
                replied = False
                for following in messages[index + 1:]:
                    if following.get("role") == "user":
                        break
                    if following.get("role") == "assistant":
                        replied = True
                        break
                interactions.append({
                    "requestId": message.get("requestId", "?"),
                    "content": message.get("content", ""),
                    "source": message.get("source", "local"),
                    "timestamp": message.get("timestamp", ""),
                    "replied": replied,
                })
        # Reverso antes del sort estable: con el mismo segundo (habitual en
        # comandos), el desempate deja primero la interacción más nueva.
        interactions.reverse()
        interactions.sort(key=lambda item: item["timestamp"], reverse=True)
        return interactions[:LOG_INTERACTIONS]

    def _help_text(self, unknown: str | None = None) -> str:
        editable = ", ".join(self.cfg["editable_names"]) or "ninguno"
        lines = []
        if unknown:
            lines.extend([f"Comando no reconocido: {one_line(unknown, 80)}", ""])
        lines.extend([
            "Comandos",
            "/clear  (/limpiar)  · reinicia la conversación.",
            "/help   (/ayuda)    · esta ayuda.",
            "/log    (/registro) · últimas 5 interacciones y consumo de tokens.",
            "/hub    (/estado)   · temperaturas, ventilador y estado del hub.",
            "/cancel (/cancela)  · cancela la petición en curso.",
            "Los comandos responden al instante y no consumen tokens.",
            "",
            "Permisos",
            "· Consultar el calendario es automático, sin confirmación.",
            "· Crear, modificar o borrar eventos pide confirmación.",
            "· La confirmación caduca a los 5 minutos; sin respuesta no se ejecuta.",
            "· En Telegram, «sí» o «adelante» acepta; «no» deniega.",
            f"· Solo se puede escribir en: {editable}.",
        ])
        return "\n".join(lines)

    def _log_text(self) -> str:
        """Resumen ordenado: interacciones y consumo. Requiere self.lock."""
        interactions = self._recent_interactions_locked()
        lines = [f"Últimas {LOG_INTERACTIONS} interacciones", ""]
        if not interactions:
            lines.extend(["Sin interacciones registradas.", ""])
        for index, item in enumerate(interactions, 1):
            request_id = item["requestId"]
            usage = self.usage_by_request.get(request_id)
            result = self.result_by_request.get(request_id)
            if result is None:
                result = "completada" if item["replied"] else "sin respuesta"
            channel = "Telegram" if item["source"] == "telegram" else "App"
            when = local_time_label(item["timestamp"], self.cfg["timezone"])
            lines.append(f"{index}) {request_id} · {channel} · {when}")
            lines.append(f"   Mensaje: «{one_line(item['content'], 160) or '(vacío)'}»")
            if usage is None:
                lines.append("   Tokens: sin datos")
            elif usage["calls"] == 0:
                lines.append("   Tokens: sin consumo")
            else:
                lines.append(f"   Tokens: prompt={usage['prompt']} "
                             f"completion={usage['completion']} "
                             f"total={usage['total']} llamadas={usage['calls']}")
            lines.append(f"   Resultado: {result}")
            lines.append("")
        totals = self.token_usage
        lines.extend([
            "Consumo total",
            f"Tokens: prompt={totals['prompt']} completion={totals['completion']} "
            f"total={totals['total']}",
            f"Llamadas: {totals['calls']}",
        ])
        for model, usage in totals["by_model"].items():
            lines.append(f"Modelo: {model} · total={usage['total']} "
                         f"llamadas={usage['calls']}")
        active = self.sessions.get(self.active_id) if self.active_id else None
        if active is None:
            lines.append("Sesión activa: nueva (se creará con el próximo mensaje)")
        else:
            lines.append(f"Sesión activa: {active['id']} ({active['state']})")
        lines.append(f"Cola: {self.jobs.qsize()} · En vuelo: {len(self.inflight)}")
        return "\n".join(lines)

    def _hub_text(self) -> str:
        snap = thermal.snapshot()
        system = self.sysmon.snapshot() if self.sysmon is not None else {}
        now = datetime.now(zoneinfo.ZoneInfo(self.cfg["timezone"]))
        return thermal.hub_summary(snap, system, now.strftime("%d/%m %H:%M"))

    def _local_reply(self, text: str, source: str, chat_id: int | None = None) -> dict:
        """Respuesta directa sin Groq (comandos). Ahorra cuota y es exacta."""
        command_text = text.strip()
        command = COMMAND_ALIASES.get(command_text.split(maxsplit=1)[0].casefold())
        dlog(self, "LOCAL_REPLY", f"command={command_text} source={source}")
        # cancel_all() toma el lock por su cuenta: se ejecuta antes de este.
        cancelled = self.cancel_all() if command == "cancel" else None
        # /hub sondea servicios (hasta 2 s cada uno): fuera del lock.
        hub_text = self._hub_text() if command == "hub" else None
        with self.lock:
            if command == "clear":
                # Sesión nueva y vacía: contexto realmente limpio.
                self.active_id = None
            session = self._active()
            session["state"] = "completed"
            session["updated_at"] = utc_now()
            request_id = new_id("req")
            if command == "clear":
                content = "Historial reiniciado. ¿En qué le puedo ayudar?"
            elif command == "cancel":
                content = ("Cancelada la petición en curso."
                           if cancelled else "No hay nada en curso.")
            elif command == "log":
                content = self._log_text()
            elif command == "hub":
                content = hub_text
            else:  # /help y comandos desconocidos
                unknown = None if command == "help" else command_text
                content = self._help_text(unknown)
            self._remember(request_id, usage={"prompt": 0, "completion": 0,
                                              "total": 0, "calls": 0},
                           result="local")
            if command != "clear":
                session["messages"].append({
                    "requestId": request_id, "sessionId": session["id"],
                    "role": "user", "content": text, "source": source,
                    "timestamp": utc_now(),
                })
            # Mismo requestId que el evento: la hidratación sustituye el
            # historial y la UI no debe perder la identidad del mensaje.
            session["messages"].append({
                "requestId": request_id, "sessionId": session["id"],
                "role": "assistant", "content": content, "source": "local",
                "timestamp": utc_now(),
            })
            session["messages"] = session["messages"][-STORE_HISTORY:]
            self._save_sessions()
            self._push_state(session["id"], request_id, "thinking")
            if command != "clear":
                self._push_message(session["id"], request_id, "user", text, source)
            self._push_state(session["id"], request_id, "responding")
            self._push_message(session["id"], request_id, "assistant",
                               content, "local")
            self._push_state(session["id"], request_id, "completed")
            result = {"requestId": request_id, "sessionId": session["id"]}
            telegram_reply = (chat_id, content) if (
                source == "telegram" and chat_id is not None) else None
        # Fuera del lock: sendMessage puede tardar hasta 20 s y congelaría
        # sesión, eventos y panel mientras tanto.
        if telegram_reply is not None:
            self._send_telegram(*telegram_reply)
        return result

    def receive(self, content: str, source: str, chat_id: int | None = None) -> dict:
        """Registra una petición y la encola al worker. Devuelve ids."""
        dlog(self, "RECEIVE", f"source={source} chat_id={chat_id} content={content[:200]}")
        text = content.strip()
        if not text:
            raise ValueError("empty_message")
        text = text[:MAX_CONTENT_LEN]
        if text.startswith("/"):
            # Comandos locales (conocidos o no): nunca gastan una llamada a Groq.
            return self._local_reply(text, source, chat_id)
        with self.lock:
            session = self._active()
            session["state"] = "thinking"
            session["updated_at"] = utc_now()
            request_id = new_id("req")
            session["messages"].append({
                "requestId": request_id, "sessionId": session["id"],
                "role": "user", "content": text, "source": source,
                "timestamp": utc_now(),
            })
            session["messages"] = session["messages"][-STORE_HISTORY:]
            self._save_sessions()
            self._push_state(session["id"], request_id, "thinking")
            self._push_message(session["id"], request_id, "user", text, source)
            self.jobs.put({"request_id": request_id, "session_id": session["id"],
                           "source": source, "chat_id": chat_id,
                           "deadline": time.monotonic() + OP_TIMEOUT_S})
            self.inflight.add(request_id)
            return {"requestId": request_id, "sessionId": session["id"]}

    def cancel(self, request_id: str) -> bool:
        """Marca cancelada. Idempotente: desconocida también devuelve ok."""
        dlog(self, "CANCEL", f"request={request_id}")
        with self.lock:
            # El conjunto se poda: solo importan las cancelaciones recientes
            # (mejor esfuerzo; una cancelación tardía se ignora igual).
            if len(self.cancelled) > 2000:
                self.cancelled.clear()
            self.cancelled.add(request_id)
            found = False
            for session in self.sessions.values():
                pending_here = any(
                    m.get("requestId") == request_id and m.get("role") == "user"
                    for m in session["messages"][-5:]
                )
                if pending_here and session["state"] not in TERMINAL_STATES:
                    session["state"] = "cancelled"
                    session["updated_at"] = utc_now()
                    self._push_state(session["id"], request_id, "cancelled")
                    self._save_sessions()
                    found = True
            # Interrumpe una confirmación en espera (equivale a denegar).
            entry = self.confirmations.pop(request_id, None)
            if entry is not None:
                entry["decision"] = "deny"
                entry["event"].set()
            removed = [iid for iid, entry in self._delegations.items()
                       if entry.get("request_id") == request_id]
            if removed:
                for iid in removed:
                    self._delegations.pop(iid, None)
                self._save_delegations()
            return found

    def cancel_all(self) -> int:
        """Cancela todas las peticiones en vuelo (cola + activa + confirmaciones)."""
        with self.lock:
            ids = list(self.inflight)
        for request_id in ids:
            self.cancel(request_id)  # cancel() toma su propio lock
        dlog(self, "CANCEL", f"cancel_all count={len(ids)}")
        return len(ids)

    # -- Groq ------------------------------------------------------------
    def _context_block(self, channel: str) -> str:
        """Fecha/hora server-side (zona configurable) + canal. Bloque variable,
        separado del sistema fijo para no romper la caché de prefijo."""
        now = datetime.now(zoneinfo.ZoneInfo(self.cfg["timezone"]))
        canal = "Telegram" if channel == "telegram" else "aplicación"
        return (f"Contexto actual: {_DIAS[now.weekday()]} {now.day} de "
                f"{_MESES[now.month - 1]} de {now.year}, "
                f"{now.strftime('%H:%M')} ({self.cfg['timezone']}). "
                f"Canal actual: {canal}.")

    # -- herramientas ----------------------------------------------------
    def tool_defs(self) -> list[dict]:
        if self._hefesto_journal is not None and self._hefesto_device is not None:
            return TOOL_DEFS + HEFESTO_TOOLS
        return TOOL_DEFS

    def _tool_def(self, tool_id: str) -> dict | None:
        return next((t for t in self.tool_defs() if t["id"] == tool_id), None)

    def _plan_steps(self, args: dict) -> tuple[list[dict] | None, str | None]:
        """Valida el plan: 2–8 pasos y solo herramientas de terminal/archivos."""
        steps = args.get("steps")
        if not isinstance(steps, list) or not (
                PLAN_MIN_STEPS <= len(steps) <= PLAN_MAX_STEPS):
            return None, f"plan inválido ({PLAN_MIN_STEPS}–{PLAN_MAX_STEPS} pasos)"
        clean = []
        for step in steps:
            if not isinstance(step, dict):
                return None, "paso inválido"
            tool = step.get("tool")
            arguments = step.get("arguments")
            if tool not in HARD_TOOLS:
                return None, f"paso no permitido ({tool})"
            if not isinstance(arguments, dict):
                return None, f"argumentos inválidos en {tool}"
            clean.append({"tool": tool, "arguments": arguments})
        return clean, None

    def _plan(self, job: dict, args: dict) -> str:
        """Aprueba de una vez una cadena de pasos difíciles (app y Telegram)."""
        steps, error = self._plan_steps(args)
        if error is not None:
            return error
        summaries = []
        risk = "write"
        for step in steps:
            text, step_risk = self._confirm_summary(step["tool"], step["arguments"])
            summaries.append(text)
            if step_risk == "destructive":
                risk = "destructive"
        summary = ("Plan: " + " → ".join(summaries), risk)
        job["deadline"] = max(job["deadline"],
                              time.monotonic() + CONFIRM_TIMEOUT_S + 60)
        if self.ask_confirmation(job["request_id"], job["session_id"],
                                 "atlas_plan", args, chat_id=job.get("chat_id"),
                                 summary=summary) != "allow_once":
            return "denegada por el usuario"
        job["plan"] = [{"tool": step["tool"],
                        "key": plan_key(step["arguments"]),
                        "used": False} for step in steps]
        return f"plan aprobado ({len(steps)} pasos)"

    def _plan_match(self, job: dict, tool_id: str, args: dict) -> bool:
        """Consume un paso aprobado solo si coincide tool y argumentos exactos."""
        key = plan_key(args)
        for step in job.get("plan") or []:
            if (not step.get("used") and step.get("tool") == tool_id
                    and step.get("key") == key):
                step["used"] = True
                return True
        return False

    def _resolve_calendar(self, name: str) -> dict | None:
        """Calendario por nombre (insensible a mayúsculas/espacios) o por id."""
        if not name:
            return None
        try:
            client = self._caldav_client()
        except atlas_caldav.CalDAVError:
            return None
        wanted = norm_name(name)
        for cal in client.calendars:
            if norm_name(cal.get("name", "")) == wanted or cal.get("id") == name:
                return cal
        return None

    def execute_tool(self, tool_id: str, args: dict, job: dict) -> str:
        """Ejecuta una herramienta. Devuelve texto para el modelo."""
        if tool_id == "atlas_plan":
            return self._plan(job, args)
        if tool_id == "hefesto_echo":
            return self._delegate_echo(job, args)
        if tool_id == "hefesto_list_dir":
            return self._delegate_read("hefesto.list_dir", job, args)
        if tool_id == "hefesto_read_file":
            return self._delegate_read("hefesto.read_file", job, args)
        if tool_id == "hefesto_write_file":
            return self._write_file(job, args)
        if tool_id == "hefesto_rename":
            return self._rename_file(job, args)
        if tool_id == "hefesto_apps":
            return self._apps(job, args)
        if tool_id == "hefesto_keyboard":
            return self._keyboard(job, args)
        if tool_id == "hefesto_media":
            return self._media(job, args)
        if tool_id == "hefesto_windows":
            return self._windows(job, args)
        if tool_id == "hefesto_system":
            return self._system(job, args)
        if tool_id == "hefesto_terminal":
            return self._terminal(job, args)
        if tool_id == "hefesto_capture":
            return self._capture(job, args)
        if tool_id == "hefesto_open_url":
            return self._open_url(job, args)
        if tool_id == "calendar_read":
            tz_name = self.cfg["timezone"]
            period = str(args.get("period", "")).strip().lower()
            try:
                if period == "next_week":
                    now = datetime.now(zoneinfo.ZoneInfo(tz_name))
                    start, end = week_bounds(now)
                    events = self.calendar_upcoming(7, start=start, end=end)
                    events = events_within(events, start, end, tz_name)
                else:
                    days = max(1, min(int(args.get("days", 7)), 31))
                    events = self.calendar_upcoming(days)
            except atlas_caldav.CalDAVError as exc:
                return f"calendario no disponible ({exc})"
            wanted = args.get("calendar")
            if wanted:
                events = [e for e in events
                          if norm_name(e.get("calendar", "")) == norm_name(str(wanted))]
            if not events:
                return "sin eventos en ese rango"
            lines = []
            for e in events[:20]:
                try:
                    label = format_event_label(e, tz_name)
                except (ValueError, KeyError):
                    label = e.get("start", "")[:16]
                lines.append(f"{label} {e['summary'][:80]} [{e['calendar']}] "
                             f"(uid {e['uid']})")
            return "Eventos:\n" + "\n".join(lines)
        if tool_id == "calendar_write":
            return self._execute_write(args)
        return "herramienta desconocida"

    def _delegate_echo(self, job: dict, args: dict) -> str:
        journal, device_id = self._hefesto_journal, self._hefesto_device
        if journal is None or device_id is None:
            return "Hefesto no está disponible (desactivado)"
        text = str(args.get("text", "")).strip()
        if not text:
            return "delegación rechazada: texto vacío"
        if len(text.encode("utf-8")) > 256:
            return "delegación rechazada: texto demasiado largo (máx. 256 bytes)"
        submission = {
            "protocolVersion": 9,
            "submissionId": new_id("sub"),
            "requestId": job["request_id"],
            "sessionId": job["session_id"],
            "taskId": new_id("tsk"),
            "toolId": "hefesto.echo",
            "arguments": {"text": text},
        }
        status, response = journal.dispatch(
            hefesto.Peer("controller", device_id), "POST",
            "/v1/hefesto/submit", json.dumps(submission).encode("utf-8"))
        if status != 200:
            dlog(self, "HEFESTO",
                 f"submit rejected error={response.get('error')} request={job['request_id']}")
            return f"Hefesto no está disponible ({response.get('error', 'desconocido')})"
        invocation_id = response["invocationId"]
        with self.lock:
            if job["request_id"] in self.cancelled:
                return "cancelada a mitad de turno"
            self._delegations[invocation_id] = {
                "invocation_id": invocation_id,
                "request_id": job["request_id"],
                "session_id": job["session_id"],
                "task_id": submission["taskId"],
                "tool_id": "hefesto.echo",
                "source": job.get("source", "local"),
                "chat_id": job.get("chat_id"),
            }
            self._save_delegations()
        dlog(self, "HEFESTO", f"delegated invocation={invocation_id} "
                              f"request={job['request_id']} task={submission['taskId']}")
        return f"delegado a Hefesto ({invocation_id})"

    def _hefesto_submit(self, tool_id: str, job: dict, arguments: dict) -> tuple[str | None, str | None]:
        journal, device_id = self._hefesto_journal, self._hefesto_device
        if journal is None or device_id is None:
            return None, "Hefesto no está disponible (desactivado)"
        with self.lock:
            if job["request_id"] in self.cancelled:
                return None, "cancelada a mitad de turno"
        submission = {
            "protocolVersion": 9,
            "submissionId": new_id("sub"),
            "requestId": job["request_id"],
            "sessionId": job["session_id"],
            "taskId": new_id("tsk"),
            "toolId": tool_id,
            "arguments": arguments,
        }
        status, response = journal.dispatch(
            hefesto.Peer("controller", device_id), "POST",
            "/v1/hefesto/submit", json.dumps(submission).encode("utf-8"))
        if status != 200:
            dlog(self, "HEFESTO",
                 f"submit rejected tool={tool_id} error={response.get('error')} request={job['request_id']}")
            return None, f"Hefesto no está disponible ({response.get('error', 'desconocido')})"
        return response["invocationId"], None

    def _hefesto_wait(self, invocation_id: str, job: dict, timeout: float) -> dict | str:
        journal, device_id = self._hefesto_journal, self._hefesto_device
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if job["request_id"] in self.cancelled:
                    return "cancelada a mitad de turno"
            status, outcome = journal.dispatch(
                hefesto.Peer("controller", device_id), "POST",
                "/v1/hefesto/outcome",
                json.dumps({"protocolVersion": 9,
                            "invocationId": invocation_id}).encode("utf-8"))
            if status == 200 and outcome.get("state") in (
                    "succeeded", "expired", "cancelled", "unknown"):
                if outcome["state"] == "succeeded":
                    return outcome.get("output") or {}
                if outcome["state"] == "expired":
                    return "Hefesto no respondió a tiempo y la operación caducó."
                return "La operación se canceló."
            time.sleep(0.5)
        return "Hefesto no respondió a tiempo (timeout de la operación)"

    def _delegate(self, tool_id: str, job: dict, arguments: dict) -> str:
        invocation_id, error = self._hefesto_submit(tool_id, job, arguments)
        if error is not None:
            return error
        output = self._hefesto_wait(invocation_id, job, 15.0)
        if isinstance(output, str):
            return output
        return str(output.get("text") or "")

    def _delegate_read(self, tool_id: str, job: dict, args: dict) -> str:
        path = str(args.get("path", ""))
        if not path.startswith("/") or "\x00" in path or len(path.encode("utf-8")) > 1024:
            return "ruta inválida (debe ser una ruta absoluta dentro de las raíces autorizadas)"
        return self._delegate(tool_id, job, {"path": path})

    def _file_info(self, path: str, job: dict) -> dict:
        """Información del archivo para el plan; `{"error": texto}` si falla."""
        invocation_id, error = self._hefesto_submit("hefesto.file_info", job, {"path": path})
        if error is not None:
            return {"error": error}
        output = self._hefesto_wait(invocation_id, job, 5.0)
        if isinstance(output, str):
            return {"error": output}
        if "text" in output:
            # file_info responde con texto cuando rechaza la ruta o el archivo.
            return {"error": str(output["text"])}
        # Normaliza la salida correcta en un único punto: una respuesta
        # malformada no debe llegar al plan (KeyError/TypeError y sin cierre).
        exists = output.get("exists")
        size, sha = output.get("size"), output.get("sha256")
        if not isinstance(exists, bool):
            return {"error": "respuesta inválida de Hefesto"}
        if exists:
            valid = (isinstance(size, int) and not isinstance(size, bool) and size >= 0
                     and isinstance(sha, str) and len(sha) == 64
                     and all(ch in "0123456789abcdef" for ch in sha))
        else:
            valid = size is None and sha is None
        if not valid:
            return {"error": "respuesta inválida de Hefesto"}
        return {"exists": exists, "size": size, "sha256": sha}

    def _write_file(self, job: dict, args: dict) -> str:
        path = args.get("path")
        content = args.get("content")
        mode = args.get("mode")
        if (not isinstance(path, str) or not path.startswith("/") or "\x00" in path
                or len(path.encode("utf-8")) > 1024):
            return "ruta inválida (debe ser una ruta absoluta dentro de las raíces autorizadas)"
        if not isinstance(content, str) or "\x00" in content or len(content.encode("utf-8")) > 16 * 1024:
            return "contenido inválido (texto UTF-8 de hasta 16 KiB)"
        if mode not in ("create", "overwrite"):
            return "mode inválido (create u overwrite)"
        info = self._file_info(path, job)
        if "error" in info:
            return str(info["error"])
        size = len(content.encode("utf-8"))
        if mode == "create":
            if info["exists"]:
                return "ya existe; usa mode overwrite para reemplazarlo"
            summary = (f"Crear «{path}» ({size} B)", "write")
            expected = None
        else:
            if not info["exists"]:
                return "el archivo ya no existe; usa mode create"
            expected = info["sha256"]
            summary = (f"Sobrescribir «{path}» (actual {info['size']} B, "
                       f"sha256 {expected[:12]}… → nuevo {size} B)", "write")
        if not self._plan_match(job, "hefesto_write_file", args):
            # El tiempo del usuario no consume el plazo de la operación.
            job["deadline"] = time.monotonic() + CONFIRM_TIMEOUT_S + 60
            if self.ask_confirmation(job["request_id"], job["session_id"],
                                     "hefesto_write_file", args,
                                     chat_id=job.get("chat_id"),
                                     summary=summary) != "allow_once":
                return "denegada por el usuario"
        result = self._delegate("hefesto.write_file", job, {
            "path": path, "content": content, "expectedHash": expected})
        if result.startswith("Escrito «"):
            self._hefesto_note(job["session_id"], result)
        return result

    def _rename_file(self, job: dict, args: dict) -> str:
        source, target = args.get("from"), args.get("to")
        for value in (source, target):
            if (not isinstance(value, str) or not value.startswith("/") or "\x00" in value
                    or len(value.encode("utf-8")) > 1024):
                return "ruta inválida (debe ser una ruta absoluta dentro de las raíces autorizadas)"
        info = self._file_info(source, job)
        if "error" in info:
            return str(info["error"])
        if not info["exists"]:
            return "el origen no existe"
        destination = self._file_info(target, job)
        if "error" in destination:
            return str(destination["error"])
        if destination["exists"]:
            return "el destino ya existe"
        summary = (f"Mover «{source}» → «{target}» ({info['size']} B, "
                   f"sha256 {info['sha256'][:12]}…)", "write")
        if not self._plan_match(job, "hefesto_rename", args):
            job["deadline"] = time.monotonic() + CONFIRM_TIMEOUT_S + 60
            if self.ask_confirmation(job["request_id"], job["session_id"],
                                     "hefesto_rename", args,
                                     chat_id=job.get("chat_id"),
                                     summary=summary) != "allow_once":
                return "denegada por el usuario"
        result = self._delegate("hefesto.rename", job, {"from": source, "to": target})
        if result.startswith("Movido «") or result.startswith("Escrito «"):
            self._hefesto_note(job["session_id"], result)
        return result

    def _apps(self, job: dict, args: dict) -> str:
        """Control de apps: delegación síncrona; burbuja solo en éxito de open/close."""
        action = args.get("action")
        if action not in ("open", "close", "list"):
            return "action inválida (open, close o list)"
        screen = args.get("screen")
        place = args.get("place")
        if (screen is not None or place is not None) and action != "open":
            return "screen/place solo aplican a open"
        if screen is not None and (
                not isinstance(screen, str) or screen not in _WINDOW_SCREENS):
            return "screen inválido (main, secondary o retina)"
        if place is not None and (
                not isinstance(place, str) or place not in _WINDOW_PLACES):
            return "place inválido (left, right, center o maximize)"
        name = args.get("name")
        bundle = args.get("bundleId")
        if action in ("open", "close") and not (
                (isinstance(name, str) and name) or (isinstance(bundle, str) and bundle)):
            return "falta name o bundleId para " + action
        arguments = {"action": action}
        for key, value in (("name", name), ("bundleId", bundle), ("query", args.get("query"))):
            if isinstance(value, str) and value:
                arguments[key] = value
        invocation_id, error = self._hefesto_submit("hefesto.apps", job, arguments)
        if error is not None:
            return error
        output = self._hefesto_wait(invocation_id, job, 20.0)
        if isinstance(output, str):
            return output
        if "apps" in output:
            return self._format_apps_list(output.get("apps") or [])
        text = str(output.get("text") or "")
        if (action == "open" and (screen is not None or place is not None)
                and text.startswith("Abierta «")):
            app = (name.strip() if isinstance(name, str) and name.strip()
                   else bundle if isinstance(bundle, str) else "")
            moved = self._move_app_window(job, app, screen, place)
            if moved.startswith("Ventana «"):
                text = f"{text}; {moved}"
            else:
                text = f"{text}; no se pudo colocar la ventana: {moved}"
        if action in ("open", "close") and (text.startswith("Abierta «")
                                            or text.startswith("Cerrada «")):
            self._hefesto_note(job["session_id"], text)
        return text

    def _move_app_window(self, job: dict, app: str, screen: str | None,
                         place: str | None) -> str:
        """Coloca la ventana de una app recién abierta; reintenta si aún no existe
        o si cae en la pantalla equivocada."""
        arguments = {"action": "move_window", "app": app, "place": place or "center"}
        if screen is not None:
            arguments["screen"] = screen
        # Mapeo de pantalla pedida a palabras clave esperadas en la respuesta.
        expected_screen_keyword = None
        if screen == "main":
            expected_screen_keyword = "principal"
        elif screen == "secondary":
            expected_screen_keyword = "secundaria"
        elif screen == "retina":
            expected_screen_keyword = "retina"
        last = "no encuentro una ventana"
        for attempt in range(6):
            invocation_id, error = self._hefesto_submit("hefesto.windows", job, arguments)
            if error is not None:
                return error
            output = self._hefesto_wait(invocation_id, job, 20.0)
            if isinstance(output, str):
                return output
            text = str(output.get("text") or "")
            # Éxito si no es error de ventana no encontrada ni AX
            if not (text.startswith("no encuentro una ventana de")
                    or text.startswith("no se pudo mover la ventana: AX")):
                # Verificar que la ventana cayó en la pantalla pedida
                if expected_screen_keyword is None or expected_screen_keyword in text:
                    return text
                # Pantalla equivocada: reintentar
                last = text
            else:
                last = text
            if attempt < 5:
                time.sleep(0.4)
        return last

    def _open_url(self, job: dict, args: dict) -> str:
        """Abre una URL http/https en el navegador por defecto; sin tarjeta previa."""
        url = args.get("url")
        if not isinstance(url, str) or not url:
            return "falta url"
        try:
            encoded = url.encode("utf-8")
        except UnicodeError:
            return "url no válida (solo http o https)"
        if len(encoded) > 2048:
            return "url demasiado larga (máx. 2048 bytes)"
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return "url no válida (solo http o https)"
        invocation_id, error = self._hefesto_submit("hefesto.open_url", job, {"url": url})
        if error is not None:
            return error
        output = self._hefesto_wait(invocation_id, job, 20.0)
        if isinstance(output, str):
            return output
        text = str(output.get("text") or "")
        if text.startswith("Abierta la web «"):
            self._hefesto_note(job["session_id"], text)
        return text

    def _format_apps_list(self, apps: list) -> str:
        if not apps:
            return "sin apps"
        lines = []
        for a in apps[:30]:
            if isinstance(a, dict):
                state = "en ejecución" if a.get("running") else "disponible"
                lines.append(f"«{a.get('name')}» [{a.get('bundleId')}] {state}")
        return "\n".join(lines) if lines else "sin apps"

    def _keyboard(self, job: dict, args: dict) -> str:
        """Teclado sintético en la app en primer plano; el texto nunca se registra."""
        action = args.get("action")
        if action not in ("type", "combo"):
            return "action inválida (type o combo)"
        if action == "type":
            text = args.get("text")
            if not isinstance(text, str) or not text:
                return "falta text para type"
            if (len(text.encode("utf-8")) > 4096
                    or any(not c.isprintable() for c in text)):
                return "texto no válido (sin saltos de línea ni controles)"
            arguments = {"action": "type", "text": text}
        else:
            combo = args.get("combo")
            if not isinstance(combo, str) or not combo:
                return "falta combo para combo"
            if len(combo.encode("utf-8")) > 64 or not _KEYBOARD_COMBO_RE.fullmatch(combo):
                return "atajo no válido"
            arguments = {"action": "combo", "combo": combo}
        # Accesibilidad: se ejecuta sin permiso; el texto tecleado no se registra.
        invocation_id, error = self._hefesto_submit("hefesto.keyboard", job, arguments)
        if error is not None:
            return error
        output = self._hefesto_wait(invocation_id, job, 20.0)
        if isinstance(output, str):
            return output
        return str(output.get("text") or "")

    def _media(self, job: dict, args: dict) -> str:
        """Teclas de sistema (volumen, brillo, reproducción); siempre con tarjeta."""
        action = args.get("action")
        if action not in ("volume_up", "volume_down", "volume_set", "mute",
                          "brightness_up", "brightness_down", "play_pause",
                          "next", "previous"):
            return ("action inválida (volume_up, volume_down, volume_set, mute, "
                    "brightness_up, brightness_down, play_pause, next o previous)")
        if action == "volume_set":
            level = args.get("level")
            if type(level) is not int or not 0 <= level <= 100:
                return "level fuera de rango (0–100)"
            if "count" in args:
                return "count no aplica a esta acción"
            arguments = {"action": action, "level": level}
        else:
            if "level" in args:
                return "level solo aplica a volume_set"
            counted = action in ("volume_up", "volume_down",
                                 "brightness_up", "brightness_down")
            if counted:
                count = args.get("count", 1)
                if type(count) is not int or not 1 <= count <= 10:
                    return "count fuera de rango (1–10)"
                arguments = {"action": action, "count": count}
            else:
                if "count" in args:
                    return "count no aplica a esta acción"
                arguments = {"action": action}
        # Accesibilidad: se ejecuta sin permiso.
        invocation_id, error = self._hefesto_submit("hefesto.media", job, arguments)
        if error is not None:
            return error
        output = self._hefesto_wait(invocation_id, job, 20.0)
        if isinstance(output, str):
            return output
        return str(output.get("text") or "")

    def _windows(self, job: dict, args: dict) -> str:
        """Ventanas: list es lectura sin tarjeta; move/resize/focus, un efecto."""
        action = args.get("action")
        if type(action) is not str or action not in _WINDOWS_WIRE:
            return "action inválida (list, move, resize o focus)"
        app = args.get("app")
        if isinstance(app, str):
            app = app.strip()
        arguments = {"action": _WINDOWS_WIRE[action]}
        screen = args.get("screen")
        if screen is not None and action != "move":
            return "screen solo aplica a move"
        if action == "list":
            # Filtro opcional; el resto de campos no aplica a list y se ignora.
            if app is not None:
                if not isinstance(app, str) or len(app) > 256:
                    return "app inválida (texto de hasta 256 caracteres)"
                if app:
                    arguments["app"] = app
            # Listar es lectura: sin tarjeta y sin burbuja.
            invocation_id, error = self._hefesto_submit("hefesto.windows", job, arguments)
            if error is not None:
                return error
            output = self._hefesto_wait(invocation_id, job, 20.0)
            if isinstance(output, str):
                return output
            if "windows" in output:
                return self._format_windows_list(output.get("windows") or [])
            return str(output.get("text") or "")
        if not isinstance(app, str) or not app:
            return "falta app"
        if len(app) > 256:
            return "app inválida (texto de hasta 256 caracteres)"
        arguments["app"] = app
        title = args.get("title")
        if title is not None:
            if not isinstance(title, str):
                return "título inválido (texto de hasta 256 caracteres)"
            title = title.strip()
            if len(title) > 256:
                return "título inválido (texto de hasta 256 caracteres)"
            if title:
                arguments["title"] = title
        if "index" in args:
            index = args["index"]
            if type(index) is not int or not 1 <= index <= 99:
                return "index fuera de rango (1–99)"
            arguments["index"] = index
        if action == "move":
            if screen is not None:
                if not isinstance(screen, str) or screen not in _WINDOW_SCREENS:
                    return "screen inválido (main, secondary o retina)"
                if "x" in args or "y" in args:
                    return "screen no se combina con x/y"
                arguments["screen"] = screen
            place = args.get("place")
            if place is not None:
                if not isinstance(place, str) or place not in _WINDOW_PLACES:
                    return "place inválido (left, right, center o maximize)"
                arguments["place"] = place
            elif screen is not None:
                # Sin posición explícita se centra en la pantalla elegida.
                arguments["place"] = "center"
            else:
                for key in ("x", "y"):
                    value = args.get(key)
                    if type(value) is not int or not -20000 <= value <= 20000:
                        return "x/y fuera de rango (-20000–20000)"
                    arguments[key] = value
        elif action == "resize":
            for key in ("width", "height"):
                value = args.get(key)
                if type(value) is not int or not 100 <= value <= 10000:
                    return "width/height fuera de rango (100–10000)"
                arguments[key] = value
        # Accesibilidad: se ejecuta sin permiso.
        invocation_id, error = self._hefesto_submit("hefesto.windows", job, arguments)
        if error is not None:
            return error
        output = self._hefesto_wait(invocation_id, job, 20.0)
        if isinstance(output, str):
            return output
        return str(output.get("text") or "")

    def _system(self, job: dict, args: dict) -> str:
        """Consulta del sistema: varias acciones en una sola llamada."""
        actions = args.get("actions")
        if actions is None and "action" in args:
            actions = [args["action"]]
        if set(args) - {"actions", "action"}:
            return "argumentos inválidos (solo actions)"
        if actions is None:
            return f"acción inválida ({_SYSTEM_ACTIONS_TEXT})"
        if not isinstance(actions, list) or not 1 <= len(actions) <= 6:
            return f"actions inválidas (1–6 de: {_SYSTEM_ACTIONS_TEXT})"
        for action in actions:
            if type(action) is not str or action not in _SYSTEM_ACTIONS:
                return f"acción inválida ({_SYSTEM_ACTIONS_TEXT})"
        # Cada invocación del dispositivo puede tardar; el plazo se amplía.
        job["deadline"] = max(job["deadline"],
                              time.monotonic() + 10.0 * len(actions) + 30)
        texts = []
        for action in actions:
            invocation_id, error = self._hefesto_submit(
                "hefesto.system", job, {"action": action})
            if error is not None:
                return error
            output = self._hefesto_wait(invocation_id, job, 10.0)
            if isinstance(output, str):
                return output
            texts.append(str(output.get("text") or ""))
        return "\n".join(text for text in texts if text)

    def _terminal(self, job: dict, args: dict) -> str:
        """Terminal general por argv directo, con tarjeta por invocación."""
        arguments, error = _terminal_arguments(args)
        if error is not None:
            return error
        if not self._plan_match(job, "hefesto_terminal", args):
            # El tiempo del usuario no consume el plazo de la operación.
            job["deadline"] += CONFIRM_TIMEOUT_S + 60
            summary = self._confirm_summary("hefesto_terminal", arguments)
            if self.ask_confirmation(job["request_id"], job["session_id"],
                                     "hefesto_terminal", arguments,
                                     chat_id=job.get("chat_id"),
                                     summary=summary) != "allow_once":
                return "denegada por el usuario"
        invocation_id, error = self._hefesto_submit("hefesto.terminal", job, arguments)
        if error is not None:
            return error
        output = self._hefesto_wait(invocation_id, job, 20.0)
        if isinstance(output, str):
            return output
        return str(output.get("text") or "")

    def _capture(self, job: dict, args: dict) -> str:
        """Captura de pantalla con OCR local, con tarjeta por invocación."""
        target = args.get("target")
        if type(target) is not str or target not in _CAPTURE_TARGETS:
            return "acción inválida (screen)"
        if set(args) != {"target"}:
            return "argumentos inválidos (solo target)"
        invocation_id, error = self._hefesto_submit(
            "hefesto.capture", job, {"target": target})
        if error is not None:
            return error
        output = self._hefesto_wait(invocation_id, job, 20.0)
        if isinstance(output, str):
            return output
        return str(output.get("text") or "")

    def _format_windows_list(self, windows: list) -> str:
        if not windows:
            return "sin ventanas"
        lines = []
        for window in windows[:30]:
            if not isinstance(window, dict):
                continue
            flags = [label for key, label in (("focused", "foco"),
                                              ("minimized", "minimizada"))
                     if window.get(key)]
            suffix = f" [{' · '.join(flags)}]" if flags else ""
            lines.append(f"«{window.get('app')}» · «{window.get('title')}» — "
                         f"{window.get('x')},{window.get('y')} "
                         f"{window.get('width')}×{window.get('height')}{suffix}")
        return "\n".join(lines) if lines else "sin ventanas"

    def _hefesto_note(self, session_id: str, content: str) -> None:
        """Burbuja violeta de Hefesto tras un efecto aprobado (escritura, movido, app)."""
        task_id = new_id("tsk")
        request_id = new_id("req")
        with self.lock:
            session = self.sessions.get(session_id)
            if session is None:
                return
            session["messages"].append({
                "requestId": request_id, "sessionId": session_id,
                "role": "assistant", "content": content, "source": "local",
                "agent": "hefesto", "taskId": task_id,
                "timestamp": utc_now(),
            })
            session["messages"] = session["messages"][-STORE_HISTORY:]
            self._save_sessions()
            self._push_event({
                "kind": "message", "type": "conversation.message_appended",
                "requestId": request_id, "sessionId": session_id,
                "timestamp": utc_now(), "role": "assistant", "content": content,
                "source": "local", "agent": "hefesto", "taskId": task_id,
            })

    def _hefesto_finish(self, entry: dict, state: str,
                        output_text: str | None) -> None:
        if state == "succeeded" and output_text is not None:
            content = output_text
        elif state == "expired":
            content = "Hefesto no respondió a tiempo y el encargo caducó."
        elif state == "cancelled":
            content = "El encargo a Hefesto se canceló."
        else:
            content = "El encargo a Hefesto quedó en un estado desconocido."
        if state == "unknown":
            self._emit_vigia("atlas.hefesto_unknown", {
                "taskId": entry.get("task_id", ""),
                "toolId": entry.get("tool_id", "hefesto.echo"),
            })
        with self.lock:
            session = self.sessions.get(entry["session_id"])
            if session is None or session["id"] != self.active_id:
                self._delegations.pop(entry["invocation_id"], None)
                self._save_delegations()
                return
            request_id = new_id("req")
            session["messages"].append({
                "requestId": request_id, "sessionId": session["id"],
                "role": "assistant", "content": content, "source": "local",
                "agent": "hefesto", "taskId": entry["task_id"],
                "timestamp": utc_now(),
            })
            session["messages"] = session["messages"][-STORE_HISTORY:]
            self._save_sessions()
            self._delegations.pop(entry["invocation_id"], None)
            self._save_delegations()
            self._push_event({
                "kind": "message", "type": "conversation.message_appended",
                "requestId": request_id, "sessionId": session["id"],
                "timestamp": utc_now(), "role": "assistant", "content": content,
                "source": "local", "agent": "hefesto",
                "taskId": entry["task_id"],
            })
        if entry.get("chat_id") is not None:
            self._send_telegram(entry["chat_id"],
                                f"Hefesto: {content}"[:MAX_CONTENT_LEN])
        dlog(self, "HEFESTO", f"continuation invocation={entry['invocation_id']} "
                              f"state={state} session={entry['session_id']}")

    def hefesto_start(self, journal, device_id: str | None) -> None:
        with self.lock:
            self._hefesto_journal = journal
            self._hefesto_device = device_id
        if device_id is None:
            return
        self._hefesto_stop = threading.Event()
        self._hefesto_thread = threading.Thread(
            target=self._hefesto_tracker, name="hefesto-tracker", daemon=True)
        self._hefesto_thread.start()
        dlog(self, "HEFESTO", f"tracker started device={device_id} "
                              f"delegations={len(self._delegations)}")

    def hefesto_stop(self) -> None:
        stop = self._hefesto_stop
        if stop is not None:
            stop.set()
        thread = self._hefesto_thread
        if thread is not None and thread.ident is not None:
            thread.join(timeout=2)

    def hefesto_status(self) -> dict:
        """Estado del dispositivo Hefesto visto por el controlador (lectura)."""
        with self.lock:
            journal, device_id = self._hefesto_journal, self._hefesto_device
        if journal is None or device_id is None:
            return {"configured": False, "deviceId": None,
                    "suspended": None, "generation": None}
        status, response = journal.dispatch(
            hefesto.Peer("controller", device_id), "GET", "/v1/hefesto/status")
        if status != 200:
            return {"configured": True, "deviceId": device_id,
                    "suspended": None, "generation": None,
                    "error": response.get("error")}
        return {"configured": True, "deviceId": device_id,
                "suspended": response["suspended"],
                "generation": response["generation"]}

    def hefesto_suspend(self) -> dict:
        """Suspende Hefesto por control remoto (solo invalida; no reactiva)."""
        with self.lock:
            journal, device_id = self._hefesto_journal, self._hefesto_device
        if journal is None or device_id is None:
            return {"ok": False, "error": "hefesto_disabled"}
        peer = hefesto.Peer("controller", device_id)
        for _ in range(2):
            status, body = journal.dispatch(peer, "GET", "/v1/hefesto/status")
            if status != 200:
                return {"ok": False, "error": body.get("error", "status_failed")}
            status, body = journal.dispatch(
                peer, "POST", "/v1/hefesto/control",
                json.dumps({"protocolVersion": 9, "action": "abort",
                            "expectedGeneration": body["generation"]}).encode("utf-8"))
            if status == 200:
                return {"ok": True, "suspended": True}
            if body.get("error") != "stale_generation":
                return {"ok": False, "error": body.get("error", "control_failed")}
        return {"ok": False, "error": "stale_generation"}

    def _hefesto_tracker(self) -> None:
        while not self._hefesto_stop.wait(1.0):
            try:
                self._hefesto_poll()
            except Exception as exc:  # el tracker nunca muere
                dlog(self, "HEFESTO", f"poll falló ({type(exc).__name__}), sigue.")

    def _hefesto_poll(self) -> None:
        with self.lock:
            journal, device_id = self._hefesto_journal, self._hefesto_device
            entries = [dict(entry) for entry in self._delegations.values()]
        if journal is None or device_id is None or not entries:
            return
        peer = hefesto.Peer("controller", device_id)
        for entry in entries:
            status, response = journal.dispatch(
                peer, "POST", "/v1/hefesto/outcome",
                json.dumps({"protocolVersion": 9,
                            "invocationId": entry["invocation_id"]}).encode("utf-8"))
            if status != 200:
                dlog(self, "HEFESTO",
                     f"outcome error={response.get('error')} "
                     f"invocation={entry['invocation_id']}")
                continue
            if response.get("state") in ("succeeded", "expired", "cancelled", "unknown"):
                output = response.get("output") or {}
                self._hefesto_finish(entry, response["state"], output.get("text"))

    def _execute_write(self, args: dict) -> str:
        action = args.get("action")
        calendar_name = str(args.get("calendar", ""))
        if action not in ("create", "update", "delete"):
            return "acción inválida (create|update|delete)"
        # Rechazo rápido sin red cuando viene un nombre (los ids con "/" pasan
        # a resolución; tras descubrir se revalida igualmente).
        if "/" not in calendar_name and norm_name(calendar_name) not in self.cfg["editable"]:
            return "calendario no editable (solo lectura)"
        try:
            client = self._caldav_client()
        except atlas_caldav.CalDAVError as exc:
            return f"calendario no disponible ({exc})"
        wanted = norm_name(calendar_name)
        cal = next((c for c in client.calendars
                    if norm_name(c.get("name", "")) == wanted
                    or c.get("id") == calendar_name), None)
        if cal is None:
            return "calendario desconocido"
        if norm_name(cal["name"]) not in self.cfg["editable"]:
            return "calendario no editable (solo lectura)"
        try:
            if action == "create":
                summary = str(args.get("summary", "")).strip()
                start = str(args.get("start", "")).strip()
                if not summary or not start:
                    return "create necesita summary y start"
                uid = new_id("evt").replace("evt-", "") + "@atlas"
                ics = atlas_caldav.build_vevent(
                    uid, summary, start,
                    str(args.get("end", "") or "") or None,
                    str(args.get("description", "") or ""),
                    str(args.get("location", "") or ""),
                    self.cfg["timezone"])
                url = client.collection_url(cal["id"]) + uid + ".ics"
                client.put_event(url, ics, new=True)
                return f"creado «{summary}» en {cal['name']} (uid {uid})"
            uid = str(args.get("uid", "")).strip()
            if not uid:
                return f"{action} necesita uid"
            url = client.find_event_url(cal["id"], uid)
            if not url:
                return "evento no encontrado"
            if action == "delete":
                client.delete_event(url)
                return f"borrado en {cal['name']} (uid {uid})"
            raw = client.get_event(url)
            patched = atlas_caldav.patch_vevent(
                raw,
                str(args.get("summary") or "") or None,
                str(args.get("start") or "") or None,
                str(args.get("end") or "") or None,
                str(args.get("description") or "") or None,
                str(args.get("location") or "") or None,
                self.cfg["timezone"])
            if patched is None:
                return "evento ilegible"
            client.put_event(url, patched)
            return f"modificado en {cal['name']} (uid {uid})"
        except atlas_caldav.CalDAVError as exc:
            return f"calendario: {exc}"
        except ValueError:
            return "fecha inválida (YYYY-MM-DD o YYYY-MM-DDTHH:MM)"

    def _confirm_summary(self, tool_id: str, args: dict) -> tuple[str, str]:
        """(resumen para la UI, riesgo)."""
        if tool_id == "calendar_write":
            action = args.get("action", "?")
            calendar = args.get("calendar", "?")
            summary = str(args.get("summary", ""))
            start = str(args.get("start", ""))
            uid = str(args.get("uid", ""))[:8]
            if action == "create":
                text = f"Crear «{summary}» en {calendar}" + (f" el {start}" if start else "")
            elif action == "update":
                text = f"Modificar evento ({uid}…) en {calendar}"
                if summary:
                    text += f": «{summary}»"
            elif action == "delete":
                text = f"Borrar evento ({uid}…) en {calendar}"
            else:
                text = f"Calendario: {action} en {calendar}"
            return (text, "write")
        if tool_id == "hefesto_list_dir":
            return (f"Listar «{args.get('path', '?')}»", "external")
        if tool_id == "hefesto_read_file":
            return (f"Leer «{args.get('path', '?')}» — el contenido saldrá del Mac hacia el modelo",
                    "external")
        if tool_id == "hefesto_write_file":
            return (f"Escribir «{args.get('path', '?')}»", "write")
        if tool_id == "hefesto_rename":
            return (f"Mover «{args.get('from', '?')}» → «{args.get('to', '?')}»", "write")
        if tool_id == "hefesto_keyboard":
            if args.get("action") == "combo":
                return (f"Pulsar {args.get('combo', '?')} en la app en primer plano", "write")
            preview = str(args.get("text", ""))
            if len(preview) > 120:
                preview = preview[:120] + "…"
            return (f"Escribir «{preview}» en la app en primer plano", "write")
        if tool_id == "hefesto_media":
            action = str(args.get("action", "?"))
            count = args.get("count", 1)
            extra = f" {count} pasos" if counted_steps(count) else ""
            labels = {
                "volume_up": f"Subir el volumen{extra}",
                "volume_down": f"Bajar el volumen{extra}",
                "volume_set": f"Poner el volumen al {args.get('level', '?')} %",
                "mute": "Silenciar o reactivar el sonido",
                "brightness_up": f"Subir el brillo{extra}",
                "brightness_down": f"Bajar el brillo{extra}",
                "play_pause": "Reproducir o pausar",
                "next": "Pasar a la siguiente pista",
                "previous": "Volver a la pista anterior",
            }
            return (labels.get(action, f"Multimedia: {action}"), "write")
        if tool_id == "hefesto_windows":
            action = str(args.get("action", "?"))
            app = str(args.get("app", "?")).strip() or "?"
            if action == "move":
                if args.get("place"):
                    labels = {"left": "a la izquierda", "right": "a la derecha",
                              "center": "al centro", "maximize": "maximizada"}
                    where = labels.get(str(args.get("place")), str(args.get("place")))
                    return (f"Mover la ventana de {app} {where}", "write")
                return (f"Mover la ventana de {app} a {args.get('x', '?')},{args.get('y', '?')}",
                        "write")
            if action == "resize":
                return (f"Redimensionar la ventana de {app} a "
                        f"{args.get('width', '?')}×{args.get('height', '?')}", "write")
            if action == "focus":
                return (f"Traer al frente la ventana de {app}", "write")
            return (f"Listar ventanas de {app}", "write")
        if tool_id == "hefesto_terminal":
            line = _terminal_line(str(args.get("program", "?")),
                                  args.get("args") or [])
            return (f"Ejecutar {line} — la salida volverá al modelo", "destructive")
        if tool_id == "hefesto_capture":
            return ("Capturar la pantalla y reconocer texto (la imagen queda en el Mac; "
                    "el texto volverá al modelo)", "external")
        return (f"Ejecutar {tool_id}", "external")

    def ask_confirmation(self, request_id: str, session_id: str,
                         tool_id: str, args: dict,
                         chat_id: int | None = None,
                         summary: tuple[str, str] | None = None) -> str | None:
        """Emite la petición y espera. Devuelve la decisión o None (timeout)."""
        if summary is None:
            summary = self._confirm_summary(tool_id, args)
        text, risk = summary
        entry = {"tool": tool_id, "args": args, "event": threading.Event(),
                 "decision": None, "expires": time.time() + CONFIRM_TIMEOUT_S,
                 "chat_id": chat_id,
                 "session_id": session_id}
        with self.lock:
            self.confirmations[request_id] = entry
            self._push_event({
                "kind": "confirmation", "type": "permission.confirmation_required",
                "requestId": request_id, "sessionId": session_id,
                "timestamp": utc_now(), "toolId": tool_id,
                "summary": text, "risk": risk,
                "expiresAt": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                           time.gmtime(entry["expires"])),
            })
        # Avisar por Telegram si hay chat asociado (fuera del lock por red).
        if chat_id is not None:
            # El resumen puede llevar contenido del usuario (p. ej. el texto del
            # teclado): el log registra su longitud, nunca el texto.
            dlog(self, "CONFIRM",
                 f"enviando aviso a Telegram chat_id={chat_id} tool={tool_id} "
                 f"summary_len={len(text)}")
            self._send_telegram(
                chat_id,
                f"⏳ Atlas necesita tu confirmación:\n{text}\n\n"
                "Responde «sí» / «adelante» para aceptar, o «no» para denegar.\n"
                "Tienes 5 minutos para responder.",
                log_text=False)
        else:
            dlog(self, "CONFIRM", f"sin chat_id (local), no se envía aviso Telegram request={request_id}")
        entry["event"].wait(CONFIRM_TIMEOUT_S)
        with self.lock:
            self.confirmations.pop(request_id, None)
        return entry["decision"]

    def find_pending_confirmation_for_chat(self, chat_id: int) -> str | None:
        """Busca una confirmación pendiente asociada a un chat de Telegram."""
        now = time.time()
        with self.lock:
            for request_id, entry in self.confirmations.items():
                if entry.get("chat_id") == chat_id and now < entry["expires"]:
                    return request_id
        return None

    def confirm(self, request_id: str, decision: str) -> bool:
        """Registra la decisión del usuario. False si caducó o no existe."""
        dlog(self, "CONFIRM", f"request={request_id} decision={decision}")
        telegram_reply: tuple[int, str] | None = None
        with self.lock:
            entry = self.confirmations.get(request_id)
            if entry is None or time.time() > entry["expires"]:
                self.confirmations.pop(request_id, None)
                return False
            session_id = entry.get("session_id", "")
            chat_id = entry.get("chat_id")
            entry["decision"] = decision
            entry["event"].set()
            # Empujar evento para que el frontend sepa que se resolvió.
            self._push_event({
                "kind": "confirmation_resolved",
                "type": "permission.resolved",
                "requestId": request_id,
                "sessionId": session_id,
                "timestamp": utc_now(),
                "decision": decision,
            })
            # Avisar por Telegram si hay chat asociado (fuera del lock).
            if chat_id is not None:
                icon = "✅" if decision == "allow_once" else "❌"
                verb = "aceptada" if decision == "allow_once" else "denegada"
                telegram_reply = (chat_id, f"{icon} Acción {verb}.")
        if telegram_reply is not None:
            self._send_telegram(*telegram_reply)
        return True

    def _account_usage(self, raw: dict, model: str) -> dict:
        """Acumula el consumo de un turno y devuelve el delta normalizado."""
        try:
            prompt = int(raw.get("prompt_tokens", 0) or 0)
            completion = int(raw.get("completion_tokens", 0) or 0)
            total = int(raw.get("total_tokens", 0) or 0)
        except (ValueError, TypeError):
            prompt = completion = total = 0
        with self.lock:
            self.token_usage["prompt"] += prompt
            self.token_usage["completion"] += completion
            self.token_usage["total"] += total
            self.token_usage["calls"] += 1
            bucket = self.token_usage["by_model"].setdefault(
                model, {"prompt": 0, "completion": 0, "total": 0, "calls": 0})
            bucket["prompt"] += prompt
            bucket["completion"] += completion
            bucket["total"] += total
            bucket["calls"] += 1
        return {"prompt": prompt, "completion": completion,
                "total": total, "calls": 1}

    def _key_slot(self, count: int) -> int:
        """Índice de clave para este turno (round-robin protegido por lock)."""
        with self.lock:
            slot = self._key_cursor % count
            self._key_cursor = (slot + 1) % count
        return slot

    def groq_completion(self, messages: list[dict]
                        ) -> tuple[str | None, list | None, str | None, dict | None]:
        """Un turno con tools. Devuelve (contenido, tool_calls, error, uso).

        Las claves rotan en round-robin. Si las tres del modelo principal
        devuelven 429, el mismo turno continúa con GROQ_FALLBACK_MODELS sin
        tocar `messages`: la tarea sigue, no se reinicia.
        """
        keys = self.cfg["groq_keys"]
        if not keys:
            return (None, None, "no_keys", None)
        try:
            max_tokens = int(self.cfg.get("groq_max_completion_tokens",
                                          DEFAULT_MAX_COMPLETION_TOKENS))
        except (TypeError, ValueError):
            max_tokens = DEFAULT_MAX_COMPLETION_TOKENS
        max_tokens = max(128, min(4096, max_tokens))
        primary = self.cfg["groq_model"]
        fallbacks = [model for model in self.cfg.get("groq_fallback_models") or []
                     if model and model != primary]
        models = [primary] + fallbacks
        start = self._key_slot(len(keys))
        key_order = keys[start:] + keys[:start]
        last_err = "unknown"
        rate_limited = False
        for model_index, model in enumerate(models):
            if model_index > 0:
                dlog(self, "LLM", f"fallback model={model} reason=http_429")
            body = json.dumps({
                "model": model,
                "temperature": self.cfg["groq_temperature"],
                "messages": messages,
                "tools": tool_payload(self.tool_defs()),
                "tool_choice": "auto",
                "parallel_tool_calls": True,
                "reasoning_effort": normalize_reasoning_effort(
                    self.cfg.get("groq_reasoning_effort")),
                "max_completion_tokens": max_tokens,
            }).encode("utf-8")
            for index, key in enumerate(key_order):
                req = urllib.request.Request(
                    GROQ_API, data=body,
                    headers={"Authorization": f"Bearer {key}",
                             "Content-Type": "application/json",
                             "User-Agent": USER_AGENT},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=GROQ_TIMEOUT_S) as response:
                        data = json.load(response)
                    delta = self._account_usage(data.get("usage") or {}, model)
                    key_number = (start + index) % len(keys) + 1
                    dlog(self, "LLM",
                         f"groq completion ok model={model} key={key_number}/{len(keys)}",
                         prompt_tokens=delta["prompt"],
                         completion_tokens=delta["completion"],
                         total_tokens=delta["total"])
                    message = (data.get("choices") or [{}])[0].get("message", {})
                    content = (message.get("content") or "").strip() or None
                    calls = message.get("tool_calls") or None
                    if content is None and not calls:
                        return (None, None, "empty_response", delta)
                    return (content, calls, None, delta)
                except urllib.error.HTTPError as exc:
                    if exc.code == 404 and model_index > 0:
                        # Modelo de la cadena retirado: pasa al siguiente.
                        last_err = f"http_{exc.code}"
                        break
                    if exc.code in (401, 403, 429) or 500 <= exc.code < 600:
                        last_err = f"http_{exc.code}"
                        rate_limited = rate_limited or exc.code == 429
                        continue
                    return (None, None, f"http_{exc.code}", None)
                except Exception:
                    last_err = "unreachable"
                    continue
            else:
                if last_err != "http_429":
                    return (None, None, last_err, None)
                # 429 en todas las claves: prueba el siguiente modelo.
                continue
        if rate_limited and last_err != "http_429":
            last_err = "http_429"
        return (None, None, last_err, None)

    # -- worker ----------------------------------------------------------
    def worker(self) -> None:
        while True:
            job = self.jobs.get()
            try:
                self._process(job)
            except Exception as exc:  # el worker nunca muere
                log(f"job falló ({type(exc).__name__}), sigue.")
            finally:
                self.jobs.task_done()

    def _emit_vigia(self, kind: str, payload: dict) -> None:
        inbox = os.path.join(os.path.dirname(self.cfg["data_dir"]),
                             "vigia-inbox")
        atlas_notify.emit_vigia_event(kind, payload, directory=inbox)

    def _complete(self, request_id: str, job: dict, text: str,
                  error: str | None, usage: dict | None = None) -> None:
        """Cierra la operación (vía común de stub, LLM y tools)."""
        dlog(self, "COMPLETE", f"request={request_id} error={error} text_len={len(text or '')}")
        with self.lock:
            self.inflight.discard(request_id)
            self._remember(request_id, usage=usage)
            session = self.sessions.get(job["session_id"])
            if session is None:
                self._remember(request_id, result="sesión perdida")
                return
            if request_id in self.cancelled:
                self.cancelled.discard(request_id)
                self._remember(request_id, result="cancelada")
                return  # cancelada a mitad: sin efectos
            if time.monotonic() > job["deadline"]:
                error, text = "timeout", ""
            self._remember(request_id,
                           result="completada" if error is None else f"error ({error})")
            session["updated_at"] = utc_now()
            if error is None:
                session["state"] = "completed"
                # Correlación estable con el evento y el mensaje del usuario:
                # si el id cambiara, la re-hidratación del frontal reiniciaría
                # la impresión del mensaje a mitad.
                session["messages"].append({
                    "requestId": request_id, "sessionId": session["id"],
                    "role": "assistant", "content": text, "source": "local",
                    "timestamp": utc_now(),
                })
                session["messages"] = session["messages"][-STORE_HISTORY:]
                self._save_sessions()
                self._push_state(session["id"], request_id, "responding")
                self._push_message(session["id"], request_id, "assistant", text, "local")
                self._push_state(session["id"], request_id, "completed")
            else:
                session["state"] = "failed"
                if text:
                    # Un error con explicación (429, max_turns) no queda vacío.
                    session["messages"].append({
                        "requestId": request_id, "sessionId": session["id"],
                        "role": "assistant", "content": text, "source": "local",
                        "timestamp": utc_now(),
                    })
                    session["messages"] = session["messages"][-STORE_HISTORY:]
                    self._save_sessions()
                    self._push_message(session["id"], request_id, "assistant",
                                       text, "local")
                else:
                    self._save_sessions()
                self._push_state(session["id"], request_id, "failed", error)
            if job["source"] == "telegram" and job.get("chat_id") is not None:
                reply = (text if text
                         else "Lo siento, ahora mismo no puedo responder.")
                telegram_reply = (job["chat_id"], reply[:MAX_CONTENT_LEN])
            else:
                telegram_reply = None
        # Fuera del lock: el envío puede tardar hasta 20 s.
        if error is not None:
            self._emit_vigia("atlas.turn_failed", {
                "requestId": request_id,
                "channel": job.get("source", "local"),
                "code": error,
            })
        if telegram_reply is not None:
            self._send_telegram(*telegram_reply)

    def _handle_tool_call(self, job: dict, call: dict) -> str:
        """Ejecuta una tool_call del modelo (con confirmación si toca)."""
        function = call.get("function", {}) if isinstance(call, dict) else {}
        # El contenido de una escritura, del teclado, el comando del terminal
        # o los títulos de ventana nunca se registra.
        logged = ("" if function.get("name") in
                  ("hefesto_write_file", "hefesto_keyboard", "hefesto_windows",
                   "hefesto_terminal", "hefesto_open_url", "atlas_plan")
                  else str(function.get("arguments") or "")[:300])
        dlog(self, "TOOL", f"call tool={function.get('name')} args={logged} request={job.get('request_id')}")
        try:
            function = call["function"]
            name = function["name"]
            args = json.loads(function.get("arguments") or "{}")
            if not isinstance(args, dict):
                args = {}
        except (ValueError, KeyError, TypeError, AttributeError):
            return "llamada malformada"
        tool = self._tool_def(name)
        if tool is None:
            return "herramienta desconocida"
        if job.get("request_id") in self.cancelled:
            self._push_tool_result(job["session_id"], job["request_id"], name,
                                   tool_card_summary(name, args), "cancelled")
            return "cancelada a mitad de turno"
        if (tool["requiresConfirmation"] and not tool.get("planConfirmation")
                and not self._plan_match(job, name, args)):
            # El tiempo del usuario no consume el plazo de la operación.
            job["deadline"] = time.monotonic() + CONFIRM_TIMEOUT_S + 60
            decision = self.ask_confirmation(job["request_id"], job["session_id"],
                                             name, args, chat_id=job.get("chat_id"))
            if decision != "allow_once":
                self._push_tool_result(
                    job["session_id"], job["request_id"], name,
                    tool_card_summary(name, args),
                    "rejected" if decision == "deny" else "cancelled")
                return ("denegada por el usuario"
                        if decision == "deny" else "caducada sin respuesta")
        # Fase visible del proceso: solo el toolId, nunca rutas ni contenido.
        self._push_state(job["session_id"], job["request_id"], "executing", name)
        result = self.execute_tool(name, args, job)
        status = tool_result_status(result)
        if should_show_tool_card(name, args, status):
            self._push_tool_result(job["session_id"], job["request_id"], name,
                                   tool_card_summary(name, args), status)
        return cap_tool_result(name, result)

    def _process(self, job: dict) -> None:
        request_id = job["request_id"]
        session_id = job["session_id"]
        channel = job.get("source", "local")
        dlog(self, "PROCESS", f"start request={request_id} session={session_id} channel={channel}")
        with self.lock:
            session = self.sessions.get(session_id)
            if session is None:
                dlog(self, "PROCESS", f"session not found, aborting request={request_id}")
                return
            history = [{"role": m["role"], "content": m["content"]}
                       for m in session["messages"]]
        if not self.cfg["groq_keys"]:
            last_user = next((m["content"] for m in reversed(history)
                              if m["role"] == "user"), "")
            dlog(self, "PROCESS", f"no groq keys, stub reply request={request_id}")
            self._complete(request_id, job,
                           f"(stub local · sin claves Groq) Recibido: {last_user}",
                           None, usage={"prompt": 0, "completion": 0,
                                        "total": 0, "calls": 0})
            return
        # Prefijo estático (sistema + tools + historial) y contexto volátil al
        # final: así Groq puede cachear el prefijo entre peticiones.
        messages = compose_messages(history, self._context_block(channel))
        last_user = next((m["content"] for m in reversed(history)
                          if m["role"] == "user"), "")
        usage_total = {"prompt": 0, "completion": 0, "total": 0, "calls": 0}
        for turn in range(MAX_TURNS):
            dlog(self, "PROCESS", f"turn {turn+1}/{MAX_TURNS} request={request_id}")
            content, calls, error, usage = self.groq_completion(messages)
            if usage is not None:
                for key in usage_total:
                    usage_total[key] += usage[key]
            if error is not None:
                dlog(self, "PROCESS", f"groq error={error} request={request_id}")
                self._complete(request_id, job, completion_error_text(error),
                               error, usage_total)
                return
            if not calls:
                dlog(self, "PROCESS", f"final response len={len(content or '')} request={request_id}")
                self._complete(request_id, job, content or "(vacío)", None, usage_total)
                return
            tool_names = [c.get("function", {}).get("name") for c in (calls or [])]
            dlog(self, "PROCESS", f"tool_calls={tool_names} request={request_id}")
            messages.append({"role": "assistant", "content": content or "",
                             "tool_calls": calls})
            for call in calls:
                result = self._handle_tool_call(job, call if isinstance(call, dict) else {})
                call_id = call.get("id", "") if isinstance(call, dict) else ""
                name = (call.get("function", {}).get("name")
                        if isinstance(call, dict) else None)
                dlog(self, "TOOL", f"tool={name} result={tool_log_result(name, result)} "
                                   f"request={request_id}")
                messages.append({"role": "tool", "tool_call_id": call_id,
                                 "content": result})
            # Un único efecto trivial ya trae su respuesta: no gastes otro turno.
            if len(calls) == 1:
                reply = direct_reply(calls, result, tool_result_status(result),
                                     last_user)
                if reply is not None:
                    dlog(self, "PROCESS",
                         f"direct reply len={len(reply)} request={request_id}")
                    self._complete(request_id, job, reply, None, usage_total)
                    return
        dlog(self, "PROCESS", f"max turns reached request={request_id}")
        self._complete(request_id, job, completion_error_text("max_turns"),
                       "max_turns", usage_total)

    # -- Telegram --------------------------------------------------------
    def _telegram_call(self, method: str, payload: dict, timeout: int) -> dict:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{TELEGRAM_API}/bot{self.cfg['token']}/{method}", data=data,
            headers={"Content-Type": "application/json",
                     "User-Agent": USER_AGENT},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)

    def _send_telegram(self, chat_id: int, text: str, *, log_text: bool = True) -> None:
        # `log_text=False` para avisos de consentimiento: el cuerpo lleva el
        # texto (es la tarjeta), pero el log solo registra su longitud.
        if log_text:
            dlog(self, "TELEGRAM", f"send chat_id={chat_id} text={text[:200]}")
        else:
            dlog(self, "TELEGRAM", f"send chat_id={chat_id} text_len={len(text)}")
        try:
            self._telegram_call("sendMessage", {"chat_id": chat_id, "text": text}, 20)
        except Exception as exc:
            log(f"sendMessage falló ({type(exc).__name__}).")

    def telegram_loop(self) -> None:
        token = self.cfg["token"]
        try:
            me = self._telegram_call("getMe", {}, 20)
            result = me.get("result") or {}
            if result.get("username"):
                with self.lock:
                    self.bot_info = {"id": result.get("id"),
                                     "username": result.get("username"),
                                     "first_name": result.get("first_name")}
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 404):
                # SystemExit en un hilo no detiene el proceso: salida dura.
                log("token de Telegram inválido (getMe 401/404). Relay detenido.")
                os._exit(2)
            log(f"getMe falló ({exc.code}), reintentando.")
        except OSError as exc:
            log(f"sin red para getMe ({exc}), reintentando.")
        log(f"Telegram activo (offset {self.offset}, "
            f"{len(self.cfg['allowed'])} id(s) autorizados).")
        fails = 0
        while True:
            try:
                data = self._telegram_call(
                    "getUpdates",
                    {"offset": self.offset, "timeout": TELEGRAM_POLL_TIMEOUT_S,
                     "allowed_updates": ["message"]},
                    TELEGRAM_POLL_TIMEOUT_S + 10,
                )
            except Exception as exc:  # red o Telegram caídos: backoff y seguir
                fails += 1
                wait = min(60, TELEGRAM_RETRY_S * (2 ** min(fails, 4)))
                log(f"poll falló ({type(exc).__name__}), reintento en {wait}s.")
                time.sleep(wait)
                continue
            fails = 0
            for update in data.get("result", []):
                self.offset = max(self.offset, int(update.get("update_id", 0)) + 1)
                message = update.get("message", {})
                sender = message.get("from", {}).get("id")
                chat_id = message.get("chat", {}).get("id")
                text = (message.get("text") or message.get("caption") or "").strip()
                if not text or sender not in self.cfg["allowed"] or chat_id is None:
                    continue
                text_lower = text.lower().strip()
                # 1. ¿Es una confirmación por texto para una operación pendiente?
                pending = self.find_pending_confirmation_for_chat(chat_id)
                if pending is not None:
                    if text_lower in CONFIRM_WORDS:
                        if self.confirm(pending, "allow_once"):
                            self._send_telegram(
                                chat_id,
                                "✅ Confirmado. Ejecutando la acción…")
                        else:
                            self._send_telegram(
                                chat_id,
                                "❌ La confirmación ya caducó. Pide de nuevo la acción.")
                        continue
                    if text_lower in DENY_WORDS:
                        if self.confirm(pending, "deny"):
                            self._send_telegram(
                                chat_id,
                                "❌ Denegado. Acción cancelada.")
                        else:
                            self._send_telegram(
                                chat_id,
                                "⚠️ No había confirmación pendiente para denegar.")
                        continue
                    # Texto no reconocido: pedir claridad sin crear nueva petición
                    self._send_telegram(
                        chat_id,
                        "Hay una acción pendiente esperando tu confirmación. "
                        "Responde «sí» / «adelante» para aceptar o «no» para denegar.")
                    continue
                # 2. No hay confirmación pendiente: procesar como petición nueva.
                try:
                    self.receive(text, "telegram", chat_id)
                except ValueError:
                    pass
            self._save_offset()


def make_handler(brain: Brain, networks, status: dict,
                 sysmon: system_monitor.SystemMonitor):
    # `networks` es la lista de redes permitidas (LAN + extras). Se sigue
    # aceptando una única red suelta por compatibilidad con llamadas antiguas.
    if isinstance(networks, (ipaddress.IPv4Network, ipaddress.IPv6Network)):
        networks = [networks]
    # RELAY_CORS_ORIGIN Puede llevar varios orígenes separados por comas
    # (dev 5173 del app + dev 5174 del panel): se devuelve SOLO el Origin que
    # hace petición si está en la lista (formato válido de CORS multi-origen).
    allowed_origins = [o.strip() for o in brain.cfg["cors_origin"].split(",")
                       if o.strip()]

    class Handler(BaseHTTPRequestHandler):
        server_version = "AtlasRelay/3"
        # HTTP/1.1 mantiene la conexión (keep-alive): el panel sondea varias
        # rutas cada 2 s y así no paga un handshake nuevo en cada petición.
        # El timeout cierra las conexiones ociosas para no dejar hilos colgados.
        protocol_version = "HTTP/1.1"
        timeout = 15

        def _cors(self) -> None:
            origin = self.headers.get("Origin", "")
            if origin and origin in allowed_origins:
                self.send_header("Access-Control-Allow-Origin", origin)

        _CONTENT_TYPES = {".html": "text/html", ".js": "text/javascript",
                          ".css": "text/css", ".svg": "image/svg+xml",
                          ".png": "image/png", ".ico": "image/x-icon",
                          ".json": "application/json", ".map": "application/json",
                          ".woff2": "font/woff2", ".txt": "text/plain"}

        def log_message(self, *args: object) -> None:
            pass  # Los accesos no se registran (menos ruido, sin IPs en logs).

        def _lan_only(self) -> bool:
            try:
                client = ipaddress.ip_address(self.client_address[0])
            except ValueError:
                return False
            if client.is_loopback:
                return True
            return client_allowed(self.client_address[0], networks)

        def _json(self, status_code: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def _panel_file(self, relpath: str) -> None:
            """Sirve los estáticos del panel (ruta dentro de PANEL_DIST_DIR)."""
            relpath = relpath.split("?", 1)[0].split("#", 1)[0]
            target = os.path.realpath(os.path.join(sysmon.panel_dist, relpath))
            if target == sysmon.panel_dist or not os.path.isdir(sysmon.panel_dist):
                # /panel/ (raíz) o ruta fuera de la raíz → index.html o 404.
                if relpath != "":
                    self._json(404, {"ok": False, "error": "not_found"})
                    return
                target = os.path.join(sysmon.panel_dist, "index.html")
            if not os.path.isfile(target):
                self._json(404, {"ok": False, "error": "not_found"})
                return
            try:
                with open(target, "rb") as fh:
                    body = fh.read()
            except OSError:
                self._json(500, {"ok": False, "error": "panel_read_failed"})
                return
            ext = os.path.splitext(target)[1].lower()
            self.send_response(200)
            self.send_header("Content-Type",
                             self._CONTENT_TYPES.get(ext, "application/octet-stream"))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict | None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return None
            if length <= 0 or length > MAX_BODY_BYTES:
                return None
            try:
                return json.loads(self.rfile.read(length))
            except ValueError:
                return None

        def do_OPTIONS(self) -> None:  # noqa: N802 (firma de BaseHTTPRequestHandler)
            if not self._lan_only():
                self._json(403, {"ok": False, "error": "same_network_only"})
                return
            self.send_response(204)
            self._cors()
            if self.headers.get("Origin", "") in allowed_origins:
                self.send_header("Access-Control-Allow-Methods", "GET, POST")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802 (firma de BaseHTTPRequestHandler)
            if not self._lan_only():
                self._json(403, {"ok": False, "error": "same_network_only"})
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/panel" or parsed.path.startswith("/panel/"):
                self._panel_file(parsed.path[len("/panel/"):])
                return
            if parsed.path == "/v1/health":
                with brain.lock:
                    queued = len(brain.events)
                    inflight = len(brain.inflight)
                bot = dict(brain.bot_info) if brain.bot_info else {}
                self._json(200, {"ok": True, "telegram": status["telegram"],
                                 "llm": status["llm"], "calendar": brain.calendar_status(),
                                 "events": queued, "queue": brain.jobs.qsize(),
                                 "inflight": inflight, "bot": bot})
                return
            if parsed.path == "/v1/system":
                self._json(200, sysmon.snapshot())
                return
            if parsed.path == "/v1/thermal":
                self._json(200, thermal.snapshot())
                return
            if parsed.path == "/v1/thermal/history":
                query = urllib.parse.parse_qs(parsed.query)
                try:
                    hours = int(query.get("hours", ["24"])[0])
                    if not 1 <= hours <= thermal.MAX_HISTORY_HOURS:
                        raise ValueError
                except ValueError:
                    self._json(400, {"ok": False, "error": "bad_hours"})
                    return
                self._json(200, {"hours": hours,
                                 "points": thermal.history(hours)})
                return
            if parsed.path == "/v1/hub":
                self._json(200, {"ok": True, "thermal": thermal.snapshot(),
                                 "system": sysmon.snapshot()})
                return
            if parsed.path == "/v1/session":
                self._json(200, {"session": brain.get_snapshot(),
                                 "cursor": brain.current_seq()})
                return
            if parsed.path == "/v1/calendar/calendars":
                try:
                    calendars = brain.calendar_calendars()
                except atlas_caldav.CalDAVError as exc:
                    if str(exc) == "no configurado":
                        self._json(501, {"ok": False, "error": "calendar_not_configured"})
                    else:
                        self._json(502, {"ok": False, "error": "calendar_upstream"})
                    return
                self._json(200, {"calendars": calendars})
                return
            if parsed.path == "/v1/calendar/upcoming":
                query = urllib.parse.parse_qs(parsed.query)
                try:
                    days = int(query.get("days", ["7"])[0])
                    if not 1 <= days <= 31:
                        raise ValueError
                except ValueError:
                    self._json(400, {"ok": False, "error": "bad_days"})
                    return
                calendar_id = query.get("calendar", [None])[0] or None
                try:
                    events = brain.calendar_upcoming(days, calendar_id)
                except atlas_caldav.CalDAVError as exc:
                    if str(exc) == "no configurado":
                        self._json(501, {"ok": False, "error": "calendar_not_configured"})
                    else:
                        self._json(502, {"ok": False, "error": "calendar_upstream"})
                    return
                self._json(200, {"events": events})
                return
            if parsed.path == "/v1/events":
                query = urllib.parse.parse_qs(parsed.query)
                try:
                    since = int(query.get("since", ["0"])[0])
                    if since < 0:
                        raise ValueError
                except ValueError:
                    self._json(400, {"ok": False, "error": "bad_since"})
                    return
                self._json(200, {"events": brain.events_since(since)})
                return
            if parsed.path == "/v1/logs":
                query = urllib.parse.parse_qs(parsed.query)
                try:
                    tail = int(query.get("tail", ["100"])[0])
                    if tail < 1 or tail > 10000:
                        raise ValueError
                except ValueError:
                    self._json(400, {"ok": False, "error": "bad_tail"})
                    return
                try:
                    with open(brain.log_path, encoding="utf-8") as fh:
                        lines = fh.readlines()
                except OSError:
                    lines = []
                tail_lines = lines[-tail:]
                self._json(200, {"lines": [ln.rstrip("\n") for ln in tail_lines],
                                 "total": len(lines)})
                return
            if parsed.path == "/v1/stats":
                with brain.lock:
                    usage = dict(brain.token_usage)
                    usage["by_model"] = {k: dict(v) for k, v in brain.token_usage["by_model"].items()}
                self._json(200, {"token_usage": usage})
                return
            if parsed.path == "/v1/hefesto/status":
                self._json(200, brain.hefesto_status())
                return
            self._json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802 (firma de BaseHTTPRequestHandler)
            if not self._lan_only():
                self._json(403, {"ok": False, "error": "same_network_only"})
                return
            path = urllib.parse.urlparse(self.path).path
            payload = self._read_json()
            if payload is None:
                self._json(400, {"ok": False, "error": "bad_body"})
                return
            if path == "/v1/send":
                content = payload.get("content", "")
                source = payload.get("source", "local")
                if not isinstance(content, str) or not content.strip():
                    self._json(400, {"ok": False, "error": "empty_message"})
                    return
                if source not in ("local", "telegram"):
                    self._json(400, {"ok": False, "error": "bad_source"})
                    return
                try:
                    ids = brain.receive(content, source)
                except ValueError:
                    self._json(400, {"ok": False, "error": "empty_message"})
                    return
                self._json(200, {"ok": True, **ids})
                return
            if path == "/v1/cancel":
                request_id = payload.get("requestId", "")
                if not isinstance(request_id, str) or not request_id:
                    self._json(400, {"ok": False, "error": "bad_request"})
                    return
                cancelled = brain.cancel(request_id)
                self._json(200, {"ok": True, "cancelled": cancelled})
                return
            if path == "/v1/confirm":
                request_id = payload.get("requestId", "")
                decision = payload.get("decision", "")
                if not isinstance(request_id, str) or not request_id:
                    self._json(400, {"ok": False, "error": "bad_request"})
                    return
                if decision not in ("allow_once", "deny"):
                    self._json(400, {"ok": False, "error": "bad_decision"})
                    return
                accepted = brain.confirm(request_id, decision)
                self._json(200, {"ok": True, "accepted": accepted})
                return
            if path == "/v1/hefesto/suspend":
                self._json(200, brain.hefesto_suspend())
                return
            if path == "/v1/system/asks":
                kind = payload.get("kind", "")
                if kind == "service":
                    unit = str(payload.get("unit", ""))
                    verb = str(payload.get("verb", ""))
                    allowed, _scope = sysmon.can_act(unit, verb)
                    if not allowed:
                        self._json(403, {"ok": False, "error": "action_not_allowed"})
                        return
                    detail = {"kind": "service", "unit": unit, "verb": verb,
                              "scope": "system"}
                    summary = f"systemctl {verb} {unit}"
                elif kind == "cancel_all":
                    detail = {"kind": "cancel_all"}
                    summary = "Cancelar TODAS las peticiones en vuelo"
                else:
                    self._json(400, {"ok": False, "error": "bad_kind"})
                    return
                op_id = sysmon.ops.create(kind, summary, detail)
                dlog(brain, "PANEL", f"asks kind={kind} summary={summary}")
                self._json(200, {"ok": True, "op": op_id, "kind": kind,
                                 "summary": summary})
                return
            if path == "/v1/system/resolve":
                op_id = payload.get("op", "")
                decision = payload.get("decision", "")
                if not isinstance(op_id, str) or not op_id:
                    self._json(400, {"ok": False, "error": "bad_request"})
                    return
                if decision not in ("allow_once", "deny"):
                    self._json(400, {"ok": False, "error": "bad_decision"})
                    return
                entry = sysmon.ops.consume(op_id)
                if entry is None:
                    self._json(404, {"ok": False, "error": "expired_or_unknown"})
                    return
                if decision == "deny":
                    dlog(brain, "PANEL", f"deny op={op_id} summary={entry['summary'][:120]}")
                    self._json(200, {"ok": True, "executed": False, "denied": True})
                    return
                detail = entry["detail"]
                if detail["kind"] == "service":
                    result = sysmon.run_service_action(detail["unit"],
                                                       detail["verb"])
                else:  # cancel_all
                    result = {"ok": True, "cancelled": brain.cancel_all()}
                dlog(brain, "PANEL",
                     f"execute kind={detail['kind']} ok={result.get('ok')}")
                self._json(200, {"ok": True, "executed": True, "result": result})
                return
            if path == "/v1/system/cancel_all":
                count = brain.cancel_all()
                self._json(200, {"ok": True, "cancelled": count})
                return
            self._json(404, {"ok": False, "error": "not_found"})

    return Handler


def load_dotenv(path: str = ".env") -> None:
    """Carga `.env` en os.environ si existe. No pisa variables ya definidas.

    Solo stdlib: formato `KEY=VALUE`, comentarios con `#`, sin comillas
    complejas. Cualquier variable ya presente en el entorno (por ejemplo al
    lanzar con `RELAY_PORT=9000 python3 …`) tiene prioridad.
    """
    if not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
    except OSError:
        return
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if not key or key in os.environ:
            continue
        # Quitar comentarios en línea (todo lo que va tras #, salvo que esté
        # entre comillas). Formato estándar de .env.
        if "#" in value and not (len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]):
            value = value.split("#", 1)[0].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ[key] = value


@contextmanager
def hefesto_listener(hosts, data_dir: str):
    # Acepta un único host como string (compatibilidad) o una lista de hosts.
    if isinstance(hosts, str):
        hosts = [hosts]
    names = ("HEFESTO_PORT", "HEFESTO_TLS_CERT", "HEFESTO_TLS_KEY",
             "HEFESTO_TLS_CA", "HEFESTO_PEERS_FILE")
    if not any(name in os.environ for name in names):
        yield None
        return
    if not all(os.environ.get(name, "").strip() for name in names):
        fail_config("Hefesto requiere puerto, certificado, clave, CA y registro de pares.")
    try:
        port = int(os.environ["HEFESTO_PORT"])
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        fail_config("Puerto de Hefesto inválido.")

    with ExitStack() as resources:
        servers = []
        try:
            peers = hefesto.load_peers(os.environ["HEFESTO_PEERS_FILE"])
            devices = {peer.device_id for peer in peers.values()
                       if peer.role == "device"}
            if len(devices) > 1:
                fail_config("El registro de pares de Hefesto solo admite un dispositivo.")
            device_id = next(iter(devices)) if devices else None
            journal = hefesto.Journal(os.path.join(data_dir, "hefesto.sqlite"))
            resources.callback(journal.close)
            for h in hosts:
                srv = hefesto.create_server(
                    (h, port), journal, peers,
                    certfile=os.environ["HEFESTO_TLS_CERT"],
                    keyfile=os.environ["HEFESTO_TLS_KEY"],
                    cafile=os.environ["HEFESTO_TLS_CA"],
                )
                servers.append(srv)
                # Registrar el cierre nada más crear: si un host posterior
                # falla, los ya creados se cierran al salir del ExitStack.
                resources.callback(srv.server_close)
        except (OSError, ValueError, sqlite3.Error):
            fail_config("Configuración segura de Hefesto no disponible.")
        lifecycle = threading.Lock()
        stopping = threading.Event()
        serving = [threading.Event() for _ in servers]
        threads: list[threading.Thread] = []

        def make_serve(srv, started: threading.Event):
            def serve():
                with lifecycle:
                    if stopping.is_set():
                        return
                    started.set()
                srv.serve_forever()
            return serve

        def stop():
            with lifecycle:
                stopping.set()
                started = [srv for srv, ev in zip(servers, serving)
                           if ev.is_set()]
            for srv in started:
                srv.shutdown()
            for thread in threads:
                if thread.ident is not None:
                    thread.join()

        # También cubre una interrupción dentro de start(), antes de entrar al with.
        resources.callback(stop)
        for srv, started in zip(servers, serving):
            thread = threading.Thread(target=make_serve(srv, started),
                                      name="hefesto-https", daemon=True)
            threads.append(thread)
            thread.start()
        log("Hefesto: listener mTLS habilitado (solo eco).")
        yield {"journal": journal, "device_id": device_id}


def main() -> int:
    load_dotenv()
    cfg = read_env()
    os.makedirs(cfg["data_dir"], exist_ok=True)

    if cfg["host"]:
        host = cfg["host"]
    else:
        # Autodetección: si el arranque pilla la red a medias (Wi-Fi/DHCP lento
        # tras un reinicio), `lan_ip()` cae a loopback y el relay quedaría
        # inalcanzable para el panel y el frontal. Reintentamos hasta 60 s y,
        # si sigue sin haber IP LAN, fallamos para que systemd reintente.
        host = lan_ip()
        waited = 0
        while ipaddress.ip_address(host).is_loopback and waited < 60:
            log("sin IP LAN aún; reintentando autodetección en 2 s…")
            time.sleep(2)
            waited += 2
            host = lan_ip()
        if ipaddress.ip_address(host).is_loopback:
            fail_config("no se pudo autodetectar la IP LAN (¿red no lista al arrancar?)")
    hosts = list(dict.fromkeys([host] + cfg["extra_hosts"]))
    for h in hosts:
        try:
            ipaddress.ip_address(h)
        except ValueError:
            fail_config(f"RELAY_HOST/RELAY_EXTRA_HOSTS no es una IP válida: {h!r}")
    networks = [ipaddress.ip_network(h + "/24", strict=False) for h in hosts]
    for n in cfg["allow_networks"]:
        try:
            networks.append(ipaddress.ip_network(n, strict=False))
        except ValueError:
            fail_config(f"RELAY_ALLOW_NETWORKS no es una red válida: {n!r}")

    brain = Brain(cfg)
    status = {
        "telegram": "enabled" if cfg["token"] else "disabled",
        "llm": "groq" if cfg["groq_keys"] else "stub",
    }
    if cfg["token"] and not cfg["allowed"]:
        fail_config("Con bot activo, TELEGRAM_ALLOWED_USER_IDS no puede estar vacío.")
    if not cfg["token"]:
        log("sin TELEGRAM_BOT_TOKEN: Telegram desactivado (canal local + API).")
    fallbacks = ", ".join(cfg["groq_fallback_models"]) or "ninguno"
    log(f"llm: {status['llm']} ({len(cfg['groq_keys'])} claves; "
        f"fallback: {fallbacks}).")

    sysmon = system_monitor.SystemMonitor(
        log_panel=lambda _kind, message: dlog(brain, "PANEL", message))
    brain.sysmon = sysmon

    handler = make_handler(brain, networks, status, sysmon)
    servers = [ThreadingHTTPServer((h, cfg["port"]), handler) for h in hosts]
    http_threads: list[threading.Thread] = []
    with ExitStack() as stack:
        for srv in servers:
            stack.callback(srv.server_close)
            thread = threading.Thread(target=srv.serve_forever, daemon=True,
                                      name="relay-http")
            thread.start()
            # shutdown registrado tras start(): solo se llama si el hilo llegó
            # a arrancar (shutdown sin serve_forever bloquearía para siempre).
            stack.callback(srv.shutdown)
            http_threads.append(thread)
        with hefesto_listener(hosts, cfg["data_dir"]) as hefesto_ctx:
            if hefesto_ctx is not None:
                brain.hefesto_start(hefesto_ctx["journal"], hefesto_ctx["device_id"])
            threading.Thread(target=brain.worker, daemon=True, name="brain-worker").start()
            if cfg["token"]:
                threading.Thread(target=brain.telegram_loop, daemon=True,
                                 name="telegram-poll").start()
            log(f"escuchando en {', '.join(hosts)}:{cfg['port']} "
                f"(redes {', '.join(str(n) for n in networks)}).")
            log(f"panel estático en /panel/ ({sysmon.panel_dist}).")
            try:
                for thread in http_threads:
                    thread.join()
            except KeyboardInterrupt:
                pass
            finally:
                brain.hefesto_stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
