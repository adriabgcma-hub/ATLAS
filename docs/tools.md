# Catálogo de herramientas de Atlas

Las herramientas viven en el cerebro (`server/atlas_relay.py`) y el modelo las
descubre por function calling de Groq.

## Política de permisos

- **Confirman siempre**: `hefesto_terminal` y las operaciones de archivo
  (`hefesto_list_dir`, `hefesto_read_file`, `hefesto_write_file`,
  `hefesto_rename`). Escritura y renombrado muestran además un plan con tamaño
  y hash.
- **Sin confirmación**: calendario (`calendar_write`), captura de pantalla,
  teclado, multimedia, ventanas, apps, `hefesto_system` y `hefesto_open_url`.
  Las lecturas triviales no dejan tarjeta; los efectos sí.
- **Cadenas difíciles**: si una tarea necesita 2+ pasos de terminal o archivos,
  `atlas_plan` pide **una sola aprobación** con la lista exacta. Después solo
  se ejecutan los pasos cuyo tool y argumentos coincidan; cualquier paso
  distinto vuelve a pedir confirmación individual.
- **Terminal:** `program` acepta una ruta absoluta o un nombre permitido
  (`pwd`, `date`, …); el relay normaliza el nombre a su ruta de macOS
  (`/bin/<nombre>` o `/usr/bin/<nombre>`) antes de validar y abrir la tarjeta.
- **Canales**: app (tarjeta con `allow_once`/`deny`) y Telegram (aviso de texto
  y respuesta «sí»/«no»). El relay decide igual en ambos.
- La ausencia de respuesta nunca autoriza y la confirmación caduca en 5 min.

## calendar_read · v1

- **Riesgo:** `read` — ejecución automática, sin confirmación.
- **Entrada:** `{days?: 1..31 (defecto 7), calendar?: nombre (opcional),
  period?: 'next_week'}`. Con `period: 'next_week'` el rango es la semana que
  viene (lunes a lunes) calculado en el servidor en `RELAY_TIMEZONE`; `days` se
  ignora en ese caso.
- **Salida:** una línea por evento con día de la semana, fecha, hora en
  `RELAY_TIMEZONE` y uid corto (ej. `lunes 9 nov 10:30 …` o
  `jueves 12 nov (todo el día) …`), o `sin eventos en ese rango` /
  `calendario no disponible (…)`.
- **Notas:** lee todos los calendarios visibles. Los eventos conservan su zona
  (TZID) o marca de todo el día; el relay convierte a la zona del contexto y el
  modelo no tiene que deducir el día de la semana.

## calendar_write · v1

- **Riesgo:** `write` — **sin confirmación**; la tarjeta de resultado cuenta el
  efecto.
- **Entrada:** `{action: create|update|delete, calendar, uid?, summary?, start?,
  end?, description?, location?}`. Fechas `YYYY-MM-DD` (todo el día) o
  `YYYY-MM-DDTHH:MM` (se interpretan en `RELAY_TIMEZONE`, se guardan en UTC).
- **Solo editables** (comparación insensible a mayúsculas/espacios;
  configurable por `CALDAV_EDIT_CALENDARS`, defecto
  `Exámenes,Celebraciones,Horario,Deberes`): cualquier otro calendario se
  rechaza en el servidor aunque el modelo lo pida. Resto: solo lectura.
- **Salida:** texto de resultado (`creado …`, `modificado …`, `borrado …`) o el
  motivo (`calendario no editable`, `evento no encontrado`, `fecha inválida`,
  `calendario: …`).
- **Notas:** `update`/`delete` usan `uid` (lo devuelve `calendar_read`);
  `update` mezcla campos sobre el evento existente (UID intacto); textos con
  escape RFC 5545.

## hefesto_system · v9

- **Riesgo:** `external` — solo lectura, sin tarjeta ni burbuja.
- **Entrada:** `{actions: [os|disk|uptime|memory|cpu|battery|network|volumes|
  processes], 1..6}`. Una sola llamada devuelve todos los datos pedidos; el
  relay ejecuta una invocación por acción en el dispositivo.
- **Salida:** textos concatenados con salto de línea. La salida que vuelve al
  modelo se recorta a 4.000 caracteres.

## atlas_plan · v1

- **Riesgo:** `destructive` — confirma una sola vez toda la cadena.
- **Entrada:** `{steps: [{tool, arguments}], 2..8}` donde `tool` solo puede ser
  `hefesto_terminal`, `hefesto_list_dir`, `hefesto_read_file`,
  `hefesto_write_file` o `hefesto_rename`.
- **Salida:** `plan aprobado (N pasos)` o `denegada por el usuario`.
- **Notas:** la tarjeta muestra el resumen de cada paso y el riesgo máximo. Tras
  aprobar, `_plan_match` consume cada paso una vez y solo si el tool y los
  argumentos canónicos coinciden; si el modelo cambia algo, se pide
  confirmación individual. También funciona por Telegram con el mismo aviso.

## Herramientas de accesibilidad (sin confirmación)

- `hefesto_keyboard`: `{action: type|combo, text?, combo?}`.
- `hefesto_media`: volumen, silencio, brillo y reproducción.
- `hefesto_windows`: `list`, `move` (con `place`, `screen` o `x`/`y`), `resize` y
  `focus`; app y título toleran erratas. `screen` es `main`, `secondary` o
  `retina` y, sin `place`, centra la ventana en esa pantalla.
- `hefesto_capture`: `{target: screen}` con OCR local; el texto vuelve al
  modelo.
- `hefesto_apps` y `hefesto_open_url`: abrir/cerrar apps y webs http/https.
  `hefesto_apps open` acepta `screen` y `place` para abrir la app y colocar su
  ventana en la pantalla pedida.

## Optimización de coste

El catálogo se envía a Groq en cada turno. Se mantiene compacto (≈6,5 KB de
payload) y el contexto variable va al final para no romper la caché de prefijo.
`hefesto_system.actions` agrupa consultas, `parallel_tool_calls` permite varias
tools por turno y un único efecto trivial (`open_url`, media o teclado) usa su
texto como respuesta sin gastar otro turno. Abrir o mover apps y ventanas deja
hablar al modelo para que complete el resto de la petición y redacte el
resultado, y una petición con varias acciones (`y`, `e`, comas, punto y coma o
saltos de línea) nunca se cierra con la primera.
