import datetime
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import atlas_notify
import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send_all(self, text):
        self.sent.append(text)
        return 1


class HealthTests(unittest.TestCase):
    def make(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = atlas_vigia.StateDB(str(Path(tmp.name) / "v.db"))
        self.addCleanup(state.close)
        cfg = atlas_vigia.load_config("/no/existe")
        notifier = FakeNotifier()
        vigia = atlas_vigia.Vigia(cfg, state, notifier)
        return vigia, state, notifier

    def test_formato_servicio(self):
        self.assertEqual(atlas_notify.format_event(
            "health.service", {"name": "nextcloud", "state": "down"}),
            "Servicio caído: nextcloud (no responde).")
        self.assertEqual(atlas_notify.format_event(
            "health.service", {"name": "nextcloud", "state": "up"}),
            "Servicio recuperado: nextcloud.")

    def test_primera_lectura_no_avisa_y_transiciona(self):
        vigia, state, notifier = self.make()
        now = datetime.datetime(2026, 12, 5, 12, tzinfo=TZ)
        with mock.patch.object(atlas_vigia, "_service_probes",
                               return_value={"nextcloud": "down"}):
            vigia.health_check(now)
            self.assertEqual(notifier.sent, [])
            vigia.health_check(now)
            self.assertEqual(notifier.sent, [])
        with mock.patch.object(atlas_vigia, "_service_probes",
                               return_value={"nextcloud": "up"}):
            vigia.health_check(now)
        self.assertIn("recuperado", notifier.sent[-1])

    def test_caida_avisa_una_sola_vez(self):
        vigia, state, notifier = self.make()
        now = datetime.datetime(2026, 12, 5, 12, tzinfo=TZ)
        with mock.patch.object(atlas_vigia, "_service_probes",
                               return_value={"nextcloud": "up"}):
            vigia.health_check(now)
        with mock.patch.object(atlas_vigia, "_service_probes",
                               return_value={"nextcloud": "down"}):
            vigia.health_check(now)
            vigia.health_check(now)
        self.assertEqual(
            len([t for t in notifier.sent if "caído" in t]), 1)

    def test_disco_bajo_tras_dos_lecturas(self):
        vigia, state, notifier = self.make()
        resources = {"disk_free_b": 10_000_000_000, "mem_used_pct": 50}
        with mock.patch.object(atlas_vigia.thermal, "resources",
                               return_value=resources), \
                mock.patch.object(atlas_vigia, "_service_probes",
                                  return_value={}):
            now = datetime.datetime(2026, 12, 5, 12, tzinfo=TZ)
            vigia.health_check(now)
            self.assertFalse(state.meta_get("health:disk_low"))
            vigia.health_check(now)
        self.assertTrue(state.meta_get("health:disk_low"))
        self.assertEqual(notifier.sent, [])

    def test_ram_alta_tras_tres_lecturas(self):
        vigia, state, notifier = self.make()
        resources = {"disk_free_b": 50_000_000_000, "mem_used_pct": 95}
        with mock.patch.object(atlas_vigia.thermal, "resources",
                               return_value=resources), \
                mock.patch.object(atlas_vigia, "_service_probes",
                                  return_value={}):
            now = datetime.datetime(2026, 12, 5, 12, tzinfo=TZ)
            for _ in range(2):
                vigia.health_check(now)
            self.assertFalse(state.meta_get("health:ram_high"))
            vigia.health_check(now)
        self.assertTrue(state.meta_get("health:ram_high"))
        self.assertEqual(notifier.sent, [])

    def test_resumen_muestra_salud_y_avisos(self):
        now = datetime.datetime(2026, 12, 5, 7, 30, tzinfo=TZ)
        text = atlas_vigia.compose_briefing(
            [], now, "Europe/Madrid",
            {"relay": "active", "temperature": 47.5,
             "services": {"nextcloud": "up"},
             "disk_free_gb": 18, "ram_used_pct": 92},
            None, {},
            health_flags={"disk_low": True, "ram_high": True,
                          "disk_threshold_gb": 20, "ram_threshold_pct": 90})
        self.assertIn("Salud: relay activo", text)
        self.assertIn("disco 18 GB libres", text)
        self.assertIn("RAM 92 %", text)
        self.assertIn("Disco bajo: 18 GB libres (umbral 20)", text)
        self.assertIn("RAM alta: 92 % (umbral 90)", text)


if __name__ == "__main__":
    unittest.main()
