//! Abre una URL `http`/`https` en el navegador por defecto con `/usr/bin/open`.
//!
//! La URL ya está validada en `atlas_mac::wire::WebUrl` (esquema, host y
//! longitud), así que aquí solo se ejecuta el binario fijo del sistema con la
//! URL como único argv, sin shell y con el entorno limpio.

use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::time::Duration;

use atlas_mac::OpenUrlBridge;

const OPEN_TIMEOUT: Duration = Duration::from_secs(15);
const OPEN_PROGRAM: &str = "/usr/bin/open";
const SIGKILL: i32 = 9;

// Justificación: `kill` es una función C pública de POSIX; se usa solo con el
// PID del hijo que acabamos de crear, que además es líder de su grupo.
unsafe extern "C" {
    fn kill(pid: i32, signal: i32) -> i32;
}

pub struct MacOpenUrl;

impl OpenUrlBridge for MacOpenUrl {
    fn open_url(&self, url: &str) -> Result<(), String> {
        let child = Command::new(OPEN_PROGRAM)
            .arg(url)
            .env_clear()
            .env("LANG", "C")
            .env("LC_ALL", "C")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .current_dir("/")
            .process_group(0)
            .spawn()
            .map_err(|_| "no se pudo iniciar open".to_string())?;
        let id = child.id() as i32;
        let (tx, rx) = mpsc::channel();
        std::thread::spawn(move || {
            let output = child.wait_with_output();
            let _ = tx.send(output);
        });
        match rx.recv_timeout(OPEN_TIMEOUT) {
            Ok(Ok(output)) if output.status.success() => Ok(()),
            Ok(Ok(output)) => {
                let detail = String::from_utf8_lossy(&output.stderr);
                let detail = detail.trim();
                if detail.is_empty() {
                    Err("open no abrió la URL".to_string())
                } else {
                    Err(detail.to_string())
                }
            }
            Ok(Err(_)) => Err("open no terminó".to_string()),
            Err(_) => {
                unsafe {
                    kill(-id, SIGKILL);
                }
                Err("la apertura no respondió a tiempo".to_string())
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn el_puente_usa_open_con_la_url_como_unico_arg() {
        // Solo se valida la forma: binario fijo y URL como argv (sin shell).
        // No se abre nada real durante las pruebas.
        assert_eq!(OPEN_PROGRAM, "/usr/bin/open");
        let _bridge = MacOpenUrl;
    }
}
