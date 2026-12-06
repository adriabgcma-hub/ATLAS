# API del cerebro (relay Python)

Frontera HTTP entre el cerebro (`server/atlas_relay.py`) y sus clientes
(app Tauri vía núcleo Rust, frontal web en dev). Todo JSON, todo **solo en
la red local**: fuera de loopback o del mismo /24 responde `403
same_network_only`. Sin autenticación adicional: la red local ES el perímetro.

Base por defecto en clientes: `http://atlas-hub.local:8765` (ver
`ATLAS_RELAY_URL`). El relay **no escucha en loopback**: se enlaza a la IP LAN
de `atlas-hub` (autodetectada) y el acceso se hace por su nombre `.local` o
por la IP LAN del momento. `127.0.0.1` solo aparece en ejemplos de caída local.

Transporte: **HTTP/1.1 con keep-alive** (el servidor cierra conexiones ociosas
tras 15 s). Todas las respuestas llevan `Content-Length`; el `204` de CORS no
tiene cuerpo. El panel sondea cada 2 s, así que reutiliza la conexión y evita
pagar un TCP nuevo (y el intento IPv6 del nombre `.local`) en cada petición.

## Eventos y tipos

Los eventos usan los mismos nombres y formas que `contracts.md`:

- `session.state_changed` → `{requestId, sessionId, timestamp, state, message?}`
- `conversation.message_appended` → `{requestId, sessionId, timestamp, role, content, source}`

En `/v1/events` cada evento lleva además `seq` (cursor monótono) y `kind`
(`message` | `state` | `tool` | `confirmation` | `confirmation_resolved`).

## Endpoints

### `GET /v1/health`

```json
{"ok": true, "telegram": "enabled|disabled", "llm": "groq|stub",
 "calendar": "enabled|standby|disabled", "events": 5, "queue": 0, "inflight": 0,
 "bot": {"id": 123, "username": "atlas_bot", "first_name": "Atlas"}}
```

`queue` e `inflight` son peticiones en cola/en vuelo; `bot` solo aparece con
`TELEGRAM_BOT_TOKEN` configurado (identidad `getMe`, se captura al arrancar).

### `GET /v1/session`

```json
{"session": {"sessionId": "ses-…", "state": "completed", "messages": […] } | null,
 "cursor": 5}
```

`cursor` es el `seq` vivo: el cliente arranca ahí para no re-jugar historia.

Cada mensaje persistido lleva el `requestId` de su interacción: la petición del
usuario y la respuesta del assistant comparten id (se distinguen por `role`).
Así la hidratación conserva la identidad de los mensajes que el cliente ya
recibió por eventos y no los vuelve a representar.

### `GET /v1/events?since=N`

```json
{"events": [{"seq": 6, "kind": "message", …}]}
```

`since < 0` → `400 bad_since`.

### `GET /v1/logs?tail=N`

Log detallado del relay (respuestas, tokens, tools, interacciones, Telegram).

```json
{"lines": ["2026-… [PROCESS] start request=…", …], "total": 1234}
```

`tail` 1..10000 (defecto 100). Archivo: `temp/atlas-relay/relay.log`.

### `GET /v1/stats`

Consumo acumulado de tokens (Groq).

```json
{"token_usage": {"prompt": 1234, "completion": 567, "total": 1801,
  "calls": 5, "by_model": {"openai/gpt-oss-120b": {"prompt": …, "completion": …, "total": …, "calls": …}}}}
```

El log detallado se escribe en `temp/atlas-relay/relay.log` (categorías:
RECEIVE, PROCESS, LLM, TOOL, COMPLETE, CANCEL, CONFIRM, TELEGRAM, LOCAL_REPLY,
PANEL).

### `GET /v1/system`

Snapshot best-effort del host atlas-hub (con caché de 3 s), fuente del panel:

```json
{"generated_at": "…",
 "units": [{"unit": "ssh.service", "description": "OpenBSD Secure Shell server",
            "load": "loaded", "active": "active", "sub": "running",
            "since": "Fri 2026-…", "pid": 123, "mem_bytes": 143000000,
            "actionable": false},
           {"unit": "atlas-relay.service", …}],
 "ports": [{"port": 8765, "address": "192.168.100.26", "service": "atlas-relay"}],
 "resources": {"mem_used_pct": 37, "disk_root": {"total": 111654973440, "free": 94074470400},
               "uptime_s": 16271, "load_1": 2.7, "temp_c": 70.0,
               "battery": {"cap_pct": 42, "status": "Full"}, "ac_connected": true},
 "actions": {"verbs": ["start", "stop", "restart"],
             "system_units": ["avahi-daemon.service", …]}}
```

Nada de esto es de la conversación: es observación del host (subprocesos con
timeout; un fallo de fuente degrada a `null`/vacío sin matar el endpoint). La
IP LAN del ejemplo es ilustrativa (puede cambiar): en URLs y clientes se usa
siempre el nombre, `atlas-hub.local`.

### `GET /v1/thermal`

Estado térmico actual de atlas-hub (solo lectura, lee sysfs directamente):

```json
{"generated_at": "…",
 "cpu": {"package_c": 47.0, "max_c": 48.0,
         "cores": [{"label": "Package id 0", "celsius": 47.0}, …]},
 "pch": {"label": "pch_wildcat_point", "celsius": 44.5},
 "battery": {"celsius": 29.1, "cap_pct": 44, "status": "Full",
             "cycles": 722, "health_pct": 89.0},
 "fan": {"rpm": 1293, "manual": 1, "min_rpm": 1299, "max_rpm": 6199},
 "curve": {"min_fan1_speed": 1300, "max_fan1_speed": 6200,
           "low_temp": 45, "high_temp": 50, "max_temp": 80,
           "polling_interval": 2},
 "cpu_limits": {"no_turbo": 1, "max_perf_pct": 90,
                "governor": "schedutil", "cur_freq_khz": 2700000},
 "resources": {"load": [0.1, 0.2, 0.3], "mem_used_pct": 37,
               "disk_free_b": 98000000000, "uptime_s": 360000},
 "alerts": {"level": "ok", "updated_at": "…", "services_stopped": false,
            "fan_fault": false, "package_c": 47.0, …}}
```

Cualquier fuente ausente degrada a `null`; el endpoint no falla.

### `GET /v1/thermal/history?hours=N`

Series escritas por `atlas-thermal` (1 muestra/30 s, 7 días):

```json
{"hours": 24, "points": [{"ts": 1795985022, "pkg": 47.0, "pch": 42.5,
                          "bat": 28.9, "rpm": 1299}]}
```

`hours` 1..168 (defecto 24); los puntos se deciman a ~720 sin perder el
último. Sin histórico → `points: []`.

### `GET /v1/hub`

Resumen para el panel: `{"ok": true, "thermal": {…}, "system": {…}}` (los dos
snapshots anteriores). Los sondeos de `/v1/system` pueden tardar hasta ~2 s por
servicio.

### `POST /v1/system/asks`

Pide una **acción** y devuelve su op-id (doble confirmación del panel). Body:

```json
{"kind": "service", "unit": "avahi-daemon.service", "verb": "restart"}
```

- `kind: "service"`: unidad systemd de sistema en la lista blanca
  (`PANEL_ACTION_UNITS`, p. ej. `atlas-relay.service` algún día, cuando haya
  reglas polkit para `atlas` en atlas-hub); verb ∈ `start|stop|restart`.
  Fuera de lista → `403 action_not_allowed`.
- `kind: "cancel_all"`: cancela TODAS las peticiones en vuelo del cerebro.

Respuesta: `{"ok": true, "op": "op-…", "kind": "…", "summary": "systemctl restart docker.service"}`
El op-id caduca en 30 s y vale una sola vez.

### `POST /v1/system/resolve`

Body: `{"op": "op-…", "decision": "allow_once"|"deny"}`.

- `deny` → `{"ok": true, "executed": false, "denied": true}`.
- `allow_once` → `{"ok": true, "executed": true, "result": {"ok": true, "rc": 0, …}}`.
- op inexistente/caducada → `404 expired_or_unknown` (se consume al resolver).

Todo queda en `relay.log` con categoría `PANEL` (asks/deny/execute).

### `POST /v1/system/cancel_all`

Atajo sin doble confirmación (es lógica interna del cerebro):
`{"ok": true, "cancelled": N}`. El panel prefieres el flujo asks/resolve con
`kind: "cancel_all"` para que salga la tarjeta ámbar.

### `GET /panel/*`

Estáticos del panel (build Vite de `apps/panel/dist`; base `/panel/`).
`GET /panel/` sirve `index.html`. 404 JSON si no hay build. Solo LAN.

### `POST /v1/send`

Body: `{"content": "…", "source": "local"|"telegram"}` (defecto `local`).

```json
{"ok": true, "requestId": "req-…", "sessionId": "ses-…"}
```

Errores: `400 empty_message` (vacío), `400 bad_source`, `400 bad_body`.

Comandos de chat (respuesta local, sin Groq). Se reconoce el primer token sin
distinguir mayúsculas; cualquier texto que empiece por `/` se trata como
comando y **no** llega al modelo. Un comando desconocido responde con el aviso
y la ayuda.

| Comando | Alias | Respuesta |
| --- | --- | --- |
| `/clear` | `/limpiar` | Reinicia la conversación (sesión nueva y vacía). |
| `/help` | `/ayuda` | Lista de comandos y flujo de permisos. |
| `/log` | `/registro` | Últimas 5 interacciones y consumo de tokens. |
| `/hub` | `/estado` | Temperaturas, ventilador, curva, carga, batería, servicios y alertas del hub. |
| `/cancel` | `/cancela` | Cancela la petición en curso («Cancelada la petición en curso.» o «No hay nada en curso.»). |

`/log` ordena las interacciones de la más reciente a la más antigua. Por cada
una muestra `requestId`, canal, hora local, mensaje del usuario, tokens
consumidos (`prompt`/`completion`/`total`/`llamadas`) y resultado
(`completada`, `cancelada`, `error (…)`, `local`). Al final, el consumo total,
el desglose por modelo, la sesión activa y el estado de cola/vuelo. El uso por
petición vive en memoria y se poda (no se persiste): tras reiniciar, las
interacciones siguen apareciendo desde `sessions.json`, pero sin desglose de
tokens. `/help` incluye el flujo de confirmaciones y la lista de calendarios
editables. Los comandos valen por ambos canales y no consumen cuota.

### `POST /v1/cancel`

Body: `{"requestId": "req-…"}` → `{"ok": true, "cancelled": true|false}`.
Idempotente: una petición desconocida devuelve `ok` sin efectos.
Interrumpe también una confirmación en espera (equivale a denegar).

### `POST /v1/confirm`

Body: `{"requestId": "req-…", "decision": "allow_once"|"deny"}` →
`{"ok": true, "accepted": true|false}` (`false` también si caducó o no existe).
`decision` inválida → `400 bad_decision`.

### Eventos de confirmación

En `/v1/events` con `kind: "confirmation"`:

```json
{"seq": 8, "kind": "confirmation", "type": "permission.confirmation_required",
 "requestId": "req-…", "sessionId": "ses-…", "timestamp": "…",
 "toolId": "hefesto_terminal", "summary": "Ejecutar una orden autorizada",
 "risk": "write", "expiresAt": "…"}
```

En `/v1/events` con `kind: "confirmation_resolved"` (cuando el usuario
confirma o deniega, por botón o por texto):
```json
{"seq": 9, "kind": "confirmation_resolved", "type": "permission.resolved",
  "requestId": "req-…", "sessionId": "ses-…", "timestamp": "…",
  "decision": "allow_once"|"deny"}
```

## Herramientas (function calling)

El cerebro ofrece el catálogo de `docs/tools.md` al modelo en cada turno
(máx. 8 turnos). Flujo: `tool_calls` → ejecutar lo automático / pedir
confirmación solo a terminal y archivos → respuestas `role: tool` → turno final.
Una cadena de 2+ pasos difíciles usa `atlas_plan`: una única aprobación y
matching exacto de tool y argumentos. El tiempo de la confirmación no consume el
plazo de la operación (30 s + espera). Se piden varias `tool_calls` en el mismo
turno (`parallel_tool_calls`) y `hefesto_system` agrupa hasta 6 `actions`.

### `GET /v1/calendar/calendars`

```json
{"calendars": [{"id": "/…/", "name": "Casa"}]}
```

Sin credenciales → `501 calendar_not_configured`; fallo iCloud → `502 calendar_upstream`.

### `GET /v1/calendar/upcoming?days=N[&calendar=ID]`

```json
{"events": [{"uid": "…", "summary": "Dentista", "start": "…", "end": "…",
             "status": "", "location": "", "calendar": "Casa"}]}
```

`days` 1..31 (defecto 7); fuera de rango → `400 bad_days`. `calendar` es el
`id` de `/v1/calendar/calendars` (URL-encoded) y solo filtra; un id
desconocido devuelve lista vacía. CalDAV es configurable con `CALDAV_URL`:
Apple (iCloud) es la configuración actual; Nextcloud queda disponible si se
revierte con `deploy/atlas-hub/set-nextcloud-env.sh`.

Cada calendario se consulta con un `REPORT` `calendar-query` con
`time-range` (una petición con los cuerpos incluidos); si el servidor no lo
soporta se cae a PROPFIND + GET por evento. Los REPORT de los calendarios se
lanzan **en paralelo** (4 a la vez) para no sumar sus latencias. El `trashbin`
se omite. El recorrido completo tiene un presupuesto de 20 s (los calendarios
que no quepan se omiten) y el resultado se cachea 300 s por rango y calendario.
La ruta HTTP y `calendar_read` consultan por defecto el evento base. Las lecturas
internas de Atlas Vigía piden `expand=True` para recordatorios y resúmenes; la
tool `calendar_read` con `period: next_week` pide exactamente de lunes a lunes.

## Hefesto: listener mTLS separado (activo en atlas-hub, solo pruebas)

Las rutas `/v1/hefesto/*` no existen en este listener HTTP. El protocolo de eco está
especificado en [Hefesto §5](./hefesto-plan.md#5-protocolo-de-base-v1-solo-eco) y vive
exclusivamente en HTTPS con certificados cliente obligatorios. No forma parte del
catálogo del LLM ni del flujo de Telegram.

Desactivado salvo configuración explícita completa de **las cinco** variables:

- `HEFESTO_PORT`: puerto independiente, 1–65535; sin valor por defecto.
- `HEFESTO_TLS_CERT`, `HEFESTO_TLS_KEY`: rutas del certificado/clave del listener.
- `HEFESTO_TLS_CA`: ruta de la CA para verificar certificados cliente.
- `HEFESTO_PEERS_FILE`: JSON externo, mapa de huella SHA-256 hexadecimal minúscula
  del certificado DER a `{role: "device"|"controller", deviceId: "id-opaco"}`.

Una configuración parcial o TLS inválida impide arrancar; nunca degrada a HTTP.
El listener usa el mismo host LAN y proceso del relay, sin helper/autoarranque nuevo.
Autoriza la huella al completar el handshake y antes de procesar HTTP: un certificado
válido de la CA pero fuera del registro se cierra sin respuesta. Cada conexión tiene un
plazo absoluto de 5 s (cerrado también contra un goteo de bytes), controlado por un
vigilante interno que solo vive mientras hay conexiones.
Su hilo, socket y journal se cierran al abandonar el contexto del servidor.
`RELAY_DATA_DIR/hefesto.sqlite` conserva invocaciones y resultados de prueba; no es
un log público ni se sirve por las rutas existentes.

En atlas-hub está activo con fines de prueba (2026-10-28): puerto 8767, certificados
en `/opt/atlas/hefesto` (700), entradas en `.env` y `ufw` limitado a
`192.168.100.0/24`. Verificado desde el Mac: estado mTLS 200, envío con certificado
de dispositivo 403 `forbidden`, HTTP plano cortado y eco completo `succeeded`. Las
credenciales son una PKI de prueba fuera del repo. La app Tauri sí puede delegar
tareas mediante su runtime nativo mTLS; este listener no expone un endpoint de
envío al LLM ni al bot.

## Variables de entorno (nombres; valores solo en `.env` local)

- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USER_IDS`
- `GROQ_API_KEY_1..3`, `GROQ_MODEL` (defecto `openai/gpt-oss-120b`),
  `GROQ_FALLBACK_MODELS` (cadena separada por comas tras 429 en todas las
  claves; defecto `openai/gpt-oss-20b,qwen/qwen3.8-27b`; vacía = sin cadena),
  `GROQ_TEMPERATURE` (defecto `0.7`, rango `0..2`),
  `GROQ_REASONING_EFFORT` (`low`|`medium`|`high`, defecto `low`; ahorra tokens de
  razonamiento) y `GROQ_MAX_COMPLETION_TOKENS` (defecto `600`, rango `128..4096`)
- `RELAY_HOST` (defecto IP LAN), `RELAY_PORT` (defecto `8765`),
  `RELAY_EXTRA_HOSTS` (IPs adicionales, como Tailscale) y
  `RELAY_ALLOW_NETWORKS` (redes CIDR adicionales permitidas),
  `RELAY_DATA_DIR` (defecto `temp/atlas-relay`, dentro del repo),
  `RELAY_CORS_ORIGIN` (vacío = sin CORS; en dev admite lista de orígenes
  separada por comas: sólo se devuelve el Origin que pide si está en la lista)
- `PANEL_*` (panel, ver `server/system_monitor.py`): `PANEL_SYSTEM_UNITS`,
  `PANEL_ACTION_UNITS` (lista blanca de acciones systemd; vacía por defecto
  en atlas-hub hasta instalar reglas polkit para `atlas`), `PANEL_DIST_DIR`
  (build del panel `apps/panel/dist`)
- `CALDAV_USERNAME` (tu Apple ID), `CALDAV_APP_PASSWORD` (contraseña de app)
- `VIGIA_INBOX` (defecto `temp/vigia-inbox` dentro del repo): buzón de eventos
  para `atlas-vigia`; el relay escribe ahí los fallos de turno y las tareas de
  Hefesto en estado desconocido (`atlas.turn_failed`,
  `atlas.hefesto_unknown`).
- `ATLAS_THERMAL_DIR` (histórico y estado térmico; defecto
  `/var/lib/atlas-thermal`)
- `RELAY_TIMEZONE` (defecto `Europe/Madrid`; la hora del contexto sale de aquí,
  nunca de APIs del Mac, para poder correr el servidor donde sea)

## Sistema y contexto (Groq)

Cada llamada lleva un `system` fijo + historial (últimos 6) y el contexto
variable **al final**, adjunto al último mensaje del usuario:

1. **Fijo** (estable entre llamadas → caché de prefijo): identidad de Atlas,
   idioma, tono, concisión, reglas de agenda, apps/webs, ventanas, batching y
   plan. Sin system prompt no hay nada de esto: pedirlo fue decisión explícita.
2. **Variable al final**: fecha/hora desde `RELAY_TIMEZONE` + canal actual
   (`Telegram` | `aplicación`). Se coloca después del historial para no romper
   la caché del prefijo (sistema + tools + historial). Groq cachea por prefijo
   exacto y los tokens cacheados no cuentan para los límites del free tier.

La agenda solo entra vía tools (decisión explícita): el calendario está
conectado al relay, pero el LLM no lo ve hasta que haya herramientas.

## Límites y notas

- Contenido por mensaje: 1..4000 caracteres; cuerpo HTTP máx. 64 KB.
- Cola de eventos: 500 (lo viejo se descarta); historial por sesión: 100
  (a Groq viajan los últimos 6).
- Los eventos no sobreviven al reinicio; sesiones y offset de Telegram sí.
- Groq con 3 claves de **organizaciones distintas** (cuotas independientes):
  rotación **round-robin** en cada llamada y failover al siguiente clave con
  401/403/429/5xx/transporte. Si las tres claves agotan el modelo con 429, el
  mismo turno continúa con `GROQ_FALLBACK_MODELS` (mismos `messages`: no se
  reinicia la tarea ni se re-ejecutan tools); un 404 de un modelo de la cadena
  se salta y el error final sigue siendo `http_429` si hubo rate limit.
  Incidencia conocida: Cloudflare rechaza el UA de urllib → UA propio.
- Límites free tier (verificados 2026-12-04): 1.000 RPD / 30 RPM / 8.000 TPM /
  200.000 TPD **por organización y modelo**, con el catálogo idéntico en las tres
  orgs. Groq anunció que desde 2026-12-14 serán 10 RPM y 100 RPD por modelo y
  organización (Whisper baja a 30 min/h y 2 h/día; tokens sin anuncio). Atlas
  usa tres orgs → hasta 300 RPD en `gpt-oss-120b` y otras 300 en cada modelo de
  la cadena (`gpt-oss-20b`, `qwen3.8-27b`, ambos con tool calling). El relay
  reduce el coste con catálogo compacto (~6,5 KB), contexto volátil al final
  (caché), batching de `hefesto_system`, `parallel_tool_calls`,
  `reasoning_effort=low` y respuesta directa de un único efecto trivial
  (`open_url`, media o teclado). Abrir o mover apps y ventanas no cierra el
  turno, para poder completar peticiones con varias acciones.
  `http_429` y `max_turns` devuelven un mensaje útil en vez de una respuesta
  vacía.
- Telegram por polling saliente con backoff (5 s→60 s); respuestas por
  `sendMessage` directo, también con la app cerrada.
