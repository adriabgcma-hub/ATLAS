# Contratos del sistema

Estos contratos describen las fronteras públicas de Atlas y se reflejan en los
tipos y validadores de Rust, TypeScript y Python. Las secciones que documenten
decisiones históricas lo indican expresamente; para el comportamiento operativo
actual prevalecen el código y sus pruebas.

## Identificadores

Todos los eventos de una operación deben incluir:

```ts
type Correlation = {
  requestId: string
  sessionId: string
  timestamp: string // ISO-8601 UTC
}
```

Los identificadores se generan en el núcleo y nunca contienen secretos ni datos personales.

## Ciclo de una sesión

```ts
type SessionState =
  | 'idle'
  | 'thinking'
  | 'awaiting_confirmation'
  | 'executing'
  | 'responding'
  | 'cancelled'
  | 'completed'
  | 'failed'
```

```ts
type SessionEvent = Correlation & {
  type: 'session.state_changed'
  state: SessionState
  message?: string
}
```

El frontend solo representa este estado; no puede forzar una transición de ejecución sin pasar por IPC y permisos.

En `executing`, `message` lleva el `toolId` del catálogo (p. ej.
`hefesto_read_file`), nunca rutas ni contenido: la app lo usa para la órbita de
fase (Hefesto en violeta, otras herramientas en azul). En `failed`, `message`
es el código estable del error. Un estado terminal limpia el mensaje.

## Canales de eventos IPC

El nombre del canal Tauri no puede contener puntos (Tauri 2 solo admite
caracteres alfanuméricos y `-`, `/`, `:`, `_`); si se viola, `listen` y `emit`
fallan y el frontal se queda sin eventos en silencio. Los canales son por tanto:

| Contrato (campo `type` del payload) | Canal Tauri |
| --- | --- |
| `session.state_changed` | `session-state-changed` |
| `conversation.message_appended` | `conversation-message-appended` |
| `permission.confirmation_required` | `permission-confirmation-required` |
| `tool.result` | `tool-result` |
| `hefesto.state_changed` | `hefesto-state-changed` |

El contrato sigue siendo el nombre con puntos: viaja dentro del payload como
`type`. El test `canales_ipc_aceptados_por_tauri` (`src-tauri/src/lib.rs`)
vigila los nombres de canal.

## Mensajes IPC

```ts
type UserMessage = Correlation & {
  type: 'conversation.send'
  content: string
  attachments?: Array<{ id: string; mediaType: string; name: string }>
}

type CancelRequest = Correlation & {
  type: 'conversation.cancel'
}
```

El núcleo debe rechazar mensajes sin `requestId`, con contenido vacío o con adjuntos que no hayan sido autorizados por la sesión.

## Herramientas

```ts
type RiskLevel = 'read' | 'write' | 'external' | 'destructive'

type ToolManifest = {
  id: string
  version: string
  description: string
  risk: RiskLevel
  inputSchema: unknown
  outputSchema: unknown
  requiresConfirmation: boolean
}

type ToolCall = Correlation & {
  type: 'tool.call'
  toolId: string
  arguments: unknown
}

type ToolResult = Correlation & {
  type: 'tool.result'
  toolId: string
  status: 'succeeded' | 'failed' | 'rejected' | 'cancelled'
  output?: unknown
  errorCode?: string
}
```

Los argumentos se validan contra `inputSchema` antes de ejecutar el adaptador. Los resultados externos se normalizan antes de devolverse al modelo.

### Tarjeta de herramienta (`tool.result`)

El cerebro publica un evento compacto cuando una herramienta hace algo que
merece contarse en el chat: efectos (calendario, archivos, apps, teclado,
multimedia, ventanas, terminal, captura, encargos) y cualquier error. Las
lecturas triviales correctas (`calendar_read`, `hefesto_system`,
`hefesto_list_dir`, `hefesto_read_file`) y los listados (`apps`/`windows`
`list`) no dejan tarjeta.

```ts
type ToolResultCard = Correlation & {
  type: 'tool.result'
  toolId: string
  summary: string // resumen seguro: sin rutas, contenido ni comandos
  status: 'succeeded' | 'failed' | 'rejected' | 'cancelled'
}
```

La tarjeta es **efímera**: viaja por `/v1/events` y por el canal Tauri
`tool-result`; el frontal la conserva mientras dure la sesión y la descarta al
cambiar de sesión o al reiniciar la app. `summary` nunca
incluye rutas, texto tecleado, comandos ni títulos de ventana; el contenido
completo sigue viviendo solo en el resultado que recibe el modelo.

## Confirmaciones

```ts
type ConfirmationRequest = Correlation & {
  type: 'permission.confirmation_required'
  toolId: string
  summary: string
  risk: RiskLevel
  expiresAt: string
}

type ConfirmationResponse = Correlation & {
  type: 'permission.respond'
  decision: 'allow_once' | 'deny'
}
```

Nunca se debe interpretar la ausencia de respuesta como autorización. Las confirmaciones caducan y se vinculan a un único `requestId`.

Solo piden confirmación las acciones difíciles: `hefesto_terminal` y las
operaciones de archivo (`hefesto_list_dir`, `hefesto_read_file`,
`hefesto_write_file`, `hefesto_rename`). Calendario, captura, teclado,
multimedia, ventanas, apps, sistema y abrir web se ejecutan sin permiso y dejan
tarjeta de resultado cuando procede. La UI muestra `ATLAS` o `HEFESTO` y, para
el plan, la etiqueta `plan` en vez del id crudo.

Cuando una tarea encadena dos o más acciones difíciles, el modelo llama primero
a `atlas_plan` con `{steps: [{tool, arguments}], 2..8}`. El relay valida que
todas sean herramientas difíciles, muestra una única tarjeta con el resumen de
cada paso (riesgo máximo `destructive`) y, si se aprueba, guarda la huella
canónica de los argumentos. Cada paso posterior se ejecuta sin volver a
preguntar solo si coinciden tool y argumentos; cualquier desviación pide
confirmación individual. El plan vive en el `job` y muere con la petición.

## Origen del mensaje

```ts
type Source = 'local' | 'telegram'
```

`local` es la barra de input de la app; `telegram` es el bot consultado por
polling saliente. El núcleo trata ambos igual; solo cambia el origen registrado.

## Mensajes añadidos a la conversación

```ts
type MessageRole = 'user' | 'assistant'

type Agent = 'atlas' | 'hefesto'

type MessageAppended = Correlation & {
  type: 'conversation.message_appended'
  role: MessageRole
  content: string // no vacío, máximo 4000 caracteres
  source: Source
  /** Agente emisor del mensaje; ausente = Atlas. */
  agent?: Agent
  /** Correlación con la delegación (taskId del protocolo Hefesto). */
  taskId?: string
}
```

El frontend suscribe este evento y representa el mensaje sin distinguir el origen:
la cadencia visual es idéntica en ambos canales. Un continuador de Hefesto llega
como `message_appended` con `agent: 'hefesto'` y **requestId propio** (nunca
reutiliza el del turno): el interino y el resultado no colisionan. Los
continuadores no emiten eventos de estado de sesión.

## Errores

Los errores expuestos al frontend deben ser seguros para mostrar:

```ts
type AtlasError = {
  code: string
  message: string
  retryable: boolean
  requestId?: string
}
```

Los detalles internos, rutas privadas, tokens y respuestas completas de proveedores solo pueden aparecer en logs locales protegidos, y nunca en eventos de UI.

## Hefesto v9 — eco, lectura, escritura, apps, teclado, multimedia, ventanas, sistema, terminal y capturas

Contrato independiente del chat, especificado en [Hefesto §5](./hefesto-plan.md#5-protocolo-v9-eco-lectura-escritura-apps-teclado-multimedia-ventanas-sistema-terminal-y-capturas).
Usa `protocolVersion: 9`, IDs opacos, campos estrictos, cuerpo máximo 128 KiB y
`output` tipado por herramienta. Catorce `toolId` sobre el mismo protocolo
(trece visibles y la interna `hefesto.file_info`):
`hefesto.echo` (`{text}`, ≤256 B), `hefesto.list_dir` y `hefesto.read_file`
(`{path}` absoluto, raíces autorizadas Documents/Desktop/Downloads/Pictures/
Music/Movies), `hefesto.write_file` (`{path, content, expectedHash|null}`),
`hefesto.rename` (`{from, to}`), `hefesto.apps` (`{action, name?, bundleId?,
query?}`), `hefesto.keyboard` (`{action, text?, combo?}`), `hefesto.media`
(`{action, count?, level?}`), `hefesto.windows` (`{action, app?, title?, index?,
x?, y?, width?, height?, place?}`) y la interna `hefesto.file_info` (`{path}`). El relay expone
al modelo `hefesto_echo` (asíncrono), `hefesto_list_dir` y `hefesto_read_file`
(lectura síncrona, con confirmación por operación), `hefesto_write_file`
(`{path, content, mode}`) y `hefesto_rename`; `hefesto.file_info` no está en el
catálogo. La de apps es **una sola** herramienta `hefesto_apps` (`{action, name?,
bundleId?, query?}`) con `requiresConfirmation: False` —trivial por adaptador,
como el eco—: tres acciones en vez de tres herramientas para no multiplicar el
catálogo que viaja en cada petición. El teclado es `hefesto_keyboard` (`{action,
text?, combo?}`), con `requiresConfirmation: False`: valida y ejecuta; la
tarjeta `tool.result` cuenta el efecto, sin texto. El catálogo incluye además
`atlas_plan`, que no actúa sobre el Mac: agrupa la aprobación de una cadena de
pasos difíciles (ver §Confirmaciones).

`hefesto.media` (`{action, count?, level?}`) controla volumen, silencio, brillo
y reproducción. Volumen y silencio se leen y fijan por **CoreAudio** en el
dispositivo de salida (funciona aunque haya un campo con entrada segura):
`volume_set` fija un nivel absoluto, `volume_up`/`volume_down` aplican 1/16 del
rango por paso sobre el valor real y `mute` invierte el estado real; si el
dispositivo no expone audio o rechaza el ajuste, se cae a las teclas de
sistema. Brillo y reproducción siguen usando teclas de sistema. Acciones:
`volume_up`, `volume_down`, `volume_set` (con `level` 0–100 obligatorio),
`mute`, `brightness_up`, `brightness_down`, `play_pause`, `next`, `previous`.
`count` 1–10 solo aplica al volumen relativo y al brillo; `level` solo a
`volume_set`. Resúmenes `Volumen al {n} %`, `Sonido silenciado/activado` y, en
el fallback por teclas, `Subido/Bajado {n} paso(s) de volumen`. El relay expone
`hefesto_media` con `requiresConfirmation: False`: valida, ejecuta y deja la
tarjeta de resultado; no hay burbuja. El protocolo sigue en v9: `level` y
`volume_set` son aditivos y un journal o dispositivo antiguo los rechaza con
error estable, sin afectar al resto de acciones.

`hefesto.windows`
(`{action, app?, title?, index?, x?, y?, width?, height?, place?}`)
lista y mueve, redimensiona o trae al frente ventanas de apps (estándar,
diálogos y flotantes). `place` (`left/right/center/maximize`) permite mover sin
coordenadas. El relay expone `hefesto_windows` con `requiresConfirmation: False`:
`list` no deja tarjeta y cada efecto válido deja una tarjeta `tool.result` (no de
permiso); sin burbuja.

`hefesto.system` (`{action: os|disk|uptime|memory|cpu|battery|network|volumes|processes}`,
una por invocación) ejecuta consultas de solo lectura por adaptadores fijos. El
relay expone `hefesto_system` con `actions` 1–6 y `requiresConfirmation: False`:
sin tarjeta y sin burbuja.

`hefesto.terminal` (`{program, args}`) ejecuta un binario de **consulta** del
sistema con argv directo, sin shell: `program` es una ruta absoluta dentro de
`/usr/bin`, `/bin`, `/usr/sbin` o `/sbin` (≤1024 B) **o un nombre permitido**
(`pwd`, `date`, …), que el relay normaliza a `/bin/<nombre>` o
`/usr/bin/<nombre>`; **su nombre debe estar en la lista blanca** de 22 binarios
de solo lectura (`date`, `echo`, `hostname`,
`ps`, `pwd`, `sleep`, `test`, `df`, `true`, `false`, `uname`, `whoami`, `id`,
`groups`, `uptime`, `sw_vers`, `vm_stat`, `cal`, `seq`, `bc`, `printf`, `yes`);
`args` es una lista de hasta 32 argumentos de ≤1024 B cada uno y ≤4096 B en
total. Intérpretes (`python3`, `osascript`, `swift`, `node`, `ruby`, `perl`,
`awk`, `sed`…), lectores/escritores de archivos (`cat`, `grep`, `find`, `ls`,
`cp`, `mv`, `vi`…), red (`curl`, `ssh`…), persistencia/configuración
(`open`, `defaults`, `crontab`, `security`…) y binarios fuera de las raíces de
sistema se rechazan **antes** de la tarjeta (relay y dispositivo, defensa en
profundidad). El relay expone `hefesto_terminal` con
`requiresConfirmation: True` y `planConfirmation: True`: cada ejecución válida
abre **exactamente una** tarjeta con el comando exacto y riesgo `destructive`; si
el comando coincide con un paso aprobado de `atlas_plan`, no vuelve a preguntar.
Sin burbuja.

`hefesto.capture` (`{target: screen}`) captura la pantalla, guarda el PNG en
`~/Documents/Atlas/capturas/` y reconoce su texto en local con Apple Vision. El
relay expone `hefesto_capture` con `requiresConfirmation: False`: cada captura
válida deja una tarjeta `tool.result` (no de permiso); sin burbuja. La imagen
nunca sale del Mac: al modelo solo vuelve el texto reconocido.

`hefesto.open_url` (`{url}`) abre una URL `http`/`https` (≤2048 B, sin controles
ni espacios y con host) en el navegador por defecto del Mac con `/usr/bin/open`
(argv directo, entorno limpio, timeout de 15 s). El relay expone
`hefesto_open_url` con `requiresConfirmation: False` (vía directa, como abrir
una app): no pide tarjeta previa y deja la tarjeta de resultado con
`Abrir la web` más una burbuja HEFESTO `Abierta la web «host»`. El journal no
persiste la URL (puede llevar tokens o parámetros privados): vive solo en
memoria hasta el `next` y una invocación en vuelo tras reinicio queda `unknown`,
sin reentrega. Si no está claro si el usuario quiere una app instalada o una
web, el modelo pregunta antes de abrir.

Rutas del protocolo (cuerpo exacto, sin campos extra):

| Método y ruta | Rol | Cuerpo además de `protocolVersion: 9` | Respuesta |
| --- | --- | --- | --- |
| GET `/v1/hefesto/status` | ambos | — | estado del dispositivo |
| POST `/v1/hefesto/register` | device | `instanceId` | estado |
| POST `/v1/hefesto/heartbeat` | device | `instanceId` | estado |
| POST `/v1/hefesto/control` | ambos | `action: resume/abort`, `expectedGeneration` | estado |
| POST `/v1/hefesto/submit` | controller | `submissionId`, `requestId`, `sessionId`, `taskId`, `toolId`, `arguments` | `{invocationId, state}` |
| POST `/v1/hefesto/next` | device | `instanceId`, `generation` | `{invocation}` o `null` |
| POST `/v1/hefesto/result` | device | `instanceId`, `generation`, `invocationId`, `output` | `{invocationId, state}` |
| POST `/v1/hefesto/outcome` | controller | `invocationId` | `{invocationId, state, output|null}` |

| `toolId` | `arguments` | `output` |
| --- | --- | --- |
| `hefesto.echo` | `{text}` ≤256 B | `{text}` |
| `hefesto.list_dir` / `hefesto.read_file` | `{path}` | `{text}` |
| `hefesto.write_file` | `{path, content, expectedHash\|null}` | `{text}` resumen |
| `hefesto.rename` | `{from, to}` | `{text}` resumen |
| `hefesto.apps` | `{action, name?, bundleId?, query?}` | `{text}` resumen (`open`/`close`) o `{apps:[{name, bundleId, running}]}` (`list`) |
| `hefesto.keyboard` | `{action, text?, combo?}` | `{text}` resumen |
| `hefesto.media` | `{action, count?, level?}` | `{text}` resumen |
| `hefesto.windows` | `{action, app?, title?, index?, x?, y?, width?, height?, place?}` | `{text}` resumen o `WindowsOutput` (`list_windows`) |
| `hefesto.system` | `{action: os\|disk\|uptime\|memory\|cpu\|battery\|network\|volumes\|processes}` | `{text}` con la salida acotada |
| `hefesto.terminal` | `{program, args}` | `{text}` con la salida acotada |
| `hefesto.capture` | `{target: screen}` | `{text}` con el nombre del PNG y el texto reconocido |
| `hefesto.open_url` | `{url}` http/https ≤2048 B | `{text}` resumen `Abierta la web «host»` |
| `hefesto.file_info` (interna) | `{path}` | `{exists, size, sha256}` o `{text}` si rechaza |

Operación del journal usada por el controlador: `POST /v1/hefesto/outcome` (rol controller)
`{invocationId}` → `{protocolVersion, invocationId, state, output|null}`.
Lectura pura del journal. `output` es una unión validada por herramienta:

```ts
/** Fila de `hefesto.apps` (`action: list`): nombre visible, bundle y si vive. */
type AppRecord = { name: string; bundleId: string; running: boolean }

/** Salida de `hefesto.apps` (`action: list`), cortada a ≤30 entradas. */
type AppsOutput = { apps: AppRecord[] }

/** Argumentos de `hefesto.keyboard`: teclear `text` o pulsar `combo`. */
type KeyboardPayload = { action: 'type' | 'combo'; text?: string; combo?: string }

/** Argumentos de `hefesto.windows`: listar o actuar sobre una ventana. */
type WindowPayload = {
  action: 'list_windows' | 'move_window' | 'resize_window' | 'focus_window'
  app?: string
  title?: string
  index?: number
  x?: number
  y?: number
  width?: number
  height?: number
  /** Solo en `move_window`: colocación relativa (sustituye a x/y). */
  place?: 'left' | 'right' | 'center' | 'maximize'
}

/** Fila de `hefesto.windows` (`action: list_windows`). */
type WindowRecord = {
  app: string
  title: string
  x: number
  y: number
  width: number
  height: number
  focused: boolean
  minimized: boolean
}

/** Salida de `hefesto.windows` (`action: list_windows`), cortada a ≤30. */
type WindowsOutput = { windows: WindowRecord[] }

/** Argumentos de `hefesto.system`: consulta cerrada del sistema. */
type SystemPayload = {
  action:
    | 'os' | 'disk' | 'uptime' | 'memory'
    | 'cpu' | 'battery' | 'network' | 'volumes' | 'processes'
}

/** Argumentos de `hefesto.terminal`: binario absoluto y argv exacto, sin shell. */
type TerminalPayload = { program: string; args: string[] }

/** Argumentos de `hefesto.capture`: pantalla completa. */
type CapturePayload = { target: 'screen' }

type HefestoOutput =
  | { text: string } // eco, list_dir, read_file, write_file, rename, open/close de apps, teclado, media, efectos de ventanas, sistema, terminal y captura (≤64 KiB)
  | AppsOutput // hefesto.apps, action=list
  | WindowsOutput // hefesto.windows, action=list_windows
  | { exists: boolean; size: number | null; sha256: string | null } // file_info
```

### Escritura

`hefesto_write_file` recibe `{path, content, mode}` (`create` falla si el destino
existe; `overwrite` lo reemplaza) y el relay inyecta en el journal el
`expectedHash` planificado —el sha256 actual o `null` para crear—; el modelo no
elige ni aporta ese `expectedHash` (solo recibe un sha256 corto de 12 hex en el
resumen de éxito). `hefesto_rename` recibe `{from, to}` y no pisa un destino existente.
`hefesto.file_info` es una invocación normal pero no visible al modelo: responde
`{exists, size, sha256}` o `{text}` cuando rechaza la ruta o el archivo. Crear,
sobrescribir y mover piden confirmación por operación con la tarjeta del plan; el
riesgo es `write`.

Límites: `content` ≤16 384 bytes UTF-8 sin NUL (solo texto); rutas absolutas
≤1024 bytes UTF-8 sin NUL; cuerpo del protocolo ≤128 KiB; `output.text` ≤64 KiB;
hash de archivos existentes para el plan ≤64 MiB.

Garantías del dispositivo: crear escribe un temporal en el mismo directorio, hace
`fsync` y publica con `hard_link` (nunca trunca ni pisa un destino); sobrescribir
recalcula el sha256 actual, lo compara con `expectedHash`, escribe temporal +
`fsync` y publica con `rename` atómico conservando el modo; mover usa `hard_link`
y elimina el origen (sin pisar) y solo dentro del mismo volumen.

Errores estables, devueltos como texto: «fuera de las raíces autorizadas», «ya
existe», «el archivo cambió desde la confirmación», «el destino ya existe», «no se
puede mover entre volúmenes» y «demasiado grande para planificar».

Resúmenes de resultado: `Escrito «<path>» (<N> B, sha256 <12 hex>)` y
`Movido «<from>» → «<to>» (<N> B)`. Tarjetas: `Crear «path» (N B)`,
`Sobrescribir «path» (actual X B, sha256 <12 hex>… → nuevo N B)` y
`Mover «from» → «to» (N B, sha256 <12 hex>…)`.

El contenido nunca se persiste en sqlite: la fila guarda el envío redactado con
`contentBytes` y `contentSha256`, y el texto vive en memoria del relay para
entregarlo al dispositivo; el ejecutor del dispositivo también conserva en
memoria las invocaciones completadas (con su contenido) para deduplicar
entregas y responder a un ACK perdido. Si el proceso se reinicia antes de la
entrega, la invocación queda `unknown` y no se reenvía.

### Apps

`hefesto.apps` recibe `{action, name?, bundleId?, query?}`. El conjunto de claves
está cerrado: una clave extra —en particular `content`— se rechaza con
`bad_argument`, porque apps nunca transporta contenido del usuario. `action` vale
solo `open`, `close` o `list` (`bad_action`), cada cadena admite ≤256 caracteres y
`open`/`close` exigen `name` o `bundleId` (`missing_target`). El relay comprueba
además la acción y el destino antes de delegar, así que un argumento malformado no
genera invocación.

La resolución del dispositivo es híbrida: `NSWorkspace.runningApplications` es la
fuente de verdad de lo que está vivo (y localiza la app antes de `terminate()`) y un
mapa cacheado `nombre/bundleId → URL`, rellenado de forma perezosa con un escaneo
único de `/Applications`, `/System/Applications` y `~/Applications`, localiza las
instaladas. Para cada paquete se lee `Info.plist` y sus nombres localizados
(`InfoPlist.loctable` y `<idioma>.lproj/InfoPlist.strings`) según los idiomas
preferidos del usuario, de modo que «Buscar» resuelve `FindMy`. El catálogo guarda
el nombre localizado como principal y el resto —nombre base e inglés— como alias;
la comparación ignora mayúsculas, acentos, espacios y puntuación, así que «Find
My», «findmy» y «Buscar» encuentran la misma app. Sin API privada, sin rutas
arbitrarias del modelo y sin ejecutar binarios sueltos. AppKit exige hilo principal
para abrir y cerrar: el ejecutor reenvía la acción y espera el resultado por un
canal con timeout, sin bloquear su hilo.

Salidas: `open`/`close` devuelven `{text}` con el resumen —`Abierta «Spotify»`,
`Cerrada «Mail»`— y `list` devuelve `AppsOutput`, cortado a ≤30 entradas con las en
ejecución primero y `query` como filtro; el relay lo traduce a líneas `«nombre»
[bundleId] en ejecución|disponible` (`sin apps` si está vacío). El cierre es **solo
suave** (`terminate`): si tras la espera la app sigue viva, el texto estable es
`«X» sigue abierta (¿tiene cambios sin guardar?); no la fuerzo` y no se fuerza nada.
Si la app no estaba corriendo, el texto es `«X» no está abierta` (sin burbuja: no se
afirma un cierre que no ocurrió). Los rechazos vuelven también como texto:
`no encuentro «X» entre las apps instaladas`,
`no se pudo abrir «X»`, `no se pudo cerrar «X»`, y en el relay, antes de delegar,
`action inválida (open, close o list)` o `falta name o bundleId para open`.

Visibilidad: `hefesto_apps` se expone con `requiresConfirmation: False` (no hay
tarjeta: es trivial por adaptador). Un `open`/`close` de éxito emite además la
burbuja `agent: hefesto` con el resumen, como las escrituras; `list` es lectura y
devuelve su resultado síncrono al modelo **sin burbuja** (lo redacta Atlas en su
turno). `open` acepta `screen` (`main`, `secondary`, `retina`) y `place`
(`left`, `right`, `center`, `maximize`); el relay abre la app y, cuando su
ventana aparece (hasta 6 intentos separados 0,4 s), delega `hefesto.windows`
`move_window` para colocarla (centrada por defecto) y devuelve un texto que une
la apertura y la colocación; si la ventana no llega o la pantalla no existe,
lo dice en vez de afirmar que quedó colocada. Reintenta hasta 6 veces, cada
0,4 s, mientras la ventana no exista o el Mac devuelva un error AX transitorio
(recién abierta, la app puede no responder aún). Ese texto vuelve al modelo y no
cierra el turno, para que pueda completar otras acciones de la misma petición.
`screen`/`place` solo valen para
`open` y se validan antes de delegar. El journal trata `hefesto.apps` como
efecto: no persiste contenido (solo `toolId`, estado e identificadores) y un
reinicio con la acción en vuelo la deja `unknown`, sin reejecutarla. Quedan
fuera de este contrato el cierre forzado y la gestión de ventanas.

### Teclado

El teclado es el **último recurso**: solo se usa cuando el usuario pide
explícitamente teclear un texto o pulsar un atajo concreto. Para ventanas, apps,
accesibilidad, volumen, reproducción o abrir webs se usan sus herramientas
directas y nunca se simula el efecto con teclas.

`hefesto.keyboard` recibe `{action, text?, combo?}` con `action` obligatoria y
solo `type` o `combo`; según la acción llega `text` o `combo`. La herramienta del
relay es `hefesto_keyboard` (`{action, text?, combo?}`, `action` requerida) con
`requiresConfirmation: False`: valida la acción y los argumentos antes de
delegar y ejecuta directamente, sin tarjeta de permiso ni aviso de Telegram. La
tarjeta `tool.result` resume el efecto sin incluir el texto.

Límites: `text` no vacío, ≤4096 bytes UTF-8 y sin caracteres de control (saltos de
línea incluidos). `combo` ≤64 bytes y sigue una gramática cerrada y **autoritativa
en el dispositivo**: 1–3 modificadores de `cmd`, `shift`, `alt`, `ctrl` —sin
repetir— más una tecla final de `a-z 0-9 space return tab esc left right up down
delete`, con al menos un modificador (por eso `return` o `s` solos no valen). La
regex del relay es algo más laxa y acepta modificadores repetidos; el dispositivo
los rechaza con `atajo no válido`.

Destino: solo la **app en primer plano**. No se activa ninguna aplicación ni se
elige ventana o campo: los eventos se postean con `CGEvent` desde la fuente HID del
sistema, el mismo camino que el teclado físico, y el texto se trocea en eventos
Unicode de ≤20 unidades UTF-16 sin partir pares sustitutos. Antes de postear se
comprueba la entrada segura del sistema (`IsSecureEventInputEnabled`): si hay un
campo con entrada segura en primer plano no se teclea nada y el texto es `hay un
campo con entrada segura en primer plano; no tecleo ahí`. También se exige el
permiso TCC de Accesibilidad (`CGPreflightPostEventAccess`); si falta, se solicita
como mucho una vez por proceso (`CGRequestPostEventAccess`) y el texto es `falta el
permiso de Accesibilidad; actívalo en Ajustes del Sistema › Privacidad y seguridad
› Accesibilidad`. El diálogo del sistema es UI: el puente ejecuta las consultas y
los posteos en el hilo principal y el hilo de Hefesto espera por canal con timeout
de 5 s; si el hilo principal no responde al consultar la entrada segura, se asume
segura y no se teclea.

Salidas: `{text}` con el resumen `Escrito {n} caracteres en «App»` (`1 carácter` en
singular) o `Pulsado {combo} en «App»`; si no se conoce el nombre de la app, `en la
app en primer plano`. Los rechazos son texto estable, sin estado `failed`: `texto no
válido (sin saltos de línea ni controles)`, `atajo no válido`, y en el relay antes
de delegar, `action inválida (type o combo)`, `falta text para type`, `falta combo
para combo`, `texto no válido (sin saltos de línea ni controles)` y `atajo no
válido`.

Privacidad: el texto tecleado nunca se persiste ni se registra. El journal guarda
solo `textBytes` y `textSha256` en los argumentos redactados, sin `text`, y el
texto vive únicamente en memoria del relay y del ejecutor del dispositivo para
entregarlo (y deduplicar entregas); el log del relay omite los argumentos de
`hefesto_keyboard` y registra el resultado solo por longitud. Al no pedir
confirmación, no hay aviso de Telegram con el texto. Un tecleo
**no** emite la burbuja `agent: hefesto`: el resumen solo vuelve al modelo, que lo
narra. El journal trata `hefesto.keyboard` como efecto con contenido: un reinicio
con la invocación en vuelo (pendiente o despachada) la deja `unknown`, sin
reentregarla ni reejecutarla.

### Ventanas

`hefesto.windows` recibe
`{action, app?, title?, index?, x?, y?, width?, height?, place?}`
con `action` obligatoria y solo `list_windows`, `move_window`, `resize_window` o
`focus_window`. El conjunto de claves está cerrado **por acción**:
`list_windows` admite `action|app`; `move_window`,
`action|app|title|index|x|y|place`; `resize_window`,
`action|app|title|index|width|height`; `focus_window`,
`action|app|title|index`. Una clave extra se rechaza con `bad_argument`. `app`
(de efecto) es texto no vacío ≤256 bytes; `title` ≤256 bytes; `index` es entero
1–99; `x`/`y` están entre −20000 y 20000; `width`/`height`, entre 100 y 10000;
`place` es `left`, `right`, `center` o `maximize`. `move_window` exige `place`
o el par `x`+`y`; si llegan ambos, manda `place`.
El journal valida todo esto antes de crear fila (`bad_action`/`bad_argument`) y
deja `unknown` una operación en vuelo si el dispositivo reinicia, sin reentrega.

En el dispositivo, las apps regulares se localizan con
`NSWorkspace.runningApplications` y sus ventanas con Accessibility
(`AXWindows`). Se aceptan las ventanas con rol `AXWindow`: las estándar
(`AXStandardWindow`) primero y después diálogos y flotantes; un subrol
desconocido se descarta y el escritorio de Finder (`AXScrollArea`) no cuenta.
El nombre de la app se resuelve de forma laxa (sin mayúsculas, acentos,
espacios ni puntuación): coincidencia exacta, prefijo o token, y erratas leves
(Damerau-Levenshtein: 1 edición hasta 5 letras, 2 desde 6); con empate entre
apps no se elige ninguna. Así «atkas» o «altas» resuelven «Atlas». El objetivo
se elige por `index` (1-based), por `title` exacto y, si no hay exacto, por
contenido; si varias ventanas coinciden el texto estable es
`hay N ventanas de «App» que coinciden; concreta el título o el índice` y no se
elige ninguna al azar. Sin `title` ni `index` se usa la ventana con foco o, si
ninguna lo tiene, la primera. `list_windows` devuelve hasta 30 `WindowRecord`
con `{app, title, x, y, width, height, focused, minimized}` (`WindowsOutput`).

Los efectos usan Accessibility pública: `move_window` con `place` calcula la
geometría sobre el área visible (`visibleFrame`) de la pantalla que más solapa
con la ventana: `left`/`right` ocupan media pantalla, `center` conserva el
tamaño y `maximize` llena el área; con `x`/`y` fija `AXPosition` acotada a la
unión de todas las pantallas conservando 200 pt de ancho y 40 pt de barra de
título visibles; `resize_window` fija `AXSize` entre 100 y 10000; `focus_window`
combina `AXFrontmost` en el elemento de aplicación, activación de AppKit,
`AXRaise`, desminimizar y foco de ventana, y **comprueba** que la app sea la de
primer plano (`frontmostApplication`, ~600 ms) antes de informar éxito.

`move_window` acepta además `screen` (`main`, `secondary` o `retina`), solo o
junto a `place`: `main` es la pantalla del menú, `secondary` la mayor de las
adicionales y `retina` la de mayor `backingScaleFactor` (> 1.0). Con `screen` y
sin `place` la ventana se centra en la pantalla elegida conservando su tamaño;
con `screen` no se admiten `x`/`y`. El dispositivo resuelve el índice con
`NSScreen` y el texto de éxito añade el nombre real de la pantalla, por ejemplo
`Ventana «T» de «App» centrada en la pantalla «Sidecar Display» en X,Y (W×H)`.
Los rechazos son texto estable: `falta app`, `index fuera de rango (1–99)`,
`x/y fuera de rango (-20000–20000)`, `width/height fuera de rango (100–10000)`,
`screen solo aplica a mover la ventana`, `screen no se combina con x/y`,
`no hay una pantalla principal|secundaria|retina`,
`«App» coincide con varias apps; indique el nombre exacto`,
`no encuentro una ventana de «App»`, la ambigüedad de ventanas y
`no se pudo {mover|redimensionar|traer} la ventana: …` (por ejemplo
`la app no aceptó el foco`); sin permiso de Accesibilidad se devuelve el texto
de permiso del teclado y no se toca nada. Los resúmenes de éxito son
`Ventana «T» de «App» movida a X,Y`,
`Ventana «T» de «App» a la izquierda|a la derecha|centrada|maximizada en X,Y (W×H)`,
`Ventana «T» de «App» redimensionada a W×H` y
`Ventana «T» de «App» traída al frente`.

Visibilidad: `hefesto_windows` usa `requiresConfirmation: False`; `list` es
lectura y no deja tarjeta, y cada efecto válido deja una tarjeta `tool.result`
(no una tarjeta de permiso) con resumen
`Mover la ventana de App a X,Y`, `Mover la ventana de App a la izquierda`
(según `place`), `Redimensionar la ventana de App a W×H` o
`Traer al frente la ventana de App`. No hay burbuja `agent: hefesto`. Los títulos
de ventana son datos del usuario: el log del relay no escribe los argumentos de
`hefesto_windows` y registra el resultado solo por longitud, así que ningún
título sale del Mac por el log.

### Sistema

El dispositivo recibe `hefesto.system` con `{action}` (una acción por
invocación) y solo `os`, `disk`, `uptime`, `memory`, `cpu`, `battery`, `network`,
`volumes` o `processes`; cualquier otra clave se rechaza con `bad_argument` y
una acción desconocida con `bad_action`. Es una consulta de solo lectura: no
ejecuta comandos del usuario ni acepta binarios, rutas ni argumentos libres. El
relay la expone como `hefesto_system` (`{actions: [...]}`, 1–6) con
`requiresConfirmation: False`, sin tarjeta y sin burbuja; valida todas las
acciones y el conjunto de claves antes de delegar, ejecuta una invocación por
acción y devuelve los textos concatenados al modelo. La salida que vuelve al
modelo se recorta a 4.000 caracteres.

En el dispositivo, cada acción tiene un adaptador fijo con binario y argumentos
cerrados: `os` → `/usr/bin/sw_vers`; `disk` → `/bin/df -kH /`; `uptime` →
`/usr/bin/uptime`; `memory` → `/usr/bin/vm_stat`; `cpu` →
`/usr/sbin/sysctl -n vm.loadavg hw.ncpu`; `battery` → `/usr/bin/pmset -g batt`;
`network` → `/usr/sbin/scutil --nwi`; `volumes` → `/bin/df -kH`;
`processes` → `/bin/ps -Ao pid,comm,pcpu,pmem -r`. Se lanzan sin shell, con el
entorno vacío salvo `LANG=C` y `LC_ALL=C`, `stdin` nulo, `stderr` descartado,
directorio de trabajo `/`, grupo de procesos propio, timeout de 2 s (5 s para
`disk`, `battery`, `network`, `volumes` y `processes`) y tope de
16 KiB de salida (el exceso se corta y añade `… (recortado)`). `processes` se
recorta además a 25 líneas. Al agotarse el
timeout se mata el grupo con `SIGKILL`; no queda ningún descendiente vivo.

Salidas: `{text}` con un encabezado y la salida del binario —
`Sistema:\n…`, `Disco:\n…`, `Tiempo encendido:\n…`, `Memoria:\n…`,
`CPU y carga:\n…`, `Batería:\n…`, `Red:\n…`, `Volúmenes:\n…` o
`Procesos:\n…`—. Una salida
vacía devuelve `la consulta no devolvió datos`; un fallo de arranque o de
ejecución se envuelve como `no se pudo consultar el sistema: …` (por ejemplo
`la consulta no respondió a tiempo (/bin/ps)`). En el relay, antes de delegar,
los textos estables son `actions inválidas (1–6 de: …)`,
`acción inválida (os, disk, uptime, memory, cpu, battery, network, volumes o
processes)` y `argumentos inválidos (solo actions)`. El journal trata `hefesto.system` como
efecto sin contenido y un reinicio con la invocación en vuelo la deja `unknown`,
sin reejecutarla. El log registra solo la acción en los argumentos y el
resultado por longitud.

### Terminal

`hefesto_terminal` recibe `{program, args}`: `program` es una ruta absoluta
(≤1024 B) dentro de `/usr/bin`, `/bin`, `/usr/sbin`, `/sbin`, `/usr/local/bin` u
`/opt/homebrew/bin`, sin componentes `.`/`..`; el relay acepta además un nombre
permitido (`pwd`, `date`, …) y lo normaliza a `/bin/<nombre>` o
`/usr/bin/<nombre>` antes de validar. `args` es una lista de hasta 32
cadenas de ≤1024 B cada una y ≤4096 B en total. El conjunto de claves es
cerrado. No hay shell: el binario se ejecuta con argv directo. Se rechazan por
nombre los intérpretes y las vías de elevación o persistencia (`sh`, `bash`,
`zsh`, `csh`, `tcsh`, `fish`, `dash`, `ksh`, `sudo`, `su`, `doas`, `launchctl`,
`systemsetup`, `shutdown`, `reboot`, `halt`, `kill`, `killall`, `pkill`, `env`,
`xargs`), aunque vivan en una raíz permitida.

En el dispositivo, el puente canonicaliza el programa, comprueba que sea un
archivo ejecutable y lo lanza con el entorno vacío salvo
`PATH=/usr/bin:/bin:/usr/sbin:/sbin`, `LANG=C` y `LC_ALL=C`, `stdin` nulo,
`stdout` y `stderr` canalizados, directorio `/` y grupo de procesos propio. El
timeout es de 10 s; al vencer se mata el grupo con `SIGKILL` y se espera el
cierre de los lectores, de modo que no queda ningún descendiente vivo. Cada
tubería se corta a 24 KiB y añade `… (recortado)`; si se corta, se mata el grupo
para que el hijo no quede bloqueado escribiendo. La salida es
`Salida (código N):`, seguida del `stdout`, de `[stderr]` si lo hay, o de
`sin salida` cuando ambos están vacíos. Los rechazos estables son
`programa no válido`, `programa no permitido`, `programa no encontrado`,
`programa no ejecutable`, `demasiados argumentos`, `argumentos no válidos` y
`comando demasiado largo`; un fallo de arranque o de ejecución se envuelve como
`no se pudo ejecutar el comando: …` (por ejemplo
`el comando no respondió a tiempo`). El relay valida antes de abrir la tarjeta y
responde `argumentos inválidos (program y args)` o `programa no permitido`.

Visibilidad: `hefesto_terminal` usa `requiresConfirmation: True` y
`planConfirmation: True`; cada ejecución válida abre **exactamente una** tarjeta
con riesgo `destructive` y resumen
`Ejecutar <comando> — la salida volverá al modelo` (los argumentos con espacios
o caracteres especiales se muestran entre «»). No hay burbuja `agent: hefesto`.
El journal trata `hefesto.terminal` como efecto con contenido: en disco solo
guarda `commandBytes` y `commandSha256`, el comando completo vive en memoria del
relay y del dispositivo para entregarlo y deduplicar, y una invocación en vuelo
tras reinicio queda `unknown`, sin reentrega. El log del relay omite los
argumentos de `hefesto_terminal` y registra el resultado solo por longitud.

### Capturas

`hefesto_capture` recibe `{target}` con `target` obligatorio y único valor
`screen`. El conjunto de claves es cerrado; el relay responde
`acción inválida (screen)` o `argumentos inválidos (solo target)` antes de
delegar.

En el dispositivo, el permiso TCC de Grabación de pantalla se comprueba con
`CGPreflightScreenCaptureAccess` y se solicita como mucho una vez por proceso con
`CGRequestScreenCaptureAccess`, siempre en el hilo principal. Sin permiso no se
captura nada y el texto estable es
`falta el permiso de Grabación de pantalla; actívalo en Ajustes del Sistema ›
Privacidad y seguridad › Grabación de pantalla y reinicia Atlas`. Con permiso se
ejecuta `/usr/sbin/screencapture -x -t png <ruta>` con entorno limpio, `stdin`
nulo, directorio `/`, grupo propio y timeout de 10 s con `SIGKILL` al grupo; el
PNG queda en `~/Documents/Atlas/capturas/captura-AAAAMMDD-HHMMSS.png` (UTC). El
texto se reconoce en local con Apple Vision (`VNRecognizeTextRequest`, nivel
`Accurate`, idiomas `es-ES` y `en-US`) con un timeout de 30 s (Vision tarda en
calentar la primera vez); ningún dato sale
del Mac salvo el texto reconocido. La salida es
`Captura guardada: <nombre>\nTexto reconocido:\n<texto>` o
`Captura guardada: <nombre>\nno se reconoció texto`; solo se devuelve el nombre
del archivo, nunca la ruta, y el texto se recorta a 64 KiB. Los fallos se
envuelven como `no se pudo capturar la pantalla: …` (por ejemplo
`la captura no respondió a tiempo` o
`el reconocimiento de texto no respondió a tiempo`).

Visibilidad: `hefesto_capture` usa `requiresConfirmation: False`; cada captura
válida deja una tarjeta `tool.result` (no de permiso) con resumen
`Capturar la pantalla y reconocer texto`. No hay burbuja `agent: hefesto`. El
journal guarda
`{target}` y deja `unknown` una captura en vuelo tras reinicio, sin reentrega; el
log del relay omite los argumentos y registra el resultado solo por longitud.

El dispositivo dentro de la app sí expone estado y control por IPC, siempre sobre
el bucle nativo (el webview nunca ve certificados, claves ni la URL interna):

```ts
type HefestoPhase =
  | 'unconfigured' | 'connecting' | 'suspended' | 'ready' | 'offline' | 'error'

type HefestoSnapshot = {
  phase: HefestoPhase
  deviceId: string | null
  generation: number | null
  lastEcho: string | null
  /** Código estable corto (p. ej. `transport_failed`); nunca rutas ni secretos. */
  detail: string | null
}

type HefestoEvent = HefestoSnapshot & { type: 'hefesto.state_changed' }
```

| Comando IPC | Entrada | Salida |
| --- | --- | --- |
| `hefesto_status` | — | `HefestoSnapshot` (estado actual, sin red) |
| `hefesto_resume` | — | — (reactivación manual tras una suspensión; el evento publica el cambio) |
| `hefesto_abort` | — | — (suspende en local al instante; el aviso al relay se reintenta) |

Al abrirse, la app activa el dispositivo sola si la suspensión anterior se había
levantado a mano; así Hefesto queda disponible por intención sin un paso extra.
Suspender —desde la app, Hub Panel o control remoto— deja un marcador
`hefesto-suspended` en el directorio de datos de la app
(`~/Library/Application Support/com.atlas.next/`). Mientras exista, arrancar no
reactiva nada: el chip muestra `Activar` y hasta que no se pulsa no se aceptan
encargos. Activar borra el marcador. El marcador no guarda datos, solo la
intención; si no se puede leer, se asume suspendido.

Las credenciales (`ATLAS_HEFESTO_CA`, `ATLAS_HEFESTO_CERT`, `ATLAS_HEFESTO_KEY`,
`ATLAS_HEFESTO_DEVICE_ID` y `ATLAS_HEFESTO_URL` opcional) se leen primero del
entorno del proceso Tauri y, si faltan, de
`~/Library/Application Support/com.atlas.next/hefesto/`: `ca.pem`, `device.pem`,
`device-key.pem`, `device-id` y `url` opcional. La clave debe tener permisos sin
grupo ni otros (600); si no, `phase` es `failed` con `credentials_unreadable`.
Sin ninguna de las dos fuentes, `phase` es `unconfigured` y el frontal oculta el
indicador: no existe un Hefesto inerte.

`deviceId` se deriva del certificado mTLS, nunca del cuerpo del cliente. `instanceId`
identifica un arranque; `generation` invalida trabajo anterior; `submissionId` evita
duplicar envíos y `invocationId` identifica la entrega/resultado. `requestId`,
`sessionId` y `taskId` sirven para correlación, no conceden permisos.

El journal conserva `pending`, `dispatched`, `succeeded`, `cancelled`, `expired` y
`unknown`. Reiniciar cancela lo pendiente e invalida instancias; un despachado sin
resultado queda desconocido, sin reintento automático. El protocolo no promete
exactly-once para efectos externos ni sustituye el consentimiento por acción.

### Privacidad

El contenido de una escritura nunca se escribe en logs ni en el journal en disco:
solo llega al archivo destino al ejecutarse. Las escrituras y el terminal siguen
pidiendo confirmación; el plan de una cadena (`atlas_plan`) no registra sus
argumentos en el log del relay. El ejecutor del dispositivo conserva
en memoria las invocaciones completadas —cada una puede incluir hasta 16 KiB de
contenido de escritura— para deduplicar entregas y responder a un ACK perdido;
ese contenido muere con el proceso, y el badge de estado solo transporta texto de
eco, nunca contenido de archivos.

## Ventana de tablas

Cada tabla GFM de una respuesta del chat ofrece `Abrir en ventana` (solo dentro
de la app Tauri; en el navegador el botón no existe). La tabla se extrae del DOM
renderizado y se envía por IPC; el webview nunca elige rutas.

```ts
type TablePayload = { title: string; headers: string[]; rows: string[][] }
```

| Comando IPC | Entrada | Salida |
| --- | --- | --- |
| `open_table_window` | `{payload: TablePayload}` | etiqueta de la ventana (`table-N`) |
| `table_payload` | `{label}` | `TablePayload` de esa ventana |
| `export_table_csv` | `{label}` | ruta absoluta del CSV escrito |

Límites antes de abrir o exportar: título ≤120 caracteres, 1–64 columnas,
≤2000 filas, cada celda ≤2000 caracteres, todas las filas con el número exacto
de columnas y payload ≤512 KiB. Los errores son estables (`título demasiado
largo`, `número de columnas inválido`, `demasiadas filas`, `fila con columnas
distintas`, `celda demasiado larga`, `tabla demasiado grande`, `tabla no
encontrada`).

La ventana se crea con `WebviewWindowBuilder` (etiqueta `table-N`, `table.html`,
título `Atlas · Tabla`, 920×640, mínimo 480×320) y su contenido vive solo en
memoria: al destruirse la ventana se elimina la tabla. La capability cubre
`main` y `table-*`. `Exportar CSV` escribe en
`~/Documents/Atlas/tablas/<título-saneado>-<epoch>.csv` con BOM UTF-8, saltos
CRLF y comillas solo cuando la celda contiene coma, comilla, salto de línea o
retorno; las comillas internas se duplican. El nombre se sanea a ASCII
minúsculas, guiones y ≤60 caracteres (`tabla` si queda vacío), y la escritura es
atómica (temporal + `rename`).
