//! Hub Panel: app macOS independiente de la app principal.
//!
//! F1: transporte HTTP hacia el relay. La UI (React compartida con
//! `apps/panel`) llama a `api_get`/`api_post` mediante `invoke`, así que no
//! hay CORS ni peticiones directas del webview al relay.
//!
//! F2: icono de barra de menús con semáforo y sondeo de `/v1/health` cada 5 s.
//! La ventana se crea bajo demanda (al abrirla) y se destruye al cerrarla: en
//! reposo la app es solo el icono de la barra y no mantiene el webview vivo.
//!
//! Seguridad: el webview nunca elige la URL del relay, solo la ruta; el
//! backend valida la ruta (`/v1/...`) y añade la base fija. El reinicio del
//! relay (SSH con clave restringida) llega en F3 y será un comando fijo.

use std::process::Stdio;
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Mutex, OnceLock,
};
use std::time::Duration;

use serde_json::Value;
#[cfg(target_os = "macos")]
use tauri::ActivationPolicy;
use tauri::{
    image::Image,
    menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Emitter, Manager, RunEvent, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
    WindowEvent,
};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};
use tauri_plugin_notification::NotificationExt;

/// Bases del relay por nombre (la IP del servidor puede cambiar): primero la
/// LAN (.local) y después MagicDNS de Tailscale, para funcionar fuera de casa.
const DEFAULT_RELAY_URLS: [&str; 2] = [
    "http://atlas-hub.local:8765",
    "http://atlas-hub.tail971f40.ts.net:8765",
];

const HEALTH_INTERVAL: Duration = Duration::from_secs(5);
/// Aviso de caída: una notificación por caída, con este margen entre avisos
/// para que un relay que oscila no genere una ráfaga.
const NOTIFY_COOLDOWN: Duration = Duration::from_secs(300);

/// Estado compartido mínimo: último estado conocido del relay (para rehacer
/// el menú al cambiar el autoarranque), si el autoarranque está disponible y
/// si el menú pidió reiniciar antes de que existiera la ventana.
struct PanelState {
    status: Mutex<RelayStatus>,
    restart_requested: AtomicBool,
    /// La ventana se está destruyendo: la salida que Tauri pide al quedarse
    /// sin ventanas hay que ignorarla (la app vive en la barra).
    closing_window: AtomicBool,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum RelayStatus {
    Ok,
    Degraded,
    Down,
}

impl RelayStatus {
    fn label(self) -> &'static str {
        match self {
            RelayStatus::Ok => "OK",
            RelayStatus::Degraded => "degradado",
            RelayStatus::Down => "sin conexión",
        }
    }

    fn menu_label(self) -> &'static str {
        match self {
            RelayStatus::Ok => "Relay: OK",
            RelayStatus::Degraded => "Relay: degradado",
            RelayStatus::Down => "Relay: sin conexión",
        }
    }

    fn icon(self) -> Image<'static> {
        // Iconos embebidos en el binario: no dependen de archivos externos.
        let bytes: &'static [u8] = match self {
            RelayStatus::Ok => include_bytes!("../icons/tray-ok.png"),
            RelayStatus::Degraded => include_bytes!("../icons/tray-warn.png"),
            RelayStatus::Down => include_bytes!("../icons/tray-down.png"),
        };
        Image::from_bytes(bytes).expect("icono de bandeja embebido no válido")
    }
}

fn relay_urls() -> Vec<String> {
    if let Ok(raw) = std::env::var("ATLAS_RELAY_URLS") {
        let urls: Vec<String> = raw
            .split(',')
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .map(str::to_string)
            .collect();
        if !urls.is_empty() {
            return urls;
        }
    }
    if let Ok(single) = std::env::var("ATLAS_RELAY_URL") {
        return vec![single];
    }
    DEFAULT_RELAY_URLS
        .iter()
        .map(|url| url.to_string())
        .collect()
}

/// URL primaria para textos de la UI (menú y notificaciones).
fn relay_url() -> String {
    relay_urls().into_iter().next().unwrap_or_default()
}

fn client() -> Result<&'static reqwest::Client, String> {
    static CLIENT: OnceLock<reqwest::Client> = OnceLock::new();
    if let Some(ready) = CLIENT.get() {
        return Ok(ready);
    }
    let built = reqwest::Client::builder()
        .timeout(Duration::from_secs(8))
        // mDNS anuncia atlas-hub.local primero como IPv6 link-local, que no
        // responde (el relay solo escucha IPv4). Sin acotar cada intento, la
        // IPv6 agota el timeout total y la petición nunca cae a IPv4.
        .connect_timeout(Duration::from_secs(2))
        .build()
        .map_err(|err| format!("cliente HTTP: {err}"))?;
    let _ = CLIENT.set(built);
    CLIENT
        .get()
        .ok_or_else(|| "cliente HTTP no inicializado".to_string())
}

/// Solo rutas de la API del relay. Rechaza URLs absolutas, `..` y espacios
/// para que el webview no pueda convertir el comando en un proxy genérico.
fn validate_path(path: &str) -> Result<&str, String> {
    let path = path.trim();
    if !path.starts_with("/v1/") {
        return Err("ruta no permitida: debe empezar por /v1/".to_string());
    }
    if path.contains("..")
        || path.contains("://")
        || path.contains('#')
        || path.chars().any(char::is_whitespace)
    {
        return Err("ruta no válida".to_string());
    }
    Ok(path)
}

async fn request(
    method: reqwest::Method,
    path: String,
    body: Option<Value>,
) -> Result<Value, String> {
    let path = validate_path(&path)?;
    #[cfg(debug_assertions)]
    eprintln!("Hub Panel → {method} {path}");
    let mut res = None;
    let mut last_error = String::from("sin conexión con el relay");
    for base in relay_urls() {
        let url = format!("{base}{path}");
        let mut req = client()?
            .request(method.clone(), &url)
            .header(reqwest::header::ACCEPT, "application/json");
        if let Some(payload) = &body {
            req = req.json(payload);
        }
        match req.send().await {
            Ok(response) => {
                res = Some(response);
                break;
            }
            Err(err) => last_error = format!("sin conexión con el relay: {err}"),
        }
    }
    let res = res.ok_or(last_error)?;
    let status = res.status();
    let text = res
        .text()
        .await
        .map_err(|err| format!("respuesta ilegible: {err}"))?;

    if !status.is_success() {
        return Err(format!("HTTP {}: {}", status.as_u16(), text));
    }
    if text.trim().is_empty() {
        return Ok(Value::Null);
    }
    serde_json::from_str(&text).map_err(|err| format!("JSON no válido: {err}"))
}

#[tauri::command]
async fn api_get(path: String) -> Result<Value, String> {
    request(reqwest::Method::GET, path, None).await
}

#[tauri::command]
async fn api_post(path: String, body: Value) -> Result<Value, String> {
    request(reqwest::Method::POST, path, Some(body)).await
}

/// Hosts SSH del relay, por orden: alias de la LAN y nombre MagicDNS. El
/// comando remoto real vive en `authorized_keys` (comando forzado); aquí no se
/// acepta nada del webview.
const PANEL_SSH_HOSTS: [&str; 2] = ["atlas-hub", "adria_admin@atlas-hub.tail971f40.ts.net"];
/// `known_hosts` guarda la clave del hub bajo el nombre LAN; se reutiliza al
/// entrar por MagicDNS (mismo servidor) para no pedir aceptar la clave otra vez.
const SSH_HOST_KEY_ALIAS: &str = "atlas-hub.local";
const SSH_TIMEOUT: Duration = Duration::from_secs(25);

#[derive(Debug, serde::Serialize)]
struct RestartResult {
    ok: bool,
    state: String,
    output: String,
}

fn ssh_key_path(app: &AppHandle) -> Result<std::path::PathBuf, String> {
    app.path()
        .app_config_dir()
        .map(|dir| dir.join("keys").join("panel_ed25519"))
        .map_err(|err| format!("no se pudo resolver Application Support: {err}"))
}

fn thermal_key_path(app: &AppHandle) -> Result<std::path::PathBuf, String> {
    app.path()
        .app_config_dir()
        .map(|dir| dir.join("keys").join("thermal_ed25519"))
        .map_err(|err| format!("no se pudo resolver Application Support: {err}"))
}

/// Curva del ventilador que envía el panel. Rust valida otra vez: la UI no es
/// una frontera de seguridad y el servidor también valida.
#[derive(Clone, Debug, serde::Serialize, serde::Deserialize)]
struct FanCurve {
    min_rpm: u32,
    max_rpm: u32,
    low_temp: u32,
    high_temp: u32,
    max_temp: u32,
}

#[derive(Debug, serde::Serialize, serde::Deserialize)]
struct CurveResult {
    ok: bool,
    #[serde(default)]
    curve: Option<Value>,
    #[serde(default)]
    fan_rpm: Option<i64>,
    #[serde(default)]
    fan_manual: Option<i64>,
    #[serde(default)]
    error: Option<String>,
}

fn validate_curve(curve: &FanCurve) -> Result<(), String> {
    if !(1300..=3000).contains(&curve.min_rpm) {
        return Err("RPM mínimo fuera de 1300–3000".to_string());
    }
    if !(3000..=6200).contains(&curve.max_rpm) {
        return Err("RPM máximo fuera de 3000–6200".to_string());
    }
    if curve.min_rpm >= curve.max_rpm {
        return Err("El RPM mínimo debe ser menor que el máximo".to_string());
    }
    if !(45..=70).contains(&curve.low_temp) {
        return Err("low_temp fuera de 45–70 °C".to_string());
    }
    if !(46..=80).contains(&curve.high_temp) {
        return Err("high_temp fuera de 46–80 °C".to_string());
    }
    if !(47..=85).contains(&curve.max_temp) {
        return Err("max_temp fuera de 47–85 °C".to_string());
    }
    if !(curve.low_temp < curve.high_temp && curve.high_temp < curve.max_temp) {
        return Err("Las temperaturas deben cumplir low < high < max".to_string());
    }
    Ok(())
}

#[tauri::command]
async fn set_fan_curve(app: AppHandle, curve: FanCurve) -> Result<CurveResult, String> {
    validate_curve(&curve)?;
    let key = thermal_key_path(&app)?;
    run_set_curve(&key, &curve).await
}

/// Aplica la curva por SSH con la clave restringida: el comando forzado del
/// servidor lee el JSON de stdin y solo puede ejecutar el helper validado.
async fn run_set_curve(key: &std::path::Path, curve: &FanCurve) -> Result<CurveResult, String> {
    if !key.exists() {
        return Err(format!(
            "falta la clave SSH de la curva en {}; instálala (ver docs/panel-app-plan.md)",
            key.display()
        ));
    }
    let mut last = String::new();
    for host in PANEL_SSH_HOSTS {
        match run_set_curve_on(host, key, curve).await {
            Ok(result) => return Ok(result),
            Err(err) => last = err,
        }
    }
    Err(last)
}

async fn run_set_curve_on(
    host: &str,
    key: &std::path::Path,
    curve: &FanCurve,
) -> Result<CurveResult, String> {
    let mut command = tokio::process::Command::new("/usr/bin/ssh");
    command
        .arg("-T")
        .arg("-i")
        .arg(key)
        .arg("-o")
        .arg("IdentitiesOnly=yes")
        .arg("-o")
        .arg("BatchMode=yes")
        .arg("-o")
        .arg("ConnectTimeout=8")
        .arg("-o")
        .arg("StrictHostKeyChecking=yes")
        .arg("-o")
        .arg(format!("HostKeyAlias={SSH_HOST_KEY_ALIAS}"))
        .arg(host)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);

    let mut child = command
        .spawn()
        .map_err(|err| format!("no se pudo ejecutar ssh: {err}"))?;
    let payload =
        serde_json::to_vec(curve).map_err(|err| format!("curva no serializable: {err}"))?;
    if let Some(mut stdin) = child.stdin.take() {
        use tokio::io::AsyncWriteExt;
        stdin
            .write_all(&payload)
            .await
            .map_err(|err| format!("no se pudo enviar la curva: {err}"))?;
        drop(stdin);
    }

    let output = tokio::time::timeout(SSH_TIMEOUT, child.wait_with_output())
        .await
        .map_err(|_| "tiempo de espera agotado al aplicar la curva".to_string())?
        .map_err(|err| format!("ssh falló: {err}"))?;
    let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();

    if let Ok(parsed) = serde_json::from_str::<CurveResult>(&stdout) {
        return Ok(parsed);
    }
    let detail = if stderr.is_empty() { stdout } else { stderr };
    Err(format!("respuesta inesperada del servidor: {detail}"))
}

/// Reinicia `atlas-relay.service` por SSH con la clave restringida del panel.
///
/// La clave instalada en `authorized_keys` tiene un comando forzado que solo
/// ejecuta `sudo systemctl restart atlas-relay && sudo systemctl is-active
/// atlas-relay`; este comando no puede pedir otra cosa. Se envía un argumento
/// inofensivo porque el comando forzado lo ignora, y si la entrada no
/// estuviera bien configurada, `ssh` falla en vez de abrir una shell.
#[tauri::command]
async fn restart_relay(app: AppHandle) -> Result<RestartResult, String> {
    let key = ssh_key_path(&app)?;
    run_restart(&key).await
}

/// Ejecuta el reinicio con la clave indicada. Separado del comando Tauri para
/// poder probarlo de extremo a extremo con `cargo test -- --ignored`.
async fn run_restart(key: &std::path::Path) -> Result<RestartResult, String> {
    if !key.exists() {
        return Err(format!(
            "falta la clave SSH del panel en {}; instala la clave restringida (ver docs/panel-app-plan.md)",
            key.display()
        ));
    }
    let mut last = String::new();
    for host in PANEL_SSH_HOSTS {
        match run_restart_on(host, key).await {
            Ok(result) => return Ok(result),
            Err(err) => {
                // Solo se prueba el siguiente host si falló la conexión.
                if !err.contains("(código 255)") {
                    return Err(err);
                }
                last = err;
            }
        }
    }
    Err(last)
}

async fn run_restart_on(host: &str, key: &std::path::Path) -> Result<RestartResult, String> {
    let mut command = tokio::process::Command::new("/usr/bin/ssh");
    command
        .arg("-i")
        .arg(key)
        .arg("-o")
        .arg("IdentitiesOnly=yes")
        .arg("-o")
        .arg("BatchMode=yes")
        .arg("-o")
        .arg("ConnectTimeout=8")
        .arg("-o")
        .arg("StrictHostKeyChecking=yes")
        .arg("-o")
        .arg(format!("HostKeyAlias={SSH_HOST_KEY_ALIAS}"))
        .arg(host)
        .arg("panel-restart")
        .kill_on_drop(true);

    let output = tokio::time::timeout(SSH_TIMEOUT, command.output())
        .await
        .map_err(|_| "tiempo de espera agotado al reiniciar el relay".to_string())?
        .map_err(|err| format!("no se pudo ejecutar ssh: {err}"))?;

    let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
    if !output.status.success() {
        let detail = if stderr.is_empty() { &stdout } else { &stderr };
        return Err(format!(
            "el reinicio falló (código {}): {}",
            output.status.code().unwrap_or(-1),
            detail
        ));
    }

    let state = stdout.lines().last().unwrap_or("").trim().to_string();
    let ok = state == "active";
    Ok(RestartResult {
        ok,
        state,
        output: stdout,
    })
}

/// Estado del relay para el semáforo. Un HTTP no-2xx o un JSON sin `ok:true`
/// cuenta como degradado (el relay responde, pero mal); un fallo de red o de
/// timeout cuenta como caído.
async fn fetch_health() -> RelayStatus {
    let Ok(http) = client() else {
        return RelayStatus::Down;
    };
    let mut res = None;
    for base in relay_urls() {
        let url = format!("{base}/v1/health");
        if let Ok(response) = http
            .get(&url)
            .header(reqwest::header::ACCEPT, "application/json")
            .send()
            .await
        {
            res = Some(response);
            break;
        }
    }
    let Some(res) = res else {
        return RelayStatus::Down;
    };
    if !res.status().is_success() {
        return RelayStatus::Degraded;
    }
    let Ok(payload) = res.json::<Value>().await else {
        return RelayStatus::Degraded;
    };
    if payload.get("ok").and_then(Value::as_bool) == Some(true) {
        RelayStatus::Ok
    } else {
        RelayStatus::Degraded
    }
}

fn build_menu(app: &AppHandle, status: RelayStatus) -> tauri::Result<Menu<tauri::Wry>> {
    let state = MenuItem::with_id(app, "status", status.menu_label(), false, None::<&str>)?;
    let open = MenuItem::with_id(app, "open", "Abrir panel", true, None::<&str>)?;
    // El reinicio real se ejecuta por SSH con la clave restringida (F3).
    let restart = MenuItem::with_id(app, "restart", "Reiniciar relay…", true, None::<&str>)?;
    let autostart_enabled = !tauri::is_dev() && app.autolaunch().is_enabled().unwrap_or(false);
    let autostart = CheckMenuItem::with_id(
        app,
        "autostart",
        "Abrir al iniciar sesión",
        !tauri::is_dev(),
        autostart_enabled,
        None::<&str>,
    )?;
    let quit = MenuItem::with_id(app, "quit", "Salir", true, Some("CmdOrCtrl+Q"))?;
    Menu::with_items(
        app,
        &[
            &state,
            &PredefinedMenuItem::separator(app)?,
            &open,
            &restart,
            &PredefinedMenuItem::separator(app)?,
            &autostart,
            &PredefinedMenuItem::separator(app)?,
            &quit,
        ],
    )
}

/// Crea la ventana solo cuando hace falta. Sin ventana declarada en
/// `tauri.conf.json`, el webview no existe al arrancar y no consume RAM
/// mientras la app vive solo en la barra de menús.
fn create_panel_window(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .title("Hub Panel")
        .inner_size(1100.0, 820.0)
        .min_inner_size(720.0, 520.0)
        .resizable(true)
        .fullscreen(false)
        .center()
        .build()
}

fn show_panel(app: &AppHandle) {
    #[cfg(target_os = "macos")]
    set_window_policy(app, true);
    if app.get_webview_window("main").is_none() {
        match create_panel_window(app) {
            Ok(_) => {
                #[cfg(debug_assertions)]
                eprintln!("Hub Panel · ventana creada");
            }
            Err(err) => {
                eprintln!("Hub Panel · no se pudo crear la ventana: {err}");
                #[cfg(target_os = "macos")]
                set_window_policy(app, false);
                return;
            }
        }
    }
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        // También en la ventana recién creada: sin esto aparece detrás y sin
        // foco, porque la app estaba en la barra (Accessory).
        let _ = window.set_focus();
    }
}

/// Abre el panel pidiendo el reinicio. Si la ventana ya existe, el evento
/// llega al listener montado; si hay que crearla, se deja marcado el aviso y
/// la UI lo recoge al montarse (`pending_restart`), sin depender de tiempos.
fn request_restart(app: &AppHandle) {
    if app.get_webview_window("main").is_some() {
        show_panel(app);
        let _ = app.emit("panel://restart-requested", ());
        return;
    }
    if let Some(state) = app.try_state::<PanelState>() {
        state.restart_requested.store(true, Ordering::SeqCst);
    }
    #[cfg(debug_assertions)]
    eprintln!("Hub Panel · reinicio pedido sin ventana");
    show_panel(app);
}

#[tauri::command]
fn pending_restart(state: tauri::State<'_, PanelState>) -> bool {
    state.restart_requested.load(Ordering::SeqCst)
}

#[tauri::command]
fn clear_restart_request(state: tauri::State<'_, PanelState>) {
    state.restart_requested.store(false, Ordering::SeqCst);
}

/// Con la ventana visible la app se comporta como una app normal (menú
/// superior y Cmd+Tab); al ocultarla vuelve a ser solo icono de barra, sin
/// Dock. `Accessory` solo no tiene menú ni aparece en Cmd+Tab: por eso se
/// alterna según haya ventana o no.
#[cfg(target_os = "macos")]
fn set_window_policy(app: &AppHandle, visible: bool) {
    let policy = if visible {
        ActivationPolicy::Regular
    } else {
        ActivationPolicy::Accessory
    };
    if let Err(err) = app.set_activation_policy(policy) {
        eprintln!("Hub Panel · política de activación: {err}");
    }
}

fn current_status(app: &AppHandle) -> RelayStatus {
    app.try_state::<PanelState>()
        .and_then(|state| state.status.lock().ok().map(|guard| *guard))
        .unwrap_or(RelayStatus::Down)
}

/// Autoarranque al iniciar sesión mediante LaunchAgent. En dev no se toca
/// para no registrar el binario de `target/debug` en el sistema.
fn init_autostart(app: &AppHandle) {
    if tauri::is_dev() {
        return;
    }
    let manager = app.autolaunch();
    if manager.is_enabled().unwrap_or(false) {
        return;
    }
    let Ok(dir) = app.path().app_config_dir() else {
        return;
    };
    let marker = dir.join("autostart-initialized");
    // Si el usuario lo desactivó desde el menú, el marcador existe: se respeta
    // y no se vuelve a activar en cada arranque.
    if marker.exists() {
        return;
    }
    match manager.enable() {
        Ok(()) => {
            let _ = std::fs::create_dir_all(&dir);
            let _ = std::fs::write(&marker, b"1");
        }
        Err(err) => eprintln!("Hub Panel · no se pudo activar el autoarranque: {err}"),
    }
}

fn toggle_autostart(app: &AppHandle) {
    if tauri::is_dev() {
        return;
    }
    let manager = app.autolaunch();
    let enabled = manager.is_enabled().unwrap_or(false);
    let result = if enabled {
        manager.disable()
    } else {
        manager.enable()
    };
    if let Err(err) = result {
        eprintln!("Hub Panel · autoarranque: {err}");
    }
    apply_status(app, current_status(app));
}

fn apply_status(app: &AppHandle, status: RelayStatus) {
    if let Some(state) = app.try_state::<PanelState>() {
        if let Ok(mut current) = state.status.lock() {
            *current = status;
        }
    }
    #[cfg(debug_assertions)]
    eprintln!("Hub Panel · relay {}", status.label());
    if let Some(tray) = app.tray_by_id("main") {
        let _ = tray.set_icon(Some(status.icon()));
        let _ = tray.set_tooltip(Some(format!("Hub Panel · relay {}", status.label())));
        if let Ok(menu) = build_menu(app, status) {
            let _ = tray.set_menu(Some(menu));
        }
    }
    // Disponible para la UI (banner/avisos en fases siguientes).
    let _ = app.emit("panel://relay-status", status.label());
}

fn spawn_health_loop(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        let mut last: Option<RelayStatus> = None;
        let mut last_notice: Option<std::time::Instant> = None;
        loop {
            let status = fetch_health().await;
            if last != Some(status) {
                apply_status(&app, status);
                // Solo al entrar en "sin conexión" (nunca en cada sondeo) y con
                // margen entre avisos. En dev se silencia para no molestar en
                // cada recarga de `tauri dev`; `ATLAS_PANEL_NOTIFY=1` lo fuerza
                // para poder probar el aviso sin montar el bundle.
                let due = last_notice.is_none_or(|at| at.elapsed() >= NOTIFY_COOLDOWN);
                if status == RelayStatus::Down && notifications_enabled() && due {
                    notify_relay_down(&app);
                    last_notice = Some(std::time::Instant::now());
                }
                last = Some(status);
            }
            tokio::time::sleep(HEALTH_INTERVAL).await;
        }
    });
}

/// Las notificaciones se silencian en dev (cada recarga de `tauri dev`
/// dispararía avisos); `ATLAS_PANEL_NOTIFY=1` permite probarlas sin bundle.
fn notifications_enabled() -> bool {
    !tauri::is_dev() || std::env::var("ATLAS_PANEL_NOTIFY").is_ok()
}

/// Notificación macOS al caer el relay. Un clic abre la ventana (la
/// confirmación del reinicio sigue viviendo en la UI).
fn notify_relay_down(app: &AppHandle) {
    let body = format!(
        "No se puede alcanzar {}. Abre el panel para reiniciarlo.",
        relay_url()
    );
    let result = app
        .notification()
        .builder()
        .title("Hub Panel · relay sin conexión")
        .body(body)
        .show();
    if let Err(err) = result {
        eprintln!("Hub Panel · no se pudo mostrar la notificación: {err}");
    }
}

fn init_notifications(app: &AppHandle) {
    let handle = app.clone();
    if let Err(err) = app.notification().on_action(move |action| {
        if action.action_id() == "tap" {
            show_panel(&handle);
        }
    }) {
        eprintln!("Hub Panel · notificaciones: {err}");
    }
}

fn main() {
    let app = match tauri::Builder::default()
        .plugin(tauri_plugin_autostart::init(
            MacosLauncher::LaunchAgent,
            None,
        ))
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .manage(PanelState {
            status: Mutex::new(RelayStatus::Down),
            restart_requested: AtomicBool::new(false),
            closing_window: AtomicBool::new(false),
        })
        .invoke_handler(tauri::generate_handler![
            api_get,
            api_post,
            restart_relay,
            set_fan_curve,
            pending_restart,
            clear_restart_request
        ])
        .setup(|app| {
            // Al abrir la app se muestra el panel; al cerrarlo se destruye el
            // webview y queda solo el icono de la barra (sin Dock ni Cmd+Tab).
            // Primer arranque del bundle: activar el autoarranque al login.
            init_autostart(app.handle());

            // Aviso de caída: registrar el clic antes de que el bucle emita el
            // primero (el plugin descarta acciones anteriores al handler).
            init_notifications(app.handle());

            let menu = build_menu(app.handle(), RelayStatus::Down)?;
            TrayIconBuilder::with_id("main")
                .icon(RelayStatus::Down.icon())
                .tooltip("Hub Panel · relay sin conexión")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "open" => show_panel(app),
                    "restart" => {
                        // La confirmación doble vive en la UI; el menú solo la abre.
                        request_restart(app);
                    }
                    "autostart" => toggle_autostart(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        show_panel(tray.app_handle());
                    }
                })
                .build(app)?;

            show_panel(app.handle());
            spawn_health_loop(app.handle().clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            // Cerrar la ventana no cierra la app: se destruye el webview y la
            // app queda en la barra de menús (sin Dock/Cmd+Tab hasta reabrir).
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                if let Some(state) = window.app_handle().try_state::<PanelState>() {
                    state.restart_requested.store(false, Ordering::SeqCst);
                    state.closing_window.store(true, Ordering::SeqCst);
                    if window.destroy().is_err() {
                        state.closing_window.store(false, Ordering::SeqCst);
                    }
                } else {
                    let _ = window.destroy();
                }
                #[cfg(debug_assertions)]
                eprintln!("Hub Panel · ventana destruida");
                #[cfg(target_os = "macos")]
                set_window_policy(window.app_handle(), false);
            }
        })
        .build(tauri::generate_context!())
    {
        Ok(app) => app,
        Err(err) => {
            eprintln!("Hub Panel no pudo arrancar: {err}");
            std::process::exit(1);
        }
    };

    app.run(|app, event| {
        // Cerrar el panel destruye la única ventana y Tauri pide salir; esa
        // salida automática se ignora (la app vive en la barra). "Salir" y
        // Cmd+Q no marcan `closing_window`, así que sí salen.
        if let RunEvent::ExitRequested { api, .. } = event {
            let closing = app
                .try_state::<PanelState>()
                .is_some_and(|state| state.closing_window.swap(false, Ordering::SeqCst));
            if closing {
                api.prevent_exit();
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::validate_path;

    #[test]
    fn acepta_rutas_de_la_api() {
        assert_eq!(validate_path("/v1/health").unwrap(), "/v1/health");
        assert_eq!(
            validate_path("  /v1/system/asks  ").unwrap(),
            "/v1/system/asks"
        );
        assert_eq!(
            validate_path("/v1/logs?tail=140").unwrap(),
            "/v1/logs?tail=140"
        );
    }

    #[test]
    fn valida_curva_correcta() {
        let curve = super::FanCurve {
            min_rpm: 1300,
            max_rpm: 6200,
            low_temp: 45,
            high_temp: 50,
            max_temp: 80,
        };
        assert!(super::validate_curve(&curve).is_ok());
    }

    #[test]
    fn rechaza_curvas_invalidas() {
        let base = super::FanCurve {
            min_rpm: 1300,
            max_rpm: 6200,
            low_temp: 45,
            high_temp: 50,
            max_temp: 80,
        };
        let cases = [
            super::FanCurve {
                min_rpm: 5000,
                ..base.clone()
            },
            super::FanCurve {
                max_rpm: 2000,
                ..base.clone()
            },
            super::FanCurve {
                min_rpm: 900,
                ..base.clone()
            },
            super::FanCurve {
                max_rpm: 7000,
                ..base.clone()
            },
            super::FanCurve {
                low_temp: 40,
                ..base.clone()
            },
            super::FanCurve {
                high_temp: 86,
                ..base.clone()
            },
            super::FanCurve {
                max_temp: 90,
                ..base.clone()
            },
            super::FanCurve {
                low_temp: 60,
                high_temp: 55,
                ..base.clone()
            },
            super::FanCurve {
                high_temp: 82,
                max_temp: 81,
                ..base.clone()
            },
        ];
        for curve in cases {
            assert!(
                super::validate_curve(&curve).is_err(),
                "debería rechazar {curve:?}"
            );
        }
    }

    #[test]
    fn rechaza_urls_absolutas_y_travesia() {
        for bad in [
            "",
            "/",
            "/panel/",
            "/v2/health",
            "http://evil.example/v1/health",
            "//evil.example/v1/health",
            "/v1/../secreto",
            "/v1/health/../../etc/passwd",
            "/v1/health con espacios",
            "/v1/health#frag",
        ] {
            assert!(validate_path(bad).is_err(), "debería rechazar {bad:?}");
        }
    }

    /// Prueba de humo real contra el relay de la LAN. Ignorada por defecto
    /// para que la suite no dependa de la red:
    /// `cargo test -p atlas-panel -- --ignored`
    #[tokio::test]
    #[ignore = "requiere el relay accesible en la LAN"]
    async fn consulta_health_del_relay_real() {
        let value = super::request(reqwest::Method::GET, "/v1/health".into(), None)
            .await
            .expect("el relay debería responder");
        assert_eq!(
            value.get("ok").and_then(|v| v.as_bool()),
            Some(true),
            "respuesta inesperada: {value}"
        );
    }

    /// Reinicio real del relay con la clave restringida del panel. Requiere
    /// haber instalado la clave en `authorized_keys` (F3).
    /// `cargo test -p atlas-panel -- --ignored`
    #[tokio::test]
    #[ignore = "reinicia atlas-relay y requiere la clave del panel instalada"]
    async fn reinicia_el_relay_real() {
        let home = std::env::var("HOME").expect("HOME");
        let key = std::path::PathBuf::from(home)
            .join("Library/Application Support/com.atlas.panel/keys/panel_ed25519");
        let result = super::run_restart(&key)
            .await
            .expect("el reinicio debería funcionar");
        assert!(result.ok, "el relay no quedó activo: {result:?}");
        assert_eq!(result.state, "active");
    }
}
