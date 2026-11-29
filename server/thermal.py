#!/usr/bin/env python3
"""Estado térmico de atlas-hub (solo stdlib).

Fuente única para dos consumidores:

- `atlas-thermal` (root): muestrea, escribe histórico y estado en
  `/var/lib/atlas-thermal` y ejecuta umbrales/protecciones.
- Relay (usuario `atlas`): lee sysfs y esos ficheros para `/v1/thermal`,
  `/v1/thermal/history` y `/v1/hub` (solo lectura).

Todas las funciones de lectura aceptan rutas base opcionales para poder
probarse con árboles falsos.
"""

from __future__ import annotations

import json
import os
import shutil
import time

SMC_DIR = "/sys/devices/platform/applesmc.768"
HWMON_DIR = "/sys/class/hwmon"
THERMAL_DIR = "/sys/class/thermal"
POWER_DIR = "/sys/class/power_supply"
PSTATE_DIR = "/sys/devices/system/cpu/intel_pstate"
CPUFREQ_DIR = "/sys/devices/system/cpu/cpu0/cpufreq"
MBPFAN_CONF = "/etc/mbpfan.conf"
HISTORY_DIR = os.environ.get("ATLAS_THERMAL_DIR", "/var/lib/atlas-thermal")

CURVE_KEYS = ("min_fan1_speed", "max_fan1_speed", "low_temp", "high_temp",
              "max_temp", "polling_interval")
MAX_HISTORY_HOURS = 168
KEEP_HISTORY_DAYS = 7


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _read_int(path: str) -> int | None:
    raw = _read(path)
    if raw in (None, ""):
        return None
    try:
        return int(float(raw))
    except ValueError:
        return None


def _celsius(raw: int | None) -> float | None:
    return None if raw is None else round(raw / 1000.0, 1)


def iso_utc() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# -- sensores -------------------------------------------------------------

def cpu_temps(hwmon_dir: str = HWMON_DIR) -> list[dict]:
    """Temperaturas de coretemp: package y núcleos."""
    out: list[dict] = []
    try:
        names = sorted(os.listdir(hwmon_dir))
    except OSError:
        return out
    for name in names:
        folder = os.path.join(hwmon_dir, name)
        if _read(os.path.join(folder, "name")) != "coretemp":
            continue
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            continue
        for entry in entries:
            if not (entry.startswith("temp") and entry.endswith("_input")):
                continue
            value = _read_int(os.path.join(folder, entry))
            if value is None:
                continue
            label = _read(os.path.join(folder,
                                       entry.replace("_input", "_label"))) or entry
            out.append({"label": label, "celsius": _celsius(value)})
    return out


def _zones(thermal_dir: str = THERMAL_DIR) -> list[dict]:
    zones: list[dict] = []
    try:
        names = sorted(os.listdir(thermal_dir))
    except OSError:
        return zones
    for name in names:
        if not name.startswith("thermal_zone"):
            continue
        folder = os.path.join(thermal_dir, name)
        zones.append({
            "zone": name,
            "type": _read(os.path.join(folder, "type")),
            "celsius": _celsius(_read_int(os.path.join(folder, "temp"))),
        })
    return zones


def pch_temp(thermal_dir: str = THERMAL_DIR) -> dict | None:
    for zone in _zones(thermal_dir):
        if (zone["type"] or "").startswith("pch_"):
            return {"label": zone["type"], "celsius": zone["celsius"]}
    return None


def battery_temp(thermal_dir: str = THERMAL_DIR) -> float | None:
    for zone in _zones(thermal_dir):
        if zone["type"] == "BAT0":
            return zone["celsius"]
    return None


def battery(power_dir: str = POWER_DIR,
            thermal_dir: str = THERMAL_DIR) -> dict | None:
    base = os.path.join(power_dir, "BAT0")
    if not os.path.isdir(base):
        return None
    full = (_read_int(os.path.join(base, "charge_full"))
            or _read_int(os.path.join(base, "energy_full")))
    design = (_read_int(os.path.join(base, "charge_full_design"))
              or _read_int(os.path.join(base, "energy_full_design")))
    health = round(100.0 * full / design, 1) if full and design else None
    return {
        "celsius": battery_temp(thermal_dir),
        "cap_pct": _read_int(os.path.join(base, "capacity")),
        "status": _read(os.path.join(base, "status")),
        "cycles": _read_int(os.path.join(base, "cycle_count")),
        "health_pct": health,
    }


def fan(smc_dir: str = SMC_DIR) -> dict:
    return {
        "rpm": _read_int(os.path.join(smc_dir, "fan1_input")),
        "manual": _read_int(os.path.join(smc_dir, "fan1_manual")),
        "min_rpm": _read_int(os.path.join(smc_dir, "fan1_min")),
        "max_rpm": _read_int(os.path.join(smc_dir, "fan1_max")),
    }


# -- configuración y límites ---------------------------------------------

def curve(conf: str = MBPFAN_CONF) -> dict:
    values: dict[str, int] = {}
    try:
        with open(conf, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key in CURVE_KEYS:
                    try:
                        values[key] = int(value.split("#")[0].strip())
                    except ValueError:
                        continue
    except OSError:
        return values
    return values


def cpu_limits(pstate_dir: str = PSTATE_DIR,
               cpufreq_dir: str = CPUFREQ_DIR) -> dict:
    return {
        "no_turbo": _read_int(os.path.join(pstate_dir, "no_turbo")),
        "max_perf_pct": _read_int(os.path.join(pstate_dir, "max_perf_pct")),
        "governor": _read(os.path.join(cpufreq_dir, "scaling_governor")),
        "cur_freq_khz": _read_int(os.path.join(cpufreq_dir, "scaling_cur_freq")),
    }


def resources() -> dict:
    data: dict = {}
    try:
        with open("/proc/loadavg", encoding="utf-8") as fh:
            parts = fh.read().split()
        if len(parts) >= 3:
            data["load"] = [float(p) for p in parts[:3]]
    except (OSError, ValueError):
        data["load"] = None
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            info = {}
            for line in fh:
                key, sep, rest = line.partition(":")
                if sep and rest.strip():
                    info[key] = int(rest.split()[0])
        total = info.get("MemTotal", 0)
        avail = info.get("MemAvailable", 0)
        data["mem_total_kb"] = total
        data["mem_available_kb"] = avail
        data["mem_used_pct"] = (round(100 * (total - avail) / total)
                                if total else None)
    except (OSError, ValueError):
        data["mem_total_kb"] = data["mem_available_kb"] = None
        data["mem_used_pct"] = None
    try:
        usage = shutil.disk_usage("/")
        data["disk_total_b"] = usage.total
        data["disk_free_b"] = usage.free
    except OSError:
        data["disk_total_b"] = data["disk_free_b"] = None
    try:
        with open("/proc/uptime", encoding="utf-8") as fh:
            data["uptime_s"] = int(float(fh.read().split()[0]))
    except (OSError, ValueError, IndexError):
        data["uptime_s"] = None
    return data


# -- histórico y estado (escritos por atlas-thermal) ----------------------

def alerts_state(directory: str = HISTORY_DIR) -> dict | None:
    raw = _read(os.path.join(directory, "state.json"))
    if not raw:
        return None
    try:
        state = json.loads(raw)
    except ValueError:
        return None
    return state if isinstance(state, dict) else None


def history(hours: int = 24, directory: str = HISTORY_DIR,
            max_points: int = 720) -> list[dict]:
    cutoff = time.time() - max(1, min(hours, MAX_HISTORY_HOURS)) * 3600
    points: list[dict] = []
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return points
    for name in names:
        if not (name.startswith("history-") and name.endswith(".jsonl")):
            continue
        try:
            with open(os.path.join(directory, name), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(item, dict) and item.get("ts", 0) >= cutoff:
                        points.append(item)
        except OSError:
            continue
    points.sort(key=lambda item: item.get("ts", 0))
    if len(points) > max_points:
        step = max(1, len(points) // max_points + 1)
        reduced = points[::step]
        if reduced[-1] is not points[-1]:
            reduced.append(points[-1])
        points = reduced
    return points


# -- snapshot y resumen ---------------------------------------------------

def snapshot() -> dict:
    temps = cpu_temps()
    package = next((t["celsius"] for t in temps
                    if t["label"] == "Package id 0"), None)
    if package is None and temps:
        package = max(t["celsius"] for t in temps)
    return {
        "generated_at": iso_utc(),
        "cpu": {
            "package_c": package,
            "max_c": max((t["celsius"] for t in temps), default=None),
            "cores": temps,
        },
        "pch": pch_temp(),
        "battery": battery(),
        "fan": fan(),
        "curve": curve(),
        "cpu_limits": cpu_limits(),
        "resources": resources(),
        "alerts": alerts_state(),
    }


def _fmt_c(value: float | None) -> str:
    return "?" if value is None else f"{value:.1f}".replace(".", ",")


def _fmt_gb(value: int | None) -> str:
    return "?" if value is None else str(round(value / 1024 ** 3))


def _fmt_uptime(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    days, rest = divmod(seconds, 86400)
    hours = rest // 3600
    return f"{days} d {hours} h" if days else f"{hours} h"


def hub_summary(snap: dict, system: dict, label: str) -> str:
    """Resumen de texto para el comando /hub (Telegram y app)."""
    cpu = snap.get("cpu") or {}
    pch = snap.get("pch") or {}
    bat = snap.get("battery") or {}
    fan = snap.get("fan") or {}
    curve = snap.get("curve") or {}
    limits = snap.get("cpu_limits") or {}
    res = snap.get("resources") or {}
    alerts = snap.get("alerts") or {}

    lines = [f"atlas-hub · {label}", ""]
    lines.append(
        f"Temperaturas: CPU {_fmt_c(cpu.get('package_c'))} °C · "
        f"PCH {_fmt_c(pch.get('celsius'))} °C · "
        f"batería {_fmt_c(bat.get('celsius'))} °C")
    fan_mode = "manual" if fan.get("manual") == 1 else "automático"
    lines.append(
        f"Ventilador: {fan.get('rpm')} RPM ({fan_mode}) · "
        f"mín {fan.get('min_rpm')} · máx {fan.get('max_rpm')}")
    if curve:
        lines.append(
            f"Curva: {curve.get('min_fan1_speed')}–{curve.get('max_fan1_speed')} RPM · "
            f"{curve.get('low_temp')}/{curve.get('high_temp')}/{curve.get('max_temp')} °C")
    if bat:
        lines.append(
            f"Batería: {bat.get('cap_pct')} % · {bat.get('status')} · "
            f"{bat.get('cycles')} ciclos · salud {bat.get('health_pct')} %")
    load = res.get("load") or [None, None, None]
    load_txt = " ".join("?" if v is None else f"{v:.2f}".replace(".", ",")
                        for v in load)
    lines.append(
        f"Carga: {load_txt} · RAM {res.get('mem_used_pct')} % · "
        f"disco {_fmt_gb(res.get('disk_free_b'))} GB libres · "
        f"uptime {_fmt_uptime(res.get('uptime_s'))}")
    turbo = "off" if limits.get("no_turbo") == 1 else "on"
    lines.append(
        f"CPU: turbo {turbo} · máx {limits.get('max_perf_pct')} % · "
        f"gobernador {limits.get('governor')}")

    services = system.get("services") or []
    units = system.get("units") or []
    parts = []
    for unit in units:
        if unit.get("unit") in ("atlas-relay.service", "mbpfan.service",
                                "atlas-thermal.service"):
            parts.append(f"{unit['unit'].replace('.service', '')} "
                         f"{unit.get('active')}")
    for service in services:
        parts.append(f"{service.get('name')} "
                     f"{'up' if service.get('up') else 'down'}")
    if parts:
        lines.append("Servicios: " + " · ".join(parts))

    level = alerts.get("level", "sin datos")
    flags = []
    if alerts.get("services_stopped"):
        flags.append("servicios detenidos")
    if alerts.get("fan_fault"):
        flags.append("ventilador parado")
    suffix = f" ({', '.join(flags)})" if flags else ""
    lines.append(f"Alertas: {level}{suffix}")
    return "\n".join(lines)