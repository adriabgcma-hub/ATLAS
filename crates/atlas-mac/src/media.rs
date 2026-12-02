use crate::keyboard::{KeyboardBridge, NO_PERMISSION_TEXT};
use crate::wire::{MediaAction, MediaPayload, OutputPayload};

pub const MEDIA_SECURE_TEXT: &str =
    "hay un campo con entrada segura en primer plano; no pulso teclas del sistema";
pub const BAD_COUNT_RANGE_TEXT: &str = "count fuera de rango (1–10)";
pub const COUNT_NOT_APPLICABLE_TEXT: &str = "count no aplica a esta acción";
pub const BAD_LEVEL_RANGE_TEXT: &str = "level fuera de rango (0–100)";
pub const LEVEL_NOT_APPLICABLE_TEXT: &str = "level solo aplica a volume_set";
pub const AUDIO_UNAVAILABLE_TEXT: &str = "el Mac no expone el volumen del dispositivo de salida";

/// Una pulsación de volumen equivale a 1/16 del rango (como las teclas).
const VOLUME_STEPS: f32 = 16.0;

/// Teclas de sistema públicas de IOKit (`NX_KEYTYPE_*`, `ev_keymap.h`).
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum SystemKey {
    SoundUp,
    SoundDown,
    BrightnessUp,
    BrightnessDown,
    Mute,
    PlayPause,
    Next,
    Previous,
}

impl SystemKey {
    pub fn nx_key_type(self) -> u32 {
        match self {
            Self::SoundUp => 0,
            Self::SoundDown => 1,
            Self::BrightnessUp => 2,
            Self::BrightnessDown => 3,
            Self::Mute => 7,
            Self::PlayPause => 16,
            Self::Next => 17,
            Self::Previous => 18,
        }
    }
}

impl MediaAction {
    /// Tecla del sistema; `volume_set` se aplica por CoreAudio, sin tecla.
    pub fn system_key(self) -> Option<SystemKey> {
        Some(match self {
            Self::VolumeUp => SystemKey::SoundUp,
            Self::VolumeDown => SystemKey::SoundDown,
            Self::Mute => SystemKey::Mute,
            Self::BrightnessUp => SystemKey::BrightnessUp,
            Self::BrightnessDown => SystemKey::BrightnessDown,
            Self::PlayPause => SystemKey::PlayPause,
            Self::Next => SystemKey::Next,
            Self::Previous => SystemKey::Previous,
            Self::VolumeSet => return None,
        })
    }

    pub fn allows_count(self) -> bool {
        matches!(
            self,
            Self::VolumeUp | Self::VolumeDown | Self::BrightnessUp | Self::BrightnessDown
        )
    }
}

/// `count` solo vale para volumen y brillo: 1–10, por defecto 1.
pub fn validate_count(action: MediaAction, count: Option<u8>) -> Result<u8, &'static str> {
    if !action.allows_count() {
        return if count.is_some() {
            Err(COUNT_NOT_APPLICABLE_TEXT)
        } else {
            Ok(1)
        };
    }
    match count.unwrap_or(1) {
        1..=10 => Ok(count.unwrap_or(1)),
        _ => Err(BAD_COUNT_RANGE_TEXT),
    }
}

/// `level` (0–100) solo vale para `volume_set` y es obligatorio.
pub fn validate_level(action: MediaAction, level: Option<u8>) -> Result<Option<u8>, &'static str> {
    if action == MediaAction::VolumeSet {
        return match level {
            Some(0..=100) => Ok(level),
            _ => Err(BAD_LEVEL_RANGE_TEXT),
        };
    }
    if level.is_some() {
        Err(LEVEL_NOT_APPLICABLE_TEXT)
    } else {
        Ok(None)
    }
}

fn volume_text(level: u8) -> String {
    format!("Volumen al {level} %")
}

fn mute_text(muted: bool) -> String {
    if muted {
        "Sonido silenciado".to_string()
    } else {
        "Sonido activado".to_string()
    }
}

fn steps(count: u8) -> String {
    if count == 1 {
        "1 paso".to_string()
    } else {
        format!("{count} pasos")
    }
}

pub fn summary(action: MediaAction, count: u8) -> String {
    match action {
        MediaAction::VolumeUp => format!("Subido {} de volumen", steps(count)),
        MediaAction::VolumeDown => format!("Bajado {} de volumen", steps(count)),
        MediaAction::VolumeSet => "Volumen ajustado".to_string(),
        MediaAction::BrightnessUp => format!("Subido {} de brillo", steps(count)),
        MediaAction::BrightnessDown => format!("Bajado {} de brillo", steps(count)),
        MediaAction::Mute => "Pulsada la tecla de silencio".to_string(),
        MediaAction::PlayPause => "Pulsada la tecla de reproducción/pausa".to_string(),
        MediaAction::Next => "Pulsada la tecla de siguiente pista".to_string(),
        MediaAction::Previous => "Pulsada la tecla de pista anterior".to_string(),
    }
}

pub fn handle_media(
    bridge: &dyn KeyboardBridge,
    payload: &MediaPayload,
) -> crate::Result<OutputPayload> {
    let count = match validate_count(payload.action, payload.count) {
        Ok(count) => count,
        Err(text) => return OutputPayload::text(text),
    };
    let level = match validate_level(payload.action, payload.level) {
        Ok(level) => level,
        Err(text) => return OutputPayload::text(text),
    };
    let audio = bridge.audio_state();
    match payload.action {
        MediaAction::VolumeSet => {
            let Some(target) = level else {
                return OutputPayload::text(BAD_LEVEL_RANGE_TEXT);
            };
            if audio.is_none() {
                return OutputPayload::text(AUDIO_UNAVAILABLE_TEXT);
            }
            return match bridge.set_audio_volume(target) {
                Ok(()) => OutputPayload::text(volume_text(
                    bridge.audio_state().map(|state| state.0).unwrap_or(target),
                )),
                Err(err) => OutputPayload::text(format!("no se pudo ajustar el volumen: {err}")),
            };
        }
        MediaAction::VolumeUp | MediaAction::VolumeDown => {
            if let Some((current, _)) = audio {
                let step = (count as f32 * 100.0 / VOLUME_STEPS).round() as i32;
                let delta = if payload.action == MediaAction::VolumeUp {
                    step
                } else {
                    -step
                };
                let target = (current as i32 + delta).clamp(0, 100) as u8;
                if bridge.set_audio_volume(target).is_ok() {
                    return OutputPayload::text(volume_text(
                        bridge.audio_state().map(|state| state.0).unwrap_or(target),
                    ));
                }
                // Si el dispositivo rechaza el ajuste, se cae a las teclas.
            }
        }
        MediaAction::Mute => {
            if let Some((_, muted)) = audio {
                if bridge.set_audio_mute(!muted).is_ok() {
                    let now = bridge.audio_state().map(|state| state.1).unwrap_or(!muted);
                    return OutputPayload::text(mute_text(now));
                }
            }
        }
        _ => {}
    }
    // Brillo, reproducción y el fallback de volumen/silencio usan teclas.
    if bridge.secure_input() {
        return OutputPayload::text(MEDIA_SECURE_TEXT);
    }
    if !bridge.can_post(true) {
        return OutputPayload::text(NO_PERMISSION_TEXT);
    }
    let key = payload
        .action
        .system_key()
        .expect("las acciones con teclas tienen clave");
    match bridge.press_system(key.nx_key_type(), count) {
        Ok(()) => OutputPayload::text(summary(payload.action, count)),
        Err(err) => OutputPayload::text(format!("no se pudo pulsar la tecla del sistema: {err}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU8, Ordering};

    struct FakeKeyboard {
        granted: bool,
        secure: bool,
        fail: bool,
        called: AtomicBool,
        prompted: AtomicBool,
        key: AtomicU32,
        presses: AtomicU8,
        audio: std::sync::Mutex<Option<(u8, bool)>>,
        volume: std::sync::Mutex<Option<u8>>,
        mute: std::sync::Mutex<Option<bool>>,
    }

    impl FakeKeyboard {
        fn ok() -> Self {
            Self {
                granted: true,
                secure: false,
                fail: false,
                called: AtomicBool::new(false),
                prompted: AtomicBool::new(false),
                key: AtomicU32::new(u32::MAX),
                presses: AtomicU8::new(0),
                audio: std::sync::Mutex::new(None),
                volume: std::sync::Mutex::new(None),
                mute: std::sync::Mutex::new(None),
            }
        }

        fn with_audio(volume: u8, muted: bool) -> Self {
            Self {
                audio: std::sync::Mutex::new(Some((volume, muted))),
                ..Self::ok()
            }
        }
    }

    impl KeyboardBridge for FakeKeyboard {
        fn can_post(&self, prompt: bool) -> bool {
            if prompt {
                self.prompted.store(true, Ordering::SeqCst);
            }
            self.granted
        }

        fn secure_input(&self) -> bool {
            self.secure
        }

        fn frontmost_app(&self) -> Option<String> {
            None
        }

        fn type_text(&self, _: &str) -> Result<(), String> {
            Ok(())
        }

        fn press(&self, _: u8, _: u16) -> Result<(), String> {
            Ok(())
        }

        fn press_system(&self, key: u32, count: u8) -> Result<(), String> {
            self.called.store(true, Ordering::SeqCst);
            self.key.store(key, Ordering::SeqCst);
            self.presses.store(count, Ordering::SeqCst);
            if self.fail {
                return Err("sin foco".to_string());
            }
            Ok(())
        }

        fn audio_state(&self) -> Option<(u8, bool)> {
            *self.audio.lock().expect("audio")
        }

        fn set_audio_volume(&self, level: u8) -> Result<(), String> {
            *self.volume.lock().expect("volumen") = Some(level);
            let state = *self.audio.lock().expect("audio");
            if let Some((_, muted)) = state {
                *self.audio.lock().expect("audio") = Some((level, muted));
            }
            Ok(())
        }

        fn set_audio_mute(&self, muted: bool) -> Result<(), String> {
            *self.mute.lock().expect("silencio") = Some(muted);
            let state = *self.audio.lock().expect("audio");
            if let Some((volume, _)) = state {
                *self.audio.lock().expect("audio") = Some((volume, muted));
            }
            Ok(())
        }
    }

    fn payload(action: MediaAction, count: Option<u8>) -> MediaPayload {
        MediaPayload {
            action,
            count,
            level: None,
        }
    }

    fn payload_level(action: MediaAction, level: Option<u8>) -> MediaPayload {
        MediaPayload {
            action,
            count: None,
            level,
        }
    }

    fn out(bridge: &FakeKeyboard, payload: &MediaPayload) -> String {
        handle_media(bridge, payload)
            .unwrap()
            .text_value()
            .unwrap()
            .to_owned()
    }

    #[test]
    fn cada_accion_mapea_su_tecla_nx() {
        let cases = [
            (MediaAction::VolumeUp, 0),
            (MediaAction::VolumeDown, 1),
            (MediaAction::BrightnessUp, 2),
            (MediaAction::BrightnessDown, 3),
            (MediaAction::Mute, 7),
            (MediaAction::PlayPause, 16),
            (MediaAction::Next, 17),
            (MediaAction::Previous, 18),
        ];
        for (action, key) in cases {
            assert_eq!(action.system_key().expect("tecla").nx_key_type(), key);
        }
        assert_eq!(MediaAction::VolumeSet.system_key(), None);
    }

    #[test]
    fn count_por_defecto_uno_y_rango_1_10() {
        assert_eq!(validate_count(MediaAction::VolumeUp, None), Ok(1));
        assert_eq!(validate_count(MediaAction::VolumeUp, Some(1)), Ok(1));
        assert_eq!(
            validate_count(MediaAction::BrightnessDown, Some(10)),
            Ok(10)
        );
        assert_eq!(
            validate_count(MediaAction::VolumeUp, Some(0)),
            Err(BAD_COUNT_RANGE_TEXT)
        );
        assert_eq!(
            validate_count(MediaAction::VolumeUp, Some(11)),
            Err(BAD_COUNT_RANGE_TEXT)
        );
    }

    #[test]
    fn count_no_aplica_a_mute_ni_reproduccion() {
        assert_eq!(validate_count(MediaAction::Mute, None), Ok(1));
        assert_eq!(
            validate_count(MediaAction::Mute, Some(1)),
            Err(COUNT_NOT_APPLICABLE_TEXT)
        );
        assert_eq!(
            validate_count(MediaAction::PlayPause, Some(2)),
            Err(COUNT_NOT_APPLICABLE_TEXT)
        );
    }

    #[test]
    fn entrada_invalida_no_toca_al_puente() {
        let bridge = FakeKeyboard::ok();
        assert_eq!(
            out(&bridge, &payload(MediaAction::VolumeUp, Some(11))),
            BAD_COUNT_RANGE_TEXT
        );
        assert_eq!(
            out(&bridge, &payload(MediaAction::Mute, Some(1))),
            COUNT_NOT_APPLICABLE_TEXT
        );
        assert!(!bridge.called.load(Ordering::SeqCst));
        assert!(!bridge.prompted.load(Ordering::SeqCst));
    }

    #[test]
    fn entrada_segura_no_pulsa() {
        let bridge = FakeKeyboard {
            secure: true,
            ..FakeKeyboard::ok()
        };
        assert_eq!(
            out(&bridge, &payload(MediaAction::VolumeUp, None)),
            MEDIA_SECURE_TEXT
        );
        assert!(!bridge.called.load(Ordering::SeqCst));
    }

    #[test]
    fn sin_permiso_pide_una_vez_y_no_pulsa() {
        let bridge = FakeKeyboard {
            granted: false,
            ..FakeKeyboard::ok()
        };
        assert_eq!(
            out(&bridge, &payload(MediaAction::PlayPause, None)),
            NO_PERMISSION_TEXT
        );
        assert!(bridge.prompted.load(Ordering::SeqCst));
        assert!(!bridge.called.load(Ordering::SeqCst));
    }

    #[test]
    fn volumen_repite_count_veces_y_resume_pasos() {
        let bridge = FakeKeyboard::ok();
        assert_eq!(
            out(&bridge, &payload(MediaAction::VolumeUp, Some(3))),
            "Subido 3 pasos de volumen"
        );
        assert_eq!(bridge.key.load(Ordering::SeqCst), 0);
        assert_eq!(bridge.presses.load(Ordering::SeqCst), 3);
    }

    #[test]
    fn level_solo_es_valido_para_volume_set() {
        assert_eq!(validate_level(MediaAction::VolumeSet, Some(0)), Ok(Some(0)));
        assert_eq!(
            validate_level(MediaAction::VolumeSet, Some(100)),
            Ok(Some(100))
        );
        assert_eq!(
            validate_level(MediaAction::VolumeSet, None),
            Err(BAD_LEVEL_RANGE_TEXT)
        );
        assert_eq!(
            validate_level(MediaAction::VolumeSet, Some(101)),
            Err(BAD_LEVEL_RANGE_TEXT)
        );
        assert_eq!(
            validate_level(MediaAction::Mute, Some(30)),
            Err(LEVEL_NOT_APPLICABLE_TEXT)
        );
        assert_eq!(validate_level(MediaAction::Mute, None), Ok(None));
    }

    #[test]
    fn volume_set_fija_el_nivel_y_lo_lee_de_vuelta() {
        let bridge = FakeKeyboard::with_audio(40, false);
        assert_eq!(
            out(&bridge, &payload_level(MediaAction::VolumeSet, Some(30))),
            "Volumen al 30 %"
        );
        assert_eq!(*bridge.volume.lock().expect("volumen"), Some(30));
        assert!(!bridge.called.load(Ordering::SeqCst));
    }

    #[test]
    fn subir_volumen_parte_del_valor_real() {
        let bridge = FakeKeyboard::with_audio(10, false);
        assert_eq!(
            out(&bridge, &payload(MediaAction::VolumeUp, Some(1))),
            "Volumen al 16 %"
        );
        assert_eq!(*bridge.volume.lock().expect("volumen"), Some(16));
        assert!(!bridge.called.load(Ordering::SeqCst));
    }

    #[test]
    fn el_silencio_invierte_el_estado_real() {
        let bridge = FakeKeyboard::with_audio(40, false);
        assert_eq!(
            out(&bridge, &payload(MediaAction::Mute, None)),
            "Sonido silenciado"
        );
        assert_eq!(*bridge.mute.lock().expect("silencio"), Some(true));
        assert_eq!(bridge.audio_state(), Some((40, true)));
    }

    #[test]
    fn la_entrada_segura_no_bloquea_el_volumen_por_coreaudio() {
        let bridge = FakeKeyboard {
            secure: true,
            ..FakeKeyboard::with_audio(10, false)
        };
        assert_eq!(
            out(&bridge, &payload_level(MediaAction::VolumeSet, Some(30))),
            "Volumen al 30 %"
        );
        assert_eq!(*bridge.volume.lock().expect("volumen"), Some(30));
    }

    #[test]
    fn volumen_absoluto_sin_dispositivo_no_pulsa_teclas() {
        let bridge = FakeKeyboard::ok();
        assert_eq!(
            out(&bridge, &payload_level(MediaAction::VolumeSet, Some(30))),
            AUDIO_UNAVAILABLE_TEXT
        );
        assert!(!bridge.called.load(Ordering::SeqCst));
        assert!(!bridge.prompted.load(Ordering::SeqCst));
    }

    #[test]
    fn brillo_y_silencio_resumen_sin_afirmar_estado() {
        let bridge = FakeKeyboard::ok();
        assert_eq!(
            out(&bridge, &payload(MediaAction::BrightnessDown, Some(1))),
            "Bajado 1 paso de brillo"
        );
        assert_eq!(
            out(&bridge, &payload(MediaAction::Mute, None)),
            "Pulsada la tecla de silencio"
        );
        assert_eq!(
            out(&bridge, &payload(MediaAction::Previous, None)),
            "Pulsada la tecla de pista anterior"
        );
        assert_eq!(bridge.presses.load(Ordering::SeqCst), 1);
    }

    #[test]
    fn error_del_puente_es_estable() {
        let bridge = FakeKeyboard {
            fail: true,
            ..FakeKeyboard::ok()
        };
        assert_eq!(
            out(&bridge, &payload(MediaAction::Next, None)),
            "no se pudo pulsar la tecla del sistema: sin foco"
        );
    }
}
