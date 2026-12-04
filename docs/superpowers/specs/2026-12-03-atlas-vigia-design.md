# Atlas Vigía — diseño

Estado: aprobado en conversación el 2026-12-03. Pendiente de revisión del
usuario y de plan de implementación.

## 1. Objetivo

Atlas deja de ser solo reactivo. Un servicio del hub, **independiente del
relay**, vigila el servidor y el calendario y envía avisos por Telegram:

- Recordatorios de eventos del calendario de **Apple** (iCloud CalDAV),
  que vuelve a ser la fuente de Atlas hasta que la migración a Nextcloud
  esté bien resuelta.
- Resumen diario con agenda, salud del hub y último backup.
- Avisos de acciones del hub: SSH, `sudo`, backup, reinicios/fallos del
  relay y térmica.
- Seguimiento de fallos del propio Atlas y de tareas de Hefesto en estado
  desconocido.

## 2. Alcance

Incluye:

- Servicio nuevo `atlas-vigia.service` (systemd de sistema) en `atlas-hub`.
- Librería compartida de avisos (`atlas_notify.py`) y programa `atlas_vigia.py`.
- Buzón de eventos `/opt/atlas/repo/temp/vigia-inbox` para backup y relay.
- Cambio mínimo en `atlas-backup.sh`, en el relay y en `atlas-relay.service`.
- Configuración versionada de ejemplo y script de despliegue.
- Operación previa: devolver el relay a iCloud (`set-icloud-env.sh`).

No incluye:

- Voz, notificaciones nativas de macOS, webhooks de Telegram ni puertos nuevos.
- Cambios en Hefesto, en sus permisos o en el protocolo v9.
- Migración definitiva a Nextcloud ni espejo Apple→Nextcloud.
- Reescritura del planificador del relay ni de su cola FIFO.
- Suites completas de pruebas del servidor (decisión del usuario): solo
  pruebas nuevas offline y comprobaciones en vivo dirigidas.

## 3. Arquitectura

```
Telegram  <──>  atlas-vigia (usuario atlas)
                  ├── seguidor de journal (ssh, sudo, atlas-*)
                  ├── planificador (recordatorios, resumen diario)
                  ├── estados SQLite /var/lib/atlas-vigia/vigia.db
                  └── buzón /opt/atlas/repo/temp/vigia-inbox
                                           <── backup (root)
                                           <── relay (atlas)

atlas-calendario: iCloud CalDAV (lectura cada 10 min, con backoff)
```

Decisiones cerradas:

- Servicio **independiente del relay**: si el relay cae, la Vigía sigue viva
  y puede avisarlo.
- El relay y la Vigía comparten `atlas_notify.py` para formato, redacción,
  deduplicación y envío.
- La Vigía corre como el usuario `atlas` (no root), con lectura del journal
  vía `SupplementaryGroups=systemd-journal`. Si el grupo no existiera en el
  hub, se usa `adm`; se comprueba en la instalación.
- Solo salida: Telegram (polling/sendMessage saliente) e iCloud CalDAV.
  No hay escucha de red nueva.

## 4. Fuentes de eventos

### 4.1 Journal

Un subproceso `journalctl -f -o json -n 0 -u ssh.service -u atlas-relay.service
-u atlas-backup.service -u atlas-health.service -t sudo` alimenta el parser.
Se guarda `__CURSOR` en SQLite para reanudar sin duplicar; si el cursor deja
de ser válido (rotación), se reanuda con `--since=-15min`.

| Fuente | Regla | Mensaje |
| --- | --- | --- |
| SSH | `MESSAGE` con `Accepted publickey for USER from IP port N` | `SSH: USER desde IP (puerto N).` |
| SSH agrupado | Varios accesos del mismo USER/IP en 60 s | `SSH: N accesos de USER desde IP en 60 s.` |
| SSH fallos | ≥5 fallos del mismo IP en 10 min (opcional) | `SSH: N intentos fallidos desde IP en 10 min.` |
| sudo interactivo | `TTY=pts/…` (o distinto de `unknown`) | `sudo: USER → COMANDO` |
| sudo no interactivo | `TTY=unknown`; agrupado por minuto | `sudo (N): COMANDO1 · COMANDO2 …` |
| Backup | Unidad `atlas-backup.service` | Aviso en directo por el buzón; el journal se usa al arrancar para sembrar el último resultado |
| Relay | Unidad `atlas-relay.service` | `Relay reiniciado (atlas-relay).` / `Relay FALLÓ (código N).` |
| Watchdog | Unidad `atlas-health.service` | `Watchdog: relay reiniciado tras fallos.` |

Los comandos `sudo` se truncan a 180 caracteres y se redactan los patrones
`password`, `passwd`, `token`, `secret`, `api_key`, `credential` y asignaciones
del tipo `CLAVE=valor`. Nunca se envía entorno, salida de comandos ni
contenido de ficheros.

### 4.2 Buzón de eventos

Directorio `/opt/atlas/repo/temp/vigia-inbox` (dueño `atlas`, modo 0700;
vive en el mismo `temp/` que el relay ya usa y puede escribir). Lo crea
`deploy-vigia.sh` con `install -d -o atlas -g atlas -m 700`; el relay también
puede crearlo si falta. Cada evento es un fichero JSON escrito de forma
atómica (temporal + `rename`) y consumido por la Vigía (se renombra a
`.processing` y se borra al terminar). El directorio conserva como máximo
200 ficheros: el emisor descarta los más antiguos si se supera.

```json
{
  "id": "uuid-opcional",
  "kind": "backup.ok",
  "at": "2026-12-06T03:12:04Z",
  "payload": {"stamp": "2026-12-06_031201", "bytes": 251658240, "seconds": 72}
}
```

| kind | Emisor | payload |
| --- | --- | --- |
| `backup.ok` | `atlas-backup.sh` | `stamp`, `bytes`, `seconds`, `dest` |
| `backup.failed` | `atlas-backup.sh` | `stamp`, `error` (última línea, redactada) |
| `backup.skipped` | `atlas-backup.sh` | `reason` (`no_card`, `two_cards`, `bad_device`) |
| `atlas.turn_failed` | relay | `requestId`, `channel`, `code` (`http_429`, `max_turns`, `provider_error`, …) |
| `atlas.hefesto_unknown` | relay | `taskId`, `toolId` |

El relay usa un helper `emit_vigia_event(kind, payload)` en `atlas_notify.py`.
Si el buzón no existe, el relay lo crea; si no puede, registra una línea y
sigue. El backup solo escribe si el directorio ya existe. La unidad del relay
**no cambia**: ya tiene `ReadWritePaths=/opt/atlas/repo/temp` y el buzón vive
dentro. La Vigía abre el buzón al arrancar y procesa lo pendiente.

El contenido de mensajes del usuario, textos de documentos y argumentos de
Hefesto **no** viajan por el buzón.

### 4.3 Backup

`atlas-backup.sh` gana un `trap` de salida que escribe un evento con el
resultado y la duración, sin alterar sus códigos de salida ni sus mensajes:

- Éxito: `backup.ok` con fecha, tamaño y segundos.
- Error: `backup.failed` con la última línea del log (redactada).
- Sin tarjeta / dos tarjetas / dispositivo interno: `backup.skipped` con motivo.
  Por defecto **sí** avisa (`notifySkipped: true`): un backup omitido es una
  copia que no existe y el usuario debe enterarse en el momento.

Para no depender de que la Vigía ya estuviera viva, al arrancar siembra el
último resultado leyendo 120 días del journal de `atlas-backup.service`
(éxito, omisión o `ERROR:`), y mantiene además `last_backup_ok` para avisar si
no hay copia correcta desde hace más de 8 días. Un fallo de systemd sin línea
`ERROR:` también cuenta como backup fallido.

La Vigía envía el recordatorio de rotación física (`hub.backup.rotation`):
domingo 10:00 por defecto, alternando `units` (SD/USB) cada semana según
`anchor`. Es independiente de los eventos de calendario y sobrevive al cambio
a Apple Calendar.

## 5. Calendario y recordatorios

Fuente: iCloud CalDAV, con las mismas variables `CALDAV_*` del relay y el
cliente existente `server/atlas_caldav.py` (solo lectura). El relay sigue
leyendo la misma fuente para el chat; la Vigía mantiene su propio estado de
recordatorios.

- Sondeo cada **10 min** (configurable) con `REPORT` de 48 h por calendario.
  El descubrimiento de calendarios se cachea 6 h.
- Ante `403`/`429` o error de red: backoff 10 → 20 → 40 → 60 min y un único
  aviso al entrar y al salir del backoff. Nunca reintentos en ráfaga.
- Recordatorio por defecto **30 min antes** (lista configurable, p. ej.
  `[60, 10]`). Si el instante ya pasó pero el evento aún está a ≥5 min, se
  envía igual; si no, se omite.
- Eventos de todo el día: sin recordatorio individual; aparecen en el resumen
  diario.
- Recurrencias: clave con `uid` + `recurrence-id` + inicio UTC + offset.
- Cancelados (`STATUS:CANCELLED`) no avisan; cambios de hora recalculan el
  recordatorio pendiente.
- Zona horaria: `RELAY_TIMEZONE` (defecto `Europe/Madrid`), con `zoneinfo`;
  el planificador recalcula cada minuto, así el cambio de hora no descoloca.
- Silencio 23:00–07:00: los recordatorios que caen ahí se descartan; los
  eventos tempranos se cubren en el resumen de las 07:30. Los avisos de
  seguridad del hub **no** respetan el silencio.

## 6. Resumen diario

A las **07:30** (configurable), un mensaje de texto:

1. Agenda de hoy (todo el día primero; luego por hora).
2. Salud del hub: relay activo/parado, temperatura y ventilador si están
   disponibles, servicios observados por el panel y reinicios recientes.
3. Último backup: resultado (OK, omitido con motivo o fallido), fecha y edad,
   próximo disparo del timer y si la unidad `ATLASBACKUP` está conectada; aviso
   si han pasado más de 8 días sin una copia correcta. Si hoy toca rotación, la
   hora y qué unidad conectar.
4. Resumen de acciones del hub de las últimas 24 h: número de accesos SSH,
   comandos `sudo` y reinicios del relay.

Si Telegram falla, reintenta cada 5 min hasta 30 min y luego lo registra sin
reintentar más. Longitud máxima 4096 caracteres; si se excede, se recorta la
agenda y se indica el recorte.

## 7. Avisos de Atlas

- `atlas.turn_failed`: un mensaje por `requestId` y código, con qué pasó y si
  conviene reintentar (p. ej. límite de Groq o `max_turns`).
- `atlas.hefesto_unknown`: una tarea quedó en estado desconocido tras un
  reinicio y **no** se reejecutó; el mensaje lo dice explícitamente.
- Ambos respetan el silencio nocturno y se resumen en el resumen diario si se
  descartaron.
- No se envían mensajes del usuario ni contenido de herramientas.

## 8. Configuración

`/opt/atlas/vigia.json` (dueño `atlas`, modo 600; no se versiona). Ejemplo
versionado en `deploy/server/vigia.example.json`:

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
    "sudo": {"enabled": true, "interactive": "individual", "nonInteractive": "grouped"},
    "backup": {
      "enabled": true,
      "notifySkipped": true,
      "rotation": {
        "enabled": true,
        "weekday": "sunday",
        "at": "10:00",
        "units": ["SD", "USB"],
        "anchor": "2026-12-06"
      }
    },
    "relay": {"enabled": true}
  },
  "atlas": {"turnFailures": true, "hefestoUnknown": true, "respectQuiet": true}
}
```

- `calendars: []` significa todos los calendarios legibles excepto `trashbin`.
- Valores ausentes usan los defaults del programa; un JSON inválido se
  rechaza al arrancar con un error de configuración claro y sin arrancar el
  servicio en bucle de fallos.
- El fichero `.env` del relay se carga con el mismo patrón que el relay
  (lectura simple `CLAVE=VALOR`, sin `eval`). Se reutilizan
  `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USER_IDS`, `CALDAV_*` y
  `RELAY_TIMEZONE`.

## 9. Seguridad y privacidad

- Solo los IDs de `TELEGRAM_ALLOWED_USER_IDS`; si la lista está vacía, no se
  envía nada y se registra un aviso único.
- Token y credenciales nunca se escriben en logs, mensajes ni estado.
- Logs: identificadores, estados, duraciones y códigos; como mucho, un resumen
  del evento. Los títulos de eventos y las IPs solo van al mensaje de
  Telegram, no al log.
- Estado SQLite con permisos 600 en `/var/lib/atlas-vigia`.
- Buzón acotado: se procesan todos los ficheros al arrancar, se descartan los
  de más de 7 días y el emisor mantiene como máximo 200 ficheros.
- Sin `sudo` para la Vigía; sin puertos nuevos; sin `shell=True`; comandos
  externos solo `journalctl` y los binarios de sistema necesarios.

## 10. Estado, deduplicación y fallos

SQLite (`vigia.db`):

- `sent(key TEXT PRIMARY KEY, sent_at TEXT NOT NULL)` — dedupe de
  recordatorios, avisos y resumen; purga a los 30 días.
- `meta(key TEXT PRIMARY KEY, value TEXT)` — cursor de journal, último sondeo,
  estado de backoff, último backup.
- `events_seen(id TEXT PRIMARY KEY, at TEXT NOT NULL)` — idempotencia del
  buzón cuando el evento trae `id`.

Fallos:

| Fallo | Comportamiento |
| --- | --- |
| Telegram caído o 429 | Reintentos con backoff en memoria; descarte logueado tras 5 intentos. Nada se pierde del estado ya marcado como enviado. |
| iCloud caído o limitando | Backoff 10→60 min; un aviso al entrar y otro al recuperar. El resumen diario indica la última actualización correcta. |
| Journal cortado | El subproceso se relanza con 5 s de espera; al reiniciar, reanuda por cursor. |
| Vigía parada | El relay y el backup dejan eventos en el buzón; se procesan al arrancar (los de más de 7 días se descartan). |
| Reloj/DST | Recalcular cada minuto con `zoneinfo`; nunca dormir más de 60 s de una vez. |
| JSON de config inválido | Error explícito y salida; systemd reintenta, pero el mensaje de error queda en journal. |

Límites: 1 mensaje/s por chat y ráfaga de 5; si la cola supera 20 mensajes,
se agrupan los avisos del hub y se descarta el exceso con una nota.

## 11. Despliegue

Ficheros:

- `server/atlas_notify.py` — envío, IDs, redacción, dedupe, rate limit.
- `server/atlas_vigia.py` — journal, buzón, planificador, resumen, estado.
- `deploy/server/atlas-vigia.service` — unidad de sistema.
- `deploy/server/vigia.example.json` — configuración de ejemplo.
- `scripts/deploy-vigia.sh` — instalación (patrón `deploy-healthcheck.sh`).
- `deploy/atlas-hub/set-icloud-env.sh` — operación de calendario (§12).
- Cambios: `deploy/server/atlas-backup.sh` y el helper de eventos en
  `server/atlas_relay.py`. La unidad del relay no cambia.
- Docs: `docs/atlas-hub.md` (§4, §9, §12), `docs/relay-api.md` (variables
  nuevas y fuente CalDAV) y `docs/implementation-plan.md`.

Unidad (resumen):

```ini
[Unit]
Description=Atlas Vigía (avisos proactivos)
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

`deploy-vigia.sh` (como root, con la contraseña de `adria_admin` cuando haga
falta):

1. Comprueba que el repo desplegado contiene los ficheros nuevos.
2. Instala la unidad en `/etc/systemd/system/` y hace `daemon-reload`.
3. Crea `/opt/atlas/vigia.json` desde el ejemplo si no existe (600, `atlas`) y
   el buzón `temp/vigia-inbox` (700, `atlas`).
4. `systemctl enable --now atlas-vigia.service`.
5. Ejecuta `--self-test` (un mensaje de prueba); el programa carga el `.env`
   con su propio lector.
6. Muestra `systemctl is-active`, `journalctl -u atlas-vigia -n 20` y el
   consumo de memoria.

La instalación de la unidad requiere autorización explícita del usuario, como
cualquier servicio nuevo del hub.

## 12. Operación: vuelta al calendario de Apple

Script `deploy/atlas-hub/set-icloud-env.sh` (patrón `set-nextcloud-env.sh`):

1. Pide Apple ID (con el valor actual como sugerencia, si existe) y la
   contraseña de aplicación con entrada oculta; limpia caracteres de control
   de un pegado con bracketed paste.
2. Valida con **un solo** `PROPFIND` a `https://caldav.icloud.com/`
   (espera 207); si falla, no guarda nada.
3. Reescribe en `/opt/atlas/repo/.env`: `CALDAV_URL=https://caldav.icloud.com`,
   `CALDAV_USERNAME`, `CALDAV_APP_PASSWORD` y
   `CALDAV_EDIT_CALENDARS=Exámenes,Eventos,Horario,Deberes`. Conserva
   `PANEL_SERVICE_PROBES` y `PANEL_SYSTEM_UNITS`.
4. Reinicia `atlas-relay`, espera y comprueba `/v1/health`.
5. Verificación manual: **una** llamada a `/v1/calendar/calendars` y, tras al
   menos un minuto, **una** a `/v1/calendar/upcoming?days=7`. Sin ráfagas.

Requisito externo: el usuario genera una contraseña de aplicación nueva en
appleid.apple.com (la antigua no está en los backups: la migración a Nextcloud
es del 16-nov y el primer backup del 20-nov). La contraseña se teclea en el
hub, nunca por el chat ni en el repositorio.

Consecuencias: Nextcloud conserva los datos migrados pero Atlas deja de
usarlos; los recordatorios de rotación creados allí dejan de verse. Los avisos
de backup pasan a Telegram. `calendar_write` escribirá de verdad en el
calendario de Apple, limitado por `CALDAV_EDIT_CALENDARS`.

## 13. Pruebas y verificación

Offline (nuevas, sin red):

- Parser de journal: SSH aceptado/fallido, `sudo` interactivo y no
  interactivo, reinicio y fallo del relay, watchdog.
- Redacción: contraseñas, tokens, asignaciones y truncado.
- Planificador: offsets, silencio, DST, evento de todo el día, recurrencias,
  recordatorio tardío y ya pasado.
- Dedupe: reinicio del proceso sin duplicar; cursor de journal.
- Rate limit y agrupación; config inválida; buzón con ficheros viejos y
  corruptos.
- CalDAV con cliente simulado: backoff ante 403/429, recuperación y un solo
  aviso por episodio.

En vivo (dirigidas, sin suites completas):

- `--self-test` entrega un mensaje.
- Un login SSH real desde el Mac genera un aviso en <15 s.
- Un `sudo` interactivo en el hub genera un aviso redactado.
- Un reinicio del relay genera su aviso (y la Vigía sigue viva).
- Un backup de prueba (o evento inyectado con `--inject backup.ok`) genera el
  aviso y actualiza el resumen.
- Recordatorio de un evento de prueba (calendario privado) a 30 min.
- Reinicio de la Vigía sin duplicados ni pérdida del cursor.

No se ejecutan las suites completas del servidor (decisión del usuario); las
pruebas nuevas se ejecutan solas y las de Rust/frontend no se tocan.

## 14. Rollback

- `sudo systemctl disable --now atlas-vigia.service` y retirar la unidad.
- El buzón deja de usarse: el relay y el backup escriben en un directorio
  ausente y lo registran, sin fallar.
- El cambio de calendario se revierte volviendo a ejecutar
  `set-nextcloud-env.sh` (existe y sigue funcionando) o reponiendo el `.env`.
- No hay migraciones de datos ni cambios destructivos.

## 15. Criterios de aceptación

- Un login SSH produce un único aviso (o uno agrupado) en menos de 15 s.
- Un `sudo` interactivo produce un aviso con el comando redactado; el no
  interactivo se agrupa por minuto.
- Éxito, fallo y omisión de backup generan su evento; la tarjeta ausente avisa
  salvo que `notifySkipped` sea `false`.
- El resumen muestra el último resultado aunque la Vigía se instalara después
  del backup (siembra desde el journal), el próximo disparo y el estado de la
  unidad; advierte si no hay copia correcta en más de 8 días.
- El domingo configurado se envía un único recordatorio de rotación, alternando
  las dos unidades.
- Un recordatorio se entrega dentro de `pollMinutes + 1` del offset, sin
  duplicados tras reiniciar la Vigía.
- El resumen de las 07:30 incluye agenda, salud, último backup y acciones de
  24 h.
- `atlas.turn_failed` y `atlas.hefesto_unknown` generan un mensaje por
  `requestId`/`taskId`, respetando el silencio.
- Ningún secreto aparece en logs ni en el estado; el proceso escucha en cero
  puertos y consume menos de 128 MB.
- `set-icloud-env.sh` deja el relay leyendo Apple con una sola validación y
  una sola lectura de agenda posterior.

## 16. Riesgos y ajustes previstos

- **Ruido inicial** de SSH/`sudo`: se ajusta tras 48 h (agrupar más, filtrar
  comandos o subir umbrales) sin tocar la arquitectura.
- **Carga de iCloud**: 1 sondeo cada 10 min con 48 h de ventana; si Apple
  limita, el backoff lo absorbe y el resumen lo indica.
- **Térmica duplicada**: `atlas-thermal` ya avisa por su cuenta; en esta
  entrega la Vigía no la toca. Unificarla es un corte posterior.
- **Acceso al journal**: si `systemd-journal` no existe en el hub, la unidad
  usa `adm`; se verifica en la instalación.
- **Limpieza de `temp/`**: si alguien borra el buzón, el relay lo recrea y los
  eventos pendientes se pierden; es aceptable para avisos, no es una auditoría
  durable.
- **Credencial de Apple**: sin contraseña de aplicación nueva no se puede
  hacer el cambio de calendario; es un requisito del usuario, no del diseño.
