# Hub Panel — app macOS independiente (plan v1)

Estado: **F1–F5 implementadas y publicadas** (barra de menús, autoarranque,
reinicio del relay por SSH con clave restringida, aviso macOS al caer el relay
y watchdog systemd en el servidor; F5 en `137e90b`, docs en `d62818b`). **F6**
tiene el bundle firmado, icono propio e instalado en `~/Applications`. El rediseño de la UI y los iconos están commiteados
(`7e457b6`, 2026-10-26), con el panel web desplegado en `atlas-hub` y el bundle
`Hub Panel.app` reconstruido en local. Sustituye al panel web servido por el
relay como *herramienta de control*, sin retirar `/panel/` (sigue disponible
para otros clientes de la LAN).

Objetivo: una app de escritorio **independiente de la app principal de ATLAS**
que permita ver el relay y **recuperarlo** (reinicio) aunque esté colgado, y
viceversa: si esta app falla, la principal sigue funcionando.

## 1. Decisiones fijadas

| Tema | Decisión |
|---|---|
| Tecnología | **Tauri v2** (Rust + React ya existente) |
| Formato | **App de barra de menús** (tray) + ventana al pulsar |
| UI | **Reutiliza `apps/panel`** (un solo frontend) |
| Canal de reinicio | **SSH con clave restringida** (comando forzado) |
| Red de seguridad | **Watchdog systemd en `atlas-hub`** (independiente del Mac) |
| Distribución | Local, firma **Apple Development**, sin App Store |
| Nombre / bundle | `Hub Panel` · `com.atlas.panel` |
| Avisos | **Notificación macOS** al caer el relay |
| Autoarranque | Al login, **off por defecto** |

## 2. Independencia de la app principal

- Bundle, proceso, icono, versión e identifier propios: no comparte runtime ni
  ciclo de actualización con la app principal.
- **Empaqueta su propio build** del panel dentro del bundle → no depende de que
  el relay sirva `/panel/`.
- Si el relay no responde: la app muestra estado "sin conexión" y ofrece el
  botón de reinicio (el caso de uso principal).
- La app principal no depende de esta; ambas solo comparten el relay (API HTTP).

## 3. Estructura de carpetas

```
apps/panel/          UI compartida React + Vite (se mantiene)
apps/panel-app/      shell Tauri v2 (nueva)
  src-tauri/
    tauri.conf.json  identifier com.atlas.panel · tray · ventana
    Cargo.toml
    src/main.rs      comandos HTTP, reinicio SSH, tray
    icons/
  package.json       script que builda la UI con PANEL_BASE=./ → dist
```

- `apps/panel/vite.config.ts`: base parametrizable por entorno
  (`PANEL_BASE`; defecto `/panel/` para el relay, `./` para la app).
- HTTP: **comandos Rust** (`health`, `snapshot`, `logs`, `session`, `stats`)
  con `reqwest` → **sin CORS** y sin tocar `RELAY_CORS_ORIGIN` del servidor.
- `restart_relay`: ejecuta un **único comando fijo** por SSH; el backend no
  acepta comandos arbitrarios desde la UI.
- Doble confirmación en la UI para reiniciar (regla ATLAS: sin permiso
  implícito).

## 4. Clave SSH restringida (corazón del reinicio)

- Clave `ed25519` **exclusiva de la app**, sin passphrase, permisos `600`,
  fuera del repo:
  `~/Library/Application Support/com.atlas.panel/keys/panel_ed25519`
- Entrada en `~adria_admin/.ssh/authorized_keys` de `atlas-hub` con comando
  forzado y sin reenvíos:

```
command="sudo systemctl restart atlas-relay && sudo systemctl is-active atlas-relay",no-pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding ssh-ed25519 AAAA... atlas-panel
```

- Esa clave **solo** puede reiniciar `atlas-relay` (y consultar su estado);
  el sudoers mínimo `atlas-deploy` ya permite esas dos operaciones sin
  contraseña.
- Rotación: eliminar la línea y regenerar la clave.

### Clave de la curva del ventilador (2026-11-29)

- Segunda clave `ed25519` dedicada, sin passphrase y fuera del repo:
  `~/Library/Application Support/com.atlas.panel/keys/thermal_ed25519`.
- Línea en `authorized_keys` con comando forzado
  `sudo /usr/local/sbin/atlas-set-curve` (sin PTY ni reenvíos) y sudoers
  acotado `/etc/sudoers.d/atlas-panel-curve`.
- La curva viaja como **JSON por stdin**; el helper valida cinco enteros (RPM
  1300–6200 y temperaturas 45–85 con `low < high < max`), reescribe
  `/etc/mbpfan.conf` de forma atómica y comprueba que mbpfan queda en manual.
  La clave no puede abrir shell ni ejecutar nada más. La clave de reinicio no
  se reutiliza: radios de acción separados.

## 5. Watchdog en el servidor (independiente del Mac)

- `deploy/server/atlas-healthcheck.py` (solo stdlib) +
  `atlas-health.service` (oneshot, root) + `atlas-health.timer` (60 s).
- Comprueba `http://<IP LAN>:8765/v1/health`; tras **2 fallos seguidos**
  reinicia `atlas-relay`.
- Funciona con el Mac apagado: cubre el caso "no hay nadie mirando".

## 6. Comportamiento de la app

- **Tray**: icono con semáforo (ok / warn / down) y menú con estado, "Abrir
  panel", "Reiniciar relay…", "Abrir al iniciar sesión" y "Salir".
- **Ventana**: mismas tarjetas del panel (servicios, puertos, Mac, relay,
  peticiones, logs) + botón "Reiniciar relay" (solo en la app) con doble
  confirmación. Al lanzar la app se abre el panel y la app es normal (Dock,
  Cmd+Tab, menú superior); al cerrarla se destruye el webview y queda solo el
  icono de barra (~16 MB en reposo).
- **Notificaciones**: una por caída (sin spam), con enlace a la ventana.
- **Autoarranque**: toggle con `tauri-plugin-autostart`, apagado por defecto.

## 7. Fases

| Fase | Contenido |
|---|---|
| F0 | Este plan + docs |
| F1 | Scaffold Tauri, build de UI con `PANEL_BASE=./`, comandos HTTP — **hecha** |
| F2 | Tray + polling de salud + ventana — **hecha** |
| F3 | Clave restringida + reinicio con doble confirmación (comandos de instalación para `atlas-hub`) — **hecha** |
| F4 | Notificaciones + autoarranque — **hecha** (aviso macOS al caer el relay y autoarranque al login) |
| F5 | Watchdog systemd + despliegue — **hecha** (healthcheck + timer en `atlas-hub`) |
| F6 | `tauri build` (Apple Development), firma profunda — **hecha** (bundle firmado + icono propio, instalado) |

### F1: qué hay ya

- `apps/panel-app/` con shell Tauri v2 (`com.atlas.panel`, ventana propia) y
  `src-tauri/src/main.rs` con los comandos `api_get` / `api_post`
  (`reqwest`, timeout 8 s, `connect_timeout` 2 s: mDNS anuncia
  `atlas-hub.local` primero como IPv6 link-local y el relay solo escucha
  IPv4). El backend **solo acepta rutas `/v1/...`**; el webview no puede
  elegir host ni convertir el comando en un proxy.
- `apps/panel/src/api.ts`: si corre dentro de Tauri usa `invoke`; si corre en
  el navegador (panel del relay) mantiene `fetch` + CORS. Un solo frontend.
  `usePoll` refresca al instante al volver a primer plano/visible: con la
  ventana oculta macOS suspende los temporizadores y el panel se quedaba con
  el último fotograma (p. ej. una tarjeta de error tras un microcorte).
- `apps/panel/vite.config.ts`: `PANEL_BASE` y `PANEL_OUT_DIR` parametrizables
  (defecto `/panel/` y `dist` para el relay).
- Builds:
  - relay: `cd apps/panel && npm run build` → `apps/panel/dist` (base `/panel/`)
  - app: `cd apps/panel-app && npm run build:ui` → `apps/panel-app/dist`
    (base `./`, empaquetado en el bundle)
- Dev de la app: `cd apps/panel-app && npm run dev` (Vite del panel en 5174 +
  ventana Tauri; los `invoke` se registran en el log solo en debug).
- Iconos: propios desde 2026-10-26 (commit `7e457b6`): rombo `◈` cian sobre
  cuadro oscuro en el bundle y rombo verde/ámbar/rojo en la bandeja. Ya no se
  copian de la app principal.
- Verificado: `cargo check --workspace`, `cargo test -p atlas-panel`
  (2 tests de validación de rutas + prueba real de `/v1/health` con
  `--include-ignored`), `npm run build` de la app principal y arranque real de
  `tauri dev` con la UI sondeando el relay por IPC (`/v1/system`, `/v1/health`,
  `/v1/session`, `/v1/stats`, `/v1/logs`).

### F2: qué hay ya

- **Barra de menús:** `TrayIconBuilder` con id `main`, icono de semáforo
  embebido en el binario (`icons/tray-ok|warn|down.png`, 44×44) y tooltip
  `Hub Panel · relay <estado>`.
- **Sondeo de salud:** cada 5 s a `/v1/health`. `ok:true` → verde; respuesta
  HTTP no-2xx o JSON sin `ok:true` → ámbar (degradado); error de red/timeout →
  rojo (sin conexión). Solo se actualiza el icono/menú cuando cambia el
  estado, y se emite el evento `panel://relay-status` para fases siguientes.
- **Menú:** estado actual (deshabilitado), separador, "Abrir panel",
  "Reiniciar relay…" (deshabilitado hasta F3) y "Salir" (⌘Q).
- **Ventana:** al lanzar la app se abre el panel; cerrarla (Cmd+W) destruye el
  webview y la app sigue en la barra. Clic izquierdo en el icono o "Abrir
  panel" la crea otra vez y la enfoca. `Cmd+Q` o "Salir" terminan la app.
- **Menú "Reiniciar relay…"** con la ventana cerrada: crea el panel y deja
  `pending_restart`, que la UI recoge al montar para abrir la confirmación.
- **macOS:** política de activación `Accessory` (sin icono en el Dock).
- Verificado en dev: arranque real con relay accesible → `relay OK` y la UI
  sondeando por IPC; arranque con `ATLAS_RELAY_URL=http://127.0.0.1:9` →
  `relay sin conexión` sin que la app muera; `cargo test -p atlas-panel`,
  `cargo fmt --check` y `cargo check -p atlas-panel`.
- **Cliente HTTP solo HTTP:** `reqwest` se compila sin TLS
  (`default-features = false, features = ["json"]`). Las URLs deben ser
  `http://…`. Por defecto se prueban en orden
  `http://atlas-hub.local:8765` (LAN) y
  `http://atlas-hub.tail971f40.ts.net:8765` (MagicDNS de Tailscale, fuera de
  casa); `ATLAS_RELAY_URLS` (lista separada por comas) y `ATLAS_RELAY_URL`
  (una sola) las sustituyen. Una URL `https://` fallaría al hacer la petición.
- **Reglas de uso/refresco:** documentadas en `AGENTS.md` § "App Hub Panel".

### F2 extra: autoarranque, instalación y bundle firmado

- **Autoarranque:** `tauri-plugin-autostart` con `MacosLauncher::LaunchAgent`.
  En el primer arranque del bundle (no en dev) se activa y se escribe el
  marcador `autostart-initialized` en
  `~/Library/Application Support/com.atlas.panel/`. Genera
  `~/Library/LaunchAgents/Hub Panel.plist` con `RunAtLoad=true` y la ruta del
  `.app`. El menú incluye "Abrir al iniciar sesión" (checkbox); si el usuario lo
  desactiva, el marcador evita que se reactive solo.
- **Instalación local:** el bundle se copia con `ditto` a
  `~/Applications/Hub Panel.app` y se lanza desde ahí, para que el
  LaunchAgent no apunte a `target/release` (se puede limpiar).
- **Build firmado:** `APPLE_SIGNING_IDENTITY="Apple Development: …" npm run
  build` (identidad del llavero, `security find-identity -v -p codesigning`).
  Resultado: `target/release/bundle/macos/Hub Panel.app` (13,5 MiB),
  `codesign --verify --deep --strict` válido y `com.atlas.panel` / `0.1.0` en
  `Info.plist`. La notarización se omite a propósito (uso local).
- **Verificado:** arranque del `.app` instalado, proceso
  `~/Applications/Hub Panel.app/Contents/MacOS/atlas-panel` activo y
  LaunchAgent creado con la ruta correcta; además se cargó con
  `launchctl bootstrap gui/$(id -u) "~/Library/LaunchAgents/Hub Panel.plist"`
  y launchd arrancó la app (`state = running`, `runs = 1`). **Login real
  confirmado por el usuario (2026-10-25).** La notificación de caída se
  implementó en F4 (ver más abajo).

### F3: qué hay ya

- **Clave exclusiva del panel:** `ed25519` sin passphrase en
  `~/Library/Application Support/com.atlas.panel/keys/panel_ed25519` (modo
  `600`, directorio `700`; nunca en el repo). Huella
  `SHA256:wExdWnMDtEF/pJCP8+nTbbpjMjFkHgkQ+l/qTZKdcr0`.
- **Instalación en `atlas-hub`** (requiere permiso del usuario; modifica
  `~adria_admin/.ssh/authorized_keys`, quedó con 2 líneas, 1 `atlas-panel`):

```
command="sudo systemctl restart atlas-relay && sudo systemctl is-active atlas-relay",no-pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIFxB0/h/yGW5mREh35tI4JWCQFlukIjP2dp5CuvLXx0 atlas-panel
```

- **Rust (`restart_relay`)**: comando IPC sin parámetros. Valida que la clave
  exista (si falta, error explicativo), ejecuta `/usr/bin/ssh` con
  `-i <clave>`, `IdentitiesOnly=yes`, `BatchMode=yes`, `ConnectTimeout=8`,
  `StrictHostKeyChecking=yes` y `HostKeyAlias=atlas-hub.local` (la clave del
  hub vive en `known_hosts` bajo el nombre LAN; MagicDNS usa el mismo servidor),
  host `atlas-hub` (LAN) o, si la conexión falla con código 255,
  `adria_admin@atlas-hub.tail971f40.ts.net` (Tailscale); argumento inofensivo
  `panel-restart` y timeout global de 25 s. La curva del ventilador prueba ambos
  hosts (es idempotente). Devuelve `{ ok, state, output }`; `ok` es
  `state == "active"`.
- **UI (React)**: botón "Reiniciar relay" arriba a la derecha, visible solo
  dentro de Tauri (`IN_TAURI`), y `RestartCard` con dos pasos (Continuar → Sí,
  reiniciar). El menú de la barra activa "Reiniciar relay…", abre la ventana y
  emite `panel://restart-requested`. Al terminar muestra toast
  `Relay reiniciado (active)` o el error. Nada de comandos arbitrarios: la UI
  solo invoca `restart_relay`.
- **Privilegios**: el `sudo` sin contraseña lo aporta
  `deploy/server/atlas-deploy.sudoers` (restart/is-active/status de
  `atlas-relay`); el comando forzado impide shell y reenvíos.
- **Verificado (2026-10-25):** prueba directa con la clave → `rc=0` en 1 s,
  salida `active`; `/v1/health` OK después y relay escuchando en
  `192.168.100.26:8765`; `cargo test -p atlas-panel -- --ignored` con
  `consulta_health_del_relay_real` y `reinicia_el_relay_real` en verde
  (1,42 s); bundle reconstruido, firmado, instalado en `~/Applications` y
  arrancado. El build web del panel (`apps/panel/dist`) se regeneró con el
  nuevo botón.
- **Prueba de caída real (confirmada por el usuario):** se paró
  `atlas-relay` en `atlas-hub` (`systemctl stop`, `inactive` y
  `/v1/health` sin respuesta); la app pasó a semáforo rojo y el reinicio desde
  la UI (doble confirmación) devolvió el servicio a `active`, con toast
  `Relay reiniciado (active)`, `/v1/health` OK y el relay escuchando otra vez
  en `192.168.100.26:8765`. El caso "relay colgado" se cubrirá con el watchdog
  de F5.
- **Despliegue:** `./scripts/deploy-relay.sh --pull` (el check de cambios sin
  commitear abortaba también con `--push`; corregido en
  `fix(deploy): --push ya no aborta por cambios sin commitear`).
  Verificado en `atlas-hub`: `/v1/health` OK, `/panel/` sirve
  `index-DaaFBFVS.js` (200, 231 604 B) y `index-CQ9_Qwgq.css` (200), y el asset
  antiguo devuelve 404.

### F4: qué hay ya

- **Plugin:** `tauri-plugin-notification` (2.x) registrado en el builder;
  `tauri_plugin_notification::NotificationExt` en Rust. No hace falta permiso
  en `capabilities/default.json` porque el aviso se emite desde Rust, no desde
  la webview (`core:default` sigue siendo el único permiso).
- **Cuándo avisa:** solo al **entrar** en `RelayStatus::Down` (transición
  verde/ámbar → rojo), nunca en cada sondeo. Además hay un enfriamiento de
  300 s (`NOTIFY_COOLDOWN`) por si el relay oscila. Si al arrancar ya está
  caído, avisa una vez.
- **Contenido:** título `ATLAS · relay sin conexión`, cuerpo
  `No se puede alcanzar <ATLAS_RELAY_URL>. Abre el panel para reiniciarlo.`
  Sin rutas privadas ni secretos.
- **Clic:** `on_action` del plugin; `action_id == "tap"` → `show_panel`
  (la confirmación del reinicio sigue en la UI, no se reinicia solo).
- **En dev:** silenciado para no llenar el centro de notificaciones con cada
  recarga de `tauri dev`; `ATLAS_PANEL_NOTIFY=1` fuerza el aviso para poder
  probarlo sin montar el bundle.
- **Verificado (2026-10-25):**
  - En dev con `ATLAS_PANEL_NOTIFY=1 ATLAS_RELAY_URL=http://127.0.0.1:9`:
    estado `relay sin conexión` y aviso emitido sin error.
  - En el bundle instalado, lanzado con
    `open -n -a "$HOME/Applications/Hub Panel.app" --env
    ATLAS_RELAY_URL=http://127.0.0.1:9`: aparece la notificación y **al
    pulsarla se abre la ventana del panel** (confirmado por el usuario).
  - Vuelta a la normalidad sin la variable: proceso con el relay real y
    `/v1/health` 200.
- **Autoarranque:** ya cubierto en "F2 extra" (sigue activo; al login abre la
  ventana además del icono, tal como pidió el usuario).

### F5: qué hay ya (watchdog en `atlas-hub`)

- **`deploy/server/atlas-healthcheck.py`** (solo stdlib, `python3` del
  sistema): comprueba `/v1/health` en `http://<IP LAN>:8765` autodetectando la
  IP como el relay (connect UDP), timeout 3 s y exige HTTP 200 + `ok: true`.
  Tras **2 fallos consecutivos** ejecuta `systemctl restart atlas-relay`;
  guarda el contador en `/var/lib/atlas-health/failures` y lo pone a cero tras
  el intento (si el servicio no levanta, espera otra tanda en vez de
  martillear cada minuto). Si el servicio está `activating`/`deactivating`, no
  lo pisa: espera a la siguiente pasada.
- **Modo seco y overrides** (para probar sin tocar el servicio):
  `ATLAS_HEALTH_DRY_RUN=1`, `ATLAS_HEALTH_URL`, `ATLAS_HEALTH_TIMEOUT`,
  `ATLAS_HEALTH_THRESHOLD`, `ATLAS_HEALTH_STATE_DIR`, `ATLAS_HEALTH_UNIT`.
  Códigos: 0 normal (sano, fallo aislado o reinicio correcto), 1 error al
  reiniciar o fallo inesperado (así `systemctl --failed` solo marca lo grave).
- **`deploy/server/atlas-health.service`**: `Type=oneshot`, `User=root`,
  `StateDirectory=atlas-health`, `TimeoutStartSec=45`, `Nice=10`,
  `NoNewPrivileges`, `ProtectHome`, `PrivateTmp`, `ProtectKernelTunables`,
  `ProtectControlGroups`.
- **`deploy/server/atlas-health.timer`**: `OnBootSec=90s`,
  `OnUnitActiveSec=60s`, `AccuracySec=10s`. Funciona con el Mac apagado.
- **`scripts/deploy-healthcheck.sh`**: copia las unidades a `/tmp`, las instala
  con `sudo` interactivo en `/etc/systemd/system`, `daemon-reload`, activa el
  timer y lanza una primera pasada. Aborta si el script del chequeo no está ya
  en `/opt/atlas/repo` (hay que desplegar el relay antes). El script del
  chequeo **no se copia**: se actualiza con el `git pull` del relay.
- **Mantenimiento:** antes de parar el relay a mano,
  `sudo systemctl stop atlas-health.timer` y volver a arrancarlo después; si
  no, el watchdog lo levanta en ~1-2 min.
- **Verificado en local (2026-10-25):** con `ATLAS_HEALTH_URL` al relay real →
  `OK`; con `http://127.0.0.1:9` y `DRY_RUN=1` → `fallo 1/2`, luego
  `DRY RUN: reiniciaría atlas-relay` y contador a cero. `python3 -m py_compile`
  y `bash -n` OK.
- **Verificado en `atlas-hub` (2026-10-25):** instalado con
  `scripts/deploy-healthcheck.sh`; `atlas-health.timer` `enabled`/`active` y
  primera pasada `Result=success`. Prueba de caída real: `systemctl stop
  atlas-relay` a las 23:24 → `/v1/health` sin respuesta durante dos pasadas →
  el watchdog reinició el servicio a las **23:26:01** (`ActiveEnterTimestamp`
  coincide con la pasada del timer) y `/v1/health` volvió a 200 a las 23:26:05,
  con el contador de nuevo a 0. Ojo: `NRestarts` de la unidad sigue en 0 porque
  systemd no cuenta los reinicios manuales (`systemctl restart`), solo los de
  su política `Restart=`.

### Renombrado a Hub Panel y política de ventana (2026-10-25)

- **Nombre:** `productName` pasa de `ATLAS Panel` a **`Hub Panel`** (bundle
  `Hub Panel.app`, título de ventana, tooltip del icono, notificaciones y logs).
  El **identificador sigue siendo `com.atlas.panel`**: de él cuelgan
  `~/Library/Application Support/com.atlas.panel/` (clave SSH del reinicio y
  marcador de autoarranque) y el binario interno `Contents/MacOS/atlas-panel`.
- **Migración del autoarranque:** se descargó el LaunchAgent antiguo
  (`launchctl bootout "gui/$(id -u)/ATLAS Panel"` + borrar
  `~/Library/LaunchAgents/ATLAS Panel.plist`), se borró el marcador
  `autostart-initialized` para que el bundle nuevo lo registrara otra vez y se
  sustituyó `~/Applications/ATLAS Panel.app` por `~/Applications/Hub Panel.app`
  (`ditto`). Resultado: `~/Library/LaunchAgents/Hub Panel.plist` con
  `RunAtLoad=true` y la ruta nueva; marcador recreado.
- **Política de activación híbrida:** `set_window_policy()` alterna
  `Regular` (ventana visible → Dock, Cmd+Tab y menú superior) y `Accessory`
  (ventana oculta → solo icono de barra). Se aplica en `setup` (ventana
  abierta al arrancar), en `show_panel()` y en `CloseRequested`. Antes era
  `Accessory` fijo, de ahí que no saliera en Cmd+Tab ni tuviera menú; en
  `tauri dev` sí aparecía porque el binario sin bundle no aplica la política.
- **Verificado:** firma profunda válida, `CFBundleName = Hub Panel`,
  `CFBundleExecutable = atlas-panel`, app corriendo desde `~/Applications/Hub
  Panel.app`, `lsappinfo` con `type="Foreground"`, relay en verde y el usuario
  confirmó Dock + Cmd+Tab + menú con la ventana y solo icono al cerrarla.

### Rediseño de la UI del panel (2026-10-26, commit `7e457b6`)

- **Portada nueva en `apps/panel`** (la misma para `/panel/` y la app): barra
  superior fija con marca `HUB PANEL`, hora del snapshot y píldora de estado
  del relay (LED + servicios activos / en vuelo / cola).
- **Fila de 6 KPIs**: servicios, peticiones, memoria, disco, uptime y energía.
  La tarjeta `MacCard` desaparece: RAM, disco, temperatura, carga, batería y AC
  pasan a los KPIs (sin duplicar datos).
- **Tarjetas**: Servicios, Puertos, **Relay Atlas** (ancha; proveedor LLM,
  calendario, bot, tokens y cola), **Peticiones** (ancha) y **Log del relay**
  (ancha). El relay va primero. La tarjeta ámbar de confirmación se mantiene.
- **Estilo**: tokens de color (cian/ámbar/rojo), rejilla de fondo y tarjetas
  con blur. Sin framework: un solo frontend y un solo CSS compartido. Sin
  emojis en la UI ni en el menú de la bandeja (los estados se leen por texto y
  por el LED/icono).
- **Frescura**: `/v1/system`, `/v1/health`, `/v1/session` y `/v1/logs` se
  sondean cada **2 s**; `/v1/stats` cada 5 s. La caché del snapshot del
  servidor baja a **3 s** para no lanzar `systemctl`/`ss` en cada petición.
  El semáforo de la bandeja sondea cada 5 s.
- **Build web regenerado**: `index-DSAldxug.js` / `index-BcTWnyd2.css`.
- **Ojo con Git**: la regla general ignora `dist/`, pero `apps/panel/dist` está
  versionado a mano. Tras un build hay que `git add -f apps/panel/dist`
  (incluidos los assets nuevos) y confirmar que se borran los viejos; si no,
  el `index.html` del repo apuntaría a ficheros ausentes.

### Ventana bajo demanda y memoria (2026-10-26)

- **Problema:** la ventana (y su `WKWebView`) se creaba en el arranque y solo se
  ocultaba al cerrar; en reposo la app ocupaba ~110 MB de huella.
- **Solución:** `tauri.conf.json` deja `"windows": []` y la ventana la crea
  `create_panel_window()` (`WebviewWindowBuilder`, 1100×820, mínimo 720×520,
  centrada) dentro de `show_panel()`. Al cerrar, `CloseRequested` llama a
  `window.destroy()`: el webview desaparece de verdad y solo queda el icono de
  la barra. El arranque abre la ventana llamando a `show_panel()` en `setup`.
- **Enfoque:** al crear la ventana, `show_panel()` hace `show()`,
  `unminimize()` y `set_focus()` para que la app pase a primer plano aunque la
  ventana acabe de nacer.
- **Cerrar sin salir:** destruir la última ventana dispara
  `RunEvent::ExitRequested`; un flag `closing_window` de `PanelState` hace
  `api.prevent_exit()` **solo** en ese caso, así Cmd+W cierra el panel sin
  salir de la app y "Salir"/Cmd+Q siguen terminándola.
- **Menú con la ventana cerrada:** "Reiniciar relay…" ya no puede emitir un
  evento a una ventana inexistente; marca `restart_requested` en
  `PanelState`, abre la ventana y la UI consulta `pending_restart`. Se lee sin
  consumir (React StrictMode monta dos veces el efecto en dev) y se limpia con
  `clear_restart_request` al cancelar o al terminar.
- **Memoria medida (`footprint`):** ~16 MB de app en reposo (antes ~110 MB) y
  ~31 MB app + ~64 MB `WebKit WebContent` con la ventana abierta.
- **Verificado:** `cargo check --workspace`, `cargo test -p atlas-panel`,
  `cargo fmt -p atlas-panel -- --check`, bundle firmado (14,63 MiB) e instalado
  con `ditto` en `~/Applications`; el usuario confirmó abrir/cerrar, foco al
  abrir y el flujo de reinicio (incluida la cancelación) desde la app.

### F6: temperatura y curva (2026-11-29)

- La temperatura no tiene tarjeta propia: es el **cuarto KPI** de la fila
  (Servicios, Peticiones, Memoria, **Temperatura**, Disco, Uptime, Energía;
  siete columnas en escritorio, 3/2/1 al estrechar). La losa muestra CPU y
  RPM; al pasar el ratón o al hacer clic (el clic lo fija y `aria-expanded`
  lo refleja) se despliega un panel flotante con CPU/PCH/batería, RPM y modo
  del ventilador, curva, salud de batería, alertas y una sparkline de 24 h
  desde `/v1/thermal/history`. Las unidades `mbpfan` y `atlas-thermal`
  aparecen en Servicios.
- Editor de curva (solo app macOS, doble confirmación): cinco valores
  validados en React, otra vez en Rust (`set_fan_curve`) y otra en el helper
  (`atlas-set-curve`). Tras aplicar se refresca `/v1/thermal`.
- Transporte: `api_get` para lecturas; SSH `-T` con `IdentitiesOnly=yes` y la
  clave `thermal_ed25519` escribiendo el JSON por stdin; mismo
  `HostKeyAlias=atlas-hub.local` que el reinicio.
- Verificación: `cargo test -p atlas-panel` (4 pasan, 2 ignoradas),
  `cargo fmt --check`, build del panel web y prueba real del helper (curva
  válida aplicada y curva inválida rechazada). En el panel web desplegado se
  comprobó que hover y clic abren el detalle (`aria-expanded=true` y
  `.thermal-detail` con CPU/PCH/batería/ventilador y curva), y se alineó su
  tipografía con el panel (valores en mono 15 px, notas a 10,5 px; el texto
  heredaba 16 px por no estar bajo `.row`). Bundle
  reconstruido (13 MB) con el KPI térmico, firmado con Apple Development,
  instalado con `ditto` en `~/Applications/Hub Panel.app` (firma profunda
  válida) y relanzado; confirmación visual del usuario (2026-11-30).

## 8. Pruebas

- Dev: `cd apps/panel-app && npm run dev`; verificación visual con el usuario.
- Producción: `npm run build` (Tauri) y prueba de la app generada.
- **Reinicio (F3):** probar el botón y el menú de la barra (doble confirmación)
  contra el relay real; solo con permiso, porque corta el servicio unos
  segundos. Comprobar el toast `Relay reiniciado (active)` y que el semáforo
  vuelve a verde. Equivalente por consola:
  `cargo test -p atlas-panel -- --ignored` (incluye `reinicia_el_relay_real`).
- **Notificaciones (F4):** lanzar el bundle con
  `open -n -a "$HOME/Applications/Hub Panel.app" --env
  ATLAS_RELAY_URL=http://127.0.0.1:9` (o `ATLAS_PANEL_NOTIFY=1` en dev):
  comprobar que el aviso aparece **una vez**, que el clic abre la ventana y que
  no se repite mientras el relay siga caído.
- **Simulación de fallo real**: `sudo systemctl stop atlas-relay` en `atlas-hub`
  (pide contraseña) → la app debe mostrarlo en rojo y recuperarlo desde la UI.
- Independencia: cerrar/eliminar una app y comprobar que la otra sigue.
- Verificar que no se exponen secretos ni rutas privadas en logs.

## 9. Riesgos y mitigaciones

- App con capacidad de reiniciar un servicio remoto → tratarla como
  privilegiada: clave restringida, comando forzado, confirmación explícita.
- Doble bundle y doble flujo de actualización → aceptado por diseño
  (independencia); versionado separado.
- UI duplicada → se evita reutilizando `apps/panel` con un build distinto.
