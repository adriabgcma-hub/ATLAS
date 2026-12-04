import datetime
import unittest
from zoneinfo import ZoneInfo

import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


class BriefingTests(unittest.TestCase):
    def test_incluye_agenda_salud_y_backup(self):
        now = datetime.datetime(2026, 12, 3, 7, 30, tzinfo=TZ)
        events = [{"uid": "a", "summary": "Dentista", "calendar": "Casa",
                   "start": "20261203T103000",
                   "start_params": ";TZID=Europe/Madrid", "status": ""}]
        text = atlas_vigia.compose_briefing(
            events, now, "Europe/Madrid",
            {"relay": "active", "temperature": 47.5,
             "services": {"nextcloud": "up", "jellyfin": "down"}},
            {"kind": "backup.ok", "at": "2026-12-01T03:00:00+00:00"},
            {"ssh": 2, "sudo": 1})
        self.assertIn("Dentista", text)
        self.assertIn("10:30", text)
        self.assertIn("Relay: activo", text)
        self.assertIn("Servicios: jellyfin down, nextcloud up", text)
        self.assertIn("Backup", text)

    def test_sin_eventos_lo_dice(self):
        now = datetime.datetime(2026, 12, 3, 7, 30, tzinfo=TZ)
        text = atlas_vigia.compose_briefing(
            [], now, "Europe/Madrid", {}, None, {})
        self.assertIn("Sin eventos", text)
        self.assertIn("sin backup registrado", text)
