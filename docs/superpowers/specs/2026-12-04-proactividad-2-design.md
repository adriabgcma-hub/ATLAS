# Proactividad 2.0 — recordatorios, salud, resumen semanal y afinado

**Fecha:** 2026-12-04
**Estado:** aprobado por el usuario (alcance y decisiones clave)
**Ámbito:** Atlas Vigía (`server/atlas_vigia.py`) y cliente CalDAV
(`server/atlas_caldav.py`), más configuración y documentación.

## 1. Objetivo

Ampliar la Vigía ya desplegada para que, además de SSH/`sudo`/backup/relay y
la agenda de Apple:

1. Avise de los **recordatorios de Apple** (VTODO): los de hoy y los atrasados
   en el resumen, y los que tienen hora con un aviso previo.
2. Avise de la **salud del hub**: servicios caídos al momento; disco y RAM en
   el resumen diario.
3. Envíe un **resumen semanal** los viernes a las 18:00.
4. **Afile los avisos** actuales: silencios por categoría, menos ruido,
   recuperaciones una sola vez y formatos claros.

No se añaden dependencias, puertos ni servicios nuevos. Todo es stdlib sobre
el proceso `atlas-vigia` que ya corre en `atlas-hub`.

## 2. Estado de partida

- La Vigía está instalada y activa en `atlas-hub` desde el 2026-12-04, con
  `User=atlas`, lectura del journal y estado SQLite en
  `/var/lib/atlas-vigia/vigia.db`.
- El relay y la Vigía leen **Apple CalDAV** (`CALDAV_URL=https://caldav.icloud.com`)
  desde el 2026-12-04. La lista de calendarios incluye `Eventos`, `Horario`,
  `Deberes`, `Exámenes`, `Recordatorios ⚠️`, `Familia B&G` y el personal.
- El resumen diario (07:30) ya incluye agenda, relay, temperatura, servicios,
  backup, unidad y rotación.
- El árbol de trabajo parte limpio; si aparecen cambios ajenos (por ejemplo en
  `server/atlas_relay.py` o `docs/relay-api.md`), **no forman parte de este
  trabajo** y no se deben tocar ni commitear aquí.
- Config real: `/opt/atlas/vigia.json` (600, `atlas`). Ejemplo versionado:
  `deploy/server/vigia.example.json`. Secretos solo en `/opt/atlas/repo/.env`.

## 3. Decisiones cerradas con el usuario

| Tema | Decisión |
|---|---|
| Recordatorios | Resumen diario (hoy + atrasados) **y** aviso 10 min antes de los que tienen hora |
| Salud | Servicio caído: aviso inmediato, también de noche. Disco/RAM: solo en el resumen |
| Umbrales | Disco < 20 GB; RAM > 90 % durante 3 comprobaciones; comprobar cada 5 min |
| Resumen semanal | Viernes a las 18:00 |
| Afinado | Silencio por categoría, sin repetir condiciones, recuperaciones una vez, textos claros |
| Spec | Escrito para poder retomar con otra herramienta de IA |

## 4. Recordatorios de Apple (VTODO)

### 4.1 Lectura CalDAV

El cliente `server/atlas_caldav.py` ya descubre calendarios y sus componentes
(`supported-calendar-component-set`) pero descarta la información. Se añadirá:

- `self.components: dict[str, set[str]]` en `CalDAVClient.__init__`.
- En `discover()`, guardar los componentes por `id` de calendario. **No** se
  añaden campos al diccionario público `{id, name}` para no cambiar la API del
  relay (`/v1/calendar/calendars`).
- `def todos(self, calendars: list[str] | None = None,
  days_back: int = 14, days_ahead: int = 7, deadline_s: float = 10.0)
  -> list[dict]`:
  - Descubre si hace falta.
  - Objetivos: calendarios con `VTODO` en `self.components`; si el servidor no
    los anuncia, los que el usuario indique en `todos.calendars`; si la lista
    está vacía, los que se llamen `Recordatorios`/`Reminders` (casefold).
  - Un único `REPORT calendar-query` por calendario objetivo con
    `<C:comp-filter name="VTODO">` y `time-range` (desde `now - days_back`
    hasta `now + days_ahead`), pidiendo `calendar-data` con `<C:expand>`.
  - Si el servidor rechaza `expand` o el `REPORT`, se reintenta **una vez** sin
    `expand` (misma petición, sin bucle). Si aun así falla, se omite ese
    calendario; no se cae el resto.
  - Parseo con `split_vtodos()` y `parse_vtodo()`; se añade `calendar` (nombre)
    y se ordena por vencimiento.
- `parse_vtodo(block) -> dict | None` devuelve, como mínimo:
  `uid`, `summary`, `due`, `due_params`, `start`, `start_params`, `status`,
  `completed`, `priority`, `recurrence_id`, `recurrence_params`, `rrule`.
- `split_vtodos(ical) -> list[str]` con el mismo desplegado de líneas que
  `split_vevents`.
- Filtros:
  - Abiertos: `STATUS` distinto de `COMPLETED`/`CANCELLED` y `COMPLETED` vacío.
  - Si tras expandir queda `RRULE` (el servidor no expandió), se **omite** el
    recordatorio. La primera vez se envía un aviso único
    `Recordatorios recurrentes: N omitidos (el servidor no los expande).`
    guardado con `todos:rrule_notice`; no se repite. V1 no calcula
    recurrencias VTODO.
  - Rango: desde `overdueDays` atrás hasta 7 días adelante.

### 4.2 Resolución de fecha

- `DUE` es la fuente; si falta, `DTSTART`.
- Se reutiliza `resolve_datetime(valor, params, tz)`:
  - `VALUE=DATE` → `date` (todo el día).
  - Fecha/hora con `TZID` o `Z` → `datetime` aware en `RELAY_TIMEZONE`.
- Un recordatorio de todo el día no genera aviso puntual; aparece en el resumen
  del día.
- Un recordatorio con hora genera aviso a `due - advanceMinutes` (+10 min).

### 4.3 Resumen diario

En el mensaje de las 07:30, después de la agenda:

```
Recordatorios: 2 para hoy (Llamar al dentista, Comprar filtro) · 1 atrasado (Renovar DNI).
```

- “Para hoy”: vencen hoy (fecha o fecha/hora), abiertos.
- “Atrasados”: vencidos antes de hoy, abiertos, dentro de `overdueDays`.
- Máximo `maxItems` por grupo (5 por defecto); título recortado a 60 caracteres;
  si hay más: `+N más`.
- Si no hay ninguno, la línea se omite.
- Los recurrentes omitidos no se listan (ver 4.1).

### 4.4 Aviso puntual

- Solo para `datetime` (no `VALUE=DATE`).
- Se evalúa en cada vuelta del planificador (cada 20 s) sobre la lista cacheada;
  la lista se refresca con el sondeo de 10 min.
- Ventana: `due - advanceMinutes <= now <= due + lateGraceMinutes`
  (10 y 10 por defecto). Así un sondeo de 10 min no pierde el aviso.
- Dedupe: clave `todo:<uid>:<due ISO>:<advance>` en la tabla `sent`.
- Silencio: si cae en 23:00–07:00 **no se envía**; queda para el resumen.
- Texto:
  - A tiempo: `Recordatorio: «Llamar al dentista» vence a las 17:30.`
  - Tarde: `Recordatorio: «Llamar al dentista» venció a las 17:30.`
- Sin título: `(sin título)`.

### 4.5 Carga de iCloud

- El sondeo de VTODO usa la misma cadencia que los eventos (10 min) y **una
  petición por calendario VTODO** (normalmente uno: Recordatorios). No se
  consultan todos los calendarios para VTODO.
- Si el `REPORT` con `expand` falla, un único reintento sin `expand`.
- Errores consecutivos: se cuenta; tras 3 seguidos se envía **un** aviso
  `Recordatorios: no se pudieron leer (CalDAV).` y se reintenta en la siguiente
  vuelta. Al recuperarse, no se manda nada (el resumen ya lo refleja).
- Nunca se registran títulos en el state; solo UID/fecha en la clave de dedupe.

## 5. Salud del hub

### 5.1 Comprobación

Nuevo `health_check(now)` en la Vigía, cada `hub.health.intervalMinutes` (5):

- Servicios: `_service_probes()` (ya existe; usa `PANEL_SERVICE_PROBES`).
  - Primera lectura: solo se guarda el estado, sin avisar (evita un aviso en
    cada arranque).
  - `up → down`: `Servicio caído: nextcloud (no responde).` Inmediato, sin
    silencio.
  - `down → up`: `Servicio recuperado: nextcloud.` Inmediato, sin silencio.
  - Condición persistente: no se repite hasta que cambie.
  - Estado en `meta.health:services` (`{name: "up"|"down"}`).
- Disco y RAM: `thermal.resources()` (ya existe en `server/thermal.py`).
  - Disco bajo: `disk_free_b < diskFreeGb * 1e9`, durante `diskChecks` (2)
    comprobaciones seguidas.
  - RAM alta: `mem_used_pct > ramUsedPct` (90), durante `ramChecks` (3).
  - Solo actualizan flags/contadores en `meta`; **no envían mensajes**. El
    resumen diario los muestra.
  - Contadores en `meta.health:disk_count`, `health:ram_count`; flags
    `health:disk_low`, `health:ram_high`.

### 5.2 Resumen diario

La línea de salud del resumen incluye relay, temperatura y servicios, y añade
disco/RAM:

```
Salud: relay activo · nextcloud up · jellyfin up · disco 45 GB libres · RAM 62 %.
```

Si los flags están activos, añade una línea de aviso:

```
⚠️ Disco bajo: 18 GB libres (umbral 20).
⚠️ RAM alta: 92 % (umbral 90).
```

La temperatura sigue bajo responsabilidad de `atlas-thermal`; la Vigía no
duplica sus umbrales.

## 6. Resumen semanal

### 6.1 Disparo

- `briefing.weekly = {"enabled": true, "weekday": "friday", "at": "18:00"}`.
- Se envía una vez por fecha (`weekly:<YYYY-MM-DD>` en `sent`).
- Si la Vigía arranca después de la hora ese viernes, se envía al arrancar.

### 6.2 Contenido

```
Atlas — resumen semanal (01/12–07/12)

Agenda de la semana:
· lun 01: ...
· mié 03: ...

Recordatorios: 3 esta semana · 1 atrasado.
Backup: OK el dom 29/11 03:37 · 251M · próximo dom 06/12 03:50.
Salud: servicios al día · disco 45 GB · RAM 62 % · temperatura máx. 63 °C.
Acciones: 12 ssh · 4 sudo · 2 reinicios del relay.
```

- Agenda: eventos de los próximos 7 días (una lectura CalDAV de 7 días, una
  sola vez a la semana); si falla, se escribe `Agenda: no disponible` y se
  envía el resto.
- Recordatorios: los que vencen en los próximos 7 días + atrasados (usa la
  lista cacheada; si está vieja, se refresca).
- Backup: último resultado/edad, próximo disparo y unidad.
- Salud: servicios, disco/RAM y máximo de CPU/PCH de los últimos 7 días
  (`thermal.history(168)`, campos `pkg`/`pch`); si no hay histórico, se omite.
- Acciones: suma de `state.actions(día)` de los últimos 7 días (`ssh`, `sudo`,
  `relay_restarts`); se omiten los ceros.
- Límite 4000 caracteres; si se excede, se recorta la agenda y se indica.

## 7. Afinado de avisos

### 7.1 Silencio (23:00–07:00)

| Categoría | Silencio |
|---|---|
| SSH y `sudo` | No (seguridad) |
| Relay/watchdog | No |
| Backup (ok/omitido/fallido) | No |
| Servicio caído/recuperado | No |
| Recordatorio puntual | Sí (queda en el resumen) |
| Recordatorios de calendario (VEVENT) | Sí (ya existía) |
| Disco/RAM | No hay mensaje en tiempo real; el resumen avisa |
| Eventos de Atlas (`atlas.*`) | Sí (ya existía) |

### 7.2 Formatos y ruido

- Resumen diario: orden agenda → recordatorios → backup → unidad → salud →
  rotación → acciones. Se omite “Últimas 24 h” si todos los contadores son 0;
  dentro de la línea se omiten las categorías con 0.
- SSH: primer acceso inmediato; adicionales agrupados a los 60 s como
  `SSH (N accesos más): …` (ya existía).
- `sudo`: interactivo inmediato; no interactivo agrupado por minuto con la
  lista de comandos (ya existía).
- Backup: texto claro ya implementado; se mantiene.
- Servicios: una transición = un mensaje; la recuperación no se repite.
- Errores de CalDAV: el aviso de recuperación solo aparece si hubo backoff
  (ya existía); los recordatorios fallidos avisan una vez tras 3 fallos.
- Sin emojis salvo los `⚠️` de avisos ya usados; sin IDs crudos; títulos
  recortados.

## 8. Arquitectura e interfaces

### 8.1 `server/atlas_caldav.py`

- `CalDAVClient.components: dict[str, set[str]]` (poblado en `discover()`).
- `CalDAVClient.todos(...)`.
- `split_vtodos(ical)`, `parse_vtodo(block)`.
- Sin cambios en `upcoming()` ni en el output de `discover()` (`{id, name}`).

### 8.2 `server/atlas_vigia.py`

- `DEFAULTS` y `load_config`: nuevas secciones `todos`, `hub.health`,
  `briefing.weekly`; validación de horas, días, umbrales y listas.
- `Vigia.__init__`: `self.todos`, `self.todos_at`, `self.next_todos`,
  `self.next_health`, `self._todo_failures`.
- El bucle llama `poll_todos(now)` con su propio intervalo (el mismo
  `reminders.pollMinutes`), después de `poll_calendar`, y `fire_todo_alerts(now)`
  en cada vuelta.
- `poll_todos(now)`.
- `plan_todo_alerts(todos, now, advance, late_grace, quiet, seen, tz)` y
  `format_todo_alert(todo, due, late)`.
- `compose_briefing(..., todos=None, health_flags=None,
  todo_overdue_days=14, todo_max_items=5)`:
  - sección de recordatorios;
  - salud con disco/RAM y flags;
  - acciones sin ceros.
- `compose_weekly(events, todos, now, tz, hub, backup, actions, thermal_max)`
  y `maybe_weekly(now)`.
- `health_check(now)` y `maybe_health(now)` (programación con
  `time.monotonic`).
- `hub_snapshot()` añade `disk_free_gb` y `ram_used_pct` leyendo
  `thermal.resources()`; el resumen usa esos valores.
- El bucle llama `maybe_health(now)` y `maybe_weekly(now)`.

### 8.3 `server/atlas_notify.py`

- `format_event("health.service", payload)`:
  - `down`: `Servicio caído: <name> (no responde).`
  - `up`: `Servicio recuperado: <name>.`
- `format_todo_alert` vive en `atlas_vigia` (no es un evento del buzón).
  `atlas_notify` solo gana el formato `health.service`.

### 8.4 Estado

- `sent`: claves `todo:...`, `weekly:<fecha>`.
- `meta`:
  - `health:services`, `health:disk_count`, `health:ram_count`,
    `health:disk_low`, `health:ram_high`.
  - `todos:rrule_notice` (una sola vez si hay recurrentes no expandidos).
  - No se guardan títulos de recordatorios.

## 9. Configuración

`/opt/atlas/vigia.json` (ejemplo versionado
`deploy/server/vigia.example.json`):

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
  "todos": {
    "enabled": true,
    "calendars": [],
    "advanceMinutes": 10,
    "lateGraceMinutes": 10,
    "overdueDays": 14,
    "maxItems": 5,
    "respectQuiet": true
  },
  "briefing": {
    "enabled": true,
    "at": "07:30",
    "weekly": {"enabled": true, "weekday": "friday", "at": "18:00"}
  },
  "hub": {
    "ssh": {"enabled": true, "coalesceSeconds": 60, "failedBurst": 0},
    "sudo": {"enabled": true, "nonInteractive": "grouped"},
    "backup": {
      "enabled": true,
      "notifySkipped": true,
      "rotation": {
        "enabled": true,
        "weekday": "sunday",
        "at": "10:00",
        "units": ["USB", "SD"],
        "anchor": "2026-12-06"
      }
    },
    "relay": {"enabled": true},
    "health": {
      "enabled": true,
      "intervalMinutes": 5,
      "services": true,
      "diskFreeGb": 20,
      "ramUsedPct": 90,
      "diskChecks": 2,
      "ramChecks": 3
    }
  },
  "atlas": {"turnFailures": true, "hefestoUnknown": true, "respectQuiet": true}
}
```

- `todos.calendars: []` = calendarios con VTODO anunciado; si el servidor no
  lo anuncia, nombres que contengan `Recordatorios`/`Reminders`.
- Cualquier valor inválido (hora, día, umbral, lista) se rechaza al arrancar
  con un `ConfigError` claro; el servicio no arranca en bucle de fallos.

## 10. Errores, límites y backoff

- CalDAV: se reutiliza el `Backoff` de eventos; el VTODO tiene su propio
  contador de 3 fallos para avisar una vez.
- Los `REPORT` de VTODO no se lanzan en paralelo con los de eventos; van
  después, en el mismo ciclo, con timeouts de 10 s.
- Resumen y semanal se recortan a 4000 caracteres.
- Pruebas de probes con timeout 2 s; un servicio lento no bloquea el resto.
- Sin dependencias nuevas; solo stdlib.

## 11. Seguridad y privacidad

- Los títulos de recordatorios son datos personales: solo se envían a los
  IDs de Telegram permitidos; no se persisten en SQLite ni en logs.
- Sin secretos en el repo; la configuración real vive en el hub (600, `atlas`).
- Sin puertos nuevos ni endpoints públicos.
- No se tocan archivos ajenos a esta fase; en particular, cualquier cambio
  sin commitear en el relay o su documentación se conserva intacto.
- El límite de iCloud se respeta: un `REPORT` por calendario VTODO cada 10 min
  y una lectura semanal de 7 días.

## 12. Pruebas

Offline (unittest, sin red):

- Parseo VTODO: fecha, fecha/hora, `STATUS`/`COMPLETED`, `RRULE` omitido,
  líneas desplegadas, `RECURRENCE-ID`.
- `todos()`: selección por componentes, fallback por nombre/config, una
  petición por calendario, fallback sin `expand`.
- Planificación: hoy, atrasado, ventana de aviso, gracia, silencio, dedupe,
  todo el día sin aviso puntual.
- Resumen: sección de recordatorios, salud con umbrales, omisión de ceros,
  recorte.
- Salud: primera lectura sin aviso, caída/recuperación una vez, flags de
  disco/RAM.
- Semanal: viernes 18:00, una vez, contenido, 7 días de acciones, máximo
  térmico, fallback sin agenda, recorte.
- Formatos de `health.service` y `todo`.

En vivo (dirigidas, con permiso):

- Un recordatorio de prueba con hora ~15 min vista → aviso 10 min antes.
- Un recordatorio de hoy sin hora → aparece en el resumen.
- Servicio caído/recuperado: se puede simular con una sonda falsa en una
  configuración de prueba; no tumbar Nextcloud/Jellyfin sin permiso.
- Resumen semanal: esperar al viernes o inyectar la hora en una prueba.
- Backup/rotación: el domingo 06/12 (ya pendiente de la fase anterior).

## 13. Despliegue y rollback

1. `python3 -m unittest` de las suites de Vigía/CalDAV.
2. Commit por tarea, push, `./scripts/deploy-relay.sh --push` (el árbol puede
   tener cambios ajenos sin commitear; `--push` no los exige limpios).
3. No hace falta migrar `/opt/atlas/vigia.json`: `load_config` mezcla la
   configuración existente sobre los valores por defecto, así que `todos`,
   `briefing.weekly` y `hub.health` entran solos. Para personalizar umbrales u
   horas, edita el JSON y reinicia `atlas-vigia`.
4. Verificar `systemctl is-active`, `/v1/health` y una lectura de VTODO (una
   sola petición) con permiso.

Rollback: restaurar el commit anterior, reponer `vigia.json` y reiniciar. No
hay migraciones destructivas; el estado nuevo son claves de `meta`/`sent`
ignoradas por la versión anterior.

## 14. Criterios de aceptación

- Un VTODO de hoy aparece en el resumen; uno con hora avisa 10 min antes, una
  vez, y respeta el silencio.
- Un servicio caído avisa al momento y su recuperación una vez; no se repite
  mientras persiste.
- Disco < 20 GB o RAM > 90 % (con las comprobaciones indicadas) se refleja en
  el resumen, sin mensajes nocturnos.
- El resumen semanal llega el viernes a las 18:00 una sola vez, con agenda,
  backup, salud, acciones y térmica.
- Los formatos y silencios de la tabla §7.1 se cumplen.
- 0 secretos en logs/estado; sin puertos nuevos; < 128 MB; pruebas verdes.

## 15. Limpieza documental

Se han eliminado los artefactos de la fase Vigía ya ejecutada:

- `docs/superpowers/plans/2026-12-03-atlas-vigia.md` (plan ejecutado).
- `docs/superpowers/specs/2026-12-03-atlas-vigia-design.md` (diseño cerrado;
  su comportamiento queda en `docs/atlas-hub.md`, `docs/implemented.md` y este
  documento).

Las referencias en `docs/implemented.md` se actualizaron y se mantiene
`scripts/backup-rotation-events.py` mientras los eventos de rotación sigan en
los calendarios.

## 16. Riesgos y decisiones abiertas

- **Recurrencias VTODO**: V1 no las calcula. Si Apple no expande, se omiten y
  se avisa una vez si hay alguna. Se puede abordar en una fase posterior.
- **Carga de iCloud**: un `REPORT` VTODO extra cada 10 min. Si Apple empieza a
  limitar, se puede subir el sondeo a 15 min o cachear más.
- **Umbrales**: 20 GB/90 % son iniciales y configurables.
- **Recordatorios sin hora**: solo resumen; si el usuario quiere aviso a una
  hora fija (p. ej. 09:00), se añade después.
