use crate::wire::{AppRecord, AppsAction, AppsOutput, AppsPayload, OutputPayload};

pub const MAX_APP_LIST: usize = 30;

#[derive(Clone, Debug)]
pub struct AppRef {
    pub name: String,
    pub bundle_id: String,
    pub url: String,
    /// Nombres alternativos (localizados o sin espacios) para resolver la app.
    pub aliases: Vec<String>,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum CloseOutcome {
    /// Ya no está: o se cerró tras `terminate()` o no estaba corriendo.
    Gone,
    /// No estaba corriendo: no había nada que cerrar.
    NotRunning,
    /// Sigue viva tras la espera acotada; no se fuerza.
    StillPresent,
}

pub trait AppBridge: Send + Sync {
    fn running(&self) -> Vec<AppRef>;
    fn installed(&self) -> Vec<AppRef>;
    fn open(&self, target: &AppRef) -> Result<(), String>;
    fn terminate(&self, target: &AppRef) -> Result<CloseOutcome, String>;
}

/// Clave de comparación laxa: minúsculas, sin sufijo `.app`, sin acentos y
/// sin espacios ni puntuación. Así «Find My», «findmy» y «FindMy» coinciden,
/// y «Música» coincide con «musica».
fn norm(value: &str) -> String {
    value
        .trim()
        .trim_end_matches(".app")
        .chars()
        .flat_map(char::to_lowercase)
        .filter_map(|c| match c {
            'á' | 'à' | 'ä' | 'â' | 'ã' => Some('a'),
            'é' | 'è' | 'ë' | 'ê' => Some('e'),
            'í' | 'ì' | 'ï' | 'î' => Some('i'),
            'ó' | 'ò' | 'ö' | 'ô' | 'õ' => Some('o'),
            'ú' | 'ù' | 'ü' | 'û' => Some('u'),
            'ñ' => Some('n'),
            'ç' => Some('c'),
            c if c.is_alphanumeric() => Some(c),
            _ => None,
        })
        .collect()
}

fn contains_name(app: &AppRef, needle: &str) -> bool {
    norm(&app.name).contains(needle) || app.aliases.iter().any(|alias| norm(alias).contains(needle))
}

/// Distancia de Damerau-Levenshtein (alineación de cadena óptima): cuenta como
/// una sola edición la transposición de letras vecinas («altas» → «atlas»).
fn distance(left: &str, right: &str) -> usize {
    let left: Vec<char> = left.chars().collect();
    let right: Vec<char> = right.chars().collect();
    let mut table = vec![vec![0usize; right.len() + 1]; left.len() + 1];
    for (i, row) in table.iter_mut().enumerate() {
        row[0] = i;
    }
    for (j, cell) in table[0].iter_mut().enumerate() {
        *cell = j;
    }
    for i in 1..=left.len() {
        for j in 1..=right.len() {
            let cost = usize::from(left[i - 1] != right[j - 1]);
            table[i][j] = (table[i - 1][j] + 1)
                .min(table[i][j - 1] + 1)
                .min(table[i - 1][j - 1] + cost);
            if i > 1 && j > 1 && left[i - 1] == right[j - 2] && left[i - 2] == right[j - 1] {
                table[i][j] = table[i][j].min(table[i - 2][j - 2] + 1);
            }
        }
    }
    table[left.len()][right.len()]
}

/// Parecido entre un nombre de app y lo pedido: 0 exacto, 10 prefijo (o token
/// de nombre/bundle), 100+distancia para erratas. `None` si no hay parecido
/// suficiente. Pensado para que «atkas» o «altas» resuelvan «Atlas».
pub fn match_score(candidate: &str, wanted: &str) -> Option<u32> {
    let candidate_norm = norm(candidate);
    let wanted_norm = norm(wanted);
    if candidate_norm.is_empty() || wanted_norm.is_empty() {
        return None;
    }
    if candidate_norm == wanted_norm {
        return Some(0);
    }
    let wanted_len = wanted_norm.chars().count();
    if wanted_len < 3 {
        return None;
    }
    let token_prefix = candidate
        .split(|c: char| !c.is_alphanumeric())
        .map(norm)
        .any(|token| !token.is_empty() && token.starts_with(&wanted_norm));
    if candidate_norm.starts_with(&wanted_norm) || token_prefix {
        return Some(10);
    }
    // Con consultas de ≤4 letras, exigir la misma inicial evita que «mail»
    // resuelva «Gmail» por una inserción, sin impedir omitir una letra
    // («qodr» → «Qoder»).
    let candidate_len = candidate_norm.chars().count();
    let same_initial = candidate_norm.chars().next() == wanted_norm.chars().next();
    if wanted_len <= 4 && candidate_len != wanted_len && !same_initial {
        return None;
    }
    let allowed = if wanted_len <= 5 { 1 } else { 2 };
    let distance = distance(&candidate_norm, &wanted_norm);
    (distance <= allowed).then_some(100 + distance as u32)
}

/// Mejor coincidencia laxa del catálogo; si dos apps empatan se devuelve
/// `None` para no actuar sobre la equivocada («no encuentro» es preferible).
fn find_fuzzy<'a>(catalog: &'a [AppRef], wanted: &str) -> Option<&'a AppRef> {
    let mut best: Option<(&AppRef, u32)> = None;
    let mut tied = false;
    for app in catalog {
        let mut score = match_score(&app.name, wanted);
        for alias in &app.aliases {
            if let Some(alias_score) = match_score(alias, wanted) {
                score = Some(score.map_or(alias_score, |current| current.min(alias_score)));
            }
        }
        let Some(score) = score else {
            continue;
        };
        match best {
            None => {
                best = Some((app, score));
                tied = false;
            }
            Some((_, current)) if score < current => {
                best = Some((app, score));
                tied = false;
            }
            Some((_, current)) if score == current && score > 0 => tied = true,
            _ => {}
        }
    }
    if tied {
        None
    } else {
        best.map(|(app, _)| app)
    }
}

pub fn find_installed<'a>(
    catalog: &'a [AppRef],
    name: Option<&str>,
    bundle: Option<&str>,
) -> Option<&'a AppRef> {
    if let Some(bundle) = bundle {
        if let Some(hit) = catalog.iter().find(|app| app.bundle_id == bundle) {
            return Some(hit);
        }
    }
    let name = name?;
    find_fuzzy(catalog, name)
}

pub fn build_list(running: &[AppRef], installed: &[AppRef], query: Option<&str>) -> Vec<AppRecord> {
    let needle = query.map(norm);
    let mut seen: Vec<String> = Vec::new();
    let mut out: Vec<AppRecord> = Vec::new();
    for app in running {
        if needle.as_ref().is_some_and(|q| !contains_name(app, q)) {
            continue;
        }
        seen.push(app.bundle_id.clone());
        out.push(AppRecord {
            name: app.name.clone(),
            bundle_id: app.bundle_id.clone(),
            running: true,
        });
    }
    for app in installed {
        if seen.contains(&app.bundle_id) {
            continue;
        }
        if needle.as_ref().is_some_and(|q| !contains_name(app, q)) {
            continue;
        }
        out.push(AppRecord {
            name: app.name.clone(),
            bundle_id: app.bundle_id.clone(),
            running: false,
        });
    }
    out.truncate(MAX_APP_LIST);
    out
}

pub fn find_running<'a>(
    running: &'a [AppRef],
    name: Option<&str>,
    bundle: Option<&str>,
) -> Option<&'a AppRef> {
    find_installed(running, name, bundle)
}

pub fn handle_apps(bridge: &dyn AppBridge, payload: &AppsPayload) -> crate::Result<OutputPayload> {
    match payload.action {
        AppsAction::List => {
            let apps = build_list(
                &bridge.running(),
                &bridge.installed(),
                payload.query.as_deref(),
            );
            Ok(OutputPayload::Apps(AppsOutput { apps }))
        }
        AppsAction::Open => {
            let catalog = bridge.installed();
            match find_installed(
                &catalog,
                payload.name.as_deref(),
                payload.bundle_id.as_deref(),
            ) {
                None => Ok(OutputPayload::text(format!(
                    "no encuentro «{}» entre las apps instaladas",
                    payload.name.as_deref().unwrap_or("?")
                ))?),
                Some(target) => match bridge.open(target) {
                    Ok(()) => Ok(OutputPayload::text(format!("Abierta «{}»", target.name))?),
                    Err(err) => Ok(OutputPayload::text(format!(
                        "no se pudo abrir «{}»: {err}",
                        target.name
                    ))?),
                },
            }
        }
        AppsAction::Close => {
            let running = bridge.running();
            let installed = bridge.installed();
            let target = find_running(
                &running,
                payload.name.as_deref(),
                payload.bundle_id.as_deref(),
            )
            .or_else(|| {
                find_installed(
                    &installed,
                    payload.name.as_deref(),
                    payload.bundle_id.as_deref(),
                )
            });
            let Some(target) = target else {
                return OutputPayload::text(format!(
                    "«{}» no está abierta",
                    payload.name.as_deref().unwrap_or("?")
                ));
            };
            match bridge.terminate(target) {
                Err(err) => Ok(OutputPayload::text(format!(
                    "no se pudo cerrar «{}»: {err}",
                    target.name
                ))?),
                Ok(CloseOutcome::Gone) => {
                    Ok(OutputPayload::text(format!("Cerrada «{}»", target.name))?)
                }
                Ok(CloseOutcome::NotRunning) => Ok(OutputPayload::text(format!(
                    "«{}» no está abierta",
                    target.name
                ))?),
                Ok(CloseOutcome::StillPresent) => Ok(OutputPayload::text(format!(
                    "«{}» sigue abierta (¿tiene cambios sin guardar?); no la fuerzo",
                    target.name
                ))?),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn app(name: &str, id: &str) -> AppRef {
        AppRef {
            name: name.into(),
            bundle_id: id.into(),
            url: format!("file:///Applications/{name}.app"),
            aliases: Vec::new(),
        }
    }

    fn app_with_aliases(name: &str, id: &str, aliases: &[&str]) -> AppRef {
        AppRef {
            aliases: aliases.iter().map(|value| (*value).to_owned()).collect(),
            ..app(name, id)
        }
    }

    #[test]
    fn resuelve_por_nombre_sin_sufijo_y_ignorando_mayusculas() {
        let catalog = vec![app("Spotify", "com.spotify.client")];
        let hit = find_installed(&catalog, Some("  spotify.app  "), None).unwrap();
        assert_eq!(hit.bundle_id, "com.spotify.client");
    }

    #[test]
    fn resuelve_por_bundle_id_directo() {
        let catalog = vec![app("Mail", "com.apple.mail")];
        assert!(find_installed(&catalog, None, Some("com.apple.mail")).is_some());
    }

    #[test]
    fn resuelve_alias_localizado_sin_espacios_ni_acentos() {
        let catalog = vec![app_with_aliases(
            "Buscar",
            "com.apple.findmy",
            &["FindMy", "Find My"],
        )];
        for name in ["buscar", "Find My", "findmy", "  BUSCAR.app "] {
            let hit = find_installed(&catalog, Some(name), None)
                .unwrap_or_else(|| panic!("no resolvió {name}"));
            assert_eq!(hit.bundle_id, "com.apple.findmy");
        }
        let music = vec![app_with_aliases("Música", "com.apple.Music", &["Music"])];
        assert!(find_installed(&music, Some("musica"), None).is_some());
    }

    #[test]
    fn resuelve_erratas_y_transposiciones_razonables() {
        let catalog = vec![
            app("Atlas", "com.atlas.next"),
            app("Safari", "com.apple.Safari"),
            app("Spotify", "com.spotify.client"),
        ];
        for name in ["atkas", "altas", "atla", " ATLAS "] {
            let hit = find_installed(&catalog, Some(name), None)
                .unwrap_or_else(|| panic!("no resolvió {name}"));
            assert_eq!(hit.bundle_id, "com.atlas.next", "con {name}");
        }
        assert_eq!(
            find_installed(&catalog, Some("safary"), None)
                .unwrap()
                .bundle_id,
            "com.apple.Safari"
        );
        // El nombre corto no se pega a otra app solo por parecerse.
        let with_gmail = vec![app("Gmail", "com.google.Gmail")];
        assert!(find_installed(&with_gmail, Some("mail"), None).is_none());
        // Pero sí admite omitir una letra si comparte la inicial.
        let qoder = vec![app("Qoder", "com.qoder.desktop")];
        assert_eq!(
            find_installed(&qoder, Some("qodr"), None).unwrap().name,
            "Qoder"
        );
        assert!(find_installed(&catalog, Some("x"), None).is_none());
    }

    #[test]
    fn nombre_ambiguo_no_elige_a_ciegas() {
        let duplicated = vec![
            app("Atlas", "com.atlas.next"),
            app("Atlas", "com.otro.atlas"),
        ];
        // Mismo nombre exacto: se queda el primero.
        assert_eq!(
            find_installed(&duplicated, Some("atlas"), None)
                .unwrap()
                .bundle_id,
            "com.atlas.next"
        );
        let ambiguous = vec![
            app("Atlanta", "com.a.atlanta"),
            app("Atlante", "com.b.atlante"),
        ];
        // «atlanto» dista lo mismo de ambas: mejor no actuar.
        assert!(find_installed(&ambiguous, Some("atlanto"), None).is_none());
    }

    #[test]
    fn lista_filtra_por_alias() {
        let installed = vec![app_with_aliases(
            "Buscar",
            "com.apple.findmy",
            &["FindMy", "Find My"],
        )];
        let list = build_list(&[], &installed, Some("find my"));
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].bundle_id, "com.apple.findmy");
        assert_eq!(list[0].name, "Buscar");
    }

    #[test]
    fn nombre_inexistente_devuelve_none() {
        let catalog = vec![app("Mail", "com.apple.mail")];
        assert!(find_installed(&catalog, Some("Gimp"), None).is_none());
    }

    #[test]
    fn lista_prioriza_en_ejecucion_sin_duplicados() {
        let running = vec![app("Spotify", "com.spotify.client")];
        let installed = vec![
            app("Spotify", "com.spotify.client"),
            app("Mail", "com.apple.mail"),
        ];
        let list = build_list(&running, &installed, None);
        assert_eq!(list[0].name, "Spotify");
        assert!(list[0].running);
        assert_eq!(
            list.iter()
                .filter(|a| a.bundle_id == "com.spotify.client")
                .count(),
            1
        );
    }

    #[test]
    fn lista_se_filtra_por_query() {
        let installed = vec![
            app("Mail", "com.apple.mail"),
            app("Safari", "com.apple.safari"),
        ];
        let list = build_list(&[], &installed, Some("saf"));
        assert_eq!(list.len(), 1);
        assert_eq!(list[0].name, "Safari");
    }

    #[test]
    fn lista_corta_a_treinta() {
        let installed: Vec<AppRef> = (0..40)
            .map(|i| app(&format!("App{i}"), &format!("id{i}")))
            .collect();
        assert_eq!(build_list(&[], &installed, None).len(), MAX_APP_LIST);
    }

    struct FakeBridge {
        running: Vec<AppRef>,
        installed: Vec<AppRef>,
        open_result: Result<(), String>,
        close_result: Result<CloseOutcome, String>,
    }
    impl AppBridge for FakeBridge {
        fn running(&self) -> Vec<AppRef> {
            self.running.clone()
        }
        fn installed(&self) -> Vec<AppRef> {
            self.installed.clone()
        }
        fn open(&self, _: &AppRef) -> Result<(), String> {
            self.open_result.clone()
        }
        fn terminate(&self, _: &AppRef) -> Result<CloseOutcome, String> {
            self.close_result.clone()
        }
    }
    fn payload(action: AppsAction, name: Option<&str>, query: Option<&str>) -> AppsPayload {
        AppsPayload {
            action,
            name: name.map(str::to_owned),
            bundle_id: None,
            query: query.map(str::to_owned),
        }
    }

    #[test]
    fn open_exitoso_da_texto_abierta() {
        let bridge = FakeBridge {
            running: vec![],
            installed: vec![app("Spotify", "com.spotify.client")],
            open_result: Ok(()),
            close_result: Ok(CloseOutcome::Gone),
        };
        let out = handle_apps(&bridge, &payload(AppsAction::Open, Some("Spotify"), None)).unwrap();
        assert_eq!(out.text_value(), Some("Abierta «Spotify»"));
    }

    #[test]
    fn open_sin_encontrar_no_abre() {
        let bridge = FakeBridge {
            running: vec![],
            installed: vec![app("Mail", "com.apple.mail")],
            open_result: Ok(()),
            close_result: Ok(CloseOutcome::Gone),
        };
        let out = handle_apps(&bridge, &payload(AppsAction::Open, Some("Gimp"), None)).unwrap();
        assert!(out.text_value().unwrap().contains("no encuentro"));
    }

    #[test]
    fn close_sigue_abierta_no_fuerza() {
        let bridge = FakeBridge {
            running: vec![app("Mail", "com.apple.mail")],
            installed: vec![],
            open_result: Ok(()),
            close_result: Ok(CloseOutcome::StillPresent),
        };
        let out = handle_apps(&bridge, &payload(AppsAction::Close, Some("Mail"), None)).unwrap();
        assert!(
            out.text_value().unwrap().contains("no la fuerzos")
                || out.text_value().unwrap().contains("sigue abierta")
        );
    }

    #[test]
    fn close_no_abierta_no_afirma_cierre() {
        let bridge = FakeBridge {
            running: vec![],
            installed: vec![app("Mail", "com.apple.mail")],
            open_result: Ok(()),
            close_result: Ok(CloseOutcome::NotRunning),
        };
        let out = handle_apps(&bridge, &payload(AppsAction::Close, Some("Mail"), None)).unwrap();
        assert_eq!(out.text_value(), Some("«Mail» no está abierta"));
    }

    #[test]
    fn list_devuelve_apps_no_texto() {
        let bridge = FakeBridge {
            running: vec![app("Spotify", "com.spotify.client")],
            installed: vec![],
            open_result: Ok(()),
            close_result: Ok(CloseOutcome::Gone),
        };
        match handle_apps(&bridge, &payload(AppsAction::List, None, None)).unwrap() {
            OutputPayload::Apps(out) => assert_eq!(out.apps[0].bundle_id, "com.spotify.client"),
            _ => panic!("esperaba OutputPayload::Apps"),
        }
    }

    #[test]
    fn argumentos_apps_ruedan_por_serde_sin_roubar_otras_ramas() {
        let json = r#"{"action":"list","query":"saf"}"#;
        let args: crate::wire::ToolArguments = serde_json::from_str(json).unwrap();
        assert!(matches!(&args, crate::wire::ToolArguments::Apps(payload)
            if payload.action == AppsAction::List
                && payload.query.as_deref() == Some("saf")));
        let back = serde_json::to_string(&args).unwrap();
        let again: crate::wire::ToolArguments = serde_json::from_str(&back).unwrap();
        assert_eq!(args, again);
    }

    #[test]
    fn salida_apps_serializa_en_camelcase_exacta() {
        let out = OutputPayload::Apps(AppsOutput {
            apps: vec![AppRecord {
                name: "Spotify".into(),
                bundle_id: "com.spotify.client".into(),
                running: true,
            }],
        });
        let json = serde_json::to_string(&out).unwrap();
        assert_eq!(
            json,
            r#"{"apps":[{"name":"Spotify","bundleId":"com.spotify.client","running":true}]}"#
        );
        let back: OutputPayload = serde_json::from_str(&json).unwrap();
        assert_eq!(out, back);
    }
}
