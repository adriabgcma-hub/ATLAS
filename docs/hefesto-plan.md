# Hefesto — plan revisado de implementación

Estado: ejecución autorizada el 2026-10-27, por entregas verificables. **Sin commits,
push, despliegues, instalación de certificados ni cambios en el Mac/servidor real
sin permiso adicional.** La revisión de seguridad sustituye al borrador conversado.

## 1. Base comprobada antes de empezar

Árbol limpio en `main`, igual a `origin/main`, HEAD `49c8cf2`. Revisados los últimos
12 commits y los cambios recientes del relay/núcleo. Se preservan `446ecb4` (cursor),
`703b135` (Markdown y streaming), `c7a478d` (identidad al rehidratar), `93716eb`
(IPC/red fuera del hilo principal) y `d37ef88` (comandos). No se reabre ese trabajo.

## 2. Producto acordado

- Atlas conserva conversación, calendario, Telegram y las capacidades actuales.
- Hefesto es su especialista para el Mac, no otro chat: Atlas delega por herramienta
  con contexto mínimo; el especialista devuelve resultados estructurados y Atlas narra.
- Orbe violeta/índigo, identidad del especialista separada del estado de tarea y del
  canal (`local`/`telegram`). El estado procede del ejecutor, no del texto del LLM.
- Solo actúa con Atlas ejecutándose; ventana oculta sí, proceso terminado no.
  Mac no disponible: rechazar y avisar. Nunca ejecutar encargos viejos al reabrir.
- App y Telegram, incluidos consentimientos por Telegram ligados a una acción exacta.
- Accesibilidad (ventanas, teclado, multimedia), apps, calendario y captura se
  ejecutan sin aprobación. Solo terminal y operaciones de archivo confirman. Una
  cadena de 2+ pasos de terminal/archivos se aprueba una vez con `atlas_plan`;
  los pasos que no coincidan exactamente con el plan se confirman individualmente.
- Abortar también suspende, invalida consentimientos y exige reactivación manual.
  Mandos: app, atajo local y Hub Panel a través del relay.
- Accesibilidad requiere habilitación explícita persistida y permisos macOS.
- Raíces: Documents, Desktop, Downloads, Pictures, Music, Movies y proyectos dados
  de alta. La ventana de tablas/CSV vive en la app y no es una herramienta de Hefesto.

## 3. Límites y valores iniciales conservadores

Estos valores permiten construir la base sin resolver decisiones sensibles por el LLM:

- En esta primera entrega solo existe `hefesto.echo`: texto de prueba, sin acceder al
  Mac, sin Groq, Telegram, shell, archivos de usuario ni permisos TCC.
- Datos de archivos y capturas no se envían al proveedor ni a Telegram por defecto.
  Antes de las herramientas reales se implementará consentimiento de exportación
  delimitado por contenido y destino; compartir chat no comparte todos los datos.
- No `sudo`, llaveros, claves, `.env`, dotfiles ni LaunchAgents. Las prohibiciones no
  se levantan mediante un botón de confirmación. El terminal general es de
  **consulta**: solo binarios de una lista blanca fija del sistema, sin
  intérpretes, lectores o escritores de archivos, red, persistencia ni
  configuración; nunca concede `sudo`, shell ni autoarranque.
- La automatización de interfaz se pausará al bloquear/dormir el Mac y no se reanudará
  automáticamente. Las operaciones sin interfaz tendrán una política explícita propia.
- 12 turnos, 5 min de trabajo, 30 s por comando y 64 KiB de salida son presupuestos
  iniciales a medir, no garantías aprobadas de rendimiento. La espera humana tiene
  caducidad separada. Un presupuesto engloba Atlas, delegaciones y reintentos.
- Un solo trabajo de Hefesto activo por dispositivo; Atlas debe seguir atendiendo
  conversación y cancelación mientras el especialista espera.

## 4. Fronteras de confianza

### Transporte e identidad

La API existente confía en la LAN y usa HTTP. **No puede lanzar Hefesto.** La base
introduce un servicio HTTPS con certificado de cliente obligatorio (mTLS), en otro
listener del mismo proceso del relay, sin helper ni servicio de autoarranque nuevo.
Certificados emitidos por una CA confiable no bastan: una tabla local de huellas
SHA-256 vincula cada certificado a un rol y un dispositivo. Roles: `device` (su
registro, latido, recogida, resultado y control propio) y `controller` (estado,
control y envío de pruebas exclusivamente al dispositivo vinculado).

No se crean ni instalan credenciales reales automáticamente. No se confía en campos
`source`, `risk`, `agent` o `deviceId` enviados por un modelo como prueba de autoridad.
No hay downgrade a HTTP, certificados sin verificar, redirects ni proxies heredados.
El frontend nunca recibe las credenciales. Las pruebas TLS usan certificados efímeros.

La huella se autoriza inmediatamente después del handshake y **antes** de leer o
escribir HTTP: un certificado válido de la CA pero no listado se cierra sin respuesta
(el cliente lo observa como fallo de transporte, no como un error de protocolo
interpretable). Además, cada conexión tiene un plazo absoluto (5 s por defecto)
vigilado por un hilo perezoso del propio listener: al vencer se cierra el socket
aunque el cliente gotee bytes. Los timeouts por operación (3 s) no acotan un goteo
dentro de un mismo registro TLS y, sin plazo absoluto, un cliente lento podía ocupar
las 32 plazas antes de autenticarse. El vigilante solo existe mientras hay
conexiones y se detiene y une al cerrar el servidor.

Antes de activar delegación real hay que autenticar también sus entradas y
confirmaciones: las rutas HTTP antiguas no pueden convertirse en una puerta indirecta.
El relay seguirá siendo una parte confiable para aprobar desde Telegram; la política
local limita su poder pero no detecta una aprobación inventada por un relay comprometido.

### Ejecutor

Rust valida herramienta y argumentos de forma independiente. `argv` evita que una
shell interprete metacaracteres, pero no aísla lo que haga un programa. Las consultas
triviales serán adaptadores de opciones cerradas, no una lista de nombres de binarios.
No se dará al webview acceso genérico a shell/fs.

Las raíces deben comprobar el objeto abierto y los enlaces, no solo prefijos de ruta.
Abrir aplicaciones del usuario no las convierte en hijos ejecutores de Hefesto;
pueden seguir abiertas al terminar, sin seguir controladas por el especialista.

### Consentimiento y privacidad

Precedencia: prohibición > autorización individual > plan > trivial.

| Operación | Política |
| --- | --- |
| Información del sistema, apps, ventanas, teclado, multimedia, abrir web | Trivial por adaptador, sin confirmación |
| Cierre normal de app | Trivial, sin descartar cambios ni aceptar diálogos de guardado |
| Calendario (crear, editar, borrar) | Automático; el servidor limita a calendarios editables |
| Captura de pantalla + OCR | Automático; la imagen queda en el Mac y solo vuelve el texto |
| Crear archivo en raíz autorizada | Confirmación + plan exacto, creación exclusiva |
| Sobrescribir/mover/renombrar existente, también en zona propia | Confirmación + plan exacto |
| Listar/leer archivos | Confirmación por operación |
| Terminal de consulta | Lista blanca; tarjeta por ejecución |
| Cadena de 2+ pasos de terminal/archivos | Un `atlas_plan` aprobado una vez; matching exacto de argumentos |
| Borrado, cierre forzado, matar procesos del usuario | Individual, identidad revalidada |
| Accesos excluidos o elevación | Rechazo |

Un consentimiento identifica tarea, invocación o versión de plan, argumentos exactos,
dispositivo, usuario autorizante, caducidad y uso único. Cambiar destino invalida el
permiso. Telegram usa botones/identificadores vinculados, no un «sí» libre para la
siguiente acción. El contenido leído es dato no confiable, nunca autorización.
Auditoría: identificadores, estados, duración y códigos; no texto de documentos,
secretos ni argumentos crudos indiscriminados.

## 5. Protocolo v9 (eco, lectura, escritura, apps, teclado, multimedia, ventanas, sistema, terminal y capturas)

Separado del historial/eventos de Atlas. JSON camelCase y `protocolVersion: 9` en
solicitudes POST y respuestas. IDs opacos ASCII `[A-Za-z0-9_-]`, 1–80 caracteres.
Errores `{protocolVersion: 9, error: "codigo_estable"}`, nunca rutas/certificados.
Cuerpo máximo 128 KiB (para transportar lecturas y escrituras de hasta 16 KiB con
escape JSON); strings del eco limitados a 256 bytes UTF-8, contenido de escritura a
16 384 bytes UTF-8 sin NUL, `output.text` a 64 KiB, los strings de apps
(`name`/`bundleId`/`query`) a 256 caracteres, el teclado a 4096 bytes de texto o
64 bytes de atajo, las ventanas a `app`/`title` de 256 bytes, `index` 1–99,
`x`/`y` entre −20000 y 20000 y `width`/`height` entre 100 y 10000; el terminal a
`program` ≤1024 bytes, ≤32 argumentos de ≤1024 bytes y ≤4096 bytes en total, y
la captura solo admite `target: screen`. Campos desconocidos, bool por entero,
versiones o tipos incorrectos se rechazan.
Generaciones entre 0 y `2^63-1`: cero representa un dispositivo aún no registrado,
nunca una instancia viva. La expiración usa milisegundos Unix positivos hasta `2^63-1`.

Cada certificado está ligado a un solo dispositivo; **no se acepta deviceId en las
solicitudes**. El servidor deriva identidad y permisos de la conexión TLS.

| Ruta | Rol | Cuerpo además de protocolVersion |
| --- | --- | --- |
| GET `/v1/hefesto/status` | Ambos | Sin cuerpo |
| POST `/v1/hefesto/register` | device | `instanceId` |
| POST `/v1/hefesto/heartbeat` | device | `instanceId` |
| POST `/v1/hefesto/control` | Ambos | `action: resume/abort`, `expectedGeneration` |
| POST `/v1/hefesto/submit` | controller | `submissionId`, `requestId`, `sessionId`, `taskId`, `toolId` (ver tabla de herramientas), `arguments` por herramienta |
| POST `/v1/hefesto/next` | device | `instanceId`, `generation` |
| POST `/v1/hefesto/result` | device | `instanceId`, `generation`, `invocationId`, `output` tipado (ver tabla de herramientas) |
| POST `/v1/hefesto/outcome` | controller | `invocationId` |

| toolId | Catálogo del modelo | `arguments` | `output` |
| --- | --- | --- | --- |
| `hefesto.echo` | `hefesto_echo` | `{text}` ≤256 B | `{text}` |
| `hefesto.list_dir` | `hefesto_list_dir` | `{path}` | `{text}` |
| `hefesto.read_file` | `hefesto_read_file` | `{path}` | `{text}` |
| `hefesto.write_file` | `hefesto_write_file` (`mode`) | `{path, content, expectedHash\|null}` | `{text}` resumen |
| `hefesto.rename` | `hefesto_rename` | `{from, to}` | `{text}` resumen |
| `hefesto.apps` | `hefesto_apps` (`requiresConfirmation: False`) | `{action, name?, bundleId?, query?}` | `{text}` resumen (`open`/`close`) o `{apps:[{name, bundleId, running}]}` (`list`) |
| `hefesto.keyboard` | `hefesto_keyboard` (`requiresConfirmation: False`) | `{action, text?, combo?}` | `{text}` resumen |
| `hefesto.media` | `hefesto_media` (`requiresConfirmation: False`) | `{action, count?, level?}` | `{text}` resumen |
| `hefesto.windows` | `hefesto_windows` (`requiresConfirmation: False`) | `{action, app?, title?, index?, x?, y?, width?, height?, place?}` | `{text}` resumen o `{windows:[{app, title, x, y, width, height, focused, minimized}]}` (`list_windows`) |
| `hefesto.system` | `hefesto_system` (`requiresConfirmation: False`) | `{actions: [os\|disk\|uptime\|memory\|cpu\|battery\|network\|volumes\|processes], 1..6}` | `{text}` concatenado y acotado |
| `hefesto.terminal` | `hefesto_terminal` (`requiresConfirmation: True`) | `{program, args}` | `{text}` con la salida acotada |
| `hefesto.capture` | `hefesto_capture` (`requiresConfirmation: False`) | `{target: screen}` | `{text}` con el nombre del PNG y el texto reconocido |
| `hefesto.open_url` | `hefesto_open_url` (`requiresConfirmation: False`) | `{url}` http/https ≤2048 B | `{text}` resumen `Abierta la web «host»` |
| — | `atlas_plan` (relay) | `{steps: [{tool, arguments}], 2..8}` | `plan aprobado (N pasos)` o `denegada por el usuario` |
| `hefesto.file_info` | — (interna) | `{path}` | `{exists, size\|null, sha256\|null}` o `{text}` si rechaza |

`expectedHash` lo inyecta el relay desde el plan (`file_info`): `null` crea en
exclusiva y un sha256 de 64 hex minúscula sobrescribe solo si el archivo sigue
igual. El modelo solo elige `mode` (`create`/`overwrite`); no ve ni aporta el
`expectedHash` del plan (recibe un sha256 corto de 12 hex en el resumen de éxito).
`content` es texto UTF-8 ≤16 384 bytes sin NUL.

Estado: `{protocolVersion, deviceId, instanceId: string|null, generation,
suspended, online, activeInvocationId: string|null}`. Estado inicial suspendido.
`register`, `heartbeat`, `control` devuelven estado; `submit` y `result` devuelven
`{protocolVersion, invocationId, state}`; `next` devuelve
`{protocolVersion, invocation: Invocation|null}`; `outcome` devuelve
`{protocolVersion, invocationId, state, output: object|null}` (lectura pura).

Invocation: `{protocolVersion, invocationId, requestId, sessionId, taskId,
deviceId, instanceId, generation, toolId, arguments, expiresAtUnixMs}`, donde
`arguments` sigue la tabla de herramientas.
No se considera autorización ni se ejecuta por recibir un mensaje de chat.

`path` (y `from`/`to` en el renombrado) es absoluto (empieza por `/`), ≤1024 bytes
UTF-8, sin NUL; el dispositivo resuelve la ruta canónica y verifica que queda dentro
de una raíz autorizada (Documents, Desktop, Downloads, Pictures, Music, Movies),
rechazando enlaces que escapan. `read_file` devuelve hasta 16 KiB de texto;
`list_dir` hasta 100 entradas; los binarios se rechazan como «no legible». Los
errores de lectura (fuera de raíz, demasiado grande, binario, sin permisos) vuelven
como `succeeded` con el mensaje en `output` (`{text}`); el protocolo no tiene estado
`failed` para resultados.

`write_file` solo escribe texto: crear publica con `hard_link` sobre un temporal
(nunca trunca ni pisa), sobrescribir exige el `expectedHash` actual y publica con
`rename` atómico conservando el modo, y `rename` mueve con `hard_link` + borrado
del origen, sin pisar y solo dentro del mismo volumen. Los resúmenes
(`Escrito «path» (N B, sha256 …)`, `Movido «from» → «to» (N B)`) vuelven como
`{text}`; los rechazos son texto estable, sin estado `failed`.

`apps` actúa solo sobre aplicaciones **instaladas** —nunca rutas arbitrarias ni
binarios sueltos—: `action` vale `open`, `close` o `list`, las claves se cierran a
`{action, name?, bundleId?, query?}` (una extra se rechaza con `bad_argument`; apps no
transporta contenido) y `open`/`close` exigen `name` o `bundleId` (`missing_target`),
comprobado por el relay antes de delegar. La resolución es híbrida:
`NSWorkspace.runningApplications` para lo vivo y un mapa cacheado `nombre/bundleId → URL`
construido con un escaneo único de `/Applications`, `/System/Applications` y
`~/Applications` leyendo `Info.plist`, sin API privada. AppKit exige hilo principal: el
ejecutor reenvía la acción y espera el resultado por un canal con timeout. `open`/`close`
devuelven `{text}` (`Abierta «X»`, `Cerrada «X»`) y `list` `{apps:[{name, bundleId,
running}]}` con lo en ejecución primero, filtrado por `query` y cortado a ≤30 entradas
para no volcar las ~300 instaladas ni gastar tokens. El cierre es **solo suave**
(`terminate`): si la app sigue viva tras la espera, el texto estable avisa y no se
fuerza. `list` no produce burbuja —es lectura y la redacta Atlas—; los efectos de
`open`/`close` sí emiten la burbuja `agent: hefesto` y, como las escrituras, quedan
`unknown` si el dispositivo se reinició con la acción en vuelo.

El teclado es el **último recurso**: solo se usa cuando el usuario pide
explícitamente teclear un texto o pulsar un atajo concreto. Ventanas, apps,
accesibilidad, volumen, reproducción y abrir webs van siempre por su herramienta
directa; nunca se simula su efecto con teclas.

`keyboard` escribe texto o pulsa un atajo en la app **en primer plano**, sin
activarla ni elegir ventana o campo: `action` vale `type` (con `text` no vacío,
≤4096 bytes UTF-8 y sin caracteres de control) o `combo` (≤64 bytes), y las claves
se cierran a `{action, text?, combo?}`. El atajo sigue una gramática cerrada y
autoritativa en el dispositivo: 1–3 modificadores `cmd`/`shift`/`alt`/`ctrl` —sin
repetir— más una tecla final de `a-z 0-9 space return tab esc left right up down
delete`, con al menos un modificador; la regex del relay es algo más laxa y el
dispositivo rechaza las repeticiones con `atajo no válido`. Los eventos se postean
con `CGEvent` público desde la fuente HID, el mismo camino que el teclado físico,
troceados en ≤20 unidades UTF-16 y desde el hilo principal. Antes de teclear se
comprueba la entrada segura del sistema y el permiso TCC de Accesibilidad: con un
campo seguro delante no se teclea (`hay un campo con entrada segura en primer
plano; no tecleo ahí`) y sin permiso se solicita una vez y se avisa (`falta el
permiso de Accesibilidad; actívalo en Ajustes del Sistema › Privacidad y seguridad
› Accesibilidad`). Resúmenes `Escrito {n} caracteres en «X»` y `Pulsado {combo} en
«X»`, sin estado `failed`. El texto no se persiste (el journal guarda solo
`textBytes` y `textSha256` en los argumentos redactados), no se registra en el log
del relay, no genera burbuja violeta y la tarjeta —siempre, con el texto como
superficie de consentimiento— lo mantiene, igual que el aviso de Telegram cuando la
petición llegó por ahí. Un reinicio con el tecleo en vuelo lo deja `unknown`, sin
reentregarlo ni reejecutarlo.

`media` controla volumen, brillo y reproducción. El volumen y el silencio se
leen y ajustan por **CoreAudio** (dispositivo de salida por defecto, elementos
0/1/2), así que funcionan también con entrada segura y no dependen del tap HID:
`volume_set` fija un nivel absoluto 0–100 (`level` obligatorio, `count`
rechazado) y `volume_up`/`volume_down` (1–10 pasos, por defecto 1) aplican 1/16
del rango por paso sobre el valor real; `mute` invierte el estado real. Si el
dispositivo no expone audio o rechaza el ajuste, se cae a las teclas de sistema.
Brillo y reproducción siguen usando teclas `NX_KEYTYPE_*`: `brightness_up`,
`brightness_down`, `play_pause`, `next` y `previous` (aquí `count` solo aplica
al brillo) postean la tecla por el tap HID desde el hilo principal, con el
mismo permiso de Accesibilidad y las mismas comprobaciones de entrada segura
que el teclado (`hay un campo con entrada segura en primer plano; no pulso
teclas del sistema`). Resúmenes estables `Volumen al {n} %`,
`Sonido silenciado/activado`, `Subido/Bajado {n} paso(s) de volumen` (solo en el
fallback por teclas), `Subido/Bajado {n} paso(s) de brillo` y
`Pulsada la tecla de …`, sin estado `failed`; un reinicio con la pulsación en
vuelo la deja `unknown`, sin reentregarla. La tarjeta es siempre obligatoria y
no hay burbuja violeta. El protocolo sigue en v9: el cambio es aditivo
(`level` opcional y una acción nueva) y ambos extremos siguen rechazando
versiones distintas de 9.

`windows` lista y mueve, redimensiona o trae al frente ventanas de apps
regulares por Accessibility pública: `action` vale `list_windows`, `move_window`,
`resize_window` o `focus_window`; `app` y `title` admiten ≤256 bytes, `index` es
1-based (1–99) y `title` se resuelve exacto y, si no hay exacto, por contenido,
con error estable si hay varias coincidencias. Se aceptan las ventanas con rol
`AXWindow` (estándar primero; después diálogos y flotantes) y la app se resuelve
por nombre o bundle con tolerancia a mayúsculas, acentos y erratas leves.
`move_window` admite `place` (`left`/`right`/`center`/`maximize`) calculado
sobre el `visibleFrame` de la pantalla que más solapa con la ventana; si no hay
`place`, exige `x`+`y`. El relay expone `hefesto_windows`
con `requiresConfirmation: False`: `list_windows` no deja tarjeta (lectura) y
cada efecto válido deja una tarjeta `tool.result`, no de permiso; sin burbuja.
Los títulos de ventana son datos del usuario y no se registran en el log del
relay.

`system` solo admite `action` `os`, `disk`, `uptime`, `memory`, `cpu`,
`battery`, `network`, `volumes` o `processes` (una acción por invocación); el
relay agrupa hasta 6 en `actions`; no hay texto ni rutas del modelo. Cada acción ejecuta un binario fijo (`/usr/bin/sw_vers`,
`/bin/df -kH /`, `/usr/bin/uptime`, `/usr/bin/vm_stat`,
`/usr/sbin/sysctl -n vm.loadavg hw.ncpu`, `/usr/bin/pmset -g batt`,
`/usr/sbin/scutil --nwi`, `/bin/df -kH`, `/bin/ps -Ao pid,comm,pcpu,pmem -r`)
sin shell, con el entorno limpio, timeout de 2 s (5 s en los lentos), grupo de
procesos propio y salida de ≤16 KiB (`ps` se corta a 25 líneas). El relay
expone `hefesto_system` con `requiresConfirmation: False`: es información del
sistema trivial por adaptador, sin tarjeta y sin burbuja.

`open_url` abre una URL `http`/`https` (≤2048 bytes, sin controles ni espacios y
con host) en el navegador por defecto con `/usr/bin/open` (argv directo, entorno
limpio, timeout de 15 s). El relay expone `hefesto_open_url` con
`requiresConfirmation: False`: no abre tarjeta previa y, al terminar, deja una
tarjeta `Abrir la web` y una burbuja HEFESTO `Abierta la web «host»`. La URL no
se persiste (puede llevar tokens o parámetros privados): vive en memoria hasta el
`next` y una invocación en vuelo tras reinicio queda `unknown`, sin reentrega. Si
no está claro si el usuario quiere una app instalada o una web, el modelo
pregunta antes de abrir.

### Estado, duplicados y fallos

- Latido con lease de 15 s; reloj monótono para disponibilidad. Al registrar una
  instancia nueva se incrementa generación y queda suspendida. No sustituir una
  instancia que siga viva: evita carreras dev/release. Registrarse de nuevo con el
  mismo ID no reanuda nada ni sirve para revivir una instancia caducada.
- El registro local es en dos fases (`prepare_registration` → `acknowledge_registration`),
  como el `resume`. El lease se ancla al **primer** envío: si se pierde el ACK y se
  reintenta, el reintento no alarga el lease local más allá del registro original del
  relay (que no renueva un ID vivo). Así el Mac nunca cree estar vivo más tiempo que el
  servidor y no ejecuta con una instancia remota ya caducada.
- Tras caducidad, el ID anterior no vuelve a admitir trabajos: nuevo registro y
  reactivación manual. Caída del relay invalida todas las instancias en memoria.
- `resume`/`abort` exigen la generación actual para evitar reactivaciones antiguas.
  Cambiar control incrementa generación. Abortar cancela pendientes y marca una
  acción despachada como `unknown` si no se puede confirmar su efecto.
- Submit requiere dispositivo vivo, no suspendido y libre; TTL de invocación 15 s
  (eco, lectura, escritura, apps, teclado y multimedia). No hay cola para
  dispositivos ausentes, ni encargos para futuros arranques.
- `submissionId` es clave de idempotencia duradera por dispositivo: repetir el mismo
  contenido devuelve la misma invocación/estado; cambiarlo produce conflicto.
- Estados persistidos en SQLite: `pending`, `dispatched`, `succeeded`, `cancelled`,
  `expired`, `unknown`. Reiniciar cancela los pendientes de eco/lectura, marca
  `unknown` los pendientes con efecto —escrituras, apps, teclado y multimedia,
  cuyo contenido no se entregó— y también los despachados. Nunca reintentar
  automáticamente un efecto de resultado desconocido.
- `next` puede repetir la misma entrega mientras es válida; Rust conserva el resultado
  por ID y rechaza argumentos modificados. Una entrega repetida no vuelve a ejecutar.
- Resultados repetidos idénticos son idempotentes; diferentes, de otra instancia,
  generación, dispositivo o caducados se rechazan. Un éxito ya registrado permite
  repetir exclusivamente su ACK idéntico incluso tras caducar o reiniciar; compara
  identidad/generación contra la invocación original y nunca ejecuta ni revive nada.
  No se persiste texto arbitrario en logs.
- Cada comienzo de tarea comprueba vida local, suspensión, generación, identidad,
  expiración y política. El presupuesto monótono local evita que un reloj atrasado
  amplíe el lease. Reiniciar el Mac genera otra instancia e invalida las entregas viejas.
- Abortar no revierte efectos anteriores; el estado distingue solicitado/confirmado/
  desconocido. Sin red no se promete que Hub Panel haya parado el Mac.

## 6. Entregas y puertas de validación

1. **Base segura, sin efectos (cerrada, 2026-10-28):** protocolo v1, mTLS/roles, registro durable,
   deduplicación, leases, control y ejecutor Rust de eco con pruebas cruzadas.
2. **Integración app/panel (primer corte, 2026-10-28/29):** bucle nativo ligado a Atlas,
   instancia única, indicador y kill switch local, arranque disponible por intención,
   suspensión persistente entre reinicios, aborto local independiente de red y estado
   recuperable, implementados y probados en dev. Verificado en vivo el ciclo
   activar → eco → suspender con el relay real y la recuperación tras reiniciar el Mac.
   Cerrada el 2026-10-30: atajo local, control desde Hub Panel y matriz de fallos
   verificada.
3. **Delegación e identidad:** entradas autenticadas, continuaciones no bloqueantes,
   orbe/etiquetas, snapshots atómicos de tareas/confirmaciones/cursor; mantener Atlas
   operativo mientras Hefesto espera. Medir resultados, latencia y tokens.
4. **Lecturas y archivos (puerta 4; corte 1, solo lectura, cerrada 2026-10-30):**
   protocolo v2 con `hefesto.list_dir`/`hefesto.read_file`, raíces del usuario con
   contención canónica (enlaces fuera se rechazan), consentimiento de exportación
   por operación, resultado síncrono al modelo, topes de 16 KiB/100 entradas y
   binarios rechazados en vez de volcados.
   **Corte 2, escritura (cerrado 2026-10-30):** protocolo v3 con
   `hefesto.write_file`, `hefesto.rename` y la interna `hefesto.file_info`, plan
   exacto con `expectedHash` (control optimista), creación exclusiva con
   `hard_link`, sobrescritura atómica con `fsync` + `rename` conservando el modo,
   movimiento sin pisar y solo en el mismo volumen, contenido nunca persistido
   (en memoria del relay y en la del ejecutor del dispositivo para deduplicar,
   auditoría sin contenido) y errores estables.
   Queda fuera de esta puerta el **borrado**, que tendrá su propio corte con
   confirmación individual e identidad revalidada; tampoco incluye `chmod`/
   propietarios, creación de directorios ni enlaces.
5. **Apps y multimedia:** adaptadores, cierre sin pérdida, permisos macOS por destino.
   El **control de apps** no espera a esta puerta: se ejecuta como corte 1 de la puerta 7
   (ver abajo); aquí queda la parte de multimedia.
   **Corte multimedia (2026-11-01, protocolo v6):** `hefesto_media` con las ocho
   acciones de volumen, brillo y reproducción por teclas de sistema; tarjeta
   siempre, sin lectura de estado, sin subprocess y sin permisos nuevos. El
   detalle y la matriz en vivo viven en §8 y en `docs/implemented.md`.
6. **Sistema y terminal general (implementados 2026-11-02/03, protocolo v9):**
   `hefesto_system` con cuatro adaptadores cerrados (`os`, `disk`, `uptime`,
   `memory`) sobre binarios y argumentos fijos, sin shell, entorno limpio,
   timeout de 2 s, grupo de procesos propio con `SIGKILL` al vencer y salida
   acotada a 16 KiB. Sin tarjeta ni burbuja; el journal valida `{action}` y
   deja `unknown` una consulta en vuelo tras reinicio.
   El **terminal de consulta** (`hefesto_terminal`, protocolo v9) ejecuta argv
   directo sin shell: ruta absoluta dentro de `/usr/bin`, `/bin`, `/usr/sbin` o
   `/sbin` **o nombre permitido que el relay normaliza a esa ruta**, con el
   nombre en la lista blanca de 22 binarios de solo lectura
   (`date`, `echo`, `hostname`, `ps`, `pwd`, `sleep`, `test`, `df`, `true`,
   `false`, `uname`, `whoami`, `id`, `groups`, `uptime`, `sw_vers`, `vm_stat`,
   `cal`, `seq`, `bc`, `printf`, `yes`), ≤32 argumentos y ≤4096 bytes de
   comando; intérpretes, lectores/escritores de archivos, red, persistencia y
   binarios fuera de las raíces de sistema se rechazan antes de la tarjeta
   (relay y dispositivo). Corre con entorno limpio, `stdin` nulo, grupo propio,
   timeout de 10 s con `SIGKILL` del grupo y 24 KiB por tubería; **cada
   ejecución pide confirmación** con el comando exacto y no emite burbuja. El
   journal no guarda el comando (solo `commandBytes`/`commandSha256`) y deja
   `unknown` una ejecución en vuelo tras reinicio. Detalle en §8.
7. **Accesibilidad, control del Mac y capturas (puerta 7; cortes 1–4 —apps, teclado,
   ventanas y capturas— implementados 2026-11-01/03 con protocolos v4, v5, v7 y v9;
   matrices en vivo registradas en §8):**
   `hefesto.apps` (`open`/`close`/`list`) con las tres acciones como trivial por
   adaptador (`hefesto_apps`, `requiresConfirmation: False`, sin tarjeta), cierre **solo
   suave** (`terminate`, sin forzar ni descartar cambios), resolución híbrida
   NSWorkspace + escaneo cacheado de `Info.plist` y sin API privada ni subprocess; `list`
   cortado a ≤30 y sin burbuja.
   **Corte 2 — teclado (`hefesto_keyboard`, 2026-11-01, protocolo v5):**
   `hefesto.keyboard` con `action` `type`/`combo` (texto ≤4096 bytes sin controles;
   atajo de 1–3 modificadores + tecla cerrada, al menos uno), tarjeta **siempre** con el
   texto como superficie de consentimiento, posteo con `CGEvent` público desde la fuente
   HID solo a la app en primer plano (sin activarla ni elegir ventana o campo), rechazo
   con campo de entrada segura delante y permiso TCC de Accesibilidad pedido como mucho
   una vez por proceso; el texto tecleado no se persiste, no se registra ni emite
   burbuja (journal con `textBytes`/`textSha256`, en vuelo tras reinicio → `unknown`).
   **Corte 3 — ventanas (`hefesto_windows`, 2026-11-01, protocolo v7):**
   `hefesto.windows` con `list_windows`/`move_window`/`resize_window`/`focus_window`
   sobre `AXUIElement` público de ApplicationServices; resolución
   NSWorkspace → ventanas estándar → índice 1–99, título exacto o contenido, con
   error estable si hay varias coincidencias. `list` no abre tarjeta; los efectos
   abren **exactamente una**, sin burbuja. La posición se acota a la unión de
   pantallas conservando 200 pt de ancho y 40 pt de barra visibles; el tamaño, a
   100–10000. Traer al frente combina `AXFrontmost`, activación de AppKit,
   `AXRaise`, desminimizar y foco, y **verifica** que la app sea de verdad la de
   primer plano antes de informar éxito. Los títulos de ventana son datos del
   usuario: no se registran en el log del relay.
   **Pantallas (2026-12-06, aditivo sobre v9):** `hefesto.windows`
   `move_window` acepta `screen` (`main`/`secondary`/`retina`) para elegir la
   `NSScreen` destino, sola (centra conservando el tamaño) o con `place`; no se
   combina con `x`/`y`. La elección es pura y probada en
   `crates/atlas-mac/src/windows.rs` (`select_screen`), y el puente añade el
   nombre real de la pantalla a la respuesta. `hefesto_apps open` acepta
   `screen`/`place`: el relay abre la app y delega `move_window` en cuanto la
   ventana existe (hasta 6 intentos de 0,4 s, también ante errores AX
   transitorios); si no aparece, lo dice. La
   captura sigue siendo `target: screen` y no se ve afectada.
   **Corte 4 — capturas (`hefesto_capture`, 2026-11-03, protocolo v9):**
   `hefesto.capture` con `target: screen` captura con `/usr/sbin/screencapture`,
   guarda el PNG en `~/Documents/Atlas/capturas/` y reconoce el texto en local
   con Apple Vision (`Accurate`, `es-ES`/`en-US`); la imagen nunca sale del Mac
   y solo el texto vuelve al modelo. Exige el TCC de Grabación de pantalla
   (comprobado y solicitado como mucho una vez por proceso), tarjeta siempre con
   riesgo `external`, timeout de 10 s en captura y en OCR, y journal que deja
   `unknown` una captura en vuelo tras reinicio. Al modelo solo se le devuelve el
   nombre del archivo, nunca la ruta.

Cada entrega es local y comprobable antes de activar la siguiente. La base no es un
agente funcional ni un anuncio de que Hefesto ya controle el Mac.

### Aceptación mínima

- Certificado ausente/no autorizado, rol equivocado y HTTP: ningún acceso a Hefesto.
- Cambio de argumentos tras entrega o aprobación: rechazo.
- Entrega/resultado/submit duplicados: no repetir ejecución ni generar otra tarea.
- Lease caducado, app cerrada, instancia distinta: no aceptar encargos viejos.
- Reinicio tras efecto sin ACK: `unknown`, sin reejecución.
- Aborto: suspensión e invalidación, reactivar no recupera trabajo anterior.
- Datos sensibles: ninguna transmisión implícita al proveedor/Telegram ni log crudo.
- Regresión: comandos, calendario, chat e identidad estable siguen pasando pruebas.
- Sin procesos huérfanos ni servicios nuevos al cerrar la prueba.

## 7. Operación y entrega

La configuración TLS futura se provisiona fuera del repo; las pruebas usan datos
ficticios. No tocar `.env`, certificados, llaveros, permisos TCC, firewall, systemd ni
`authorized_keys` reales en esta ronda. Firmar siempre con identidad estable; no asumir
que cada build pierde TCC ni que notarizar conserva permisos. Verificarlo en su fase.

Credenciales del dispositivo: el entorno `ATLAS_HEFESTO_*` tiene prioridad; si
falta, el bundle lee `~/Library/Application Support/com.atlas.next/hefesto/`
(`ca.pem`, `device.pem`, `device-key.pem` con permisos 600, `device-id` y `url`
opcional). Así el agente arranca al abrir la app sin variables ni lanzadores
auxiliares; el webview nunca ve los ficheros. El journal se busca en orden: LAN
(`https://atlas-hub.local:8767`) y, si el fallo es de red, MagicDNS
(`https://atlas-hub.tail971f40.ts.net:8767`); `ATLAS_HEFESTO_URLS` (lista
separada por comas) o `ATLAS_HEFESTO_URL`/fichero `url` (un solo extremo)
mandan sobre esa lista. El cliente necesita que el certificado cubra cada
nombre usado; la validación del acceso fuera de casa y del SAN MagicDNS queda
pendiente con Tailscale activo. Un rechazo del servidor nunca se reintenta por
la otra vía.

`docs/implemented.md` mantiene implementaciones publicadas y sus commits exactos:
no añadir un commit ficticio para cambios todavía locales. Registrar aquí pruebas y
resultados y mantener `docs/implementation-plan.md` sincronizado. El deploy habitual
requiere commits; queda pendiente hasta autorización explícita de publicación.

## 8. Registro de ejecución

- 2026-10-27: revisados historial y árbol limpio; plan actualizado tras la revisión.
- Integración opcional del listener en el relay, con configuración completa obligatoria
  y cierre del hilo/socket/journal al terminar. Sin activación ni despliegue real.
- Regresión de frontend: `npm test` (31 pruebas) y `npm run build`, correctos.
  `npm run lint` mantiene tres fallos preexistentes del panel: `api.ts:149` (refs en
  render), `Cards.tsx:19,26` (exports para Fast Refresh). No se modifican esos archivos.
- Sintaxis de integración y pruebas Python comprobada con `py_compile`.
- `python3 -m unittest discover -s server -p 'test_hefesto*.py' -q`: 60 pruebas
  correctas (48 unitarias + 12 de integración). Incluyen mTLS efímero, roles, entradas
  estrictas, carreras de registro, idempotencia, relojes, aborto, reinicio, cierre de
  recursos, goteo lento y regresión de comandos.
- `cargo test -p atlas-mac`: 45 pruebas correctas, incluida la integración Rust–Python
  por mTLS con certificados temporales. Se comprueban eco Unicode, entrega/resultado
  duplicados, mutación, rechazo de roles/CA/huellas, aborto, reinicio y ausencia de replay.
  El proceso Python y sus certificados temporales se eliminan al finalizar la prueba.
- Corregida la discrepancia de generación inicial: cero solo sin instancia; ambos
  extremos rechazan enteros fuera del rango definido. Añadida limpieza ante interrupción
  de `Thread.start()`, además del cierre normal y por error dentro del contexto.
- `cargo test --workspace`: 56 pruebas correctas; las dos pruebas reales del panel
  permanecen ignoradas (no se consulta ni reinicia el servidor). `cargo check --workspace`,
  `cargo clippy -p atlas-mac --all-targets -- -D warnings`, `cargo fmt -p atlas-mac -- --check`
  y `git diff --check`, correctos. Cargo reutiliza dependencias existentes, sin cambiar versiones.
- Auditoría de procesos: sin Atlas/Hefesto/dev activos (0 MiB), puertos 5173/5174 libres.
  `launchctl list` conserva Hub Panel registrado sin PID; no se ha modificado ni detenido.
- No se cambia UI ni se enlaza la biblioteca a Tauri, por lo que no se reconstruye ni
  instala un bundle. Las pruebas reales de salida/crash/bloqueo de Atlas corresponden
  a la entrega 2; esta validación cubre protocolo, biblioteca y fixtures aislados.
- 2026-10-28, revisión final independiente con dos hallazgos MEDIUM corregidos:
  1. **Lease local tras ACK perdido (Rust):** el lease local se anclaba al ACK, pero el
     relay lo ancla al registro original y no renueva un ID vivo; perder el ACK y
     reintentar alargaba la vida que el Mac creía tener. Ahora el registro es en dos
     fases (`prepare_registration` fija el primer envío; `acknowledge_registration`
     valida contra él) y hay prueba de regresión: un reintento no permite ejecutar más
     allá de los 15 s del primer envío.
  2. **Trabajo lento antes de autenticar (Python):** el listener leía HTTP antes de
     comprobar la huella y no tenía plazo absoluto; un cliente lento podía ocupar las 32
     plazas sin haberse autenticado. Ahora la huella se autoriza al terminar el handshake
     y antes de cualquier byte HTTP (no listado ⇒ cierre sin respuesta, visto por el
     cliente como fallo de transporte), y un vigilante perezoso cierra la conexión a los
     5 s aunque gotee bytes; el vigilante se detiene y une en `server_close`.
  Pruebas nuevas: goteo lento cortado antes del timeout de inactividad, certificado no
  listado cerrado sin tocar el journal y reintento de registro sin extensión de lease.
  Revalidado: Python 60 (48 + 12), `cargo test -p atlas-mac` 45, `cargo test --workspace`
  56, clippy `-D warnings`, `cargo fmt -p atlas-mac -- --check` y `git diff --check`.
- Auditoría tras la revisión: sin procesos Atlas/Hefesto/Vite/Tauri ni pruebas Python
  vivos; puertos 5173/5174/8765 sin listener. `launchctl list` conserva Hub Panel
  registrado sin PID (no se ha tocado).
- 2026-10-28, prueba en vivo en loopback con el cableado real del relay: listener
  arrancado por `hefesto_listener` (sin Telegram/Groq ni `.env`), certificados efímeros
  y journal temporal, manejado con `curl` como cliente mTLS externo. 13 comprobaciones
  correctas: estado inicial, registro, resume, submit, next, result, submit repetido
  idempotente, abort y estado final; huella no listada (curl 56, sin respuesta HTTP),
  CA ajena (curl 60) y HTTP plano (curl 56, sin servicio). El arnés vive en `/tmp`, no
  en el repo; al terminar no quedan procesos, listeners ni temporales.
- 2026-10-28, publicación y despliegue de prueba (autorizados): commit `e22157f`
  subido a `origin/main` y relay desplegado con `./scripts/deploy-relay.sh`;
  `/v1/health` correcto (Telegram y Groq activos). PKI de prueba (CA, servidor y
  clientes `device`/`controller`, `peers.json`) generada fuera del repo en un
  directorio del usuario con permisos 700/600, y validada localmente contra un
  listener real con la consola `hefesto-echo` (eco, reutilización de instancia,
  Unicode y límite de 256 bytes).
- 2026-10-28, activación del listener en atlas-hub completada por el usuario con
  el bundle de `/tmp/hefesto-setup`: `.env` con las cinco variables, certificados
  en `/opt/atlas/hefesto` (700) y `ufw` limitado a la LAN. Verificado desde el
  Mac: `atlas-relay` activo (PID 5584, ~22 MB), listener en
  `192.168.100.26:8767`, `/v1/health` correcto, estado mTLS 200, envío con el
  certificado de dispositivo 403 `forbidden` (RBAC) y HTTP plano cortado antes
  de cualquier respuesta. El bundle de activación (con `server.key`) se eliminó
  del servidor.
- 2026-10-28, corregida la consola de prueba `hefesto-echo` (fuera del repo):
  `atlas-hub.local` anuncia primero un IPv6 link-local donde el relay no escucha
  y `urllib` gastaba el timeout de 10 s en cada petición, agotando la lease de
  15 s (`device_offline`). Ahora resuelve IPv4 conservando el nombre para SNI y
  verificación de certificado, y hace `heartbeat` justo después de registrar
  porque registrar un ID vivo no renueva la lease. Eco completo correcto dos
  veces seguidas (Unicode incluido, instancia reutilizada, generación estable) y
  `--status` mostrando la instancia viva.
- 2026-10-29, integración en la app (local, sin commit): módulo
  `crates/atlas-mac/src/runtime.rs` (latido 5 s, sondeo 1 s, reconexión 15 s,
  fases, snapshot camelCase y aborto local con reintento remoto) y cableado
  Tauri (`hefesto_status`/`hefesto_resume`/`hefesto_abort`, evento
  `hefesto-state-changed`, hilo único y credenciales solo por entorno
  `ATLAS_HEFESTO_CA/CERT/KEY/DEVICE_ID`; el webview nunca las ve). Badge
  violeta con Activar/Suspender y último eco. Pruebas: `cargo test -p
  atlas-mac` 53 (11 de runtime), `cargo test -p atlas-next` 1, `cargo check
  --workspace`, clippy sin avisos, `npm run build` y `npm test` 31.
- Prueba en vivo en dev con el relay real (el Mac se reinició entre medias y se
  relanzó `tauri dev`): la app registra `app-2810-1793228549937-1` (generación
  40, suspendida); el usuario pulsa Activar → generación 41; el eco
  `6275aef5…` se ejecuta en menos de 1 s (sin agotar el TTL de 15 s) y el
  usuario lo ve en el chip; el usuario pulsa Suspender → generación 42 con
  `suspended: true`. Ciclo completo confirmado.
- Borde de diseño registrado: un `resume` iniciado por el controlador no
  habilita la ejecución del dispositivo; el ejecutor solo adopta la activación
  si la app la inicia (ACK con la generación exacta siguiente) y rechaza una
  respuesta "sin cambios" (`crates/atlas-mac/tests/executor.rs`). En la prueba
  previa el eco quedó pendiente hasta caducar; no se relaja el contrato.
- Al cerrar: `tauri dev` parado por tarea/PID, puerto 5173 libre, sin procesos
  Atlas/Vite/Tauri ni agentes nuevos en `launchctl`. Siguen en `atlas-hub` el
  relay y el listener 8767; nada queda vivo en el Mac.
- Pendiente: atajo local, control desde Hub Panel, matriz completa de fallos y
  commit (requiere permiso explícito).
- 2026-10-29, aclarado el papel del interruptor tras preguntarlo el usuario:
  la detección por intención (entrega 3) decide *cuándo* Atlas delega; el
  interruptor decide *si este Mac acepta ejecutar*. Decisión del usuario para
  el arranque: **disponible por intención** (activo) salvo suspensión
  pendiente, en vez de exigir Activar en cada apertura. Implementado en la
  capa Tauri con una compuerta (`hefesto_gate`): un registro nuevo reactiva
  solo si no hay marcador; una suspensión desde `ready` (Hub Panel/Telegram)
  o local escribe `hefesto-suspended` en el directorio de datos de la app
  (`~/Library/Application Support/com.atlas.next/`) y exige Activar a mano,
  también tras reiniciar; Activar adjunta la reactivación y borra el
  marcador. Lectura conservadora: si el marcador no se puede consultar, se
  asume suspendido. Pruebas: 4/4 en `cargo test -p atlas-next`, clippy sin
  avisos; `cargo fmt --check` solo conserva el desorden de imports previo.
- 2026-10-29, prueba en vivo del nuevo arranque: tras lanzar dev sin marcador
  la app registró `app-4995-…` (gen 44), se auto-activó (gen 45) sin clic y
  ejecutó el eco `935386e3…`; un abort del controlador llevó a gen 46,
  `suspended: true` y marcador creado; al reiniciar registró `app-5427-…`
  (gen 48) y siguió suspendida durante 12 s (sin reactivarse sola); el
  usuario pulsó Activar (gen 49, marcador limpio). Un eco posterior quedó
  pendiente porque la app se cerró limpiamente durante la prueba (sin
  informes de fallo): al morir el proceso no hay sondeo y la invocación
  caduca a los 15 s, como está diseñado. Relanzada sin marcador, se
  auto-activó (gen 52) y ejecutó `596ddef4…`; el usuario pulsó Suspender
  (gen 53) y el marcador quedó escrito. Al cerrar: `tauri dev` parado por
  tarea/PID, 5173 libre, sin procesos ni agentes Atlas en el Mac; el
  marcador de suspensión queda a propósito como último estado intencionado.
- 2026-10-29, entrega 3 (delegación por intención) implementada y desplegada:
  operación `outcome` de lectura (rol controller), el listener entrega el
  journal y deriva el dispositivo, herramienta `hefesto_echo` con catálogo
  dinámico, continuador persistente con cancelación, hilo de seguimiento con
  recuperación tras reinicio, contratos `agent`/`taskId` (Rust y TS) y
  etiqueta violeta HEFESTO. Commits `10f3ae1`…`616e16d` (baseline `855e035`,
  valla de docs `313ac0e`). Pruebas: `python3 -m unittest discover -s server
  -p 'test_hefesto*.py' -q` 87, `npm test` 37, `npm run build` y
  `cargo check --workspace`.
- 2026-10-29, prueba en vivo con el relay real desplegado: delegación local
  con continuador violeta, delegación por Telegram con seguimiento
  «Hefesto: …» al chat de origen, cancelación a mitad de turno y suspensión
  con encargo en vuelo («El encargo a Hefesto se canceló.»), y reinicio del
  relay con encargo en vuelo (recuperación → «estado desconocido»). El
  tracker arranca con `device=mac-one` y el listener escucha en 8767.
- 2026-10-29, dos defectos encontrados en la prueba en vivo y corregidos:
  1) la cancelación a mitad de turno no cortaba la ejecución de herramientas
  (el único control estaba en `_complete`); ahora `_handle_tool_call` y
  `_delegate_echo` revalidan la cancelación (`0f7877b`). 2) el botón de
  cancelar quedaba deshabilitado durante una petición en curso (InputBar
  deshabilitaba input y botón justo cuando debían cancelar); corregido con
  test de regresión (`b43a68d`). Bundle de Atlas reconstruido con Apple
  Development, firma profunda válida, instalado en `/Applications/Atlas.app`.
- 2026-10-30, cierre de la entrega 2 (tres frentes) implementado y desplegado:
  1. **Atajo local** `cmd+shift+a` para alternar la ventana de chat: extraída
     la lógica a una función pura `next_visibility(visible, focused)` en
     `src-tauri/src/lib.rs` con su test (4 combinaciones); oculta solo si la
     ventana está visible y con foco, y si no la muestra, la desminimiza y le
     da foco (`0166925`).
  2. **Control de suspensión desde Hub Panel:** el relay expone
     `GET /v1/hefesto/status` (estado `{configured, deviceId, suspended,
     generation}`) y `POST /v1/hefesto/suspend` (kill switch: lee la
     generación, envía `control abort`, reintenta una vez ante
     `stale_generation`); ambos detrás de `_lan_only()`. El panel añade la
     tarjeta Hefesto (badge con `deviceId`, cadena Consultando/Sin
     configurar/Suspendido/Activo y botón Suspender de un clic, activo solo
     con `configured && !suspended`) que sondea cada 2 s (`cc36b8b` +
     `e9f1895`, build del panel `cc92ca1`).
  3. **Matriz de fallos en vivo** (con el usuario, TODO verde): salida normal
     sin huérfanos; crash (`kill -9`) con relanzamiento limpio, reconexión y
     suspensión persistida; pérdida de red (reinicio del relay) con reconexión
     del dispositivo; suspensión remota desde el panel (marcador escrito,
     gen 123→124) y local desde la app (gen→128); reinicio con encargo en
     vuelo (tracker recupera `delegations=1`, continuación `state=unknown` sin
     reejecución). Atajo verificado en vivo.
  Commits de la entrega: spec `1ade92e`, plan `724ba0f`, relay `cc36b8b`,
  panel `e9f1895`, atajo `0166925`, build `cc92ca1`. Pruebas: Python 93
  (88 + 5 nuevas de control remoto), panel `npm run build` y
  `cargo test -p atlas-next` (atajo). Desplegado con `./scripts/deploy-relay.sh`
  (`/v1/health` OK) y bundle de Atlas reconstruido con Apple Development
  (firma profunda válida), instalado en `/Applications/Atlas.app`.
- Auditoría al cerrar la entrega 2: solo queda abierta la app del usuario
  (`/Applications/Atlas.app`, PID 83026, ~40 MB); sin procesos
  Hefesto/Vite/Tauri ni pruebas Python, puertos 5173/5174/8765 libres y
  `launchctl` sin agentes nuevos (Hub Panel registrado sin PID). El marcador
  de suspensión queda como último estado intencionado del usuario.
- 2026-10-30, lectura segura de archivos (puerta 4, corte 1), implementada,
  desplegada y probada en vivo con el usuario:
  1. **Protocolo v2**: `protocolVersion` en 2, `toolId` admitidos
     `hefesto.echo`/`hefesto.list_dir`/`hefesto.read_file`, `arguments` por
     herramienta (`{text}` ≤256 B; `{path}` absoluta ≤1024 B, sin NUL) y
     `output: {text}` ≤64 KiB (cuerpo máximo 128 KiB en transporte).
  2. **Dispositivo**: `atlas-mac::tools` con `Roots` (Documents, Desktop,
     Downloads, Pictures, Music, Movies; canónica y contención por
     componentes, un enlace que sale se rechaza), `list_dir` (≤100 entradas,
     ordenadas) y `read_file` (≤16 KiB, tamaño en el mensaje, NUL/UTF-8
     inválido → «binario/no legible»); el despachador del ejecutor enruta por
     `toolId` sin cambiar el eco.
  3. **Relay**: catálogo con `hefesto_list_dir`/`hefesto_read_file`
     (`requiresConfirmation: True`), tarjeta «Leer … — el contenido saldrá del
     Mac hacia el modelo», espera síncrona de `outcome` (0,5 s, 15 s) y el
     resultado vuelve al LLM en el mismo turno; la respuesta la redacta
     Atlas (las lecturas no generan mensaje «Hefesto:» aparte).
  4. **Registro IPv4**: el cliente Rust del dispositivo resuelve el nombre y
     ordena IPv4 primero (`resolve_to_addrs`); el link-local IPv6 de mDNS
     agotaba el timeout y el dispositivo no llegaba a registrarse. La
     resolución reintenta hasta tres veces y TLS/resolución se construyen en
     el hilo de Hefesto, fuera del arranque de la ventana (`e0eb90c`).
  5. **Prueba en vivo**: tarjeta mostrada, respuesta con `LUNA-42` leída de
     `~/Documents/atlas-prueba-lectura.txt`, y `/etc/hosts` rechazado por
     estar fuera de las raíces (sin confirmación).
  Commits: spec `3a4fd1a`, plan `f8ce127`, herramientas `1dd3914`, journal v2
  `6932ef7`, despachador `6658691`, relay `6d315ed`, docs `94e5ca1`, fix IPv4
  `295da62`. Pruebas: Python 147, `cargo test --workspace`, clippy
  `-D warnings` y `cargo fmt --check`; relay desplegado (`/v1/health` OK) y
  bundle Apple Development con firma profunda válida instalado.
- 2026-10-30, escritura segura de archivos (puerta 4, corte 2), implementada y
  documentada (la prueba en vivo queda para Task 7):
  1. **Protocolo v3**: `protocolVersion: 3`, `toolId` admitidos
     `hefesto.write_file` (`{path, content, expectedHash|null}`),
     `hefesto.rename` (`{from, to}`) y la interna `hefesto.file_info`
     (`{path}` → `{exists, size, sha256}` o `{text}`); eco y lectura mantienen
     sus shapes. Contenido ≤16 384 B UTF-8 sin NUL, rutas ≤1024 B absolutas,
     cuerpo ≤128 KiB y `output.text` ≤64 KiB.
  2. **Dispositivo**: creación exclusiva con temporal + `fsync` + `hard_link`
     (sin truncar), sobrescritura con sha256 actual comparado con
     `expectedHash` + temporal + `rename` atómico conservando el modo, y
     movimiento con `hard_link` + borrado del origen, sin pisar y solo en el
     mismo volumen. El plan hashea existentes hasta 64 MiB.
  3. **Journal**: el contenido no se persiste; la fila sqlite guarda
     `contentBytes`/`contentSha256` y el texto vive en memoria. `outcome`
     devuelve `output` tipado y una escritura sin entregar tras reiniciar
     queda `unknown`.
  4. **Relay**: catálogo con `hefesto_write_file` (`mode`) y
     `hefesto_rename`, `planConfirmation` y una sola tarjeta con
     `Crear`/`Sobrescribir`/`Mover`; `file_info` es interna, no se expone y
     no abre tarjeta. Los errores estables y los resúmenes
     `Escrito …`/`Movido …` vuelven al modelo en el mismo turno.
  5. **Chat**: las órbitas de fase etiquetan también `hefesto_write_file`
     («Escribiendo archivo») y `hefesto_rename` («Moviendo archivo»).
  Commits: `cf1f3ab` (protocolo v3), `00bac6e` (herramientas del
  dispositivo), `99dc59a` (renombrado sin pisar y modo conservado), `dfa5ad2`
  (journal v3), `53ef4d1` (despacho), `446c7ad` (relay: plan y confirmación),
  `e9cbd30` (file_info normalizado y tarjeta única) y `fb42e65` (órbitas del
  chat). Pruebas: `cargo test --workspace` (91 correctas, 2 ignoradas),
  `cargo clippy -p atlas-mac --all-targets -- -D warnings`,
  `cargo fmt -p atlas-mac -- --check`,
  `python3 -m unittest discover -p "test_*.py"` 205 OK,
  `python3 -m py_compile`, `npm test` 52 y `npm run build`. Prueba en vivo
  pendiente de Task 7: crear, sobrescribir con el hash de la tarjeta, hash
  obsoleto, mover y ruta fuera de raíces, seguida de despliegue del relay y
  verificación del bundle.
- 2026-10-30, prueba en vivo de la escritura (Task 7) con el relay desplegado:
  crear (10 B) y sobrescribir (6 B) correctos, hash obsoleto rechazado sin pisar
  («el archivo cambió desde la confirmación»; el modelo lo reportó mal como
  éxito, hallazgo de prompt pendiente), mover (17 B) correcto, `/etc` fuera de
  raíces sin tarjeta y sin archivo, y journal sin contenido (solo
  `contentBytes`/`contentSha256`). Bundle Apple Development instalado.
- 2026-10-30, visibilidad de Hefesto en la escritura (petición del usuario):
  tras cada escritura o movimiento con éxito, el relay publica un mensaje
  `agent: hefesto` («Escrito …»/«Movido …») que la app dibuja como burbuja
  violeta HEFESTO, y la tarjeta de confirmación se etiqueta HEFESTO para las
  herramientas `hefesto_*` (antes ATLAS). Reutiliza el contrato `agent`/`taskId`
  existente; sin cambios de protocolo. Pruebas: Python 209, frontend 54,
  `cargo test --workspace`, clippy y fmt.
- 2026-11-01, control de apps (puerta 7, corte 1), implementado, desplegado y
  probado en vivo:
  1. **Protocolo v4**: `protocolVersion` sube de 3 a 4 en `wire.rs` (que ya solo
     acepta 4), en el journal y en los submits del relay, con sus fixtures.
     `crates/atlas-core` y `src/types/contracts.ts` no declaran versión, así que
     el tercer espejo es el documental (`docs/contracts.md`).
  2. **Dispositivo**: `crates/atlas-mac/src/apps.rs` concentra la lógica pura —
     resolver `name` (exacto, insensible a mayúsculas y variantes de acentos) o
     `bundleId` directo, construir la lista con las en-ejecución primero y las
     coincidencias de `query`, cortada a 30— detrás del trait `AppBridge`
     (`installed`/`running`/`open`/`terminate`). `handle_apps` devuelve `Result`
     y propaga los errores de texto sin `unwrap`.
  3. **Puente real**: `src-tauri/src/hefesto_apps.rs` (`WorkspaceApps`) usa
     `NSWorkspace.runningApplications` y un escaneo **cacheado** de `Info.plist`
     en `/Applications`, `/System/Applications` y `~/Applications`, y reenvía al
     hilo principal la apertura del bundle (`NSWorkspace.openURL`, API pública
     equivalente a `openApplicationAtURL`) y `terminate`, con
     `run_on_main_thread` + canal y timeout en todas las rutas. La espera del
     cierre vive en el hilo llamante con sondas cortas, para que el runloop siga
     girando. `atlas-mac` no conoce el `AppHandle`. Sin API privada
     (`_LSCopyAllApplicationURLs`, `LSApplicationWorkspace`) y sin lista de
     binarios.
  4. **Journal v4**: `hefesto.apps` es operación sin contenido persistido (solo
     toolId, estado e ids, como `file_info`); el conjunto de argumentos se
     restringe a `action|name|bundleId|query` **antes** de guardar, así `content`
     no puede colarse, y una invocación en vuelo tras reinicio queda `unknown`
     sin reejecutar.
  5. **Relay**: **una sola** herramienta `hefesto_apps` con
     `requiresConfirmation: False` (nunca abre tarjeta), validación antes de
     delegar (`action` fuera de vocabulario, o `open`/`close` sin `name` ni
     `bundleId` → no se submit), revalidación de la cancelación y burbuja violeta
     `agent: hefesto` solo en el éxito de `open`/`close`; `list` vuelve al modelo
     sin burbuja.
  6. **Chat**: `HEFESTO_PHASES` añade la clave `hefesto_apps` → órbita violeta
     «Hefesto · Gestiona apps».
  - **Revisión final de rama (corregido antes de cerrar):** cerrar una app
    instalada pero **no abierta** devolvía «Cerrada «X»» y publicaba burbuja,
    afirmando un cierre que no ocurrió. Ahora el puente distingue el caso con
    `CloseOutcome::NotRunning` y el texto es `«X» no está abierta`, sin burbuja;
    con test unitario. `docs/contracts.md` recoge las tres salidas del cierre
    (`Cerrada`, `no está abierta`, `sigue abierta … no la fuerzo`). También se
    corrigió en el registro que la apertura usa `NSWorkspace.openURL` (pública,
    equivalente a `openApplicationAtURL`), no esta última.
  Commits: spec+plan `c17d993`, protocolo `77e1a62`, módulo apps `bb27b15` y su
  fix sin unwrap `4ac2d02`, despacho `23f0277`, puente NSWorkspace `7df0bf7`,
  journal `f731e67` y su restricción de claves `cab6dc7`, relay `a65f897`,
  docs y órbita `bd71711` + `355fa2a`, registro `94cd2e0` y el fix de la
  revisión final `fix(hefesto): cerrar una app no abierta no afirma cierre`.
  Pruebas: `cargo test --workspace` 107
  correctas (2 ignoradas del panel), `cargo clippy --workspace --all-targets --
  -D warnings` limpio, `python3 -m unittest discover` 271 OK, `npm test` 55 y
  `npm run build`. Deuda **preexistente** que este corte no toca: `cargo fmt
  --all -- --check` sigue fallando en `crates/atlas-core` y `npm run lint`
  conserva los tres avisos de `apps/panel` (limpiada después en
  `chore(panel): formato y lint limpios`, sin cambios de comportamiento).
  Desplegado con
  `./scripts/deploy-relay.sh` (push `8273df7..355fa2a`, `atlas-relay` activo y
  `/v1/health` OK) y bundle con identidad Apple Development instalado en
  `/Applications/Atlas.app` con firma profunda válida (el paso del DMG vuelve a
  fallar tras firmar el `.app`, como en builds anteriores).
- 2026-11-01, matriz en vivo del control de apps (relay v4 + bundle nuevo,
  disparada por HTTP sin tocar la UI):
  1. «Lista las apps en ejecución» → `executing` con `message: hefesto_apps`
     (dispara la órbita violeta), sin tarjeta, y el modelo devuelve Finder, Qoder,
     Safari y Atlas en ejecución con el resto como disponibles; **sin** burbuja.
  2. «Abre TextEdit» → sin tarjeta, burbuja `agent: hefesto` «Abierta «TextEdit»»
     y proceso real verificado (`TextEdit` PID 65748).
  3. «Cierra TextEdit sin forzar» → burbuja «Cerrada «TextEdit»» y el proceso
     desaparece (cierre suave, sin `forceTerminate`).
  4. «Abre NoExiste-QA-9999» → sin burbuja y sin abrir nada; el texto estable del
     dispositivo («no encuentro …») llega al modelo, que lo reporta.
  5. «Cierra Mail» con Mail **no** abierta → ««Mail» no está abierta», sin burbuja
     (antes de la corrección afirmaba «Cerrada «Mail»»); y la regresión «abre y
     cierra TextEdit» vuelve a dar «Abierta …» y «Cerrada …» con sus burbujas y
     los procesos creados y eliminados de verdad.
  Auditoría de procesos al terminar: solo vivo `Atlas.app` (PID 65581, ~75 MB,
  lanzado con las variables del dispositivo para la prueba); sin TextEdit, sin
  procesos Hefesto/Vite/Tauri ni descendientes huérfanos y sin RAM añadida.
- 2026-11-01, teclado sintético (puerta 7, corte 2), implementado, desplegado y
  probado en vivo:
  1. **Protocolo v5**: `protocolVersion` sube de 4 a 5 en `wire.rs`, el journal y
     los submits del relay, con sus fixtures. `crates/atlas-core` y
     `src/types/contracts.ts` siguen sin declarar versión; el tercer espejo es
     `docs/contracts.md`.
  2. **Dispositivo**: `crates/atlas-mac/src/keyboard.rs` con la gramática cerrada
     del atajo (`cmd|shift|alt|ctrl` + una tecla de `a-z`, `0-9`, `space`,
     `return`, `tab`, `esc`, flechas, `delete`; 1–3 modificadores, al menos uno,
     keycodes ANSI), la validación del texto (no vacío, ≤4096 B, sin controles)
     y los textos estables, detrás del trait
     `KeyboardBridge` (`can_post`, `secure_input`, `frontmost_app`, `type_text`,
     `press`).
  3. **Puente real**: `src-tauri/src/hefesto_keyboard.rs` (`CgKeyboard`) escribe
     con eventos **Unicode** de CGEvent (keycode 0, trozos de ≤20 unidades
     UTF-16, down+up, `CGEventTapLocation::HID`) y pulsa atajos con flags; todo
     va al hilo principal con `run_on_main_thread` + canal y timeout. Comprueba
     `CGPreflightPostEventAccess` y pide el permiso con
     `CGRequestPostEventAccess` **una vez por arranque**; `IsSecureEventInputEnabled`
     (Carbon paraguas, subframework HIToolbox) bloquea el tecleo con el texto
     `hay un campo con entrada segura en primer plano; no tecleo ahí`.
  4. **Journal v5**: `hefesto.keyboard` es efecto con contenido; el texto **no se
     persiste** (solo `textBytes`/`textSha256` y el cuerpo en memoria), el
     conjunto de claves se restringe a `action|text|combo` y una invocación en
     vuelo tras reinicio queda `unknown` sin reejecutar.
  5. **Relay**: una sola herramienta `hefesto_keyboard`
     (`requiresConfirmation: True` + `planConfirmation: True`, una tarjeta por
     llamada y ninguna si la entrada es inválida), validación previa, tarjeta
     `Escribir «…» (recortado a 120 caracteres) en la app en primer plano` /
     `Pulsar cmd+s en la app en primer plano` con riesgo `write`, y **sin burbuja**
     (el texto no se replica a Telegram). El log nunca contiene el texto: los
     args del teclado se redactan y `ask_confirmation` registra `summary_len` en
     vez del resumen.
  6. **Chat**: `HEFESTO_PHASES` añade `hefesto_keyboard` → órbita violeta
     «Hefesto · Tecleando».
  Commits: plan `2ef02eb`, protocolo `4b27fa4`, módulo teclado `02bee11`,
  despacho `adb6234`, puente CGEvent `971b03b`, journal `8b7d443`, relay
  `86d4d24` y su fix de logs `1895fb2`, docs y órbita `fea849f` + `0e13266`,
  precisión del permiso en el spec `24ae479`. Pruebas: `cargo test --workspace`
  126 correctas (2 ignoradas del panel), `cargo clippy --workspace --all-targets
  -- -D warnings` limpio, `cargo fmt --all -- --check` limpio, Python 326 OK,
  `npm test` 56, `npm run build` y `npm run lint` limpios. Desplegado con
  `./scripts/deploy-relay.sh` (push de los 11 commits del corte, `atlas-relay`
  activo y `/v1/health` OK) y bundle Apple Development instalado en
  `/Applications/Atlas.app` con firma profunda válida (el paso del DMG vuelve a
  fallar tras firmar el `.app`, como en builds anteriores).
- 2026-11-01, matriz en vivo del teclado (relay v5 + bundle nuevo, disparada por
  HTTP sin tocar la UI):
  1. «Escribe exactamente esto en la ventana activa: PRUEBA-TECLADO-42» → tarjeta
     `Escribir «PRUEBA-TECLADO-42» en la app en primer plano`, aprobada, y el texto
     aparece en un documento de TextEdit **abierto desde fichero**: el autoguardado
     dejó `PRUEBA-TECLADO-42` en `/tmp/hefesto-kbd.txt`, verificado en disco (sin
     duplicados por el par down/up). El primer intento con ventanas sin título
     pareció no escribir: había varias ventanas abiertas y el texto fue a otra; la
     prueba controlada con fichero demuestra el tecleo.
  2. «Escribe … EXTRA» + «Pulsa cmd+s» → el fichero pasó a
     `PRUEBA-TECLADO-42EXTRA`: el atajo se aplicó y TextEdit guardó.
  3. Diálogo `display dialog … with hidden answer` en primer plano → el
     dispositivo devolvió `hay un campo con entrada segura en primer plano; no
     tecleo ahí`, sin postear ninguna tecla; el diálogo quedó vacío y se cerró
     matando su PID propio.
  4. En todas las llamadas el log del relay muestra `args=` vacío (sin texto), la
     tarjeta lleva el texto recortado y **no** se publica burbuja `agent: hefesto`.
  5. El permiso de Accesibilidad ya estaba concedido a `Atlas.app`, así que no
     apareció el diálogo de TCC; sin permiso la ruta devuelve el error estable y no
     teclea (cubierto por los tests del puente y del dispositivo).
  Auditoría al terminar: vivos `Atlas.app` (PID 95909, ~69 MB) y `TextEdit`
  (PID 95930, ~54 MB) con el documento de prueba abierto; sin `osascript`, sin
  procesos Vite/Tauri y sin huérfanos nuevos. El fichero de prueba
  `/tmp/hefesto-kbd.txt` se deja para inspección del usuario.
- 2026-11-01, multimedia (puerta 5), implementado, desplegado y probado en vivo:
  1. **Protocolo v6**: `protocolVersion` sube de 5 a 6 en `wire.rs`, el journal y
     los submits del relay, con todos sus fixtures; ambos extremos rechazan 5.
  2. **Dispositivo**: `crates/atlas-mac/src/media.rs` con el mapa cerrado
     `MediaAction → NX_KEYTYPE_*` (0/1/2/3/7/16/17/18), la validación de `count`
     (1–10 solo para volumen y brillo, por defecto 1; presencia en el resto es
     error), los textos estables y `handle_media` (validar → entrada segura →
     permiso → pulsar), detrás del trait `KeyboardBridge`, al que se añade
     `press_system`. No lee estado: los resúmenes confirman la pulsación, no un
     valor (`Subido 2 pasos de volumen`, `Pulsada la tecla de silencio`, …).
  3. **Puente real**: `src-tauri/src/hefesto_keyboard.rs` postea eventos
     **system-defined** de AppKit (`NSEventType::SystemDefined`, subtipo 8,
     `NX_KEYDOWN`/`NX_KEYUP` en `data1`, flag de función) al tap HID desde el
     hilo principal, `count` veces y sin dormir; reutiliza el permiso de
     Accesibilidad y las comprobaciones de entrada segura del teclado, sin
     subprocess ni API privada.
  4. **Journal v6**: `hefesto.media` es efecto **sin contenido**: claves cerradas
     `action|count`, `bad_action`/`bad_count` antes de crear fila, sin
     `_contents` ni redacción (nada que ocultar) y `unknown` sin reentrega si el
     dispositivo reinicia con la pulsación en vuelo.
  5. **Relay**: una sola herramienta `hefesto_media`
     (`requiresConfirmation: True` + `planConfirmation: True`), validación antes
     de la tarjeta, normalización de `count` (siempre presente en volumen/brillo,
     ausente en el resto), tarjeta con resumen «Subir el volumen 2 pasos» /
     «Silenciar o reactivar el sonido» / «Pausar» y riesgo `write`, y **sin
     burbuja** `agent: hefesto`.
  6. **Chat**: `HEFESTO_PHASES` añade `hefesto_media` → órbita violeta
     «Hefesto · Multimedia».
  Commits: spec `1424ec2`, plan `0d67bd6`, protocolo `760fe2e`, media pura y
  puente `4404e02`, despacho `47e00de`, journal `dd63828`, relay `d2537a7`,
  órbita/contratos/plan `6266fad` y este registro. Pruebas: `cargo test
  --workspace` 139 correctas (2 ignoradas del panel), clippy
  `--workspace --all-targets -- -D warnings` limpio, `cargo fmt --check` limpio,
  Python 380 OK, frontend 57, `npm run build` y `npm run lint` limpios.
  Desplegado con `./scripts/deploy-relay.sh` (commits del corte, `atlas-relay`
  activo y `/v1/health` OK) y bundle Apple Development con firma profunda válida
  instalado en `/Applications/Atlas.app` (el paso del DMG vuelve a fallar tras
  firmar el `.app`).
- 2026-11-01, matriz en vivo de multimedia (relay v6 + bundle nuevo, disparada
  por HTTP sin tocar la UI):
  1. «Sube el volumen dos pasos» → tarjeta «Subir el volumen 2 pasos» (riesgo
     `write`), aprobada; el dispositivo devolvió «Subido 2 pasos de volumen» y el
     Mac pasó de volumen 0 y silenciado a volumen 12 sin silencio (leído con
     `osascript`): las dos pulsaciones de tecla de sistema llegaron de verdad.
     Sin burbuja `agent: hefesto`; el log del relay muestra
     `args={"action":"volume_up","count":2}` (sin contenido que ocultar).
  2. La segunda llamada («Baja el volumen un paso») devolvió
     `hay un campo con entrada segura en primer plano; no pulso teclas del
     sistema` y el volumen siguió en 12: la pantalla estaba **bloqueada** y
     `loginwindow` (PID 435) sostenía la entrada segura, así que el guard actuó
     correctamente y no se posteó nada. La misma llamada, minutos antes, había
     quedado `device_offline` tras dos minutos sin latido con la pantalla
     bloqueada (macOS suspendió los timers del proceso): el dispositivo se
     re-registró solo al volver la actividad, sin reejecutar nada.
  3. Matriz de validación del journal por mTLS con el certificado `controller`:
     `count` 0, 11, `"2"` y `true` → `bad_count`; `count` en `mute` →
     `bad_count`; `action` «explode» → `bad_action`; claves `content`/`text` →
     `bad_argument`; `count` 10 → aceptado (rechazado después por dispositivo
     offline). Cero filas creadas por las inválidas y ninguna tarjeta.
  4. Pendiente de repetir con la pantalla desbloqueada: bajar volumen, silenciar,
     brillo y play/pausa (el guard de entrada segura los rechaza, con razón,
     mientras `loginwindow` tiene el foco). La tarjeta, la validación, el texto
     del dispositivo, la ausencia de burbuja y el camino real de teclas de
     volumen quedaron verificados.
  Auditoría al terminar: vivo `Atlas.app` (PID 13012, ~52 MB) lanzado con las
  variables del dispositivo; sin Vite, sin relay local, sin `osascript` ni
  procesos huérfanos; el driver de prueba vive en `/tmp/hefesto_live.py`.
- 2026-11-02, continuación de la matriz en vivo de multimedia con la pantalla
  desbloqueada (mismo relay v6 y bundle v7): «Baja el volumen un paso» devolvió
  «Bajado 1 paso de volumen» y el volumen pasó de 12 a 0; «Silencia el sonido»
  dos veces devolvió «Pulsada la tecla de silencio» y el estado alternó
  `true → false → true`; «Sube/Baja el brillo» devolvió «Subido/Bajado 1 paso de
  brillo» y el cambio se vio en pantalla; «Pausa o reanuda la música» con Music
  abierto pasó de detenido a reproduciendo y luego a pausa, y Music se cerró
  después. Todas las llamadas abrieron su tarjeta, no emitieron burbuja y el
  dispositivo devolvió el texto estable; la matriz de validación por mTLS ya
  quedó registrada en el bloque anterior.
- 2026-11-01/02, ventanas (puerta 7, corte 3), implementado, desplegado y probado
  en vivo:
  1. **Protocolo v7**: `protocolVersion` sube de 6 a 7 en `wire.rs`, el journal y
     los submits del relay, con fixtures; ambos extremos rechazan 6.
  2. **Dispositivo**: `crates/atlas-mac/src/windows.rs` con el módulo puro
     (resolución por índice 1–99, título exacto/contiene/ambiguo, validación de
     posición −20000…20000 y tamaño 100–10000, textos estables y
     `handle_windows` detrás del trait `WindowBridge`), el brazo de despacho en
     el ejecutor y la inyección del puente en el runtime.
  3. **Puente real**: `src-tauri/src/hefesto_windows.rs` usa ApplicationServices
     (`AXUIElementCreateApplication`, `AXCopyAttributeValue`, `AXSetAttributeValue`,
     `AXPerformAction`, `AXValueCreate/GetValue`, `AXIsProcessTrusted`), con
     timeout de mensajes de 2 s por app y por ventana, viaje al hilo principal y
     espera fuera con timeout de 5 s; la pantalla primaria (`NSScreen::screens[0]`)
     fija el eje AX y la posición se acota a la unión de pantallas. El foco se
     arregló tras la prueba en vivo (`f31a76a`): `AXFrontmost` + activación de
     AppKit y comprobación real con `frontmostApplication` durante ~600 ms fuera
     del hilo principal; si la app no queda al frente, el texto es
     `no se pudo traer la ventana: la app no aceptó el foco`, nunca un éxito falso.
  4. **Journal v7**: `hefesto.windows` con claves cerradas por acción,
     `bad_action`/`bad_argument` antes de crear fila, `output` de listado
     `{windows:[…]}` validado (≤30, tipos estrictos) y `unknown` sin reentrega si
     el dispositivo reinicia con una operación en vuelo.
  5. **Relay**: `hefesto_windows` con `requiresConfirmation: True` y
     `planConfirmation: True`; `list` sin tarjeta y cada efecto válido con
     exactamente una tarjeta y sin burbuja. Los títulos son datos del usuario:
     los argumentos no se escriben en el log y el resultado se registra solo por
     longitud; una `action` no-string se rechaza sin `TypeError`.
  6. **Chat**: `HEFESTO_PHASES` añade `hefesto_windows` → órbita violeta
     «Hefesto · Ventanas».
  7. **En vivo**: `list` de TextEdit devolvió «Sin título» en 141,64 586×488;
     mover a 100,150 y redimensionar a 900×700 se verificaron con los bounds
     reales de AppleScript (100,150,1000,850); «Trae al frente la ventana de
     TextEdit» desde Safari dejó TextEdit como `frontmost` real (el primer
     intento, antes del arreglo, devolvía éxito con Safari aún al frente); con
     dos ventanas de Finder tituladas «adria» la operación se rechazó por
     ambigüedad sin mover nada; `list` no abrió tarjeta y los efectos no
     emitieron burbuja. Matriz por mTLS con el certificado `controller`:
     `action` «explode» → `bad_action`; clave extra, `app` no-string, `index` 0,
     `x` 20001, `width` 99, `title` no-string y clave desconocida →
     `bad_argument`. Cero filas creadas por las inválidas.
  Commits: spec y plan `85c5b14`; protocolo `41ec0f2`, wire y módulo `b254fa8`,
  despacho `7afc569`, puente AX `24b4447` y `106a9ec`, journal `1c67051`, relay
  `0dec531` y `ec0f5c3`, foco `f31a76a`.
  Pruebas: `cargo test --workspace` 162 correctas (2 ignoradas), clippy
  `--workspace --all-targets -- -D warnings` y `cargo fmt --check` limpios,
  Python 444, frontend 58, `npm run build` y `npm run lint` limpios. Relay v7
  desplegado y `/v1/health` OK; bundle Apple Development con firma profunda válida
  instalado en `/Applications/Atlas.app` (el DMG vuelve a fallar tras firmar).
  Auditoría al terminar: `Atlas.app`, TextEdit, Safari y las dos ventanas de
  Finder de prueba cerrados; sin procesos de prueba ni huérfanos.
- 2026-11-03, terminal de consulta (puerta 6, corte 1), implementado, desplegado y
  probado en vivo:
  1. **Protocolo v8**: `protocolVersion` sube de 7 a 8 en `wire.rs`, el journal y
     los submits del relay, con fixtures; ambos extremos rechazan 7.
  2. **Dispositivo**: `crates/atlas-mac/src/system.rs` con el enum cerrado
     `SystemAction` (`os`, `disk`, `uptime`, `memory`), el trait `SystemBridge`,
     el encabezado de cada consulta y `handle_system`; el ejecutor y el runtime
     inyectan el puente y devuelven un texto estable si falta.
  3. **Puente real**: `src-tauri/src/hefesto_system.rs` ejecuta binarios fijos
     (`/usr/bin/sw_vers`, `/bin/df -kH /`, `/usr/bin/uptime`, `/usr/bin/vm_stat`)
     sin shell, con `env_clear` + `LANG/LC_ALL=C`, stdin nulo, stderr descartado,
     directorio `/`, grupo de procesos propio, timeout de 2 s y `SIGKILL` al
     grupo si vence; el lector corta a 16 KiB y mata el grupo si hay más. No usa
     permisos TCC nuevos ni API privada.
  4. **Journal v8**: `hefesto.system` con `{action}` cerrado, `bad_action`/
     `bad_argument` antes de crear fila y `unknown` sin reentrega si el
     dispositivo reinicia con una consulta en vuelo.
  5. **Relay**: `hefesto_system` con `requiresConfirmation: False`, validación de
     la acción y de claves extra antes de delegar, retorno síncrono del texto,
     sin tarjeta y sin burbuja; el log registra la acción y el resultado solo por
     longitud.
  6. **Chat**: `HEFESTO_PHASES` añade `hefesto_system` → órbita violeta
     «Hefesto · Sistema».
  7. **En vivo**: «¿Qué versión de macOS tengo?» devolvió «macOS 27.0.1», que
     coincide con `sw_vers` (27.0.1, build 26A434); «¿Cuánto espacio libre queda
     en el disco?» devolvió 42 GB, que coincide con `df -kH /`; ninguna abrió
     tarjeta ni emitió burbuja, y no quedaron procesos de consulta vivos.
  Commit `c440380`. Pruebas: `cargo test --workspace` 181 (2 ignoradas), clippy
  `--workspace --all-targets -- -D warnings` y `cargo fmt --check` limpios,
  Python 495, frontend 59, `npm run build` y `npm run lint` limpios. Relay v8
  desplegado y `/v1/health` OK; bundle Apple Development con firma profunda válida
  instalado en `/Applications/Atlas.app` (el DMG vuelve a fallar tras firmar).
- 2026-11-03, terminal general (puerta 6, corte 2), capturas (puerta 7, corte 4) y
  ventana de tablas, implementados, desplegados y probados hasta donde permite el
  TCC:
  1. **Protocolo v9**: `protocolVersion` sube de 8 a 9 en `wire.rs`, el journal y
     los submits del relay; `TerminalPayload {program, args}`,
     `CapturePayload {target: screen}`, `hefesto.terminal` y `hefesto.capture`.
     Ambos extremos rechazan 8.
  2. **Terminal**: `crates/atlas-mac/src/terminal.rs` valida ruta absoluta dentro
     de las seis raíces, sin `.`/`..`, con la lista de intérpretes y vías de
     elevación denegada, ≤32 argumentos y ≤4096 B; `handle_terminal` devuelve
     `Salida (código N):` con stdout, `[stderr]` o `sin salida`. El puente
     `src-tauri/src/hefesto_terminal.rs` canonicaliza, exige archivo ejecutable,
     ejecuta argv directo con entorno limpio, grupo propio, timeout de 10 s y
     `SIGKILL` al grupo, y corta cada tubería a 24 KiB.
  3. **Capturas**: `crates/atlas-mac/src/capture.rs` compone el encabezado con el
     nombre del PNG y el texto recortado a 64 KiB; `src-tauri/src/hefesto_capture.rs`
     comprueba y solicita el TCC de Grabación de pantalla en el hilo principal,
     captura con `screencapture -x -t png` (timeout 10 s) a
     `~/Documents/Atlas/capturas/captura-AAAAMMDD-HHMMSS.png` y reconoce el texto
     con Apple Vision (`Accurate`, `es-ES`/`en-US`, timeout 10 s). La imagen no
     sale del Mac y no se devuelve la ruta.
  4. **Journal v9**: `hefesto.terminal` es efecto con contenido (solo
     `commandBytes`/`commandSha256` en disco; comando en memoria) y
     `hefesto.capture` guarda `{target}`; una invocación en vuelo tras reinicio
     queda `unknown`, sin reentrega. La validación es cerrada
     (`bad_argument`/`bad_action`) antes de crear fila.
  5. **Relay**: `hefesto_terminal` (riesgo `destructive`) y `hefesto_capture`
     (riesgo `external`), ambos con `requiresConfirmation` + `planConfirmation`:
     una tarjeta por invocación válida y ninguna con entrada inválida; sin
     burbuja. Los argumentos del terminal se omiten del log y los resultados de
     terminal y captura se registran solo por longitud. El tiempo de espera del
     usuario no consume el plazo de la operación.
  6. **Ventana de tablas**: `src-tauri/src/table.rs` guarda `TablePayload` en
     memoria y crea `table-N` (`table.html`, `Atlas · Tabla`, 920×640) con
     `WebviewWindowBuilder`; `export_table_csv` escribe BOM UTF-8, CRLF y comillas
     RFC 4180 en `~/Documents/Atlas/tablas/<título>-<epoch>.csv` de forma atómica.
     Límites: título ≤120, 1–64 columnas, ≤2000 filas, celda ≤2000 y payload
     ≤512 KiB. En el chat, cada tabla GFM muestra `Abrir en ventana` solo dentro
     de Tauri.
  7. **En vivo**: `hefesto_terminal` con `/bin/echo hola` abrió la tarjeta
     `Ejecutar /bin/echo hola — la salida volverá al modelo` (riesgo
     `destructive`); tras aprobar, el modelo recibió `hola`. `hefesto_capture`
     abrió la tarjeta de captura (riesgo `external`) y devolvió el texto estable
     de permiso denegado porque el Mac aún no tenía concedido el TCC de Grabación
     de pantalla; la ruta OCR real se verificó el 2026-11-08 con el permiso
     concedido. La ventana de tablas está cubierta por pruebas de unidad y
     build, y verificada visualmente en la app por el usuario (2026-11-04).
  Commit `3cfe4da`. Pruebas: `cargo test --workspace` 207 (2 ignoradas), clippy
  `--workspace --all-targets -- -D warnings` y `cargo fmt --check` limpios,
  Python 586, frontend 61, `npm run build` y `npm run lint` limpios. Relay v9
  desplegado y `/v1/health` OK; bundle Apple Development con firma profunda válida
  e instalado en `/Applications/Atlas.app` (el DMG también se generó esta vez).
- 2026-11-20, consolas y credenciales de prueba consolidadas: `hefesto-echo`,
  `hefesto-control`, sus configuraciones (`certs.d/`) y un `generate-certs.sh`
  pasan al repo en `testing/hefesto/` (sin secretos); los certificados,
  `peers.json` y `.instance` se movieron de `~/atlas-hefesto` a
  `~/Library/Application Support/atlas-hefesto-test` (directorio 700, claves
  600), y los scripts los leen de `HEFESTO_HOME` con esa ruta por defecto.
  Verificado: `openssl verify` de device/controller/server contra la CA, huellas
  idénticas a `peers.json`, generador probado en un directorio temporal (cadena
  válida y rechazo a sobrescribir sin `--force`) y `hefesto-control status` por
  mTLS devolvió protocolo 9 y `mac-one` (dispositivo suspendido/offline con la
  app cerrada). La carpeta antigua del home se eliminó.

## Ajuste de permisos y coste de tokens (2026-12-02)

Cambio de política decidido por el usuario y aplicado en el relay:

- **Confirman solo** terminal y operaciones de archivo (`list_dir`, `read_file`,
  `write_file`, `rename`). Calendario, captura, teclado, multimedia y ventanas
  pasan a ejecución automática; siguen dejando tarjeta `tool.result` cuando
  procede. `hefesto_system` sigue sin tarjeta.
- **`atlas_plan`**: una cadena de 2–8 pasos de terminal/archivos se aprueba una
  sola vez. El plan guarda la huella canónica de cada paso y solo autoriza
  coincidencias exactas; cualquier desviación vuelve a pedir confirmación
  individual. Vale igual en app y Telegram.
- **Tokens**: `SYSTEM_FIXED` baja de 2.128 a 1.473 caracteres y el payload de
  herramientas de 10.788 a 6.530. El contexto volátil (fecha/hora) va al final
  del último mensaje para que Groq cachee el prefijo estático (sistema + tools +
  historial; los tokens cacheados no cuentan para el free tier). `hefesto_system`
  acepta `actions` 1–6 en una llamada; `parallel_tool_calls` y
  `reasoning_effort=low` (configurable) reducen turnos y tokens de razonamiento;
  `max_completion_tokens` queda en 600 por defecto. Un único efecto trivial
  (`open_url`, media o teclado) usa su texto como respuesta sin gastar otro
  turno; abrir o mover apps y ventanas sí deja un turno al modelo para completar
  el resto de la petición y redactar el resultado. Los resultados que vuelven al
  modelo se recortan (4.000 caracteres en captura, sistema, terminal y
  calendario) y `http_429`/`max_turns` responden con un mensaje útil en vez de
  quedar vacíos.
- **Pruebas**: Python 370 (21 de permisos, plan, batching y tokens; 1 de
  normalización de terminal), frontend 75 (2 de etiqueta del plan), `tsc -b` y
  `lint` limpios.
- **Publicado (2026-12-03)**: commits `9060358` y `8d68170`; relay desplegado y
  `/v1/health` OK. Sonda de solo lectura: `/v1/stats` 9→3 llamadas y
  2.954,8→2.069,3 prompt por llamada; `/v1/logs` 37/37 turnos antiguos con una
  sola tool y `hefesto_system.actions` agrupando memoria, CPU y disco en una
  sola llamada. La prueba de terminal detectó que el modelo enviaba
  `program: "pwd"`; se normaliza a `/bin/pwd`, la tarjeta muestra
  `Ejecutar /bin/pwd` y la denegación no llegó a `submit`.
