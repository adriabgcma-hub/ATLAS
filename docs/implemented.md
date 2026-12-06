# Implementado

Historial de implementaciones publicadas en GitHub.

Cada entrada debe incluir el nombre exacto del commit que contiene el cambio.

## Historial

### Pantallas: elegir dónde abrir o mover una ventana

- **Commits:** `009acde`, `579bbd8`, `d058c70`, `d1f78e3`
- **Fecha:** `2026-12-06`
- **Descripción:** Atlas puede abrir una app directamente en una pantalla
  concreta. `hefesto_windows` `move` acepta `screen` (`main`, `secondary`,
  `retina`): `main` es la pantalla del menú, `secondary` la mayor de las
  adicionales y `retina` la de mayor `backingScaleFactor` (> 1.0); con `screen`
  y sin `place` la ventana se centra conservando su tamaño y no se admite
  `x`/`y`. La selección es pura y probada (`select_screen`) y el puente resuelve
  el índice con `NSScreen`, añadiendo el nombre real de la pantalla al texto de
  éxito (`… en la pantalla «Sidecar Display» …`). `hefesto_apps open` acepta
  `screen` y `place`: abre la app y delega `move_window` en cuanto la ventana
  existe (hasta 6 intentos de 0,4 s, también ante errores AX transitorios
  `cannot complete`), sin afirmar una colocación que el Mac no haya confirmado.
  El journal valida `screen` (antes lo rechazaba con `bad_argument`) y el prompt
  ejecuta todas las acciones independientes de la petición. Para que una
  petición como «abre Spotify en la principal y Qoder en la retina» no se corte
  tras la primera app, `hefesto_apps`/`hefesto_windows` dejan hablar al modelo
  (la respuesta directa de un único efecto trivial se limita a `open_url`,
  media y teclado) y las peticiones con coordinación (`y`/`e`, comas, punto y
  coma o saltos de línea) tampoco se cierran con la primera acción.
  Verificación: `cargo test --workspace` en verde (las 2 pruebas reales siguen
  ignoradas), Python 482, `cargo fmt --check`, `clippy -D warnings`,
  `npm run lint` y `npm run build` limpios; relay
  desplegado (`/v1/health` OK). Prueba en vivo con la app Tauri: «abre Spotify
  en la pantalla principal y Qoder en la pantalla retina» ejecutó las dos
  acciones y devolvió `Ventana «Spotify Premium» de «Spotify» centrada en la
  pantalla «C27R500» en 240,120 (1440×870)` y `Ventana «Qoder» de «Qoder»
  centrada en la pantalla «Built-in Retina Display» en -1440,30 (1561×870)`; el
  iPad (Sidecar) no estaba conectado en ese momento, así que `retina` resolvió
  a la pantalla Retina integrada, la única con densidad > 1.
- **Documentación relacionada:** `docs/contracts.md`, `docs/tools.md`,
  `docs/hefesto-plan.md`, `docs/implementation-plan.md`, `docs/relay-api.md`.

### Tarjetas por turno, vía directa de accesibilidad y abrir web

- **Commits:** `a59242b`, `f47a12e`
- **Fecha:** `2026-12-02`
- **Descripción:** correcciones tras reproducir los tests 1–7 con la app real.
  **Tarjetas pasadas:** un turno fallido sin respuesta dejaba sus tarjetas al
  final y se acumulaban; ahora un mensaje nuevo del usuario limpia `toolCards`
  y solo se dejan al final las del último request. **Abrir web:** nueva
  herramienta `hefesto_open_url` (`{url}` http/https ≤2048 B) que abre con
  `/usr/bin/open`, sin tarjeta previa, con tarjeta `Abrir la web` y burbuja
  HEFESTO; la URL no se persiste en el journal y una invocación en vuelo tras
  reinicio queda `unknown`. **Vía directa:** el prompt y las descripciones usan
  ventanas, apps, multimedia y web por su herramienta; `hefesto_keyboard` queda
  solo para peticiones explícitas de teclear o pulsar un atajo. **Turnos:**
  `MAX_TURNS` sube de 4 a 8 y el ruteo de «agenda/eventos» apunta a
  `calendar_read` (antes iba a `hefesto_system` y moría con `max_turns`).
  Verificación: Rust 233 tests (2 ignoradas), Python 345, frontend 73, build,
  lint, clippy y fmt limpios. Relay desplegado y `/v1/health` OK; bundle Atlas
  reconstruido, firmado e instalado. Prueba en vivo: «abre la web example.com»
  usó `hefesto_open_url` (burbuja + tarjeta `Abrir la web`) y abrió Safari; la
  consulta multi-dato del sistema llegó a recuperar cpu, batería, red, volúmenes
  y procesos (turno 6/8) pero la llamada final de Groq devolvió `http_429` por
  el volumen de pruebas de la sesión.
- **Documentación relacionada:** `docs/contracts.md`, `docs/hefesto-plan.md`,
  `docs/implementation-plan.md`.

### Revisión de bugs y mejoras: URLs, tarjetas, volumen, sistema, calendario y acceso remoto

- **Commits:** `1273eea`, `95546ef`
- **Fecha:** `2026-12-02`
- **Descripción:** tanda de siete mejoras pedidas por el usuario.
  **URLs:** `tauri-plugin-opener` abre enlaces `http/https` del chat fuera del
  webview; esquemas locales o relativos se rechazan. **Órbitas:** las fases de
  calendario muestran «Atlas · Consultando/Editando calendario», el resto usa
  un nombre legible y el cambio de fase retira la órbita anterior de inmediato.
  **Tarjetas de herramientas:** contrato `tool.result` (Python/Rust/TS, canal
  `tool-result`) con resumen seguro y estado
  `succeeded/failed/rejected/cancelled`; solo para efectos y errores, sin
  persistencia, colocadas antes de la respuesta del turno. **Volumen:**
  `hefesto.media` gana `volume_set` (`level` 0–100) y lee/ajusta volumen y
  silencio por CoreAudio (funciona con entrada segura), con fallback a teclas;
  el journal valida `bad_level`. **Sistema:** `hefesto.system` añade `cpu`,
  `battery`, `network`, `volumes` y `processes` con binarios fijos, timeouts de
  2/5 s y salida acotada. **Calendario:** `REPORT` paralelo (4 hilos, deadline
  20 s) con rango UTC exacto y caché de 5 min. **Acceso remoto:** app y Hub
  Panel prueban LAN y caen a MagicDNS; el reinicio SSH del panel reintenta solo
  ante código 255. **Repositorio:** auditoría sin reestructuración y mapa en
  `docs/index.md`. El protocolo sigue en v9 porque el cambio de media es
  aditivo. El reinicio SSH del panel usa `HostKeyAlias=atlas-hub.local` para
  reutilizar la clave de `known_hosts` al entrar por MagicDNS. Verificación:
  Rust 227 tests (2 ignoradas), Python 337, frontend 71,
  `npm run build`/`lint`, clippy y fmt limpios. Relay desplegado y `/v1/health`
  OK. Bundles Atlas (`/Applications/Atlas.app`, también DMG) y Hub Panel
  (`~/Applications/Hub Panel.app`) reconstruidos con Apple Development e
  instalados con firma profunda válida. MagicDNS no se pudo probar desde el Mac
  porque Tailscale está parado: hay que arrancarlo (permiso del usuario) y, para
  Hefesto fuera de casa, ampliar el SAN del certificado. La prueba visual queda
  pendiente de la siguiente sesión.
- **Documentación relacionada:** `docs/contracts.md`, `docs/hefesto-plan.md`,
  `docs/relay-api.md`, `docs/panel-app-plan.md`, `docs/atlas-hub.md`,
  `docs/architecture.md`, `docs/index.md`, `docs/implementation-plan.md`.

### Optimización tanda 2: workspaces, tests, CalDAV, sweep, runtime y panel

- **Commits:** `2cb3e17`, `2dfe735`, `98e5f21`, `b6880e7`, `98fad55`, `7f15147`
- **Fecha:** `2026-11-08`
- **Descripción:** tanda de rendimiento y limpieza sin cambio visible.
  **npm workspaces** (`2cb3e17`): raíz declara `apps/panel` y `apps/panel-app`;
  sus `node_modules` bajan de 67 y 15 MB a 2,8 MB y 4 KB, la raíz se queda en
  191 MB. **Tests del journal** (`2dfe735`): los helpers de `JournalTests` pasan
  a una fixture sin tests y las 9 subclases dejan de heredar los 38 casos base;
  `test_hefesto` baja de 459 a 117 ejecuciones (~8,5 s) y la suite Python de
  598 a 264, sin perder cobertura. **CalDAV** (`98e5f21`): el descubrimiento de
  calendarios es single-flight con caché TTL de 300 s (`CAL_CALENDARS_TTL`);
  un error de CalDAV invalida caché y cliente. **Sweep** (`b6880e7`): el
  barrido de vencimientos del journal corre como mucho cada
  `SWEEP_MIN_INTERVAL_S = 5` segundos por dispatch, no en cada petición.
  **Runtime** (`98fad55`): el bloque de Hefesto sale de `src-tauri/src/lib.rs`
  a `hefesto_runtime.rs` (921→~570 líneas), con las mismas funciones
  `pub(crate)` y tests movidos. **Panel** (`7f15147`): `reqwest` del panel se
  compila sin `rustls-tls` —solo habla HTTP con el relay— y se documenta en
  `docs/panel-app-plan.md`. Verificación: frontend build, lint y 61 tests;
  Rust 214 tests + 2 ignoradas; Python 264; clippy y fmt limpios. Relay
  desplegado y `/v1/health` OK.
- **Documentación relacionada:** `docs/panel-app-plan.md`,
  `docs/implementation-plan.md`.

### Comando `/cancel` como comando local

- **Commit:** `ee71d55`
- **Fecha:** `2026-11-06`
- **Descripción:** `/cancel` (`/cancela`) pasa de «comando no reconocido» a comando local real: llama a `cancel_all()` (marca canceladas la petición activa y las encoladas y deniega confirmaciones en espera) y responde al instante sin gastar Groq — «Cancelada la petición en curso.» o «No hay nada en curso.». Como `cancel_all()` toma el lock por su cuenta, se ejecuta antes del bloque bloqueado de `_local_reply`. La ayuda (`/help`), `docs/relay-api.md` y el plan de implementación lo documentan. 2 pruebas nuevas en `test_hefesto_integration.py` (cancelación con petición en vuelo y sin nada en curso); suite Python 598. Verificado en vivo: una pregunta larga cancelada a los pocos milisegundos quedó sin respuesta y el comando devolvió la confirmación. Relay desplegado y sano.
- **Documentación relacionada:** `docs/relay-api.md` (§ Comandos de chat), `docs/implementation-plan.md`.

### Fechas de agenda con zona, día semanal y next_week en servidor

- **Commit:** `71b8d18`
- **Fecha:** `2026-11-06`
- **Descripción:** el incidente del 2026-11-06: al preguntar «qué tenía la semana que viene», el modelo confundía eventos y fechas porque `calendar_read` devolvía el instante ISO crudo (`20261109T103000`) sin zona ni día de la semana, y tenía que deducir la semana él mismo. Ahora `parse_vevent` conserva los parámetros RFC 5545 (`TZID`, `VALUE=DATE`) de `DTSTART`/`DTEND`; `resolve_datetime` interpreta hora local flotante, TZID y UTC (sufijo `Z`) y devuelve un `datetime` aware en `RELAY_TIMEZONE` (o un `date` para todo-el-día); `week_bounds` calcula en el servidor el lunes→lunes de la semana siguiente; `events_within` filtra por ese rango resolviendo cada inicio; y `format_event_label` produce `lunes 9 nov 10:30` o `jueves 12 nov (todo el día)`. `calendar_read` acepta `period: "next_week"` y toda la salida lleva día semanal + hora en la zona del contexto. Sin cambios en escrituras ni expansión de recurrencias. Pruebas offline nuevas en `server/test_calendar.py` (10, incluidas la regresión del 6→9–15 y la conversión UTC→local); suite Python 596. Relay desplegado y sano.
- **Documentación relacionada:** `docs/tools.md` (§ calendar_read), `docs/implementation-plan.md`.

### Captura: timeout de OCR ampliado

- **Commit:** `864d7e5`
- **Fecha:** `2026-11-04`
- **Descripción:** la primera captura tras abrir Atlas fallaba con «no se pudo capturar la pantalla: el reconocimiento de texto no respondió a tiempo» porque Vision tarda en calentar la primera vez. El `OCR_TIMEOUT` pasa de 10 s a 30 s (`src-tauri/src/hefesto_capture.rs`); el timeout del `screencapture` sigue en 10 s. Verificado en vivo con el bundle reconstruido: la captura guarda el PNG en `~/Documents/Atlas/capturas/` y devuelve el texto reconocido de la pantalla. Forma parte de la tanda de pruebas exhaustivas de herramientas del 2026-11-04: las suites quedaron en Rust 211 (2 ignoradas), Python 586 y frontend 61, clippy/fmt/lint/build limpios.
- **Documentación relacionada:** `docs/contracts.md` (§ Capturas).

### Resolución de apps por nombre localizado

- **Commit:** `8dd5cec`
- **Fecha:** `2026-11-04`
- **Descripción:** Hefesto no encontraba apps cuyo nombre en el Mac está localizado: «abre buscar» o «abre find my» fallaban porque el catálogo de instaladas solo leía el `CFBundleDisplayName` base (`FindMy`) y comparaba de forma exacta. Ahora `read_app` además lee `Contents/Resources/InfoPlist.loctable` y `<idioma>.lproj/InfoPlist.strings` para los idiomas preferidos del usuario (leídos de `.GlobalPreferences.plist`, sin `defaults` ni AppKit), usa el nombre localizado como principal y guarda el base y el inglés como alias; la comparación (`norm`) ignora mayúsculas, acentos, espacios y puntuación, así «Find My», «findmy», «Buscar» y «Música»/«musica» resuelven la misma app. `find_installed`/`find_running` comparan contra nombre y alias, y el filtro de `list` también. Probado en vivo con el bundle reconstruido: «abre buscar» y «abre find my» devuelven `Abierta «Buscar»` (FindMy abierto de verdad). Pruebas nuevas en `crates/atlas-mac/src/apps.rs` (alias sin espacios/acentos, filtro por alias) y `src-tauri/src/hefesto_apps.rs` (variantes de idioma, `FindMy` expone «Buscar» en español); `cargo test --workspace` 211 (2 ignoradas), clippy y fmt limpios. El relay no cambia (sin redespliegue); bundle firmado e instalado en `/Applications/Atlas.app`.
- **Documentación relacionada:** `docs/contracts.md` (§ Apps), `docs/implementation-plan.md`.

### Terminal general y capturas con OCR local de Hefesto (puertas 6 y 7)

- **Commit:** `3cfe4da`
- **Fecha:** `2026-11-03`
- **Descripción:** el protocolo sube a **v9** y añade dos efectos con tarjeta. **`hefesto_terminal`** (`{program, args}`) ejecuta argv directo sin shell: `program` es una ruta absoluta dentro de `/usr/bin`, `/bin`, `/usr/sbin`, `/sbin`, `/usr/local/bin` u `/opt/homebrew/bin` (≤1024 B, sin `.`/`..`), con intérpretes y vías de elevación o persistencia denegados por nombre (`sh`, `bash`, `zsh`, `sudo`, `launchctl`, `kill`, `env`, `xargs`…), ≤32 argumentos de ≤1024 B y ≤4096 B en total. El puente canonicaliza y exige un archivo ejecutable, corre con el entorno vacío salvo `PATH/LANG/LC_ALL`, `stdin` nulo, `stdout`/`stderr` canalizados, directorio `/`, grupo de procesos propio, timeout de 10 s con `SIGKILL` al grupo y 24 KiB por tubería; la salida es `Salida (código N):` con stdout, `[stderr]` o `sin salida`. Cada ejecución válida abre **exactamente una** tarjeta con el comando exacto y riesgo `destructive`, sin burbuja. **`hefesto_capture`** (`{target: screen}`) comprueba y solicita el TCC de Grabación de pantalla en el hilo principal (como mucho una vez por proceso), captura con `/usr/sbin/screencapture -x -t png` (timeout 10 s) a `~/Documents/Atlas/capturas/captura-AAAAMMDD-HHMMSS.png` (UTC) y reconoce el texto en local con Apple Vision (`Accurate`, `es-ES`/`en-US`, timeout 10 s). La imagen no sale del Mac y solo vuelve el texto (recortado a 64 KiB) más el nombre del PNG, nunca la ruta; cada captura válida abre una tarjeta con riesgo `external`, sin burbuja. El journal v9 trata ambos como efectos: `hefesto.terminal` guarda solo `commandBytes`/`commandSha256` en disco (comando en memoria) y `hefesto.capture` guarda `{target}`; una invocación en vuelo tras reinicio queda `unknown`, sin reentrega. El relay omite los argumentos del terminal y registra los resultados de terminal y captura solo por longitud. Las órbitas «Hefesto · Terminal» y «Hefesto · Captura» se clavean en sus herramientas. Probado en vivo: `/bin/echo hola` mostró la tarjeta `Ejecutar /bin/echo hola — la salida volverá al modelo` y, tras aprobar, el modelo recibió `hola`; la captura mostró su tarjeta y devolvió el texto estable de permiso denegado porque el Mac aún no tenía concedido el TCC de Grabación de pantalla (la ruta OCR real se verificó el 2026-11-08 con el permiso concedido). Pruebas: `cargo test --workspace` 207 (2 ignoradas), clippy `--workspace --all-targets -- -D warnings` y `cargo fmt --check` limpios, Python 586, frontend 61, `npm run build` y `npm run lint` limpios; relay v9 desplegado (`/v1/health` OK) y bundle Apple Development con firma profunda válida e instalado en `/Applications/Atlas.app` (el DMG también se generó).
- **Documentación relacionada:** `docs/hefesto-plan.md` §5, §6 y §8, `docs/contracts.md`, `docs/implementation-plan.md`.

### Ventana de tablas y exportación CSV

- **Commit:** `3cfe4da`
- **Fecha:** `2026-11-03`
- **Descripción:** cada tabla GFM de una respuesta muestra una barra `Tabla` con `Abrir en ventana` (solo dentro de Tauri; en el navegador no existe). El DOM renderizado se extrae en `TablePayload {title, headers, rows}` y se envía por IPC: `open_table_window` valida y guarda la tabla en memoria bajo una etiqueta `table-N`, y crea con `WebviewWindowBuilder` una ventana `table.html` titulada `Atlas · Tabla` (920×640, mínimo 480×320); `table_payload` la entrega a la ventana y `export_table_csv` la escribe. Límites: título ≤120 caracteres, 1–64 columnas, ≤2000 filas, celda ≤2000 caracteres, filas del mismo ancho y payload ≤512 KiB. El CSV lleva BOM UTF-8, saltos CRLF y comillas RFC 4180 (se duplican las internas), y se publica de forma atómica (temporal + `rename`) en `~/Documents/Atlas/tablas/<título-saneado>-<epoch>.csv`; el webview nunca elige la ruta. Al destruirse la ventana se elimina su tabla; la capability cubre `main` y `table-*`, y Vite sirve `index.html` y `table.html`. Cubierto por pruebas Rust de validación, CSV, saneado y límites, y por una prueba de frontend del botón; ventana verificada visualmente en la app por el usuario (2026-11-04).
- **Documentación relacionada:** `docs/contracts.md` (§ Ventana de tablas), `docs/implementation-plan.md`.

### Chat: cursor de streaming junto al texto

- **Commit:** `fix(chat): cursor de streaming junto al texto`
- **Fecha:** `2026-10-27`
- **Descripción:** la barra que parpadea durante el revelado caía una línea por debajo del texto porque se renderizaba como hermano posterior al bloque Markdown (y con `margin-top: 4px`). Ahora `MarkdownMessage` recibe `streaming` y un plugin rehype inserta el cursor dentro del último bloque renderizado —párrafo, título, lista anidada, cita, tabla o código—, justo tras el último carácter; en bloques de código va antes del salto final que añade Markdown. Se retira el margen superior y no cambia ni la duración del revelado (6 s de techo) ni los mensajes del usuario. Verificado: `npm run build`, `npm test` 31/31 (16 pruebas nuevas del cursor por tipo de bloque, HTML escapado y salto final del código), eslint de los componentes del chat y `cargo check --workspace`; en navegador, geometría DOM sobre 11 formatos (cursor en la misma línea, 2-6 px tras el texto, uno solo por mensaje) y `ConversationPanel` real revelando 696 caracteres en ~6,18 s incluso con la pestaña oculta, sin cursor al terminar y sin errores de consola. Bundle reconstruido con Apple Development, firma profunda válida, binario embebe `index-DHDxsiMz.js` / `index-Do2eRXct.css`, instalado con `ditto` en `/Applications/Atlas.app` y abierto (PID 96994, ~115 MB). Lint global mantiene los 3 errores previos de Hub Panel; el Vite de prueba se cerró por PID y no quedan procesos huérfanos.
- **Documentación relacionada:** `docs/implementation-plan.md` (§ Presentación del chat).

### Chat: markdown formateado y streaming adaptativo

- **Commit:** `feat(chat): markdown formateado y streaming adaptativo`
- **Fecha:** `2026-10-27`
- **Descripción:** las respuestas del LLM dejan de mostrarse como markdown crudo. Se añaden `react-markdown` 10, `remark-gfm` 4 y `remark-breaks` 4, y `MarkdownMessage` (memoizado) renderiza títulos, listas, código y tablas GFM; el HTML crudo queda desactivado (react-markdown lo escapa), los enlaces abren en pestaña nueva y las tablas van envueltas en un contenedor con scroll. `ConversationPanel` renderiza solo los mensajes del assistant como markdown; los del usuario siguen en texto plano. Las tablas pasan a medir según su contenido (`width: auto; min-width: 100%`), con mínimo de 84 px por columna y cabeceras `white-space: nowrap`: en un chat de 296 px una tabla de 6 columnas ocupa 598 px y scrollea en horizontal en vez de partir los títulos letra a letra. El revelado progresivo calcula su duración con la longitud (`streamDuration` = longitud × 18 ms acotado entre 400 ms y 6 s) y avanza por tiempo transcurrido, no por tick, de modo que un mensaje de 3759 caracteres se completa en ~6 s (antes ~68 s) y una pestaña en segundo plano se pone al día al volver en lugar de alargar la espera. Verificado: `npm run build`, `npm test` (15/15) y eslint de los ficheros nuevos; en navegador, tabla inyectada de 6 columnas con 598/296 px y scroll, cabeceras en una línea, y streaming de 3759 caracteres medido en 4,18 s desde que se detectó el cursor (≈6 s desde el inicio). Bundle reconstruido con Apple Development, firma profunda válida (`codesign --verify --deep --strict`), binario embebe `index-ClN1lmhm.js` e `index-uDjekY4f.css`, instalado con `ditto` en `/Applications/Atlas.app` y abierto. Coste: el JS del frontal pasa de ~219 KB a 382,72 KB (119,20 KB gzip). El Vite de desarrollo se cerró por PID al terminar.
- **Documentación relacionada:** `docs/implementation-plan.md` (§ Presentación del chat).

### Chat: identidad estable de mensajes al rehidratar

- **Commit:** `fix(chat): identidad estable de mensajes al rehidratar`
- **Fecha:** `2026-10-27`
- **Descripción:** a veces el revelado progresivo del último mensaje se reiniciaba a mitad y volvía a imprimir todo el texto. Causa: el relay persistía la respuesta del assistant con un `requestId` nuevo (`new_id("req")`) mientras el evento `conversation.message_appended` llevaba el `requestId` de la interacción; la rehidratación cada 30 s sustituía el historial y cambiaba la identidad del último mensaje, y `ConversationPanel` lo tomaba por un mensaje nuevo (`revealed = 0`). Ahora el assistant persistido comparte `requestId` con la petición del usuario, tanto en respuestas normales como en comandos locales, y la hidratación de la misma sesión fusiona el snapshot con los mensajes recibidos en vivo en vez de reemplazarlos, de modo que un snapshot anterior al último evento ya no lo borra. Verificado: `npm test` 15/15 (dos pruebas nuevas para la fusión), `tsc -b` y lint; relay desplegado con `./scripts/deploy-relay.sh` (`/v1/health` OK) y comprobado que el usuario y el assistant de un `/help` comparten `requestId` (`req-4764…`); bundle firmado con Apple Development (firma profunda válida), `index-MpYmPoOi.js` embebido, reinstalado en `/Applications/Atlas.app` y app abierta.
- **Documentación relacionada:** `docs/relay-api.md` (§ `GET /v1/session`).

### App: eventos IPC con canales válidos y red fuera del hilo principal

- **Commit:** `fix(app): recibir eventos IPC y no bloquear el hilo principal`
- **Fecha:** `2026-10-27`
- **Descripción:** la app parecía no responder aunque el relay sí procesaba los mensajes. Causa doble: (1) Tauri 2 no admite puntos en nombres de evento, el frontend escuchaba `session.state_changed` / `conversation.message_appended` / `permission.confirmation_required` y el núcleo emitía los mismos nombres con guiones, de modo que React no recibía ningún evento y el orbe se quedaba en el estado `failed` anterior; (2) una petición `session_get` hacía E/S HTTP síncrona en el hilo principal (stack del hang de las 23:02: `run_invoke_handler → session_get → relay::http → poll`). El núcleo pasa a emitir y escuchar los canales `session-state-changed`, `conversation-message-appended` y `permission-confirmation-required` (el contrato con puntos sigue dentro del payload como `type`), y todos los comandos IPC (`conversation_send`, `conversation_cancel`, `permission_respond`, `session_get`, `relay_drain`) ejecutan la red con `spawn_blocking`. El cliente del relay ordena IPv4 antes que el IPv6 link-local que devuelve `atlas-hub.local` y limita cada intento a 2 s; el frontend re-hidrata al montar y cada 30 s, y el chat respeta los saltos de línea con `white-space: pre-wrap`. Verificado: `cargo check --workspace`, `cargo test --workspace` (8 + 1 + 2 pruebas OK), `npm run build`, `npm test` (13/13) y `npm run lint` (solo los 3 errores previos de `apps/panel`). Bundle reconstruido con Apple Development, firma profunda válida (`codesign --verify --deep --strict`) e instalado con `ditto` en `/Applications/Atlas.app`; el binario embebe `index-BKVKt3rr.js` / `index-BcGiiHem.css` y el usuario confirmó que responde en release.
- **Documentación relacionada:** `docs/contracts.md` (§ Canales de eventos IPC), `docs/implementation-plan.md`.

### Relay: comandos locales con alias y /log con tokens

- **Commit:** `feat(relay): /log con tokens y comandos locales con alias`
- **Fecha:** `2026-10-27`
- **Descripción:** los comandos de chat se resuelven localmente sin llamar a Groq y valen por la app y Telegram. Se reconoce el primer token sin distinguir mayúsculas; cualquier texto que empiece por `/` se trata como comando (nunca llega al modelo) y uno desconocido responde con el aviso y la ayuda. `/clear` (`/limpiar`) reinicia la conversación, `/help` (`/ayuda`) lista comandos y explica el flujo de confirmaciones y calendarios editables, y `/log` (`/registro`) muestra las 5 últimas interacciones de la más reciente a la más antigua con `requestId`, canal, hora local, mensaje, tokens (`prompt`/`completion`/`total`/llamadas) y resultado, seguidas del consumo total, desglose por modelo, sesión activa y estado de cola/vuelo. El uso por petición vive en memoria y se poda (no se persiste), y las respuestas conservan los saltos de línea en ambos canales. Verificado tras `./scripts/deploy-relay.sh`: push y pull `8fa8316..93716eb`, servicio `atlas-relay` `active` desde las 18:04:37, `/v1/health` OK (`telegram: enabled`, `llm: groq`, `queue: 0`) y `sha256` de `server/atlas_relay.py` idéntico en el Mac y en `/opt/atlas/repo`.
- **Documentación relacionada:** `docs/relay-api.md` (§ Comandos de chat), `docs/implementation-plan.md`.

### Hub Panel: ventana bajo demanda y ~16 MB en reposo

- **Commit:** `perf(panel-app): ventana bajo demanda y 16 MB en reposo`
- **Fecha:** `2026-10-26`
- **Descripción:** la app de barra de menús deja de mantener el `WKWebView` vivo en reposo. `tauri.conf.json` pasa a `"windows": []` y la ventana la crea `create_panel_window()` dentro de `show_panel()` (1100×820, mínimo 720×520, centrada) cuando se abre el panel desde el icono, el menú, una notificación o el arranque de la app; al cerrar, `CloseRequested` la destruye (`window.destroy()`) y solo queda la bandeja. Para que no se quede detrás, `show_panel()` hace `show()`, `unminimize()` y `set_focus()` también cuando la ventana acaba de nacer. Destruir la última ventana dispara `RunEvent::ExitRequested`, así que `PanelState.closing_window` permite `api.prevent_exit()` solo en Cmd+W (cerrar oculta); "Salir" y Cmd+Q siguen cerrando la app. Con la ventana cerrada, "Reiniciar relay…" marca `restart_requested` y la UI lo lee con el comando `pending_restart` (sin consumir, por el doble montaje de React StrictMode) y lo limpia con `clear_restart_request` al cancelar o terminar. Memoria medida con `footprint`: ~16 MB en reposo (antes ~110 MB) y ~31 MB app + ~64 MB `WebKit WebContent` con la ventana abierta. Verificado: `cargo check --workspace`, `cargo test -p atlas-panel`, `cargo fmt -p atlas-panel -- --check`, bundle firmado con Apple Development (14,63 MiB, firma profunda válida) instalado con `ditto` en `~/Applications`, y prueba del usuario de abrir/cerrar, foco al abrir y flujo de reinicio (incluida la cancelación). Build web regenerado (`index-kGpyvxw7.js`, `index-BcTWnyd2.css`) y desplegado en `atlas-hub`.
- **Documentación relacionada:** `AGENTS.md` (§ App Hub Panel: ventana y ciclo de la ventana), `docs/panel-app-plan.md` (§7 "Ventana bajo demanda y memoria", §6, §8), `docs/architecture.md` (§ Hub Panel: ventana).

### Relay: keep-alive HTTP/1.1 para bajar la latencia del panel

- **Commit:** `perf(relay): keep-alive HTTP/1.1 para bajar la latencia del panel`
- **Fecha:** `2026-10-26`
- **Descripción:** el relay respondía con HTTP/1.0 y `Connection: close`, de modo que cada sondeo del panel abría un TCP nuevo y pagaba el intento previo de IPv6 link-local del nombre `atlas-hub.local` (~220 ms) antes de caer a IPv4 (~8 ms). El `Handler` pasa a `protocol_version = "HTTP/1.1"` con `timeout = 15` para cerrar conexiones ociosas; el servidor ya era `ThreadingHTTPServer`, así que las conexiones vivas no bloquean a otros clientes, y todas las respuestas llevan `Content-Length` (el `204` de CORS no tiene cuerpo). Verificado tras desplegar `12bff7e`: `curl` muestra `HTTP/1.1 200 OK` y `Re-using existing connection`; 10 peticiones seguidas a `/v1/health` dan 0,23 s la primera (0,218 s de conexión) y ~0,010 s las demás; en caliente `/v1/system` 0,011 s (0,051 s la primera si regenera el snapshot), `/v1/session` 0,012 s, `/v1/stats` 0,010 s y `/v1/logs` 0,015 s. `/v1/health` OK y watchdog sin cambios.
- **Documentación relacionada:** `docs/atlas-hub.md` (§7, frescura y transporte), `docs/relay-api.md` (transporte HTTP).

### Panel: refresco cada 2 s y sin emojis en UI y bandeja

- **Commit:** `perf(panel): refresco cada 2 s y sin emojis en UI y bandeja`
- **Fecha:** `2026-10-26`
- **Descripción:** el panel se refresca más rápido y deja de usar emojis. En `apps/panel/src/App.tsx` los sondeos pasan a 2 s para `/v1/system`, `/v1/health`, `/v1/session` y `/v1/logs`, y a 5 s para `/v1/stats`; el snapshot del servidor (`server/system_monitor.py`) se cachea 3 s en vez de 10 s para no lanzar `systemctl`/`ss` en cada petición. Se quitan los emojis de los toasts (`Relay reiniciado (active)`), del KPI de energía (`AC`) y del menú de la bandeja (`Relay: OK`, `Relay: degradado`, `Relay: sin conexión`); el semáforo de la app pasa a sondear cada 5 s. Build web regenerado (`index-Dp5nL5mO.js`, `index-BcTWnyd2.css`). Verificado: `npm run build` del panel y de la app, `cargo check --workspace`, `cargo fmt -p atlas-panel -- --check` y búsqueda sin emojis en los builds. Desplegado con `./scripts/deploy-relay.sh --push`: `/panel/assets/index-Dp5nL5mO.js` 200 (232850 B), el asset anterior `index-DSAldxug.js` 404 y `/v1/health` OK. El bundle Tauri se reconstruyó con Apple Development (firma profunda válida), se instaló con `ditto` en `~/Applications/Hub Panel.app` y se relanzó: el binario embebe `index-Dp5nL5mO.js` y las etiquetas `Relay: OK` / `Relay: degradado` / `Relay: sin conexión` sin emojis, mantiene 4 conexiones HTTP reutilizadas contra `atlas-hub` y se cerró la instancia antigua que corría desde `target/release`.
- **Documentación relacionada:** `docs/panel-app-plan.md` (§ Rediseño de la UI del panel), `docs/atlas-hub.md` (§7), `docs/relay-api.md` (`/v1/system`), `AGENTS.md` (§ Semáforo).

### Hub Panel: rediseño de portada e iconos propios

- **Commit:** `feat(panel): rediseño de portada e iconos propios de Hub Panel`
- **Fecha:** `2026-10-26`
- **Descripción:** portada nueva en la UI compartida (`apps/panel`, sirve a `/panel/` y a la app): topbar fija con marca `HUB PANEL`, hora del snapshot y píldora de estado del relay (LED + servicios activos / en vuelo / cola), fila de 6 KPIs (servicios, peticiones, memoria, disco, uptime y energía) y tarjetas de Relay Atlas, Peticiones y Log a ancho completo; la antigua tarjeta `MacCard` desaparece porque sus datos pasan a los KPIs. Se añaden iconos propios de Hub Panel (rombo cian en el bundle, rombo verde/ámbar/rojo en la bandeja) en lugar de los copiados de la app principal. Build web regenerado (`index-DSAldxug.js`, `index-BcTWnyd2.css`) y bundle `Hub Panel.app` reconstruido con Apple Development y firma profunda válida. Verificado: `npm run build` de la app principal, `npm run build` del panel, `cargo check --workspace`, `cargo fmt -p atlas-panel -- --check` y `codesign --verify --deep --strict` OK. Desplegado en `atlas-hub` tras publicar `655b33a` con `./scripts/deploy-relay.sh --pull`: relay `active`, `/v1/health` OK y `/panel/` sirve los assets nuevos (`index-DSAldxug.js` 200, `index-BcTWnyd2.css` 200; el viejo `index-DaaFBFVS.js` devuelve 404). Nota: `dist/` está ignorado por `.gitignore`; los assets del panel se versionan con `git add -f`.
- **Documentación relacionada:** `docs/panel-app-plan.md` (§ Rediseño de la UI del panel), `docs/atlas-hub.md` (§7, §10), `AGENTS.md` (§ Builds separados).

### Fix: URL del relay por nombre en frontal y núcleo Tauri

- **Commit:** `fix(frontend): usar atlas-hub.local como URL por defecto del relay`
- **Fecha:** `2026-10-26`
- **Descripción:** el frontal web en dev (`src/App.tsx`) y el núcleo Tauri (`src-tauri/src/lib.rs`) dejan de usar la IP `192.168.100.26` como defecto y pasan a `http://atlas-hub.local:8765`, coherente con `ATLAS_RELAY_URL` y con la regla de no hardcodear IPs (la IP del servidor puede cambiar). Verificado con `npm run build` y `cargo check --workspace`.
- **Documentación relacionada:** `docs/relay-api.md` (base por defecto), `AGENTS.md` (§ URL del relay).

### Hub Panel: renombrado del bundle y ventana con Dock/Cmd+Tab

- **Commit:** `feat(panel-app): renombrar el bundle a Hub Panel y ventana con Dock/Cmd+Tab`
- **Fecha:** `2026-10-25`
- **Descripción:** la app pasa a llamarse **Hub Panel** en todo lo visible (`productName` → bundle `Hub Panel.app`, título de ventana, tooltip del icono, notificaciones y logs), manteniendo a propósito el identificador `com.atlas.panel` porque de él cuelgan `~/Library/Application Support/com.atlas.panel/` (clave SSH del reinicio y marcador de autoarranque) y el binario interno `Contents/MacOS/atlas-panel`. Se corrige además el comportamiento de ventana: con `ActivationPolicy::Accessory` fijo la app no salía en Cmd+Tab ni tenía menú superior; ahora `set_window_policy()` alterna `Regular` con la ventana visible (Dock, Cmd+Tab y menú) y `Accessory` al cerrarla (solo icono de barra), aplicado en `setup`, `show_panel()` y `CloseRequested`. Migración local: `launchctl bootout` del LaunchAgent antiguo, borrado de `~/Library/LaunchAgents/ATLAS Panel.plist`, borrado del marcador `autostart-initialized`, sustitución de `~/Applications/ATLAS Panel.app` por `Hub Panel.app` con `ditto` y primer arranque para que el plugin registre `Hub Panel.plist` (`RunAtLoad=true`, ruta nueva). Verificado: firma profunda válida, `CFBundleName = Hub Panel`, `CFBundleExecutable = atlas-panel`, app corriendo desde `~/Applications/Hub Panel.app`, `lsappinfo` con `type="Foreground"`, relay en verde, y confirmación del usuario de Dock + Cmd+Tab + menú superior con la ventana abierta y solo icono de barra al cerrarla. `cargo check -p atlas-panel` y `cargo fmt --check` OK.
- **Documentación relacionada:** `AGENTS.md` (§ App Hub Panel: ventana, Dock/Cmd+Tab y nombre), `docs/panel-app-plan.md` (§6, §7 "Renombrado a Hub Panel").

### Watchdog del relay: reinicio automático en atlas-hub (F5)

- **Commit:** `feat(health): watchdog systemd que reinicia el relay si no responde (F5)`
- **Fecha:** `2026-10-25`
- **Descripción:** red de seguridad en el servidor, independiente del Mac. `deploy/server/atlas-healthcheck.py` (solo stdlib) comprueba `/v1/health` en la IP LAN autodetectada (nunca loopback), con timeout 3 s, y exige HTTP 200 + `ok: true`; tras **2 fallos consecutivos** ejecuta `systemctl restart atlas-relay`. Guarda el contador en `/var/lib/atlas-health/failures` y lo reinicia tras cada intento (si el servicio no levanta, espera otra tanda en vez de martillear cada minuto); si el servicio está `activating`/`deactivating` no lo pisa. Modo seco (`ATLAS_HEALTH_DRY_RUN=1`) y overrides de URL/timeout/umbral/estado/unidad para poder probarlo sin tocar el servicio; exit 0 salvo error real al reiniciar. Unidades: `atlas-health.service` (oneshot, root, `StateDirectory`, `TimeoutStartSec=45`, `Nice`, `NoNewPrivileges`, `ProtectHome`, `PrivateTmp`, `ProtectKernelTunables`, `ProtectControlGroups`) y `atlas-health.timer` (90 s tras arranque, luego 60 s). Instalación única con `scripts/deploy-healthcheck.sh` (copia las unidades, `sudo` interactivo, `daemon-reload`, `enable --now` y primera pasada; aborta si el script no está ya en `/opt/atlas/repo`). Verificado: en local sano contra el relay real y en seco con `1/2` → `2/2` → `DRY RUN: reiniciaría`; en `atlas-hub` timer `enabled`/`active` con primera pasada `Result=success` y prueba de caída real: relay parado a las 23:24, reinicio automático a las 23:26:01 y `/v1/health` 200 a las 23:26:05, contador a 0. `NRestarts` sigue en 0 porque systemd no cuenta los reinicios manuales.
- **Documentación relacionada:** `docs/atlas-hub.md` (§9 watchdog y su operación), `docs/panel-app-plan.md` (§7 F5), `AGENTS.md` (watchdog y mantenimiento).

### ATLAS Panel: aviso macOS al caer el relay (F4)

- **Commit:** `feat(panel-app): aviso macOS al caer el relay (F4)`
- **Fecha:** `2026-10-25`
- **Descripción:** la app de barra de menús avisa cuando el relay deja de responder. Añade `tauri-plugin-notification` (2.7) registrado en Rust (`NotificationExt`); el bucle de salud, al detectar la transición a `RelayStatus::Down`, muestra una notificación `ATLAS · relay sin conexión` con el cuerpo `No se puede alcanzar <ATLAS_RELAY_URL>. Abre el panel para reiniciarlo.` Solo avisa al **entrar** en rojo (nunca en cada sondeo) y con un enfriamiento de 300 s para relays que oscilan; si al arrancar ya está caído avisa una vez. `on_action` del plugin: un clic (`tap`) abre la ventana del panel, sin reiniciar nada por su cuenta (la doble confirmación sigue en la UI). En dev el aviso está silenciado para no llenar el centro de notificaciones en cada recarga, con escape `ATLAS_PANEL_NOTIFY=1`. No requiere permisos nuevos en `capabilities/default.json` porque se emite desde Rust. Verificado: en dev con `ATLAS_PANEL_NOTIFY=1 ATLAS_RELAY_URL=http://127.0.0.1:9` el estado pasa a `relay sin conexión` y el aviso se emite sin error; en el bundle instalado lanzado con `open -n -a "$HOME/Applications/ATLAS Panel.app" --env ATLAS_RELAY_URL=http://127.0.0.1:9` aparece la notificación y el clic abre la ventana (confirmado por el usuario); vuelta a la normalidad con `/v1/health` 200. `cargo check --workspace`, `cargo test -p atlas-panel` y `cargo fmt --check` OK; bundle reconstruido con Apple Development (14,2 MiB), firma profunda válida e instalado en `~/Applications`.
- **Documentación relacionada:** `docs/panel-app-plan.md` (§7 F4, §8), `AGENTS.md` (§ App ATLAS Panel: notificaciones).

### ATLAS Panel: reinicio del relay por SSH con clave restringida (F3)

- **Commit:** `feat(panel-app): reinicio del relay por SSH con doble confirmación (F3)`
- **Fecha:** `2026-10-25`
- **Descripción:** la app de barra de menús puede reiniciar el relay sin depender de nadie delante del servidor. Clave `ed25519` exclusiva en `~/Library/Application Support/com.atlas.panel/keys/panel_ed25519` (`600`, fuera del repo), instalada en `~adria_admin/.ssh/authorized_keys` de `atlas-hub` con comando forzado `sudo systemctl restart atlas-relay && sudo systemctl is-active atlas-relay` y `no-pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding`; el `sudo` sin contraseña lo aporta `deploy/server/atlas-deploy.sudoers`. El comando IPC `restart_relay` no acepta parámetros: valida la clave, ejecuta `/usr/bin/ssh` con host fijo `atlas-hub`, `BatchMode`, `IdentitiesOnly`, `StrictHostKeyChecking=yes` y timeout de 25 s, y devuelve `{ ok, state, output }`. En la UI compartida (`apps/panel`) aparece "Reiniciar relay" solo dentro de Tauri, con `RestartCard` de dos pasos; el menú de la barra activa "Reiniciar relay…" (abre la ventana y emite `panel://restart-requested`) y el resultado se muestra como toast. Verificado: prueba directa con la clave (`rc=0`, `active`, relay de nuevo OK en `192.168.100.26:8765`), `cargo test -p atlas-panel -- --ignored` con `consulta_health_del_relay_real` y `reinicia_el_relay_real` en verde (1,42 s), bundle reconstruido con Apple Development, firma profunda válida e instalado en `~/Applications`, panel web regenerado con el nuevo botón, `cargo check --workspace`, `cargo test -p atlas-panel` y `cargo fmt --check` OK. Prueba de caída real con el usuario: `atlas-relay` parado en `atlas-hub` (`inactive`, `/v1/health` sin respuesta) → semáforo rojo y reinicio desde la UI con doble confirmación → `active`, toast `✅ Relay reiniciado (active)`, health OK y relay de nuevo escuchando en `192.168.100.26:8765`. Desplegado en `atlas-hub` con `./scripts/deploy-relay.sh --pull` (`/v1/health` OK): `/panel/` sirve `index-DaaFBFVS.js` y `index-CQ9_Qwgq.css` (200) y el asset antiguo devuelve 404. Nota: la comprobación de cambios sin commitear del script abortaba también con `--push` (solo `--pull` la evitaba); se desplegó con `--pull` porque los WIP de `src/` siguen abiertos, y el fix quedó en el commit `fix(deploy): --push ya no aborta por cambios sin commitear`.
- **Documentación relacionada:** `docs/panel-app-plan.md` (§4, §7 F3, §8), `AGENTS.md` (§ App ATLAS Panel: reinicio y clave), `docs/atlas-hub.md` (§4 clave del panel).

### ATLAS Panel: bandeja con semáforo, autoarranque y bundle firmado (F2)

- **Commit:** `feat(panel-app): bandeja con semáforo, autoarranque y bundle firmado (F2)`
- **Fecha:** `2026-10-25`
- **Descripción:** la app independiente `apps/panel-app` pasa a ser una app de barra de menús. Añade `TrayIconBuilder` con id `main`, iconos de semáforo embebidos (`icons/tray-ok|warn|down.png`), tooltip y menú (estado, "Abrir panel", "Reiniciar relay…" deshabilitado hasta F3, "Abrir al iniciar sesión" y "Salir" con ⌘Q). Un bucle async sondea `/v1/health` cada 10 s: verde si `ok:true`, ámbar si el relay responde mal (HTTP no-2xx o JSON sin `ok:true`), rojo si no hay red/timeout; solo actualiza icono/menú al cambiar de estado y emite `panel://relay-status`. Cerrar la ventana (Cmd+W) ahora la oculta en vez de terminar la app; se reabre con clic izquierdo en el icono o "Abrir panel". En macOS usa `ActivationPolicy::Accessory` (sin Dock). Autoarranque con `tauri-plugin-autostart` (LaunchAgent `~/Library/LaunchAgents/ATLAS Panel.plist`, activado en el primer arranque del bundle y desactivable desde el menú, con marcador para no reactivarse solo; deshabilitado en dev). Bundle `ATLAS Panel.app` 0.1.0 firmado con Apple Development (`codesign --verify --deep --strict` válido) e instalado en `~/Applications`. Verificado en dev con relay real (`relay OK` + UI por IPC) y con `ATLAS_RELAY_URL=http://127.0.0.1:9` (`relay sin conexión`, app viva); arranque del bundle instalado, LaunchAgent creado con la ruta correcta y probado con `launchctl bootstrap` (launchd arrancó la app: `state = running`, `runs = 1`), y login real confirmado por el usuario; `cargo check --workspace`, `cargo test -p atlas-panel` y `cargo fmt --check` OK. Reglas de uso/refresco/lanzamiento/bundle/autoarranque añadidas a `AGENTS.md`.
- **Documentación relacionada:** `docs/panel-app-plan.md` (§7 F2 y F2 extra), `AGENTS.md` (§ App ATLAS Panel).

### ATLAS Panel: scaffold de la app macOS independiente (F1)

- **Commit:** `feat(panel-app): scaffold Tauri v2 con UI compartida y comandos HTTP`
- **Fecha:** `2026-10-25`
- **Descripción:** nueva app de escritorio independiente de la app principal en `apps/panel-app` (Tauri v2, identifier `com.atlas.panel`, ventana y bundle propios, versión `0.1.0`). Reutiliza el frontend de `apps/panel` con dos builds: el del relay sigue con base `/panel/` en `apps/panel/dist` y el de la app usa base relativa (`PANEL_BASE=./`) y sale a `apps/panel-app/dist` (`PANEL_OUT_DIR`). `apps/panel/src/api.ts` detecta Tauri (`isTauri()`) y envía las peticiones por los comandos IPC `api_get`/`api_post`, implementados en Rust con `reqwest` (timeout 8 s); en navegador sigue usando `fetch` con CORS. El backend valida que la ruta empiece por `/v1/` y rechaza URLs absolutas, `..`, fragmentos y espacios, de modo que el webview no puede usar el comando como proxy. Añadido `apps/panel-app/src-tauri` al workspace de Cargo. Verificado: `cargo check --workspace`, `cargo test -p atlas-panel` (validación de rutas + `/v1/health` real contra `atlas-hub`), `npm run build` de la app principal y arranque real con `tauri dev` (la UI sondea `/v1/system`, `/v1/health`, `/v1/session`, `/v1/stats` y `/v1/logs` por IPC). `npm run lint` mantiene 4 errores previos en `apps/panel` (refs durante render y fast-refresh), ajenos a este cambio.
- **Documentación relacionada:** `docs/panel-app-plan.md` (§7 F1), `docs/index.md`.

### Fix: el relay ya no puede quedar escuchando en loopback si arranca sin red

- **Commit:** `fix(relay): reintentar autodetección de IP LAN al arrancar sin red`
- **Fecha:** `2026-10-25`
- **Descripción:** tras el reinicio de `atlas-hub` a las 11:07 el relay arrancó 5 s después, antes de que el Wi-Fi/DHCP tuviera IP; `lan_ip()` cayó al fallback `127.0.0.1` y el relay quedó activo pero inalcanzable desde la LAN (panel y frontal sin interactuar). Como el socket de loopback se abre sin error, `Restart=on-failure` no se disparaba. Ahora, cuando `RELAY_HOST` está vacío y la autodetección devuelve loopback, el relay reintenta cada 2 s hasta 60 s y, si sigue sin IP LAN, sale con error de config (exit 2) para que systemd lo reinicie. Verificado en `atlas-hub`: tras reiniciar quedó escuchando en `192.168.100.26:8765`, `/v1/health` OK y `/panel/` 200.
- **Documentación relacionada:** `docs/atlas-hub.md` (§10 troubleshooting, §11 notas de instalación).

### Panel ATLAS recortado a atlas-hub: fuera docker/nube/unidades fantasma y unidades de usuario

- **Commit:** `feat(panel): recortar panel a atlas-hub (sin docker/nube/unidades fantasma)`
- **Fecha:** `2026-10-24`
- **Descripción:** auditoría de servicios en `atlas-hub` contra la docu: solo están instalados y operativos `ssh.service`, `avahi-daemon.service` y `atlas-relay.service` (unidad de sistema idéntica al repo); `ufw` está instalado y `enabled` pero **INACTIVA** (pendiente de activar con sudo interactivo). NO existen en atlas-hub: docker (sin binario/socket), tailscale, cups, macfan, lid-monitor, smartmontools, NetworkManager (la red la gestiona ifupdown), el compose de Nextcloud (`/home/adria/nextcloud/…`) ni las piezas de host del panel antiguo (polkit `50-atlas-panel.rules`, sudoers `atlas-panel`, ayudante `panel-docker.sh`). Corte aplicado: en `server/system_monitor.py` desaparecen docker/nube/tailscale del snapshot (`GET /v1/system` sin claves `docker`/`cloud`), el alcance de usuario (sin linger) y el ayudante sudo; `PANEL_ACTION_UNITS` queda **VACÍA** por defecto (solo se reactiva por `.env` al integrar unidades + reglas polkit); unidades por defecto ahora `ssh, avahi-daemon, ufw, atlas-relay`; `KNOWN_PORTS` reduce a 22/8765. En `server/atlas_relay.py` el flujo asks/resolve solo acepta `kind: "service"` y `cancel_all` (fuera compose). Frontend `apps/panel/`: eliminadas tarjetas Contenedores/Docker y Nube·Nextcloud (y sus tipos), rótulo `homelab`→`atlas-hub`; build nuevo desplegado vía Git (assets hash renombrados). Docu actualizada: `docs/atlas-hub.md` (§3 perímetro, §7 panel, §9/§10/§11) y `docs/relay-api.md` (schema `/v1/system`, kinds de asks y variables `PANEL_*`). Nota: el unit systemd del repo cambia solo en un comentario (el instalado sigue funcional hasta un próximo paso con sudo interactivo).
- **Documentación relacionada:** `docs/atlas-hub.md` (§3, §7), `docs/relay-api.md`.

### Panel ATLAS v1: observador del sistema, acciones con doble confirmación y /panel estático

- **Commit:** `feat(relay): observador /v1/system, acciones con doble confirmación y /panel estático` (`docs:` previo: `docs: manual de operaciones del relay y API del panel`)
- **Fecha:** `2026-10-23`
- **Descripción:** nuevo módulo `server/system_monitor.py` (unidades systemd sistema+usuario, puertos `ss`, docker vía ayudante sudo restringido `/usr/local/lib/atlas/panel-docker.sh`, nube Nextcloud + `tailscale serve`, recursos/batería/temperatura) con caché de 10 s. Endpoints: `GET /v1/system`, `POST /v1/system/asks` → `POST /v1/system/resolve` (doble confirmación, op-id TTL 30 s, ya sea acción de unidad, compose app/db o cancel_all) y `POST /v1/system/cancel_all`; `Brain.cancel_all()` + trackeo `inflight`; `/v1/health` ampliado (`bot.username` de `getMe`, `queue`, `inflight`); CORS multi-origen (eco del Origin solicitante), estáticos del panel en `/panel/*`. Frontend `apps/panel/` (React 19 + Vite, base `/panel/`, sin router) con tarjetas: Servicios systemd (start/stop/restart), Puertos, Contenedores, Nube Nextcloud, Este Mac (RAM/disco/temp/batería), Relay·Telegram (bot, tokens por modelo, cola), Peticiones (mensajes con origen TG/local + cancelar) y Log del relay; tarjeta ámbar de confirmación clonada del `ConfirmationPanel` del frontal. Permisos en homelab: polkit `50-atlas-panel.rules` (whitelist docker/cups/avahi/macfan/lid-monitor/smartmontools; sshd/tailscaled/NetworkManager excluidos a propósito) y sudoers `/etc/sudoers.d/atlas-panel` para el ayudante. Panel verificado en `http://192.168.100.26:8765/panel/` con acción real ejecutada tras confirmación.
- **Documentación relacionada:** `docs/atlas-hub.md` (manual del servidor), `docs/relay-api.md`, `docs/index.md`.

### Sync del relay: procesar historial y confirmaciones en primera sync + apuntar a homelab

- **Commit:** `feat(frontend): procesar historial y confirmaciones en primera sync del relay y apuntar a homelab` (`770c1dd`)
- **Fecha:** `2026-10-23`
- **Descripción:** la primera sincronización de `pollDevRelay()` ahora procesa mensajes del historial (sin animar letras), confirmaciones pendientes y confirmaciones resueltas, en lugar de solo marcar todo como visto. La URL por defecto del relay en Tauri cambia de `127.0.0.1` a `192.168.100.26` (homelab). Consolidada la documentación de reglas de construcción y pruebas en `AGENTS.md`; eliminados `docs/construction-rules.md` y `docs/testing.md`. Desplegado en homelab con `./scripts/deploy-relay.sh --push`; relay verificado sano en `http://192.168.100.26:8765/v1/health` (`{"ok": true, "telegram": "enabled", "llm": "groq", "calendar": "standby", "events": 0}`).
- **Documentación relacionada:** `docs/relay-api.md`, `AGENTS.md`.

### Fix: mensajes de Telegram no aparecían al abrir el frontend (modo dev)

- **Commit:** `Fix dev: procesar mensajes del historial en la primera sincronización con el relay`
- **Fecha:** `2026-10-18`
- **Descripción:** en modo dev, cuando se enviaban mensajes por Telegram
  sin el frontend activo y luego se abría la app, los mensajes de usuario no
  aparecían — solo las respuestas del LLM. Causa: la primera sincronización
  de `pollDevRelay()` marcaba todos los eventos como vistos (incluidos los
  mensajes del historial) sin procesarlos. Fix: la primera sync ahora también
  procesa mensajes (sin animar letras), confirmaciones y estados. Verificado:
  `npm run build`, `npm run lint`, `cargo check --workspace`.
- **Documentación relacionada:** `docs/relay-api.md`.

### Comando /log: últimos 3 registros en pantalla

- **Commit:** `Comando /log: muestra ultimos 3 registros del log sin llamar al LLM`
- **Fecha:** `2026-10-17`
- **Descripción:** comando `/log` que muestra los últimos 3 registros del log
  en el panel de chat sin llamar al LLM. Útil para debugging rápido.
- **Documentación relacionada:** `docs/relay-api.md`.

### Logging: log detallado + endpoints /v1/logs y /v1/stats

- **Commit:** `Logging: log detallado (respuestas, tokens, tools, interacciones) + endpoints /v1/logs y /v1/stats`
- **Fecha:** `2026-10-17`
- **Descripción:** log detallado a archivo (`temp/atlas-relay/relay.log`) con
  categorías RECEIVE, PROCESS, LLM, TOOL, COMPLETE, CANCEL, CONFIRM, TELEGRAM,
  LOCAL_REPLY. Tracking de tokens por modelo (prompt/completion/total/calls).
  Endpoints `GET /v1/logs?tail=N` y `GET /v1/stats`. Verificado live.
- **Documentación relacionada:** `docs/relay-api.md`.

### Fix CalDAV: evitar throttle de Apple

- **Commit:** `Fix CalDAV: evitar throttle de Apple (PROPFIND+GET en vez de REPORT) + ampliar barras de chat/input`
- **Fecha:** `2026-10-17`
- **Descripción:** el cliente CalDAV usaba `REPORT` (filtrado por fecha en servidor)
  que Apple throttled (403). Ahora usa `PROPFIND` (listar .ics) + `GET`
  (leer cada evento) con concurrencia (ThreadPoolExecutor, 8 workers) y
  filtrado de fecha en cliente. Caché de 120 s en el relay. Verificado live:
  lectura de 5 eventos en 11 s, escritura (crear/borrar) con confirmación UI.
  Barras de chat e input ampliadas a 400 px.
- **Documentación relacionada:** `docs/tools.md`, `docs/relay-api.md`.

### UI/Chat: streaming visual + limpieza de código muerto

- **Commit:** `UI/Chat: streaming visual + limpieza de codigo muerto del intento de streaming server`
- **Fecha:** `2026-10-16`
- **Descripción:** streaming simulado en el frontend (revelado progresivo
  letra a letra con cursor `▌`, cadencia 18 ms) sin depender del relay.
  Eliminado código muerto del intento de streaming server-side:
  `_push_stream`, tipo `StreamChunk`, acción `conversation.stream_chunk`,
  listener IPC y rama en el poll de dev. Contratos TS/Rust/docs coherentes.
- **Documentación relacionada:** `docs/contracts.md`, `docs/relay-api.md`.

### UI: anillo pensando + toggle del chat + panel suave

- **Commit:** `UI: anillo pensando + toggle del chat + panel suave`
- **Fecha:** `2026-10-16`
- **Descripción:** barra de entrada compacta (320px) con indicador orbital
  de pensamiento y toggle del panel apilados en el mismo hueco con fundido
  cruzado (sin desmontar nodos ni reiniciar el giro). Animaciones del panel
  con blur y easing (950ms aparecer, 1250ms desaparecer). Burbuja de
  órbita con estilo frosted glass. Colores fijos del agente (sin paleta
  multi-agente). Verificado: build, lint, test (13/13).
- **Documentación relacionada:** `docs/implementation-plan.md`.

### Fase 4: tools de calendario

- **Commit:** `Fase 4: tools de calendario`
- **Fecha:** `2026-10-16`
- **Descripción:** `calendar_read` (todos, auto) + `calendar_write` (solo
  Exámenes/Celebraciones/Horario/Deberes, siempre con confirmación en UI).
  Bucle multi-turno con function calling, allowlist servidora (ni el permiso
  del usuario la salta), confirmaciones con caducidad, panel ámbar.
  Verificado live: lectura, deny, allow con rechazo en Familia, escritura real
  en Deberes. Throttle de Apple intermitente durante las pruebas.
- **Documentación relacionada:** `docs/tools.md`, `docs/relay-api.md`,
  `docs/implementation-plan.md`.

### Fase 3: cerebro en Python + panel

- **Commit:** `Fase 3: cerebro en Python y panel`
- **Fecha:** `2026-10-16`
- **Descripción:** el cerebro se muda al relay Python 24/7 (sesiones
  persistidas, Groq con 3 claves rotativas, worker FIFO, respuesta directa a
  Telegram, cola de eventos). Rust adelgaza a contratos + HTTP (`session.rs` y
  `provider.rs` eliminados). Panel de conversación con respuestas del LLM.
  Verificación: cerebro live con Groq real; incidencia 403 por UA de urllib
  resuelta con UA propio; fix replay (cursor vivo en `/v1/session`, hidratación
  sin letras, vistos por `requestId:rol`).
- **Documentación relacionada:** `docs/architecture.md`,
  `docs/implementation-plan.md`, `docs/relay-api.md`.

### Revisión de estabilidad (2026-10-16)

- **Commit:** `Fase 3: cerebro en Python y panel`
- **Descripción:** relay: poda del conjunto de canceladas, backoff exponencial
  del poll (5s→60s), salida dura con token inválido, `health.events` honesto,
  timestamps en log. Frontal: tope de 200 mensajes, poda de timers al drenar.
  Rust: cero warnings, clippy limpio. Suite verde + ciclo Groq live.
- **Limitaciones conocidas:** cola de jobs sin cota (latencia crece si Groq va
  lento); redelivery de Telegram ante caída entre batches (duplicado posible);
  eventos en memoria (no sobreviven al reinicio; el historial sí).

### Fase 2: canales, relay y sesiones

- **Commit:** `Fase 2: canales, relay y sesiones`
- **Fecha:** `2026-10-12`
- **Descripción:** Atlas recibe mensajes por 2 canales (input local + Telegram)
  que convergen en el núcleo. `crates/atlas-core`: contratos espejo, sesiones
  identificadas/cancelables, stub local tras interfaz `Responder`, cliente HTTP
  mínimo del relay (solo std). IPC Tauri: `conversation_send/cancel`,
  `session_get`, `relay_drain`; eventos `session.state_changed` y
  `conversation.message_appended`; errores `AtlasError`. Relay Python
  (stdlib, polling saliente, FIFO, solo red local). Frontend suscrito a eventos
  con la misma cadencia visual en ambos canales y botón de cancelar.
  Verificación: `npm run build`, `npm run lint`, `npm run test` (10/10),
  `cargo test -p atlas-core` (15/15), `cargo check --workspace`, humo del relay.
- **Documentación relacionada:** `docs/contracts.md`, `docs/implementation-plan.md`,
  `docs/architecture.md`.

### Bot de Telegram creado y verificado

- **Commit:** `Fase 2: canales, relay y sesiones` (el token vive solo en
  `.env` local, nunca en Git).
- **Fecha:** `2026-10-12`
- **Descripción:** bot @ATLAS_Assister_BOT creado vía @BotFather y verificado con
  `getMe`. `TELEGRAM_ALLOWED_USER_IDS` fijado con 1 id. Modo polling saliente
  (`getUpdates`), sin webhook, según lo decidido en el plan.
- **Documentación relacionada:** `docs/implementation-plan.md`.

### Initial commit

- **Commit:** `Initial commit`
- **Descripción:** creación del repositorio nuevo con la base visual actual de Atlas y su configuración inicial.

### Anclar documentación y cerrar fase 1

- **Commit:** `Anclar documentación y cerrar fase 1`
- **Fecha:** `2026-10-12`
- **Descripción:** publica `AGENTS.md` y toda la documentación de Atlas (arquitectura, contratos, reglas de construcción, plan, implementado, seguridad, release y testing) y marca la Fase 1 — base visual estable — como completada. Verificación previa: `npm run build`, `npm run lint` y `cargo check --workspace` pasan sin errores.
- **Documentación relacionada:** `docs/index.md`, `docs/architecture.md`, `docs/contracts.md`, `docs/construction-rules.md`, `docs/implementation-plan.md`, `docs/implemented.md`, `docs/security.md`, `docs/release.md`, `docs/testing.md`.

### Delegación por intención a Hefesto (entrega 3)

- **Commit:** `feat(hefesto): operación outcome de lectura para el controlador` … `feat(chat): etiqueta HEFESTO violeta para continuadores` (`10f3ae1`…`616e16d`)
- **Fecha:** `2026-10-29`
- **Descripción:** el Brain del relay delega encargos a Hefesto por intención del LLM sin bloquear el chat: operación `outcome` de lectura (rol controller) en el protocolo v1, el listener entrega el journal y deriva el dispositivo, herramienta `hefesto_echo` con catálogo dinámico, continuador persistente con cancelación, hilo de seguimiento con recuperación tras reinicio, contratos `agent`/`taskId` en los tres espejos (docs, Rust, TypeScript) y etiqueta violeta HEFESTO en la UI. Desplegado en atlas-hub y probado en vivo (local y Telegram, cancelación, suspensión y reinicio). Pruebas: 87 Python, 37 frontend, build y `cargo check --workspace`.
- **Documentación relacionada:** `docs/hefesto-plan.md` §8, `docs/implementation-plan.md`, `docs/contracts.md`.

### Cancelación a mitad de turno (dos arreglos)

- **Commit:** `fix(hefesto): la cancelación a mitad de turno no ejecuta herramientas` y `fix(chat): el botón de cancelar queda activo durante la petición`
- **Fecha:** `2026-10-29`
- **Descripción:** la prueba en vivo de cancelación destapó dos defectos. En el relay, el único control de cancelación estaba al cierre del turno (`_complete`): si el usuario cancelaba mientras el LLM pensaba, la herramienta se ejecutaba igual y la delegación se registraba después, publicando el continuador; ahora `_handle_tool_call` y `_delegate_echo` revalidan la cancelación. En la app, `InputBar` deshabilitaba el input y el botón de enviar durante una petición en curso, de modo que ni Enter ni la X llegaban a `onCancel`; ambos quedan activos y el envío del formulario enruta a la cancelación. Tests de regresión añadidos en ambos lados.
- **Documentación relacionada:** `docs/hefesto-plan.md` §8.

### Cierre de la entrega 2 de Hefesto

- **Commit:** `feat(hefesto): suspensión remota de Hefesto desde el relay` … `chore(panel): build con la tarjeta Hefesto` (`1ade92e`…`cc92ca1`)
- **Fecha:** `2026-10-30`
- **Descripción:** cierra la entrega 2 con sus tres frentes. (1) Atajo local `cmd+shift+a` que alterna la ventana de chat con lógica pura y testeada (`next_visibility`: oculta solo si está visible y con foco). (2) Control de suspensión de Hefesto desde el Hub Panel: el relay expone `GET /v1/hefesto/status` y `POST /v1/hefesto/suspend` (kill switch con reintento ante `stale_generation`, tras `_lan_only()`), y el panel añade la tarjeta Hefesto con badge, cadena de estado y botón Suspender de un clic. (3) Matriz de fallos en vivo verificada con el usuario: salida normal, crash con recuperación, pérdida de red, suspensión remota y local, reinicio con encargo en vuelo (sin reejecución) y el atajo. Pruebas: Python 93 (88 + 5), build del panel y `cargo test -p atlas-next`. Desplegado con `./scripts/deploy-relay.sh` y bundle reconstruido con Apple Development.
- **Documentación relacionada:** `docs/hefesto-plan.md` §8, `docs/atlas-hub.md` §6.

### Lectura segura de archivos de Hefesto (puerta 4, corte 1)

- **Commit:** `3a4fd1a`…`295da62` (spec, plan, herramientas, journal v2, despachador, relay, docs y fix IPv4)
- **Fecha:** `2026-10-30`
- **Descripción:** primer corte de la puerta 4 — solo lectura. El protocolo pasa a v2 con `hefesto.list_dir` y `hefesto.read_file` sobre raíces del usuario (Documents, Desktop, Downloads, Pictures, Music, Movies), contención canónica por componentes (un enlace que sale se rechaza), 100 entradas por listado, 16 KiB por lectura y binarios rechazados como «no legible». Cada operación pide consentimiento antes de exportar contenido y el resultado vuelve al modelo en el mismo turno (lo redacta Atlas; las lecturas no generan mensaje «Hefesto:» aparte). El cliente Rust resuelve el nombre y prefiere IPv4 porque el link-local de mDNS agotaba el timeout e impedía registrar el dispositivo. Probado en vivo con el usuario: tarjeta de confirmación, `LUNA-42` leída de `~/Documents/atlas-prueba-lectura.txt` y `/etc/hosts` rechazado por estar fuera de las raíces. Pruebas: Python 147, `cargo test --workspace`, clippy `-D warnings` y `cargo fmt --check`; relay desplegado y bundle Apple Development con firma profunda válida.
- **Documentación relacionada:** `docs/hefesto-plan.md` §5 y §6, `docs/contracts.md`.

### Órbitas por fase del turno

- **Commit:** `f4c2ddc`, `1899526`, `e0eb90c`
- **Fecha:** `2026-10-30`
- **Descripción:** las órbitas del orbe dejan de mostrar solo la petición y la confirmación: el relay publica `session.state_changed` en `executing` con el `toolId` antes de ejecutar cada herramienta, y la app sustituye la órbita de la fase anterior por la real. Hefesto se dibuja en violeta («Hefesto · Leyendo archivo», «Hefesto · Listando carpeta», «Hefesto · Encargo»), otras herramientas con su nombre en azul y «Atlas · Redactando respuesta» mientras redacta; al terminar el turno todo estalla. La primera versión dependía del render y el drenado por lotes la ocultaba, así que el controlador (`src/state/phaseOrbits.ts`, con pruebas sobre un puerto falso) crea cada órbita al procesar el evento de estado y el drenado baja a 1 s. El `message` de `executing` es solo el `toolId`, nunca rutas ni contenido. Además, el cliente de Hefesto reintenta la resolución del nombre (mDNS lento dejaba el registro colgado hasta relanzar) y construye TLS/resolución dentro del hilo, fuera del arranque de la ventana. Verificado en vivo: el flujo del relay emite `thinking → confirmation → executing 'hefesto_read_file' → responding → completed`, órbita violeta tras permitir y azul al responder; paquete Apple Development instalado. Pruebas: 51 frontend, 150 Python, `cargo test --workspace`, clippy y fmt.
- **Documentación relacionada:** `docs/contracts.md`, `docs/implementation-plan.md`, `docs/hefesto-plan.md` §8.

### Escritura segura de archivos de Hefesto (puerta 4, corte 2)

- **Commit:** `cf1f3ab`…`e1a4cee` (protocolo v3, herramientas, journal v3, despacho, relay y docs) más `feat(hefesto): burbuja y tarjeta de Hefesto en escritura y renombrado`
- **Fecha:** `2026-10-30`
- **Descripción:** segundo corte de la puerta 4 — escritura con consentimiento. El protocolo pasa a v3 con `hefesto.write_file` (`{path, content, mode}`), `hefesto.rename` (`{from, to}`) y la interna `hefesto.file_info`; el dispositivo crea sin pisar (temporal + `fsync` + `hard_link`), sobrescribe con el sha256 del plan y `rename` atómico conservando el modo, y mueve con `hard_link` + borrado en el mismo volumen. El contenido nunca se persiste (el journal guarda `contentBytes`/`contentSha256`) y una escritura pendiente queda `unknown` tras reinicio. El relay abre una sola tarjeta «Crear/Sobrescribir/Mover» con `planConfirmation` e inyecta el `expectedHash`; los errores estables y `Escrito …`/`Movido …` vuelven al modelo en el mismo turno. Probado en vivo con el relay desplegado: crear (10 B), sobrescribir (6 B), hash obsoleto rechazado sin pisar, mover (17 B) y `/etc` fuera de raíces sin tarjeta. Tras la prueba, petición del usuario: el relay publica una burbuja violeta HEFESTO (`agent: hefesto`) con el resultado de cada escritura/movimiento y la tarjeta de confirmación se etiqueta HEFESTO para `hefesto_*`. Pruebas: Python 209, frontend 54, `cargo test --workspace`, clippy y fmt; relay desplegado y bundle Apple Development con firma profunda válida.
- **Documentación relacionada:** `docs/hefesto-plan.md` §5 y §8, `docs/contracts.md`.

### Control de apps de Hefesto (puerta 7, corte 1)

- **Commit:** `c17d993`…`355fa2a` (spec y plan, protocolo v4, módulo apps, despacho, puente NSWorkspace, journal, relay, órbita y docs), registro `94cd2e0` y `fix(hefesto): cerrar una app no abierta no afirma cierre`
- **Fecha:** `2026-11-01`
- **Descripción:** primer corte de la puerta 7 — Hefesto gestiona aplicaciones. El protocolo sube a **v4** con un único `toolId` de dispositivo, `hefesto.apps` (`{action: open|close|list, name?, bundleId?, query?}`), y el relay expone **una sola** herramienta `hefesto_apps` con `requiresConfirmation: False`: abrir, cerrar y listar son triviales por adaptador y nunca abren tarjeta. La lógica pura vive en `crates/atlas-mac/src/apps.rs` (resolución híbrida: `NSWorkspace.runningApplications` como fuente de verdad y un mapa cacheado de `Info.plist` escaneado en `/Applications`, `/System/Applications` y `~/Applications`; lista con las en ejecución primero, filtrada por `query` y cortada a **≤30**) detrás del trait inyectado `AppBridge`; `src-tauri/src/hefesto_apps.rs` lo implementa reenviando al **hilo principal** la apertura del bundle (`NSWorkspace.openURL`, API pública equivalente a `openApplicationAtURL`) y `terminate`, con `run_on_main_thread` y timeout en cada ruta, sin `unwrap` y sin API privada ni lista de binarios. El cierre es **solo suave**: si la app sigue viva devuelve ««X» sigue abierta (¿tiene cambios sin guardar?); no la fuerzo» y no se fuerza nada; si no estaba abierta responde ««X» no está abierta» sin publicar burbuja (defecto destapado por la revisión final —antes afirmaba «Cerrada»— y corregido con `CloseOutcome::NotRunning`). El journal trata `hefesto.apps` como operación sin contenido (las claves de argumentos se restringen antes de guardar) y una invocación en vuelo queda `unknown` tras reinicio, sin reejecutar. Tras el éxito de `open`/`close` el relay publica la burbuja violeta `agent: hefesto` («Abierta «X»»/«Cerrada «X»»); `list` vuelve al modelo sin burbuja, y la órbita «Hefesto · Gestiona apps» se clavea en el `toolId`. Probado en vivo con el relay desplegado: `list` devuelve las apps reales del Mac sin burbuja; «abre TextEdit» arranca el proceso (PID verificado) y burbuja «Abierta «TextEdit»»; «cierra TextEdit» lo termina suavemente con «Cerrada «TextEdit»» y el proceso desaparece; «abre NoExiste-QA-9999» responde «no encuentro …» sin abrir nada y sin burbuja; «cierra Mail» con Mail no abierta responde ««Mail» no está abierta» sin burbuja; sin procesos huérfanos ni RAM añadida. Pruebas: `cargo test --workspace` 107 (2 ignoradas), clippy `--workspace --all-targets -- -D warnings` limpio, Python 271, frontend 55 y `npm run build`; relay desplegado a v4 (`./scripts/deploy-relay.sh`, push `8273df7..355fa2a`) y bundle Apple Development con firma profunda válida instalado en `/Applications/Atlas.app`. La deuda preexistente de `cargo fmt` en `atlas-core` y de lint en `apps/panel` se limpió después en `chore(panel): formato y lint limpios`.
- **Documentación relacionada:** `docs/hefesto-plan.md` §5, §6 y §8, `docs/contracts.md`, `docs/implementation-plan.md`.

### Teclado sintético de Hefesto (puerta 7, corte 2)

- **Commit:** `2ef02eb`…`24ae479` (spec y plan, protocolo v5, módulo teclado, despacho, puente CGEvent, journal, relay, fix de logs, órbita y docs)
- **Fecha:** `2026-11-01`
- **Descripción:** segundo corte de la puerta 7 — Hefesto escribe texto y pulsa un atajo en la app que está en primer plano. El protocolo sube a **v5** con un único `toolId` de dispositivo, `hefesto.keyboard` (`{action: type|combo, text?, combo?}`), y el relay expone **una sola** herramienta `hefesto_keyboard` con **tarjeta siempre** (`requiresConfirmation` + `planConfirmation`: una tarjeta por llamada válida y ninguna con entrada inválida). El texto es no vacío, ≤4096 B y sin controles; el atajo es `mods+tecla` con 1–3 modificadores y una tecla de un conjunto cerrado, al menos un modificador (nada de Enter suelto), traducido a keycodes ANSI. La lógica pura vive en `crates/atlas-mac/src/keyboard.rs` detrás del trait `KeyboardBridge`; `src-tauri/src/hefesto_keyboard.rs` implementa el puente real con **eventos Unicode de CGEvent** en el hilo principal (trozos de ≤20 unidades UTF-16, down+up, `HID`), comprueba `CGPreflightPostEventAccess` y pide el permiso **una vez por arranque** con `CGRequestPostEventAccess`, y respeta la **entrada segura** (`IsSecureEventInputEnabled`) sin postear nada. El journal trata `hefesto.keyboard` como efecto con contenido: el texto **nunca se persiste** (solo `textBytes`/`textSha256`, cuerpo en memoria), las claves se restringen a `action|text|combo` y una invocación en vuelo queda `unknown` tras reiniciar. El relay valida antes de delegar, **nunca escribe el texto en el log** (args redactados y `summary_len` en el aviso de confirmación) y **no publica burbuja** `agent: hefesto`: la tarjeta con el texto recortado a 120 caracteres es la superficie de consentimiento. La órbita «Hefesto · Tecleando» se clavea en `hefesto_keyboard`. Probado en vivo con el relay desplegado y el bundle nuevo: el texto tecleado en un documento de TextEdit **abierto desde fichero** quedó autoguardado en `/tmp/hefesto-kbd.txt` (verificado en disco, sin duplicados), `cmd+s` lo guardó de nuevo tras añadir `EXTRA` (atajo verificado), y con un diálogo de respuesta oculta el dispositivo devolvió «hay un campo con entrada segura en primer plano; no tecleo ahí» sin postear teclas. Pruebas: `cargo test --workspace` 126 (2 ignoradas), clippy `--workspace --all-targets -- -D warnings` y `cargo fmt --check` limpios, Python 326, frontend 56, `npm run build` y `npm run lint` limpios; relay desplegado a v5 (`./scripts/deploy-relay.sh`, 11 commits) y bundle Apple Development con firma profunda válida instalado en `/Applications/Atlas.app`.
- **Documentación relacionada:** `docs/hefesto-plan.md` §5, §6 y §8, `docs/contracts.md`, `docs/implementation-plan.md`.

### Multimedia de Hefesto (puerta 5)

- **Commit:** `1424ec2`…`6266fad` (spec, plan, protocolo v6, módulo media, despacho, puente de teclas de sistema, journal, relay, órbita y docs)
- **Fecha:** `2026-11-01`
- **Descripción:** puerta 5 — Hefesto sube/baja volumen y brillo, silencia y controla la reproducción con las **teclas de sistema** del Mac. El protocolo sube a **v6** con un único `toolId` de dispositivo, `hefesto.media` (`{action, count?}`), ocho acciones cerradas (`volume_up`, `volume_down`, `mute`, `brightness_up`, `brightness_down`, `play_pause`, `next`, `previous`) y `count` 1–10 solo para volumen y brillo (por defecto 1; su presencia en el resto es error). La lógica pura vive en `crates/atlas-mac/src/media.rs` (mapa a `NX_KEYTYPE_*` 0/1/2/3/7/16/17/18, validación, textos estables y guardas validar → entrada segura → permiso → pulsar) detrás del trait `KeyboardBridge`, al que se añade `press_system`; `src-tauri/src/hefesto_keyboard.rs` postea eventos **system-defined** de AppKit (`NSEventType::SystemDefined`, subtipo 8, `NX_KEYDOWN`/`NX_KEYUP` en `data1`, flag de función) al tap HID desde el hilo principal, `count` veces, reutilizando el permiso de Accesibilidad y la entrada segura del teclado, sin subprocess ni API privada. El journal trata `hefesto.media` como efecto **sin contenido** (claves cerradas `action|count`, `bad_action`/`bad_count` antes de crear fila, sin `_contents`) y lo deja `unknown` sin reentrega si el dispositivo reinicia en vuelo. El relay expone **una sola** herramienta `hefesto_media` con `requiresConfirmation: True` y `planConfirmation: True` (una tarjeta por llamada válida, ninguna con entrada inválida), valida antes de la tarjeta, normaliza `count` y **no publica burbuja** `agent: hefesto`; la órbita «Hefesto · Multimedia» se clavea en `hefesto_media`. No lee estado (volumen/pista actual): los resúmenes confirman la pulsación, no un valor. Probado en vivo con el relay v6 desplegado: «sube el volumen dos pasos» abrió la tarjeta «Subir el volumen 2 pasos», el dispositivo devolvió «Subido 2 pasos de volumen» y el Mac pasó de volumen 0/silenciado a volumen 12/sin silencio (leído con `osascript`), sin burbuja; con la pantalla bloqueada (`loginwindow` con entrada segura) el dispositivo devolvió el rechazo estable y no cambió el volumen; la matriz de validación por mTLS dio `bad_count`/`bad_action`/`bad_argument` en todos los casos inválidos. Con la pantalla desbloqueada se completó la matriz: bajar volumen (12→0), silenciar dos veces (`true→false→true`), subir y bajar brillo y play/pausa con Music (detenido→reproduciendo→pausa, y Music cerrado después), siempre con tarjeta y sin burbuja. Pruebas: `cargo test --workspace` 139 (2 ignoradas), clippy `--workspace --all-targets -- -D warnings` y `cargo fmt --check` limpios, Python 380, frontend 57, `npm run build` y `npm run lint` limpios; relay desplegado a v6 (`./scripts/deploy-relay.sh`, `/v1/health` OK) y bundle Apple Development con firma profunda válida instalado en `/Applications/Atlas.app`.
- **Documentación relacionada:** `docs/hefesto-plan.md` §5, §6 y §8, `docs/contracts.md`, `docs/implementation-plan.md`.

### Ventanas de Hefesto (puerta 7, corte 3)

- **Commit:** `85c5b14` (spec y plan), `41ec0f2`…`f31a76a` (protocolo v7, wire y módulo puro, despacho, puente Accessibility, journal, relay, órbita, corrección del foco y docs)
- **Fecha:** `2026-11-01`–`2026-11-02`
- **Descripción:** tercer corte de la puerta 7 — Hefesto lista ventanas estándar y las mueve, redimensiona o trae al frente. El protocolo sube a **v7** con `hefesto.windows` (`{action: list_windows|move_window|resize_window|focus_window, app?, title?, index?, x?, y?, width?, height?}`) y el relay expone **una sola** herramienta `hefesto_windows` con `requiresConfirmation` + `planConfirmation`: `list` es lectura sin tarjeta y cada efecto válido abre **exactamente una**; sin burbuja. La lógica pura vive en `crates/atlas-mac/src/windows.rs` (resolución índice 1-based, título exacto/contiene/ambiguo con error estable, validación de posición −20000…20000 y tamaño 100–10000, textos estables) detrás del trait `WindowBridge`; `src-tauri/src/hefesto_windows.rs` implementa el puente con **Accessibility pública** de ApplicationServices (`AXUIElementCreateApplication`, copia/fijado de atributos, `AXPerformAction`, `AXValueCreate/GetValue`, `AXIsProcessTrusted`), timeout de mensajes de 2 s por app y por ventana, viaje al hilo principal y espera con timeout de 5 s. La posición se acota a la unión de pantallas conservando 200 pt de ancho y 40 pt de barra; el foco combina `AXFrontmost`, activación de AppKit, `AXRaise`, desminimizar y foco, y **verifica** con `frontmostApplication` que la app sea de verdad la de primer plano (~600 ms): el primer intento en vivo devolvía éxito con Safari aún al frente, y se corrigió (`f31a76a`) para responder `la app no aceptó el foco` en vez de un falso positivo. El journal valida claves cerradas por acción y deja `unknown` una operación en vuelo tras reinicio; los títulos de ventana son datos del usuario y el relay no los escribe en el log (argumentos omitidos, resultado solo por longitud). La órbita «Hefesto · Ventanas» se clavea en `hefesto_windows`. Probado en vivo con el relay v7 desplegado y el bundle nuevo: listar TextEdit («Sin título» 141,64 586×488), mover a 100,150 y redimensionar a 900×700 verificados con los bounds reales de AppleScript, traer TextEdit al frente desde Safari con foco real confirmado, ambigüedad con dos ventanas de Finder tituladas «adria» rechazada sin mover nada, `list` sin tarjeta y efectos sin burbuja; la matriz de validación por mTLS dio `bad_action` y `bad_argument` en todos los casos inválidos (acción, claves, tipos, índice, coordenadas y tamaño) sin crear filas. Pruebas: `cargo test --workspace` 162 (2 ignoradas), clippy `--workspace --all-targets -- -D warnings` y `cargo fmt --check` limpios, Python 444, frontend 58, `npm run build` y `npm run lint` limpios; relay desplegado y `/v1/health` OK, bundle Apple Development con firma profunda válida instalado en `/Applications/Atlas.app` (el DMG vuelve a fallar tras firmar).
- **Documentación relacionada:** `docs/hefesto-plan.md` §5, §6 y §8, `docs/contracts.md`, `docs/implementation-plan.md`.

### Carga automática de Hefesto desde Application Support

- **Commit:** `176636f`
- **Fecha:** `2026-11-03`
- **Descripción:** el agente ya no depende de lanzar el bundle con `ATLAS_HEFESTO_*`: `hefesto_transport` lee primero el entorno (prioridad para desarrollo) y, si falta, `~/Library/Application Support/com.atlas.next/hefesto/` (`ca.pem`, `device.pem`, `device-key.pem`, `device-id` y `url` opcional). Las rutas de los PEM se resuelven como rutas (no como contenido, defecto detectado y corregido antes de cerrar), la clave debe tener permisos sin grupo ni otros (600) o el estado es `credentials_unreadable`, y el webview nunca ve los ficheros. El bundle se reconstruyó con Apple Development, se instaló en `/Applications/Atlas.app` y se lanzó con `open -a` sin variables: el dispositivo `mac-one` quedó `online`, no suspendido, y ejecutó en vivo `hefesto_apps list` devolviendo las apps reales del Mac. Si se cierra la ventana, la app termina y el dispositivo queda offline (comportamiento existente); al reabrir, se registra solo. Pruebas nuevas en `src-tauri/src/lib.rs` (entorno vs fichero, rutas de PEM, id/url recortados, permisos 600) y `cargo test --workspace` 170 (2 ignoradas); clippy y fmt limpios.
- **Documentación relacionada:** `docs/hefesto-plan.md` §7, `docs/contracts.md`, `docs/implementation-plan.md`.

### Consultas del sistema de Hefesto (puerta 6, corte 1)

- **Commit:** `c440380`
- **Fecha:** `2026-11-03`
- **Descripción:** primer corte de la puerta 6 — Hefesto responde consultas de solo lectura del Mac con adaptadores cerrados, no con una terminal. El protocolo sube a **v8** con `hefesto.system` (`{action: os|disk|uptime|memory}`) y el relay expone **una sola** herramienta `hefesto_system` con `requiresConfirmation: False`: sin tarjeta y sin burbuja, porque es información trivial por adaptador. El modelo solo elige la acción; el dispositivo fija binario y argumentos (`/usr/bin/sw_vers`, `/bin/df -kH /`, `/usr/bin/uptime`, `/usr/bin/vm_stat`), sin shell, con `env_clear` + `LANG/LC_ALL=C`, stdin nulo, stderr descartado, directorio `/`, grupo de procesos propio, timeout de 2 s con `SIGKILL` al grupo y tope de 16 KiB de salida. La lógica pura (`crates/atlas-mac/src/system.rs`) valida y antepone encabezado (`Sistema`, `Disco`, `Tiempo encendido`, `Memoria`); el puente real vive en `src-tauri/src/hefesto_system.rs` y no usa permisos TCC nuevos ni API privada. El journal v8 valida `action` y claves cerradas (`bad_action`/`bad_argument`) antes de crear fila y deja `unknown` sin reentrega una consulta en vuelo tras reinicio. El log del relay registra la acción y el resultado solo por longitud. La órbita «Hefesto · Sistema» se clavea en `hefesto_system`. Probado en vivo con el relay v8 desplegado y el bundle nuevo: «¿Qué versión de macOS tengo?» devolvió «macOS 27.0.1» (coincide con `sw_vers`, build 26A434) y «¿Cuánto espacio libre queda en el disco?» devolvió 42 GB (coincide con `df -kH /`), sin tarjeta ni burbuja y sin procesos de consulta vivos. Pruebas: `cargo test --workspace` 181 (2 ignoradas), clippy `--workspace --all-targets -- -D warnings` y `cargo fmt --check` limpios, Python 495, frontend 59, `npm run build` y `npm run lint` limpios; relay v8 desplegado (`/v1/health` OK) y bundle Apple Development con firma profunda válida instalado en `/Applications/Atlas.app` (el DMG vuelve a fallar tras firmar). El **terminal general** se cerró después en el protocolo v9 (`3cfe4da`).
- **Documentación relacionada:** `docs/hefesto-plan.md` §5, §6 y §8, `docs/contracts.md`, `docs/implementation-plan.md`.

### Limpieza de pruebas y tope del log

- **Commit:** `824d16c`
- **Fecha:** `2026-11-02`
- **Descripción:** se retiraron los archivos efímeros de las pruebas en vivo (`/private/tmp`, documentos de prueba en `~/Documents`, `.superpowers/`, `__pycache__/`) y las specs/planes de las tandas ya cerradas (delegación, entrega 2, lecturas, escritura y apps), conservando teclado, multimedia y ventanas. Además, `relay.log` queda acotado a las **últimas 300 líneas**: cada `dlog` escribe y, si se supera el tope, reescribe el archivo con las 300 más recientes de forma atómica (`tmp` + `replace`), bajo un lock que serializa escrituras concurrentes. `/v1/logs` nunca devuelve más de esas 300. Pruebas nuevas en `server/test_relay_log.py` (305 líneas → 300, con la primera y la última correctas; log corto intacto) y suite Python completa en 446.
- **Documentación relacionada:** `docs/atlas-hub.md`.

### Aligeración de la escena y arreglos del relay

- **Commit:** `9cfd606`
- **Fecha:** `2026-11-03`
- **Descripción:** tanda de optimización sin cambio visual. **Frontend:** `strict` activado en `tsconfig.app.json` y `tsconfig.node.json` (ya compilaba limpio); el revelado del streaming baja de 16 a 33 ms sin alargar la duración (el avance se calcula por tiempo); la posición de la barra de input se cachea 250 ms por ráfaga en vez de llamar a `getBoundingClientRect()` por letra; se elimina el código que nunca se activaba (boot, modo dormido, voz: `BootDriver`, `SleepDriver`, `bootWindow`, `levelRef` y la rama `speaking`, ~290 líneas en `Scene.tsx` más `Orbits` y los tipos), el efecto de órbitas usa `findLast` con `[conversation]` como dependencia y `orbitedConfirmsRef` se limpia también al responder con botón; se borra `public/icons.svg` (sin referencias). **Panel:** fuera CSS muerto (`.state-chip.off`, regla duplicada de `relay-led`) y `dist` regenerado. **Rust:** `Executor.completed` purga las invocaciones expiradas al insertar (la memoria queda acotada por la ventana del lease, no por el uptime); `reqwest` de `atlas-mac` pierde la feature `json` que no usaba y `core-graphics` sube a 0.25 para no compilarse dos veces. **Relay:** los envíos a Telegram de `_local_reply`, `confirm` y `_complete` salen del lock global (antes podían bloquear sesión, eventos y panel hasta 20 s); `/v1/logs` recorta el salto de línea real (`rstrip("\n")`) y `/v1/health` calcula el estado de CalDAV en cada petición en vez de congelarlo al arrancar. Verificación: `npm run build`, `npm run lint`, 59 pruebas de frontend, `cargo check --workspace`, `cargo test -p atlas-mac`, 495 pruebas Python (2 log + 377 journal + 16 integración + 100 delegación), `cargo fmt --check` limpios; comprobación visual en dev con relay real (orbe rojo acorde a la sesión `failed`) y con relay inalcanzable (idle normal), sin procesos vivos al terminar. Relay desplegado con `./scripts/deploy-relay.sh` y `/v1/health` OK. Bundle `Atlas.app` reconstruido con identidad Apple Development (el DMG también se generó esta vez), `codesign --verify --deep --strict` válido e instalado en `/Applications/Atlas.app`; arranque probado (el dispositivo `mac-one` quedó registrado en el relay) y app cerrada tras la prueba. También se reconstruyó `Hub Panel.app` desde la UI compartida (`PANEL_BASE=./`, sin `.state-chip.off`), firmado e instalado en `~/Applications/Hub Panel.app`; arranque probado y cerrado después.
- **Documentación relacionada:** `docs/atlas-hub.md`, `docs/architecture.md`.

### Terminal de consulta con lista blanca (corrección C1)

- **Commit:** `239a0e0`
- **Fecha:** `2026-11-08`
- **Descripción:** el terminal de Hefesto pasa de lista negra a **lista blanca**: solo ejecuta 22 binarios de consulta de solo lectura (`date`, `echo`, `hostname`, `ps`, `pwd`, `sleep`, `test`, `df`, `true`, `false`, `uname`, `whoami`, `id`, `groups`, `uptime`, `sw_vers`, `vm_stat`, `cal`, `seq`, `bc`, `printf`, `yes`) en `/usr/bin`, `/bin`, `/usr/sbin` y `/sbin` (fuera las raíces escribibles por el usuario). La política vive en las cuatro capas —relay (`_TERMINAL_ALLOWED` y descripción del modelo), journal (`hefesto.py`), dispositivo (`terminal.rs`) y puente (revalida la ruta canónica)— y el rechazo ocurre antes de la tarjeta. Cierra el hueco detectado en el testing: `python3 -c` se ejecutaba de verdad. TDD con tests en rojo→verde en relay, journal, módulo y puente; Python 264, workspace Rust 214 (2 ignoradas del panel), clippy y fmt limpios. Relay desplegado y verificado en vivo: `/usr/bin/python3` rechazado sin tarjeta y `/bin/echo` funcionando con tarjeta. Bundle `Atlas.app` reconstruido con identidad Apple Development (esta vez también se generó el DMG), firma profunda válida en el bundle y en la copia instalada en `/Applications/Atlas.app`; app relanzada con el bundle nuevo (instancia `app-27415-…` registrada y online).
- **Documentación relacionada:** `docs/contracts.md`, `docs/hefesto-plan.md`.

### Atlas Hub como servidor de servicios (Tailscale, Cockpit, Nextcloud, Jellyfin)

- **Commit:** `63fd30d` → `589b596` (serie: `1ff3cb6`, `6128559`, `017aac2`, `ee89223`…`7fcd7bf`, `3a80831`, `f929e3f`, `ec73e3c`/`752eb83`, `f30d900`, `a0995ba`, `547b06c`, `a1be29c`)
- **Fecha:** `2026-11-16`
- **Descripción:** `atlas-hub` pasa de solo-relay a servidor autoalojado accesible desde fuera sin abrir puertos. **Acceso remoto:** Tailscale gestionado (tailnet `100.64.0.0/10`; el router queda intocable). **Perímetro:** `ufw` activo con reglas versionadas (`deploy/atlas-hub/ufw.sh`): 8765/8767, 9090 (Cockpit), 8080 (Nextcloud) y 8096 (Jellyfin) solo desde LAN + tailnet. **Relay:** perímetro multi-red y multi-bind (`client_allowed`, `RELAY_EXTRA_HOSTS`, `RELAY_ALLOW_NETWORKS`); CalDAV configurable con `CALDAV_URL` (`caldav_base()` + `CalDAVClient(base_url)`) y resolución de hrefs relativos al origen para bases con ruta (Nextcloud); 8 tests de caldav. **Panel:** sondas HTTP de servicios (`PANEL_SERVICE_PROBES`) en el snapshot y tarjeta **Servicios** con enlace a Cockpit. **Servicios:** Podman rootless (usuario `services`, quadlets `deploy/atlas-hub/quadlet/` + `setup-services.sh` idempotente): MariaDB 11, Nextcloud 35 (linuxserver) y Jellyfin (direct play); Cockpit + cockpit-podman como consola. Migrados 76 eventos de iCloud a Nextcloud (Exámenes/Eventos/Horario/Deberes) con recurrencias. Scripts de operación: `set-nextcloud-env.sh` (valida credenciales CalDAV antes de guardar) y `reset-nextcloud-admin.sh`. Verificación: relay desplegado con `/v1/health` OK y calendario leyendo Nextcloud; sondas nextcloud/jellyfin `up`; Nextcloud `installed:true` y Jellyfin `StartupWizardCompleted`. Pendientes declarados: prueba desde iPhone y backup.
- **Documentación relacionada:** `docs/atlas-hub.md`.

### Contraseñas unificadas y Cockpit de vuelta a Safari (operación)

- **Commit:** `docs(atlas-hub): contraseñas unificadas y Cockpit vuelve a Safari`
- **Fecha:** `2026-11-17`
- **Descripción:** operación sin cambios de código. El usuario puso **una única contraseña** para todo el hub — servidor (`adria_admin`), Cockpit, Nextcloud (`adria-admin`) y Jellyfin — excepto el Mac. Cockpit autentica con PAM (cuentas Linux), así que `sudo passwd adria_admin` cubre servidor y Cockpit a la vez; Nextcloud se cambió con `reset-nextcloud-admin.sh` y Jellyfin en su web. Cambiar la contraseña de Nextcloud **rompió la credencial CalDAV del relay** (era la contraseña de admin, no un token): `/v1/calendar/calendars` devolvió `calendar_upstream` (HTTP 401); se re-apuntó con `set-nextcloud-env.sh` y el calendario volvió a listar y a devolver próximos eventos (lo robusto para el futuro es una app password). **Cockpit en ventana propia descartado:** se probó una ventana Tauri (`WebviewUrl::External("https://atlas-hub:9090")`) pero salía pantalla en blanco porque el certificado de Cockpit es autofirmado (`CN=atlas-hub`, caduca dic-2027) y el webview (WKWebView) lo rechaza sin el «continuar de todas formas» de Safari; se revirtió todo al plugin opener (árbol limpio). Si algún día se quiere ventana propia, la vía es un certificado de Tailscale (`tailscale cert` para `atlas-hub.tail971f40.ts.net`, tailnet `tail971f40.ts.net`). **Pendientes declarados:** prueba desde el iPhone (Tailscale) y backup del servidor.
- **Documentación relacionada:** `docs/atlas-hub.md`.

### Backup semanal de atlas-hub a microSD (exFAT ATLASBACKUP)

- **Commit:** `ec40d7f` (serie: `6186a83`, `dfe2e59`, `cdaade7`)
- **Fecha:** `2026-11-20`
- **Descripción:** copia semanal del hub **desde el propio servidor** (systemd timer, nada en el Mac): `atlas-backup.timer` (domingos 03:00, `Persistent=true`, retardo ≤1 h) lanza `atlas-backup.service` (oneshot, root) → `deploy/server/atlas-backup.sh`, instalado con `scripts/deploy-backup.sh`. Destino: microSD GPT **exFAT** etiqueta `ATLASBACKUP` (montada por etiqueta; rotación manual de 2 tarjetas) en `<tarjeta>/<fecha>/`: volúmenes Podman `mariadb-data`, `nextcloud-config`, `nextcloud-data`, `jellyfin-config` (export comprimido), `secrets`, `media`, `.env` del relay y `SHA256SUMS`; conserva los 2 más recientes. Sin tarjeta → exit 0; aborta si la etiqueta resolviera a `/dev/sda*`. Los contenedores además arrancan al inicio (`[Install] WantedBy=default.target` en los quadlets, `51356fb`). **Tropiezos resueltos:** (1) `podman` rootless exige cwd accesible a `services` (`cannot chdir`, `cdaade7`); (2) `podman volume export -o -` falla como `services` («open /dev/stdout: permission denied») y el `| gzip` enmascaraba el error guardando tarballs vacíos de 20 B → se exporta a `/opt/services/.atlas-backup-<vol>.tar` y se aborta con `ERROR: export vacío` (`ec40d7f`). **Verificación (2026-11-20):** dos ejecuciones con tamaños reales (nextcloud-config 157 MB, nextcloud-data 68 MB, mariadb-data 22 MB, jellyfin-config 34 KB), `sha256sum -c` y `gzip -t` OK, tar de MariaDB con ficheros InnoDB/Aria; timers `atlas-backup` y `atlas-health` activos. **Segunda unidad (2026-11-21, `cc93545`):** un USB de 14,6 GB con la misma etiqueta `ATLASBACKUP` (UUID `7FA6-D38A`) se suma como soporte rotativo; el script ahora **aborta si hay más de una unidad con esa etiqueta** (antes `blkid -L` elegía al azar) y monta por dispositivo (`findmnt -L` no existe en util-linux 2.41). Backup de prueba en el USB verificado (tamaños reales, sumas y `gzip -t` OK) y SD reconectada sigue escribible (`ro=0`).
- **Documentación relacionada:** `docs/atlas-hub.md` §9.

### Recordatorios de rotación del backup (Apple Calendar + Nextcloud)

- **Commit:** `018df1c` (serie: `c9ab7d7`)
- **Fecha:** `2026-11-21`
- **Descripción:** dos series alternas (domingos 10:00, `FREQ=WEEKLY;INTERVAL=2`) en el calendario **Eventos**: desde el 22/11 «conecta el USB y llévate la SD» y desde el 29/11 «conecta la SD y llévate el USB», con aviso 10 min antes. En Apple Calendar se crearon vía AppleScript; en Nextcloud con `scripts/backup-rotation-events.py` (idempotente, lee `CALDAV_*` del `.env` del relay; `--verify` imprime DTSTART/RRULE del `.ics` guardado). Verificado en Nextcloud: `DTSTART:20261122T090000Z` / `20261129T090000Z` y `RRULE:FREQ=WEEKLY;INTERVAL=2` en ambos.
- **Documentación relacionada:** `docs/atlas-hub.md` §9.

### Cierre de la etapa servidor: contraseñas post-GRUB y token de CalDAV

- **Commit:** `80b690c`
- **Fecha:** `2026-11-23`
- **Descripción:** operación de cierre del servidor. Tras el reset por GRUB, Nextcloud (`adria-admin`) y Jellyfin se alinean con la contraseña nueva del hub. El botón de contraseñas de aplicación se movió en Nextcloud 35, así que se añadió `deploy/atlas-hub/create-nextcloud-token.sh`: pide la contraseña del admin (oculta), crea una contraseña de aplicación vía `POST /ocs/v2.php/core/getapppassword`, la guarda con `set-nextcloud-env.sh` (valida PROPFIND 207) y reinicia `atlas-relay`; si la API falla, cae a la contraseña del admin. **Verificado:** token creado, relay activo con `calendar: enabled` listando y leyendo los calendarios de Nextcloud, Jellyfin `/health` 200. **Pendiente único:** prueba desde el iPhone por Tailscale.
- **Documentación relacionada:** `docs/atlas-hub.md` §4 y §12.

### Protección térmica del hub (mbpfan + límites de CPU)

- **Commit:** `6a0ce40`
- **Fecha:** `2026-11-26`
- **Descripción:** instalación de `lm-sensors` y `mbpfan` con curva versionada (`deploy/atlas-hub/thermal/mbpfan.conf`): mínimo 1300 RPM, rampa desde 50 °C y máximo a 80 °C. La semántica real de mbpfan 2.4 rampa entre `high_temp` y `max_temp`, con `low_temp` como suelo de histéresis. Drop-in de systemd que devuelve el ventilador al SMC si el demonio muere sin señal; `atlas-cpu-power.service` apaga el turbo y fija `max_perf_pct=90`; `/usr/local/bin/atlas-thermal-report` resume temperaturas, ventilador, curva y límites. **Verificado:** servicios activos, ventilador a 1293 RPM en manual con el paquete a 47 °C, `no_turbo=1` y `max_perf_pct=90`. Sin prueba de carga: calibración pendiente.
- **Documentación relacionada:** `docs/atlas-hub.md` §2.

### Protección térmica completa: vigilancia, /hub y curva desde el panel

- **Commit:** serie `d9bdb0f`, `d33270a`, `bbe3c15`, `166e756`, `a317e9c`, `202d426`
- **Fecha:** `2026-11-29`
- **Descripción:** fase 2 y 3 de la protección térmica. **Servidor:** `atlas-thermal.service` (root) muestrea cada 30 s, escribe histórico de 7 días y estado en `/var/lib/atlas-thermal`, avisa por Telegram a 75/85/92 °C, detiene Jellyfin/Nextcloud tras 2 min a ≥90 °C y apaga ordenado tras 1 min a ≥96 °C; detecta ventilador parado con CPU caliente. **Relay:** módulo `thermal` (solo lectura de sysfs), endpoints `/v1/thermal`, `/v1/thermal/history?hours=N` y `/v1/hub`, comando `/hub` (`/estado`) en Telegram y app; `mbpfan` y `atlas-thermal` se observan siempre en el snapshot. **Curva desde el panel:** helper `atlas-set-curve` (root, JSON por stdin, rangos validados) con clave SSH dedicada `thermal_ed25519` y sudoers acotado; editor de cinco valores en Hub Panel con doble confirmación y validación en React, Rust y helper. **Portada:** la temperatura es el cuarto KPI (junto a Memoria y Peticiones) y despliega el detalle con hover o clic (`aria-expanded`); en la app, botón «Ajustar curva». **Verificación:** prueba de carga real 4 hilos/90 s → meseta 64 °C (PCH 56) y ventilador ~2350 RPM; 19 pruebas Python y 4 Rust OK; `/hub` probado por la API; helper probado con curva válida e inválida; hover/clic del KPI comprobados en el panel web desplegado; bundle firmado (13 MB) reconstruido con el KPI, instalado y firma profunda válida.
- **Documentación relacionada:** `docs/atlas-hub.md` §2, `docs/relay-api.md`, `docs/panel-app-plan.md` §4 y §7.

### Estabilidad del relay y Hub Panel (2026-11-30)

- **Commit:** `53eff67`
- **Fecha:** `2026-11-30`
- **Descripción:** revisión de estabilidad e independencia tras un reinicio manual del relay. **Hub Panel:** `connect_timeout` de 2 s en reqwest —mDNS anuncia `atlas-hub.local` primero como IPv6 link-local y el relay solo escucha IPv4, así que un intento podía consumir los 8 s y mostrar «sin conexión»— y `usePoll` refresca al instante con `visibilitychange`/`focus` para no dejar congelado el último fotograma cuando macOS suspende el webview. **Relay:** unit con `Restart=always`, `RestartSec=5`, `TimeoutStopSec=15`, `StartLimitIntervalSec=60`/`Burst=5`, `TasksMax=64` y `MemoryMax=512M`, instalado en `atlas-hub` y verificado con `systemctl show`. **Independencia:** relay y watchdog viven en el servidor (no dependen del Mac); el panel reinicia el relay por SSH aunque esté caído; Nextcloud/Jellyfin caídos no afectan a `/v1/health`. **Verificación:** `tsc`, 4 pruebas Rust, prueba real de health por el cliente del panel (0,54 s), bundle firmado e instalado, `systemd-analyze verify` del unit y `/v1/health` OK.
- **Documentación relacionada:** `docs/atlas-hub.md` §6 y §11, `docs/panel-app-plan.md` §F1.

### Optimización del hub: CPUQuota y log sin secretos (2026-11-30)

- **Commit:** `37ccca5`, `4eb34da`
- **Fecha:** `2026-11-30`
- **Descripción:** cierre del pendiente de optimización. Jellyfin `CPUQuota=250%` y Nextcloud `150%` en sus quadlets (sección `[Service]`, que Quadlet pasa a systemd); `setup-services.sh` reinicia Nextcloud y Jellyfin porque `start` no recrea una unidad ya activa. El log de instalación pasa a `600` porque el resumen imprime las credenciales de la BD. **Verificación:** `cpu.max` 250000/100000 y 150000/100000, contenedores recreados (Nextcloud 302, Jellyfin 200) y MariaDB sin reiniciar; prueba manual del aviso térmico con un script puntual sobre `atlas-thermal` (sin tocar umbrales), con entrega **confirmada** en Telegram.
- **Documentación relacionada:** `docs/atlas-hub.md` §3, §5 y §12.

### Auditoría del sistema y agenda CalDAV acotada (2026-11-30)

- **Commit:** `283160c`, `4d3dae9`, `11cf64c`, `f248113`
- **Fecha:** `2026-11-30`
- **Descripción:** auditoría completa a petición del usuario. **Herramienta nueva** `server/audit_hub.py`: auditor de solo lectura (endpoints, contratos de error, panel y assets, CORS, térmica, recursos, frescura y fugas de secretos) con resolución IPv4 primero y 21 pruebas propias. **Bug corregido:** `/v1/calendar/upcoming` se colgaba (>40 s) porque hacía un GET por evento contra Nextcloud y trataba `trashbin` como calendario; ahora usa `REPORT calendar-query` con `time-range` (fallback PROPFIND + GET), omite `trashbin`, limita cada petición y el total a 20 s y admite `?calendar=ID`; medido por calendario: 18–20 s → ~0,6 s y total 7 días 4,3 s (0,2 s con caché). **Docs:** corregidas frases obsoletas (Cmd+W, confirmación visual del panel, referencias a iCloud y a PROPFIND en `relay-api.md`) y documentado el socket de Cockpit. **Verificación:** 320 pruebas Python, 4 Rust (+2 ignoradas), 61 Vitest, `tsc`, lint, build, `bash -n` y auditoría en vivo 39 OK · 0 WARN · 0 FAIL.
- **Documentación relacionada:** `docs/relay-api.md`, `docs/atlas-hub.md` §4/§6/§9/§10.

### Ventanas de Hefesto tolerantes y colocación relativa (2026-12-02)

- **Commit:** `b3da1a1`, `d97ae97`
- **Fecha:** `2026-12-02`
- **Descripción:** corrección de los fallos de accesibilidad detectados en las pruebas del usuario. **Resolución de apps:** nombre o bundle con coincidencia laxa (mayúsculas, acentos, tokens y erratas Damerau-Levenshtein: 1 edición hasta 5 letras, 2 desde 6; con ≤4 letras se exige la misma inicial al omitir una, así «qodr» resuelve «Qoder» pero «mail» no resuelve «Gmail»); con empate no se actúa. Se aplica a `hefesto_windows` y a abrir/cerrar apps (`find_installed`). **Ventanas:** se aceptan rol `AXWindow` (estándar primero, luego diálogos/flotantes; el escritorio de Finder sigue fuera), así Safari con un diálogo abierto ya aparece. **Colocación:** `move_window` admite `place` (`left`/`right`/`center`/`maximize`) calculado sobre el `visibleFrame` de la pantalla que más solapa con la ventana; `x`/`y` siguen valiendo y el journal exige `place` o el par. **Relay:** esquema con `place`, resúmenes «Mover la ventana de App a la izquierda» y prompt que pide pasar la app tal cual y usar `place` para izquierda/derecha/centrar/maximizar. Protocolo v9 (aditivo). **Verificación:** sonda directa al journal desplegado: «qodr» → Qoder, Safari (diálogo) y Finder (ventana real) aparecen, y `place` left/right/center sobre Atlas devuelve la geometría esperada y se restauró a 220,73 1000×700; `cargo fmt`/`clippy` limpios, 240 pruebas Rust, 347 Python, 73 Vitest; relay desplegado y bundle firmado verificado e instalado en `/Applications/Atlas.app`.
- **Documentación relacionada:** `docs/contracts.md` §Hefesto v9/Ventanas, `docs/hefesto-plan.md` §5, `docs/implementation-plan.md` §Hefesto.

### Permisos relajados y ahorro de tokens del relay (2026-12-03)

- **Commit:** `906035883f0aab5701e417b7c9ff9097cef03fd0` — `feat(relay): confirma solo terminal/archivos y recorta tokens de Groq`
- **Fecha:** `2026-12-03`
- **Descripción:** **Permisos:** solo `hefesto_terminal` y las operaciones de archivo (`list_dir`, `read_file`, `write_file`, `rename`) piden confirmación; calendario, captura, teclado, multimedia, ventanas y abrir web pasan a automático con tarjeta `tool.result`. `atlas_plan` agrupa cadenas de 2–8 pasos duros con una sola aprobación y matching canónico exacto, y pide confirmación individual ante cualquier desviación. **Tokens:** catálogo 10.788→6.530 caracteres (−39,5 %) y `SYSTEM_FIXED` 2.128→1.473 (−30,8 %); contexto volátil al final para caché de prefijo; `parallel_tool_calls`, `hefesto_system.actions` 1–6, `reasoning_effort=low`, `max_completion_tokens=600`, respuesta directa de un único efecto trivial y recorte de resultados voluminosos a 4.000 caracteres. **Verificación:** 369 pruebas Python, 75 Vitest, `tsc -b`, lint, build y `cargo check --workspace`; relay desplegado y `/v1/health` OK. **Sonda en vivo (2026-12-03):** `/v1/stats` pasó de 9 llamadas/26.593 prompt (2.954,8 por llamada) a 3 llamadas/6.208 (2.069,3; −30,0 %) tras el reinicio; `/v1/logs` histórico 49 llamadas/3.093,4 prompt de media y 37/37 turnos con una sola tool. Las 3 llamadas nuevas quedaron en 2.052–2.100 prompt (−33,1 % frente a la media histórica) y `hefesto_system` agrupó `memory`, `cpu` y `disk` en una sola `tool_call` en 2 turnos. Hefesto estaba `device_offline`, así que la respuesta directa de un efecto trivial solo quedó cubierta por tests unitarios.
- **Documentación relacionada:** `docs/tools.md`, `docs/security.md`, `docs/contracts.md`, `docs/hefesto-plan.md`, `docs/relay-api.md`, `docs/implementation-plan.md`.

### Normalización de nombres de terminal (2026-12-03)

- **Commit:** `8d681708be86f4f943748e7aee4847e700613bae` — `fix(relay): normaliza nombres de terminal a rutas permitidas`
- **Fecha:** `2026-12-03`
- **Descripción:** la prueba en vivo de `hefesto_terminal` reveló que el modelo enviaba `{"program":"pwd","args":[]}` y la validación lo rechazaba antes de la tarjeta (5 reintentos con «argumentos inválidos»). El relay ahora acepta un nombre permitido y lo normaliza a `/bin/<nombre>` (`date`, `echo`, `hostname`, `ps`, `pwd`, `sleep`, `test`, `df`) o `/usr/bin/<nombre>` (resto de la lista blanca) antes de validar; el esquema documenta la ruta o el nombre. **Verificación:** 370 pruebas Python; catálogo 6.637 caracteres; relay desplegado y `/v1/health` OK; sonda en vivo con `pwd` mostró la tarjeta `Ejecutar /bin/pwd — la salida volverá al modelo` y se denegó sin `submit` al dispositivo.
- **Documentación relacionada:** `docs/contracts.md`, `docs/hefesto-plan.md`, `docs/tools.md`, `docs/implementation-plan.md`.

### Atlas Vigía: avisos proactivos (2026-12-04)

- **Commits:** `686cb87` (spec y plan), `9c3f28b` (librería de avisos), `f562e42` (recurrencias CalDAV), `e6decc0` (configuración y estado), `95aa274` (journal y recordatorios), `4062c4e` (resumen diario), `8000be3` (servicio y bucle), `c782563` (eventos del backup), `0b9b3f7` (eventos del relay), `680e652` (despliegue y manual), `3223255` (calendario Apple), `23c9822` (agrupación de `sudo`)
- **Fecha:** `2026-12-04`
- **Descripción:** servicio independiente `atlas-vigia` que vigila `ssh.service`, los `sudo` interactivos, `atlas-relay.service`, `atlas-backup` y el watchdog; avisa por Telegram con redacción de secretos, rate limit y dedupe en SQLite. Incluye recordatorios de eventos CalDAV con expansión de recurrencias (`RECURRENCE-ID`), resumen diario del hub y seguimiento de tareas de Atlas/Hefesto. El backup publica `backup.ok`/`backup.failed`/`backup.skipped` y el relay publica fallos de turno y tareas desconocidas en el buzón `/opt/atlas/repo/temp/vigia-inbox`. Scripts `deploy-vigia.sh` (unidad systemd, config y self-test) y `set-icloud-env.sh` (volver al calendario de Apple). **Verificación:** 38 pruebas nuevas y 17 de CalDAV en verde, 117 de delegación como regresión, `py_compile` y `bash -n` limpios; relay desplegado el 2026-12-04 con `/v1/health` OK. La Vigía quedó instalada y activa en `atlas-hub` el 2026-12-04 y el calendario volvió a Apple ese mismo día (ver la entrada siguiente).
- **Documentación relacionada:** `docs/atlas-hub.md`, `docs/relay-api.md`, `docs/implementation-plan.md`.

### Vigía: estado del último backup y rotación de unidades (2026-12-04)

- **Commit:** `75ec29cf4c4ca99b8d9700d31e5013d20607d675` — `feat(vigia): informa del último backup y recuerda la rotación`
- **Fecha:** `2026-12-04`
- **Descripción:** la Vigía siembra el último resultado de `atlas-backup` leyendo 120 días del journal al arrancar (éxito, omisión o `ERROR:`) y conserva el último OK para avisar si no hay copia correcta en más de 8 días. El resumen diario muestra resultado, edad, próximo disparo del timer y si la unidad `ATLASBACKUP` está conectada. Las omisiones avisan por defecto (`notifySkipped: true`) y el domingo a las 10:00 se envía un recordatorio de rotación alternando SD/USB (`hub.backup.rotation`). Se evita el aviso duplicado entre el buzón y el fallo de systemd. **Verificación:** 78 pruebas de Vigía y CalDAV en verde; `py_compile` y `git diff --check` limpios. Desplegado en `atlas-hub` y servicio reiniciado el 2026-12-04; siembra verificada (`backup.ok` del 29/11 a las 03:37, 251 MB, y `last_backup_ok` igual).
- **Documentación relacionada:** `docs/atlas-hub.md` §Backup y §Atlas Vigía, `docs/implementation-plan.md`.

### Calendario de Apple restaurado para Atlas (2026-12-04)

- **Commit:** `3223255` — `feat(caldav): script para volver a leer el calendario de Apple`
- **Fecha:** `2026-12-04`
- **Descripción:** se ejecutó `deploy/atlas-hub/set-icloud-env.sh` en `atlas-hub` con una contraseña de aplicación nueva; validó con un único PROPFIND (207) y dejó `CALDAV_URL=https://caldav.icloud.com` con las credenciales del usuario en el `.env` del relay (600, `atlas`). Una lectura de `/v1/calendar/calendars` devolvió 7 calendarios (personal, Eventos, Recordatorios, Horario, Deberes, Exámenes y Familia B&G) y el relay pasó a `calendar: enabled`. Se reiniciaron el relay y la Vigía; ambos leen Apple desde entonces. Nextcloud sigue disponible solo como calendario local de Nextcloud.
- **Documentación relacionada:** `docs/atlas-hub.md` §Backup y §Atlas Vigía, `docs/relay-api.md`, `docs/implementation-plan.md`.

### Vigía: rotación corregida a USB/SD y aviso de las 10:00 más claro (2026-12-04)

- **Commit:** `7e43e962ad32ee5b69226a5bb73c7a652dac759a` — `fix(vigia): rota a USB/SD y explica el aviso de las 10:00`
- **Fecha:** `2026-12-04`
- **Descripción:** la unidad conectada al hub es la **SD** (lector Apple SD Card Reader); el orden por defecto pasa a `["USB", "SD"]` con ancla `2026-12-06`, así el domingo 06/12 el aviso pide conectar el USB y llevarse la SD. El mensaje de las 10:00 explica qué unidad se acaba de usar, los dos pasos de la rotación y en qué unidad se hará la próxima copia; si el backup falló o se omitió, lo dice y no pide cambiar de unidad a ciegas. **Verificación:** 79 pruebas de Vigía y CalDAV en verde; `py_compile` y `git diff --check` limpios.
- **Documentación relacionada:** `docs/atlas-hub.md` §Backup y §Atlas Vigía, `docs/implementation-plan.md`.

### Groq: rotación de claves y cadena de modelos ante 429 (2026-12-04)

- **Commits:** `724b248` — `feat(relay): reparte las claves Groq y encadena modelos ante 429`; `d4fb85d` — `fix(relay): etiqueta la clave real en el log de Groq`
- **Fecha:** `2026-12-04`
- **Descripción:** cuotas verificadas contra la API: las tres claves son de organizaciones distintas (contadores independientes) y el límite es **por modelo**, no por clave. El relay rota las claves en **round-robin** por turno; si las tres devuelven 429 con el modelo principal, el mismo turno continúa con `GROQ_FALLBACK_MODELS` (defecto `openai/gpt-oss-20b,qwen/qwen3.8-27b`) conservando `messages` y los resultados de tools, sin reiniciar la tarea. Solo el 429 dispara el cambio de modelo; un 404 de un modelo de la cadena se salta y el error final sigue siendo `http_429` si hubo rate limit. Los tokens se atribuyen al modelo real en `/v1/stats` y el log muestra `model=` y `key=i/3`.
- **Verificación:** 431 pruebas Python en verde; relay desplegado y `/v1/health` OK; sonda en vivo con tres mensajes seguidos en `atlas-hub`: `key=1/3`, `key=2/3` y `key=3/3`, `/v1/stats` con `calls=3` y `by_model` solo con `openai/gpt-oss-120b`.
- **Documentación relacionada:** `docs/relay-api.md` §Variables de entorno y §Límites y notas.

### Proactividad 2.0: recordatorios, salud y resumen semanal (2026-12-05)

- **Commit:** `d906cb13d62f89c042e81a8ef6bad882d9b7775d` — `feat(vigia): añade recordatorios, salud y resumen semanal`
- **Fecha:** `2026-12-05`
- **Descripción:** **Recordatorios Apple (VTODO):** el cliente CalDAV guarda los componentes por calendario, lee solo los calendarios que anuncian VTODO con un REPORT cada 10 min (expansión del servidor y un reintento sin `expand`), y la Vigía resume hoy/atrasados a las 07:30 y avisa 10 min antes de los que tienen hora (10 min de gracia, silencio 23:00–07:00 y dedupe por UID/fecha). Los recurrentes que el servidor no expande se omiten con un aviso único. **Salud del hub:** cada 5 min sondea `PANEL_SERVICE_PROBES`; una caída o recuperación avisa al momento una sola vez por transición, también de noche. Disco (< 20 GB durante 2 lecturas) y RAM (> 90 % durante 3) solo actualizan flags que el resumen diario muestra con `⚠️`. **Resumen semanal:** viernes a las 18:00 con agenda de 7 días, recordatorios, backup, salud, máximo térmico y acciones. **Afinado:** el resumen diario usa una línea `Salud:` (relay, temperatura, servicios, disco y RAM), ordena agenda → recordatorios → backup → salud → rotación → acciones y omite categorías a cero. La configuración existente se mezcla con los defaults, sin migración. **Verificación:** 470 pruebas Python en verde, `py_compile` y `git diff --check` limpios; commit publicado (`d906cb1`) y relay desplegado con `/v1/health` OK. `atlas-vigia` reiniciada en `atlas-hub` el 2026-12-05 a las 21:51 CET: `active`, `Result=success`, 20,6 MB, con `compose_weekly` presente en el repo desplegado. Los logs del servicio requieren `sudo`; la comprobación se hizo por estado y proceso. Queda la prueba funcional en vivo (recordatorio con hora, resumen semanal y transición de servicio).
- **Documentación relacionada:** `docs/atlas-hub.md` §Atlas Vigía y §12, `docs/implementation-plan.md` §Proactividad 2.0, `docs/superpowers/specs/2026-12-04-proactividad-2-design.md`.

## Plantilla para futuras implementaciones

### Nombre exacto del commit

- **Commit:** `Nombre exacto del commit`
- **Fecha:** `AAAA-MM-DD`
- **Descripción:** resumen breve de lo implementado.
- **Documentación relacionada:** enlaces a los documentos afectados.

