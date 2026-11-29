import json
import os
import tempfile
import time
import unittest

import thermal


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


class ThermalParsingTest(unittest.TestCase):
    def test_cpu_temps_lee_package_y_nucleos(self):
        with tempfile.TemporaryDirectory() as tmp:
            hwmon = os.path.join(tmp, "hwmon")
            core = os.path.join(hwmon, "hwmon4")
            _write(os.path.join(core, "name"), "coretemp\n")
            _write(os.path.join(core, "temp1_label"), "Package id 0\n")
            _write(os.path.join(core, "temp1_input"), "47000\n")
            _write(os.path.join(core, "temp2_label"), "Core 0\n")
            _write(os.path.join(core, "temp2_input"), "46500\n")
            other = os.path.join(hwmon, "hwmon1")
            _write(os.path.join(other, "name"), "pch_wildcat_point\n")
            _write(os.path.join(other, "temp1_input"), "44500\n")
            temps = thermal.cpu_temps(hwmon)
        self.assertEqual(temps, [
            {"label": "Package id 0", "celsius": 47.0},
            {"label": "Core 0", "celsius": 46.5},
        ])

    def test_pch_y_bateria_por_zona(self):
        with tempfile.TemporaryDirectory() as tmp:
            zones = os.path.join(tmp, "thermal")
            _write(os.path.join(zones, "thermal_zone0", "type"),
                   "pch_wildcat_point\n")
            _write(os.path.join(zones, "thermal_zone0", "temp"), "44500\n")
            _write(os.path.join(zones, "thermal_zone1", "type"), "BAT0\n")
            _write(os.path.join(zones, "thermal_zone1", "temp"), "29100\n")
            self.assertEqual(thermal.pch_temp(zones),
                             {"label": "pch_wildcat_point", "celsius": 44.5})
            self.assertEqual(thermal.battery_temp(zones), 29.1)

    def test_battery_salud_y_ciclos(self):
        with tempfile.TemporaryDirectory() as tmp:
            bat = os.path.join(tmp, "BAT0")
            _write(os.path.join(bat, "capacity"), "44\n")
            _write(os.path.join(bat, "status"), "Full\n")
            _write(os.path.join(bat, "cycle_count"), "722\n")
            _write(os.path.join(bat, "charge_full"), "5836000\n")
            _write(os.path.join(bat, "charge_full_design"), "6559000\n")
            zones = os.path.join(tmp, "thermal")
            _write(os.path.join(zones, "thermal_zone1", "type"), "BAT0\n")
            _write(os.path.join(zones, "thermal_zone1", "temp"), "29100\n")
            data = thermal.battery(tmp, zones)
        self.assertEqual(data["cap_pct"], 44)
        self.assertEqual(data["cycles"], 722)
        self.assertEqual(data["celsius"], 29.1)
        self.assertEqual(data["health_pct"], 89.0)

    def test_fan(self):
        with tempfile.TemporaryDirectory() as tmp:
            smc = os.path.join(tmp, "applesmc.768")
            _write(os.path.join(smc, "fan1_input"), "1293\n")
            _write(os.path.join(smc, "fan1_manual"), "1\n")
            _write(os.path.join(smc, "fan1_min"), "1299\n")
            _write(os.path.join(smc, "fan1_max"), "6199\n")
            data = thermal.fan(smc)
        self.assertEqual(data, {"rpm": 1293, "manual": 1,
                                "min_rpm": 1299, "max_rpm": 6199})

    def test_curve_ignora_comentarios_y_claves_desconocidas(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = os.path.join(tmp, "mbpfan.conf")
            _write(conf, "[general]\n# comentario\n"
                         "min_fan1_speed = 1300\nmax_fan1_speed = 6200\n"
                         "low_temp = 45\nhigh_temp = 50\nmax_temp = 80\n"
                         "polling_interval = 2\notra = 99\n")
            data = thermal.curve(conf)
        self.assertEqual(data, {"min_fan1_speed": 1300,
                                "max_fan1_speed": 6200, "low_temp": 45,
                                "high_temp": 50, "max_temp": 80,
                                "polling_interval": 2})

    def test_cpu_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            pstate = os.path.join(tmp, "pstate")
            cpufreq = os.path.join(tmp, "cpufreq")
            _write(os.path.join(pstate, "no_turbo"), "1\n")
            _write(os.path.join(pstate, "max_perf_pct"), "90\n")
            _write(os.path.join(cpufreq, "scaling_governor"), "schedutil\n")
            _write(os.path.join(cpufreq, "scaling_cur_freq"), "2700000\n")
            data = thermal.cpu_limits(pstate, cpufreq)
        self.assertEqual(data["no_turbo"], 1)
        self.assertEqual(data["max_perf_pct"], 90)
        self.assertEqual(data["governor"], "schedutil")


class ThermalHistoryTest(unittest.TestCase):
    def test_history_filtra_y_ordena(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = int(time.time())
            _write(os.path.join(tmp, "history-20261126.jsonl"),
                   json.dumps({"ts": now - 3600, "pkg": 45}) + "\n" +
                   json.dumps({"ts": now - 30 * 86400, "pkg": 99}) + "\n")
            _write(os.path.join(tmp, "history-20261127.jsonl"),
                   json.dumps({"ts": now - 60, "pkg": 47}) + "\n")
            points = thermal.history(24, tmp)
        self.assertEqual([p["pkg"] for p in points], [45, 47])

    def test_history_decima_sin_perder_el_ultimo(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = int(time.time())
            rows = [json.dumps({"ts": now - 100 + i, "pkg": i})
                    for i in range(100)]
            _write(os.path.join(tmp, "history-20261126.jsonl"),
                   "\n".join(rows) + "\n")
            points = thermal.history(24, tmp, max_points=10)
        self.assertLessEqual(len(points), 11)
        self.assertEqual(points[-1]["pkg"], 99)

    def test_alerts_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(thermal.alerts_state(tmp))
            _write(os.path.join(tmp, "state.json"),
                   json.dumps({"level": "warn", "services_stopped": False}))
            self.assertEqual(thermal.alerts_state(tmp)["level"], "warn")


class HubSummaryTest(unittest.TestCase):
    def test_resumen_incluye_datos_clave(self):
        snap = {
            "cpu": {"package_c": 47.0, "max_c": 48.0, "cores": []},
            "pch": {"celsius": 44.5},
            "battery": {"celsius": 29.1, "cap_pct": 44, "status": "Full",
                        "cycles": 722, "health_pct": 89.0},
            "fan": {"rpm": 1293, "manual": 1, "min_rpm": 1299,
                    "max_rpm": 6199},
            "curve": {"min_fan1_speed": 1300, "max_fan1_speed": 6200,
                      "low_temp": 45, "high_temp": 50, "max_temp": 80},
            "cpu_limits": {"no_turbo": 1, "max_perf_pct": 90,
                           "governor": "schedutil"},
            "resources": {"load": [0.1, 0.2, 0.3], "mem_used_pct": 37,
                          "disk_free_b": 94 * 1024 ** 3, "uptime_s": 360000},
            "alerts": {"level": "ok"},
        }
        system = {
            "services": [{"name": "nextcloud", "up": True},
                         {"name": "jellyfin", "up": True}],
            "units": [{"unit": "atlas-relay.service", "active": "active"}],
        }
        text = thermal.hub_summary(snap, system, "29/11 12:34")
        self.assertIn("CPU 47,0 °C", text)
        self.assertIn("Ventilador: 1293 RPM (manual)", text)
        self.assertIn("turbo off", text)
        self.assertIn("nextcloud up", text)
        self.assertIn("Alertas: ok", text)


if __name__ == "__main__":
    unittest.main()