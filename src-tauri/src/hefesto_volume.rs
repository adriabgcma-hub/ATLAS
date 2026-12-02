//! Volumen y silencio del dispositivo de salida por CoreAudio.
//!
//! A diferencia de las teclas de sistema, leer y fijar el volumen no depende
//! del foco ni de la entrada segura, así que funciona con un campo de
//! contraseña delante. Si el dispositivo no expone la propiedad, se devuelve
//! `None`/error y el llamador cae a las teclas.

use std::ffi::c_void;
use std::ptr;

type OSStatus = i32;

#[repr(C)]
struct AudioObjectPropertyAddress {
    selector: u32,
    scope: u32,
    element: u32,
}

#[link(name = "CoreAudio", kind = "framework")]
extern "C" {
    fn AudioObjectGetPropertyData(
        object: u32,
        address: *const AudioObjectPropertyAddress,
        qualifier_size: u32,
        qualifier: *const c_void,
        data_size: *mut u32,
        data: *mut c_void,
    ) -> OSStatus;
    fn AudioObjectSetPropertyData(
        object: u32,
        address: *const AudioObjectPropertyAddress,
        qualifier_size: u32,
        qualifier: *const c_void,
        data_size: u32,
        data: *const c_void,
    ) -> OSStatus;
}

const SYSTEM_OBJECT: u32 = 1;
const ELEMENT_MAIN: u32 = 0;

const fn fourcc(value: &[u8; 4]) -> u32 {
    u32::from_be_bytes(*value)
}

const SCOPE_GLOBAL: u32 = fourcc(b"glob");
const SCOPE_OUTPUT: u32 = fourcc(b"outp");
const DEFAULT_OUTPUT: u32 = fourcc(b"dOut");
const VOLUME_SCALAR: u32 = fourcc(b"volm");
const MUTE: u32 = fourcc(b"mute");

fn address(selector: u32, scope: u32, element: u32) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress {
        selector,
        scope,
        element,
    }
}

fn default_output_device() -> Option<u32> {
    let prop = address(DEFAULT_OUTPUT, SCOPE_GLOBAL, ELEMENT_MAIN);
    let mut device: u32 = 0;
    let mut size = std::mem::size_of::<u32>() as u32;
    // Justificación: CoreAudio es FFI C pública; los punteros apuntan a
    // variables locales del tipo que la propiedad declara.
    let status = unsafe {
        AudioObjectGetPropertyData(
            SYSTEM_OBJECT,
            &prop,
            0,
            ptr::null(),
            &mut size,
            &mut device as *mut u32 as *mut c_void,
        )
    };
    (status == 0 && device != 0).then_some(device)
}

fn get_f32(device: u32, selector: u32) -> Option<f32> {
    for element in [ELEMENT_MAIN, 1, 2] {
        let prop = address(selector, SCOPE_OUTPUT, element);
        let mut value = 0f32;
        let mut size = std::mem::size_of::<f32>() as u32;
        let status = unsafe {
            AudioObjectGetPropertyData(
                device,
                &prop,
                0,
                ptr::null(),
                &mut size,
                &mut value as *mut f32 as *mut c_void,
            )
        };
        if status == 0 {
            return Some(value.clamp(0.0, 1.0));
        }
    }
    None
}

fn get_u32(device: u32, selector: u32) -> Option<u32> {
    for element in [ELEMENT_MAIN, 1, 2] {
        let prop = address(selector, SCOPE_OUTPUT, element);
        let mut value: u32 = 0;
        let mut size = std::mem::size_of::<u32>() as u32;
        let status = unsafe {
            AudioObjectGetPropertyData(
                device,
                &prop,
                0,
                ptr::null(),
                &mut size,
                &mut value as *mut u32 as *mut c_void,
            )
        };
        if status == 0 {
            return Some(value);
        }
    }
    None
}

fn set_f32(device: u32, selector: u32, value: f32) -> Result<(), String> {
    let prop = address(selector, SCOPE_OUTPUT, ELEMENT_MAIN);
    let status = unsafe {
        AudioObjectSetPropertyData(
            device,
            &prop,
            0,
            ptr::null(),
            std::mem::size_of::<f32>() as u32,
            &value as *const f32 as *const c_void,
        )
    };
    if status == 0 {
        return Ok(());
    }
    // Algunos dispositivos exponen el volumen por canal (1 y 2).
    let mut applied = 0;
    for element in [1u32, 2] {
        let prop = address(selector, SCOPE_OUTPUT, element);
        let status = unsafe {
            AudioObjectSetPropertyData(
                device,
                &prop,
                0,
                ptr::null(),
                std::mem::size_of::<f32>() as u32,
                &value as *const f32 as *const c_void,
            )
        };
        if status == 0 {
            applied += 1;
        }
    }
    if applied > 0 {
        Ok(())
    } else {
        Err(format!("CoreAudio rechazó el volumen ({status})"))
    }
}

fn set_u32(device: u32, selector: u32, value: u32) -> Result<(), String> {
    let prop = address(selector, SCOPE_OUTPUT, ELEMENT_MAIN);
    let status = unsafe {
        AudioObjectSetPropertyData(
            device,
            &prop,
            0,
            ptr::null(),
            std::mem::size_of::<u32>() as u32,
            &value as *const u32 as *const c_void,
        )
    };
    if status == 0 {
        return Ok(());
    }
    let mut applied = 0;
    for element in [1u32, 2] {
        let prop = address(selector, SCOPE_OUTPUT, element);
        let status = unsafe {
            AudioObjectSetPropertyData(
                device,
                &prop,
                0,
                ptr::null(),
                std::mem::size_of::<u32>() as u32,
                &value as *const u32 as *const c_void,
            )
        };
        if status == 0 {
            applied += 1;
        }
    }
    if applied > 0 {
        Ok(())
    } else {
        Err(format!("CoreAudio rechazó el silencio ({status})"))
    }
}

fn percent_from_volume(value: f32) -> u8 {
    (value.clamp(0.0, 1.0) * 100.0).round() as u8
}

fn volume_from_percent(level: u8) -> f32 {
    level.min(100) as f32 / 100.0
}

/// `(volumen 0–100, silenciado)`. `None` si no hay dispositivo o no expone
/// el volumen: el llamador usa entonces las teclas de sistema.
pub fn state() -> Option<(u8, bool)> {
    let device = default_output_device()?;
    let volume = get_f32(device, VOLUME_SCALAR)?;
    let muted = get_u32(device, MUTE)
        .map(|value| value != 0)
        .unwrap_or(false);
    Some((percent_from_volume(volume), muted))
}

pub fn set_volume(level: u8) -> Result<(), String> {
    let device = default_output_device().ok_or("sin dispositivo de salida")?;
    set_f32(device, VOLUME_SCALAR, volume_from_percent(level))
        .map_err(|err| format!("volumen: {err}"))
}

pub fn set_mute(muted: bool) -> Result<(), String> {
    let device = default_output_device().ok_or("sin dispositivo de salida")?;
    set_u32(device, MUTE, u32::from(muted)).map_err(|err| format!("silencio: {err}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn los_selectores_son_fourcc_big_endian() {
        assert_eq!(fourcc(b"volm"), 0x766f_6c6d);
        assert_eq!(fourcc(b"dOut"), 0x644f_7574);
    }

    #[test]
    fn convierte_porcentaje_y_volumen_sin_salirse_del_rango() {
        assert_eq!(percent_from_volume(0.0), 0);
        assert_eq!(percent_from_volume(0.305), 31);
        assert_eq!(percent_from_volume(1.0), 100);
        assert_eq!(percent_from_volume(1.7), 100);
        assert_eq!(volume_from_percent(0), 0.0);
        assert_eq!(volume_from_percent(50), 0.5);
        assert_eq!(volume_from_percent(200), 1.0);
    }
}
