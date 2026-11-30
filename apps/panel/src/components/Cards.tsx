import { useState } from 'react'
import type { ChangeEvent } from 'react'
import type {
  FanCurve, Health, HefestoStatus, Snapshot, Stats, ThermalPoint,
  ThermalSnapshot, Unit,
} from '../api'
import { IN_TAURI } from '../api'
import { dotClass, unitLabel } from './format'
import { openExternal } from '../api'

/* Léxico visual: tarjetas sueltas; nada de framework (tokens en panel.css). */

export function Card({ title, badge, wide, tone, className, children }: {
  title: string; badge?: string; wide?: boolean; tone?: 'err'; className?: string
  children: React.ReactNode
}) {
  const cls = ['card', wide ? 'wide' : '', tone === 'err' ? 'err' : '', className ?? '']
    .filter(Boolean).join(' ')
  return (
    <section className={cls}>
      <h2>{title}{badge ? <span className="badge">{badge}</span> : null}</h2>
      {children}
    </section>
  )
}

export function UnitRow({ unit, onAct }: { unit: Unit; onAct?: (unit: string, verb: string) => void }) {
  const busy = unit.active === 'activating'
  return (
    <div className="row">
      <span className={`dot ${dotClass(unit.active, unit.load)}`}></span>
      <div className="grow">
        <div className="name">{unitLabel(unit.unit)}</div>
        <div className="sub">
          {unit.description ?? '—'}{unit.since ? ` · ${unit.since}` : ''}
          {unit.mem_bytes ? ` · ${(unit.mem_bytes / 1e6).toFixed(0)} MB` : ''}
        </div>
      </div>
      {unit.actionable && onAct && (
        <div className="actions" style={{ display: 'flex', gap: 6 }}>
          {(['start', 'stop', 'restart'] as const).map(verb => (
            <button key={verb} className="btn" disabled={busy}
                    onClick={() => onAct(unit.unit, verb)}>
              {verb}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

export function UnitsCard({ snap, onAct }: { snap: Snapshot; onAct: (unit: string, verb: string) => void }) {
  return (
    <Card title="Servicios (systemd)" badge={snap.units.length + ' unidades'}>
      {snap.units.map(u => <UnitRow key={u.unit} unit={u} onAct={onAct} />)}
    </Card>
  )
}

/** Sondas HTTP de los servicios del hub (Nextcloud, Jellyfin…) + acceso a Cockpit. */
export function ServicesCard({ snap }: { snap: Snapshot }) {
  // Tolerante con relays antiguos que aún no publican `services`.
  const services = snap.services ?? []
  return (
    <Card title="Servicios" badge={`${services.length} sondas`}>
      {services.map(s => (
        <div className="row" key={s.name}>
          <span className={`dot ${s.up ? 'ok' : 'dim'}`}></span>
          <div className="grow">
            <div className="name">{s.name}</div>
            <div className="sub">{s.up ? 'activo' : 'sin respuesta'}</div>
          </div>
        </div>
      ))}
      <div style={{ marginTop: 8 }}>
        <a className="btn" href="https://atlas-hub:9090" target="_blank" rel="noreferrer"
           style={{ display: 'inline-block', textDecoration: 'none' }}
           onClick={(e) => { e.preventDefault(); openExternal('https://atlas-hub:9090') }}>
          Abrir Cockpit
        </a>
      </div>
    </Card>
  )
}

export function PortsCard({ snap }: { snap: Snapshot }) {
  return (
    <Card title="Puertos a la escucha" badge={String(snap.ports.length)}>
      <div>
        {snap.ports.map(p => (
          <span key={p.port} className="chip">{p.port}<small>{p.service ?? p.address}</small></span>
        ))}
      </div>
    </Card>
  )
}

export function RelayCard({ health, stats, relayUnit }: {
  health: Health | null; stats: Stats | null; relayUnit: Unit | undefined
}) {
  const usage = stats?.token_usage
  return (
    <Card title="Relay Atlas" wide badge={`llm: ${health?.llm ?? '—'} · cal: ${health?.calendar ?? '—'}`}>
      <div className="row">
        <span className={`dot ${health?.telegram === 'enabled' ? 'ok' : 'dim'}`}></span>
        <div className="grow">
          <div className="name">
            Telegram {health?.telegram ?? '—'}
            {health?.bot?.username ? ` · @${health.bot.username}` : ''}
          </div>
          <div className="sub">
            {relayUnit?.since ? `arrancado ${relayUnit.since}` : 'unidad no vista'}
            {relayUnit?.mem_bytes ? ` · ${(relayUnit.mem_bytes / 1e6).toFixed(1)} MB` : ''}
          </div>
        </div>
        <span className={`state-chip ${health && health.inflight > 0 ? 'warn' : 'on'}`}>
          {health ? `vuelo ${health.inflight} · cola ${health.queue}` : '—'}
        </span>
      </div>
      <div className="metrics">
        <div className="metric"><div className="k">Proveedor LLM</div>
          <div className="v">{health?.llm ?? '—'}</div></div>
        <div className="metric"><div className="k">Calendario</div>
          <div className="v">{health?.calendar ?? '—'}</div></div>
        <div className="metric"><div className="k">Llamadas LLM</div>
          <div className="v">{usage?.calls ?? 0}</div></div>
        <div className="metric"><div className="k">Tokens total</div>
          <div className="v">{(usage?.total ?? 0).toLocaleString('es-ES')}</div></div>
        <div className="metric"><div className="k">Events buffer</div>
          <div className="v">{health?.events ?? 0}</div></div>
      </div>
      {usage && Object.entries(usage.by_model).length > 0 && (
        <div style={{ marginTop: 6 }}>
          {Object.entries(usage.by_model).map(([model, m]) => (
            <span key={model} className="chip">{model}<small>{m.total.toLocaleString('es-ES')} tok</small></span>
          ))}
        </div>
      )}
    </Card>
  )
}

export function PeticionesCard({ health, session, onCancelAll }: {
  health: Health | null
  session: import('../api').SessionResp | null
  onCancelAll: () => void
}) {
  const msgs = session?.session?.messages ?? []
  const state = session?.session?.state ?? 'idle'
  const chip = ['idle', 'completed', 'failed', 'cancelled'].includes(state) ? '' : 'warn'
  return (
    <Card title="Peticiones" wide badge={state}>
      <div className="row">
        <span className={`state-chip ${chip}`}>{state}</span>
        {health && health.inflight > 0 && (
          <button className="btn danger" onClick={onCancelAll}>cancelar en vuelo ({health.inflight})</button>
        )}
      </div>
      {msgs.length === 0 && <div className="empty">Sin mensajes en la sesión activa.</div>}
      <div className="msg-list">
        {msgs.slice(-12).map(m => (
          <div className="row" key={m.requestId + m.role}>
            <span className={`state-chip ${m.role === 'user' ? 'on' : ''}`}>
              {m.role === 'user'
                ? (m.source === 'telegram' ? 'TG · TÚ' : 'TÚ')
                : 'ATLAS'}
            </span>
            <div className="grow">
              <div className="sub" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                {m.content.length > 140 ? m.content.slice(0, 140) + '…' : m.content}
              </div>
            </div>
          </div>
        ))}
      </div>
    </Card>
  )
}

export function LogsCard({ lines, total }: { lines: string[]; total: number }) {
  return (
    <Card title="Log del relay" wide className="log-card" badge={`${lines.length} lineas · ${total} en total`}>
      <pre className="logs">{lines.join('\n') || 'Log vacío.'}</pre>
    </Card>
  )
}

export function ConfirmCard({ summary, resolving, onDecide }: {
  summary: string
  resolving: boolean
  onDecide: (decision: 'allow_once' | 'deny') => void
}) {
  return (
    <div className="confirm-card">
      <h3>Acción del panel — requiere confirmación</h3>
      <p>{summary}</p>
      <div className="actions">
        <button className="btn deny" disabled={resolving} onClick={() => onDecide('deny')}>Denegar</button>
        <button className="btn allow" disabled={resolving} onClick={() => onDecide('allow_once')}>Permitir una vez</button>
      </div>
    </div>
  )
}

/** Doble confirmación para reiniciar el relay desde la app macOS. */
export function RestartCard({ step, busy, onCancel, onNext, onRestart }: {
  step: 1 | 2
  busy: boolean
  onCancel: () => void
  onNext: () => void
  onRestart: () => void
}) {
  const final = step === 2
  return (
    <div className="confirm-card">
      <h3>{final ? 'Confirmación final' : 'Reiniciar el relay'}</h3>
      <p>
        {final
          ? 'Se ejecutará ahora el reinicio por SSH con la clave restringida del panel. ¿Seguro?'
          : 'Se reiniciará atlas-relay.service en atlas-hub. El panel y el frontal quedarán sin conexión unos segundos.'}
      </p>
      <div className="actions">
        <button className="btn deny" disabled={busy} onClick={onCancel}>Cancelar</button>
        {final ? (
          <button className="btn danger" disabled={busy} onClick={onRestart}>
            {busy ? 'Reiniciando…' : 'Sí, reiniciar'}
          </button>
        ) : (
          <button className="btn allow" disabled={busy} onClick={onNext}>Continuar</button>
        )}
      </div>
    </div>
  )
}

const celsius = (value: number | null | undefined) =>
  value == null ? '—' : value.toFixed(1).replace('.', ',')

function Sparkline({ points }: { points: ThermalPoint[] }) {
  const values = points
    .map(p => p.pkg)
    .filter((v): v is number => v != null && Number.isFinite(v))
  if (values.length < 2) return <div className="empty">Sin histórico todavía.</div>
  const min = Math.min(...values) - 2
  const max = Math.max(...values) + 2
  const span = Math.max(4, max - min)
  const step = 100 / (values.length - 1)
  const path = values
    .map((v, i) => `${(i * step).toFixed(2)},${(100 - ((v - min) / span) * 100).toFixed(2)}`)
    .join(' ')
  return (
    <svg className="spark" viewBox="0 0 100 100" preserveAspectRatio="none"
         role="img" aria-label="Histórico de temperatura">
      <polyline points={path} fill="none" stroke="currentColor" strokeWidth="1.6"
                vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

/** KPI de temperatura: compacto en la fila de KPIs; el detalle se abre al
 *  pasar el ratón o al hacer clic (el clic lo fija). */
export function ThermalKpi({ thermal, history, onEdit }: {
  thermal: ThermalSnapshot | null
  history: ThermalPoint[]
  onEdit: () => void
}) {
  const [hovered, setHovered] = useState(false)
  const [pinned, setPinned] = useState(false)
  const open = hovered || pinned
  const level = thermal?.alerts?.level ?? 'sin datos'
  const pkg = thermal?.cpu.package_c ?? null
  const fan = thermal?.fan
  const curve = thermal?.curve ?? {}
  const bat = thermal?.battery
  return (
    <div className={`kpi thermal-kpi${open ? ' open' : ''}`}
         role="button" tabIndex={0} aria-expanded={open}
         onMouseEnter={() => setHovered(true)}
         onMouseLeave={() => setHovered(false)}
         onClick={() => setPinned(value => !value)}
         onKeyDown={event => {
           if (event.key === 'Enter' || event.key === ' ') {
             event.preventDefault()
             setPinned(value => !value)
           }
         }}>
      <div className="kpi-k">Temperatura</div>
      <div className="kpi-v">
        {pkg == null ? '—' : pkg.toFixed(0)}<small>°C</small>
      </div>
      <div className="kpi-sub">{fan?.rpm ?? '—'} RPM · {level}</div>
      {open && (
        <div className="kpi-detail-wrap">
          <div className="thermal-detail">
            <div className="metrics">
              <div className="metric"><div className="k">CPU</div>
                <div className="v">{celsius(pkg)} °C</div></div>
              <div className="metric"><div className="k">PCH</div>
                <div className="v">{celsius(thermal?.pch?.celsius)} °C</div></div>
              <div className="metric"><div className="k">Batería</div>
                <div className="v">{celsius(bat?.celsius)} °C</div></div>
              <div className="metric"><div className="k">Ventilador</div>
                <div className="v">{fan?.rpm ?? '—'} <small>RPM</small></div></div>
            </div>
            <Sparkline points={history} />
            <div className="sub">
              Curva {curve.min_fan1_speed ?? '—'}–{curve.max_fan1_speed ?? '—'} RPM ·
              {' '}rampa {curve.low_temp ?? '—'}→{curve.high_temp ?? '—'}→{curve.max_temp ?? '—'} °C ·
              {' '}{fan?.manual === 1 ? 'control mbpfan' : 'control SMC'}
            </div>
            {bat?.health_pct != null && (
              <div className="sub">
                Batería {bat.cap_pct ?? '—'} % · {bat.cycles ?? '—'} ciclos · salud {bat.health_pct} %
              </div>
            )}
            {thermal?.alerts?.services_stopped && (
              <div className="sub">Servicios detenidos por temperatura.</div>
            )}
            {IN_TAURI ? (
              <button className="btn" onClick={event => { event.stopPropagation(); onEdit() }}>
                Ajustar curva
              </button>
            ) : (
              <div className="sub">Ajuste de curva solo en la app de Mac.</div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

/** Editor de la curva del ventilador con doble confirmación (solo app). */
export function CurveEditor({ initial, busy, onCancel, onApply }: {
  initial: FanCurve
  busy: boolean
  onCancel: () => void
  onApply: (curve: FanCurve) => void
}) {
  const [curve, setCurve] = useState<FanCurve>(initial)
  const [step, setStep] = useState<1 | 2>(1)
  const [error, setError] = useState<string | null>(null)

  const change = (key: keyof FanCurve) => (event: ChangeEvent<HTMLInputElement>) => {
    setCurve(prev => ({ ...prev, [key]: Number(event.target.value) }))
    setError(null)
  }

  const validate = (): string | null => {
    if (!(curve.min_rpm >= 1300 && curve.min_rpm <= 3000)) return 'RPM mínimo: 1300–3000'
    if (!(curve.max_rpm >= 3000 && curve.max_rpm <= 6200)) return 'RPM máximo: 3000–6200'
    if (curve.min_rpm >= curve.max_rpm) return 'El RPM mínimo debe ser menor que el máximo'
    if (!(curve.low_temp >= 45 && curve.low_temp <= 70)) return 'low_temp: 45–70 °C'
    if (!(curve.high_temp >= 46 && curve.high_temp <= 80)) return 'high_temp: 46–80 °C'
    if (!(curve.max_temp >= 47 && curve.max_temp <= 85)) return 'max_temp: 47–85 °C'
    if (!(curve.low_temp < curve.high_temp && curve.high_temp < curve.max_temp)) {
      return 'Debe cumplirse low < high < max'
    }
    return null
  }

  const next = () => {
    const problem = validate()
    if (problem) { setError(problem); return }
    setStep(2)
  }

  const final = step === 2
  return (
    <div className="confirm-card">
      <h3>{final ? 'Confirmación final' : 'Curva del ventilador'}</h3>
      {final ? (
        <>
          <p>
            Se aplicará {curve.min_rpm}–{curve.max_rpm} RPM con rampa
            {' '}{curve.low_temp}/{curve.high_temp}/{curve.max_temp} °C.
            mbpfan se reinicia y el ventilador vuelve al control manual.
          </p>
          <div className="actions">
            <button className="btn deny" disabled={busy} onClick={() => setStep(1)}>Volver</button>
            <button className="btn danger" disabled={busy} onClick={() => onApply(curve)}>
              {busy ? 'Aplicando…' : 'Sí, aplicar'}
            </button>
          </div>
        </>
      ) : (
        <>
          <p>
            mbpfan sube por encima de <b>high_temp</b> y llega al máximo en
            {' '}<b>max_temp</b>; <b>low_temp</b> es el suelo de histéresis.
          </p>
          <div className="curve-grid">
            <label>RPM mínimo<input type="number" value={curve.min_rpm} onChange={change('min_rpm')} /></label>
            <label>RPM máximo<input type="number" value={curve.max_rpm} onChange={change('max_rpm')} /></label>
            <label>low_temp °C<input type="number" value={curve.low_temp} onChange={change('low_temp')} /></label>
            <label>high_temp °C<input type="number" value={curve.high_temp} onChange={change('high_temp')} /></label>
            <label>max_temp °C<input type="number" value={curve.max_temp} onChange={change('max_temp')} /></label>
          </div>
          {error && <div className="sub" style={{ color: 'var(--red)' }}>{error}</div>}
          <div className="actions">
            <button className="btn deny" disabled={busy} onClick={onCancel}>Cancelar</button>
            <button className="btn allow" disabled={busy} onClick={next}>Continuar</button>
          </div>
        </>
      )}
    </div>
  )
}

/** Estado de Hefesto y suspensión remota (el relay invalida; no reactiva). */
export function HefestoCard({ status, busy, onSuspend }: {
  status: HefestoStatus | null
  busy: boolean
  onSuspend: () => void
}) {
  const configured = status?.configured ?? false
  const suspended = status?.suspended
  const label = !status
    ? 'Consultando…'
    : !configured
      ? 'Sin configurar'
      : suspended
        ? 'Suspendido'
        : 'Activo'
  return (
    <Card title="Hefesto" badge={configured ? (status!.deviceId ?? '') : '—'}>
      <div className="kpi-row">
        <span className={`relay-led${suspended === false ? ' on' : ''}`} aria-hidden="true" />
        <span>{label}</span>
      </div>
      {configured && suspended === false && (
        <button className="btn danger" onClick={onSuspend} disabled={busy}>
          {busy ? 'Suspendiendo…' : 'Suspender'}
        </button>
      )}
    </Card>
  )
}
