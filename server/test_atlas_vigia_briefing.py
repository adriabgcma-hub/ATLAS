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
        next_run = datetime.datetime(2026, 12, 6, 2, 50,
                                     tzinfo=datetime.timezone.utc)
        text = atlas_vigia.compose_briefing(
            events, now, "Europe/Madrid",
            {"relay": "active", "temperature": 47.5,
             "services": {"nextcloud": "up", "jellyfin": "down"}},
            {"kind": "backup.ok", "at": "2026-12-01T03:00:00+00:00",
             "size_text": "237M"},
            {"ssh": 2, "sudo": 1},
            next_backup=next_run, card_present=True)
        self.assertIn("Dentista", text)
        self.assertIn("10:30", text)
        self.assertIn("Relay: activo", text)
        self.assertIn("Servicios: jellyfin down, nextcloud up", text)
        self.assertIn("Backup: OK", text)
        self.assertIn("237M", text)
        self.assertIn("próximo dom 06/12 03:50", text)
        self.assertIn("Unidad ATLASBACKUP conectada", text)

    def test_sin_eventos_lo_dice(self):
        now = datetime.datetime(2026, 12, 3, 7, 30, tzinfo=TZ)
        text = atlas_vigia.compose_briefing(
            [], now, "Europe/Madrid", {}, None, {})
        self.assertIn("Sin eventos", text)
        self.assertIn("sin datos en el journal", text)

    def test_backup_omitido_y_sin_tarjeta(self):
        now = datetime.datetime(2026, 12, 3, 7, 30, tzinfo=TZ)
        next_run = datetime.datetime(2026, 12, 6, 2, 50,
                                     tzinfo=datetime.timezone.utc)
        text = atlas_vigia.compose_briefing(
            [], now, "Europe/Madrid", {},
            {"kind": "backup.skipped",
             "at": "2026-12-01T03:00:00+00:00", "reason": "no_card"}, {},
            next_backup=next_run, card_present=False,
            last_ok={"kind": "backup.ok",
                     "at": "2026-11-20T03:00:00+00:00"})
        self.assertIn("OMITIDO", text)
        self.assertIn("no había ninguna unidad", text)
        self.assertIn("no conectada", text)
        self.assertIn("Sin backup correcto desde hace", text)

    def test_rotacion_de_hoy(self):
        now = datetime.datetime(2026, 12, 6, 7, 30, tzinfo=TZ)
        text = atlas_vigia.compose_briefing(
            [], now, "Europe/Madrid", {}, None, {},
            rotation=("SD", "USB", "10:00"))
        self.assertIn("Rotación hoy a las 10:00", text)
        self.assertIn("conecta la unidad SD", text)
