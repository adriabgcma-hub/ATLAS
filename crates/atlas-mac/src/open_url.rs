use crate::wire::{OpenUrlPayload, OutputPayload};

pub trait OpenUrlBridge: Send + Sync {
    /// Abre la URL en el navegador por defecto del Mac.
    fn open_url(&self, url: &str) -> Result<(), String>;
}

/// Host visible (sin credenciales ni query) para el resumen: no se devuelve la
/// URL completa porque puede llevar tokens o parámetros sensibles.
fn host_of(url: &str) -> String {
    reqwest::Url::parse(url)
        .ok()
        .and_then(|parsed| parsed.host_str().map(str::to_owned))
        .unwrap_or_else(|| url.to_string())
}

pub fn handle_open_url(
    bridge: &dyn OpenUrlBridge,
    payload: &OpenUrlPayload,
) -> crate::Result<OutputPayload> {
    let url = payload.url.as_str();
    match bridge.open_url(url) {
        Ok(()) => OutputPayload::text(format!("Abierta la web «{}»", host_of(url))),
        Err(err) => OutputPayload::text(format!("no se pudo abrir la web: {err}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct FakeBridge {
        result: Result<(), String>,
        opened: std::sync::Mutex<Option<String>>,
    }

    impl OpenUrlBridge for FakeBridge {
        fn open_url(&self, url: &str) -> Result<(), String> {
            *self.opened.lock().unwrap() = Some(url.to_string());
            self.result.clone()
        }
    }

    fn payload(url: &str) -> OpenUrlPayload {
        OpenUrlPayload::new(url).expect("url válida")
    }

    #[test]
    fn abre_y_resume_con_el_host() {
        let bridge = FakeBridge {
            result: Ok(()),
            opened: std::sync::Mutex::new(None),
        };
        let output = handle_open_url(&bridge, &payload("https://example.com/path?q=1")).unwrap();
        assert_eq!(output.text_value(), Some("Abierta la web «example.com»"));
        assert_eq!(
            *bridge.opened.lock().unwrap(),
            Some("https://example.com/path?q=1".to_string())
        );
    }

    #[test]
    fn rechaza_esquemas_no_web_y_sin_host() {
        for url in [
            "ftp://example.com",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "http://",
            "https://",
            "http:///ruta",
            "mailto:x@y.z",
            "https://a b.com",
            "https://ejemplo\n.com",
        ] {
            assert!(OpenUrlPayload::new(url).is_err(), "aceptó {url}");
        }
    }

    #[test]
    fn acepta_http_y_https() {
        for url in [
            "http://example.com",
            "https://example.com",
            "HTTP://EXAMPLE.COM",
            "https://sub.example.com/a/b?c=d#e",
        ] {
            assert!(OpenUrlPayload::new(url).is_ok(), "rechazó {url}");
        }
    }

    #[test]
    fn rechaza_url_demasiado_larga() {
        let url = format!("https://example.com/{}", "a".repeat(2048));
        assert!(OpenUrlPayload::new(url).is_err());
    }
}
