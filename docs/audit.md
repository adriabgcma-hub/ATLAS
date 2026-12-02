# Auditoría y pruebas del sistema (2026-11-30)

Registro de la auditoría completa pedida por el usuario: limpiar la
documentación, probar todo el sistema e implementar herramientas útiles, sin
consultas intermedias. Todo lo aplicado es reversible (ver §6).

## 1. Alcance

- Revisión de las suites existentes y ejecución completa (Python, Rust, web,
  scripts).
- Pruebas en vivo del hub: relay, panel, unidades, recursos, térmica y agenda.
- Detección y corrección de un cuelgue real en la agenda CalDAV.
- Limpieza de afirmaciones obsoletas en la documentación.
- Herramienta nueva de auditoría de solo lectura.

## 2. Herramienta nueva: `server/audit_hub.py`

Auditor de solo lectura pensado para ejecutarse desde el Mac contra el relay:

```bash
python3 server/audit_hub.py            # atlas-hub.local:8765
python3 server/audit_hub.py --host atlas-hub.local --port 8765 --timeout 6
```

- Resuelve el nombre **IPv4 primero** (mDNS anuncia `atlas-hub.local` como IPv6
  link-local, que no responde) manteniendo el nombre en la cabecera `Host`.
- Comprueba: `/v1/health`, `/v1/system`, `/v1/thermal`,
  `/v1/thermal/history`, `/v1/hub`, `/v1/session`, `/v1/logs`,
  `/v1/calendar/upcoming`, contratos de error (`bad_hours`, `bad_tail`,
  `bad_kind`, `empty_message`, 404), CORS (origen permitido y ajeno), panel
  `/panel/` + assets, umbrales de memoria/disco/temperatura, frescura del
  snapshot y fugas de secretos (patrón de token de bot y marcadores de `.env`).
- Salida `[OK]/[WARN]/[FAIL]`, resumen y código de salida 1 si hay algún FAIL.
- Funciones puras testeadas en `server/test_audit_hub.py` (21 pruebas).

## 3. Pruebas ejecutadas (2026-11-30)

| Suite | Comando | Resultado |
|---|---|---|
| Python (relay, térmica, calendario, Hefesto, auditor) | `python3 -m unittest discover -p "test_*.py"` (en `server/`) | **320 OK** en ~11,4 s |
| Rust workspace | `cargo test --workspace` | **4 OK**, 2 ignoradas (pruebas reales que reinician el relay) |
| Web (Vitest) | `npm run test` | **61 OK** (7 ficheros) |
| TypeScript panel | `npx tsc --noEmit` (en `apps/panel`) | OK |
| Build frontal principal | `npm run build` | OK |
| ESLint | `npm run lint` | OK |
| Sintaxis de scripts | `bash -n` sobre 12 scripts de `scripts/` y `deploy/` | OK |
| Auditoría en vivo | `python3 server/audit_hub.py` | **39 OK · 0 WARN · 0 FAIL** |

Comprobaciones en vivo adicionales: Nextcloud 302 / Jellyfin 200; relay 0
reinicios; `atlas-thermal` 0 reinicios y `level: ok`; histórico de 24 h fresco;
CPUQuota ya aplicado (250 %/150 %); backup semanal programado (última pasada
2026-11-29); Cockpit por socket en 9090.

## 4. Hallazgos y correcciones

### 4.1 Agenda CalDAV colgada (corregido)

`GET /v1/calendar/upcoming` no respondía (>40 s con `curl`) mientras
`/v1/calendar/calendars` iba en 0,27 s. Causa: por cada calendario se hacía
PROPFIND + **un GET por evento**, y Nextcloud tarda ~300 ms por GET; además
`trashbin` se trataba como calendario y no había plazo global.

Medido por calendario (`days=7`, antes → después):

| Calendario | Antes | Después |
|---|---|---|
| Exámenes | 20,1 s (plazo) | 0,64 s |
| Eventos | 18,5 s (1 evento) | 0,60 s (4 eventos) |
| Horario / Deberes | 5,5 / 6,4 s | ~0,60 s |
| Resto | 0,7–2,0 s | ~0,60 s |
| **Total 7 días** | 20 s sin completar | **4,3 s** (0,2 s con caché) |

Correcciones aplicadas:

- `REPORT calendar-query` con `time-range` por calendario: una petición trae
  los cuerpos (`calendar-data`); si el servidor no lo soporta, fallback al
  PROPFIND + GET anterior.
- `trashbin` se omite (se anuncia como calendario pero no lo es).
- Presupuesto total de 20 s y timeout por petición (6 s GET / 10 s REPORT);
  los calendarios que no quepan se omiten en vez de colgar la ruta.
- Filtro opcional `?calendar=ID` en la ruta y caché por `(days, calendar)`.

### 4.2 Cockpit «inactivo» (aclarado)

`cockpit.service` aparece `inactive` y el auditor lo marcaba como WARN: es un
**falso positivo**. `cockpit.socket` está activo en 9090 y arranca el servicio
al conectar. Se retiró la comprobación y se documentó en `atlas-hub.md` §4.

### 4.3 Documentación obsoleta (corregido)

- `architecture.md`: decía que Cmd+W «oculta» la ventana; la destruye.
- `panel-app-plan.md`: la confirmación visual del panel figuraba pendiente.
- `atlas-hub.md`: referencias a iCloud en el troubleshooting y a la prohibición
  de martillear iCloud; la agenda ya es Nextcloud.
- `relay-api.md`: la descripción de `upcoming` decía «solo iCloud» y
  «PROPFIND + GET (~10 s)»; actualizada a Nextcloud + REPORT y plazo.

### 4.4 Observación sin acción

La sesión activa del relay está en `failed` (último mensaje del usuario sin
respuesta del asistente). Es coherente con peticiones cortadas por los
reinicios del relay durante el despliegue; el estado vuelve a `completed` con
la siguiente petición correcta. No se modifica nada.

## 5. Cambios aplicados (commits)

- `283160c` — `fix(relay): acota /v1/calendar/upcoming y añade auditor del hub`
- `4d3dae9` — `docs: corrige estados obsoletos del panel y de Cockpit`
- `11cf64c` — `feat(relay): filtro por calendario en /v1/calendar/upcoming`
- `f248113` — `perf(relay): upcoming usa REPORT con time-range y mantiene el fallback`
- Commit de documentación de esta auditoría (sección nueva + índice +
  `implemented.md`).

El relay se desplegó con `./scripts/deploy-relay.sh` tras cada cambio de
`server/`; no se tocaron unidades systemd, contenedores ni datos.

## 6. Cómo deshacer

Todo es aditivo o reversible con Git:

```bash
git revert f248113 11cf64c 4d3dae9 283160c   # en este orden
./scripts/deploy-relay.sh                     # devuelve el relay al código anterior
```

- La herramienta se elimina sola al revertir `283160c` (nada quedó instalado
  fuera del repo).
- Los cambios de documentación de esta auditoría se deshacen revirtiendo su
  commit de docs.
- No hay estado nuevo en el servidor: ni servicios, ni ficheros fuera de
  `/opt/atlas/repo`.

## 7. Observaciones y siguientes pasos

- El descubrimiento CalDAV tarda ~4 s y se cachea 5 min; la agenda completa
  7 días tarda ~4,3 s en frío (0,2 s cacheada). Si molesta, el siguiente paso
  sería consultar calendarios en paralelo (hoy es serie a propósito).
- El plazo de 20 s es una red de seguridad: con el REPORT cada calendario va
  en ~0,6 s, así que no debería recortar resultados.
- Sigue pendiente lo ya declarado en `atlas-hub.md` §12: prueba del iPhone por
  Tailscale, revisión de `tailscaled` y soak térmico opcional.
