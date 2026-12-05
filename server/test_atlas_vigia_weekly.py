import datetime
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send_all(self, text):
        self.sent.append(text)
        return 1


class WeeklyComposeTests(unittest.TestCase):
    def test_contenido(self):
        now = datetime.datetime(2026, 12, 4, 18, 0, tzinfo=TZ)
        events = [{"uid": "e", "summary": "Cena", "calendar": "Casa",
                   "start": "20261204T200000",
                   "start_params": ";TZID=Europe/Madrid", "status": ""}]
        todos = [{"uid": "t", "summary": "Comprar",
                  "due": "20261206T100000",
                  "due_params": ";TZID=Europe/Madrid", "status": "",
                  "completed": "", "rrule": ""}]
        text = atlas_vigia.compose_weekly(
            events, todos, now, "Europe/Madrid",
            {"relay": "active", "services": {"nextcloud": "up"},
             "disk_free_gb": 45, "ram_used_pct": 62},
            {"kind": "backup.ok", "at": "2026-11-29T02:37:00+00:00",
             "size_text": "251M"},
            {"ssh": 12, "sudo": 4, "relay_restarts": 2, "atlas_silenciado": 0},
            63.0)
        self.assertIn("resumen semanal", text)
        self.assertIn("Cena", text)
        self.assertIn("Recordatorios: 1 esta semana", text)
        self.assertIn("Backup: OK", text)
        self.assertIn("12 ssh", text)
        self.assertIn("temperatura máx. 63", text)
        self.assertNotIn("atlas_silenciado", text)

    def test_sin_agenda_lo_dice(self):
        now = datetime.datetime(2026, 12, 4, 18, 0, tzinfo=TZ)
        text = atlas_vigia.compose_weekly(
            None, [], now, "Europe/Madrid", {}, None, {}, None)
        self.assertIn("Agenda: no disponible", text)

    def test_recorta_e_indica(self):
        now = datetime.datetime(2026, 12, 4, 18, 0, tzinfo=TZ)
        events = [{"uid": str(i), "summary": "Evento " + "X" * 80,
                   "calendar": "Casa", "start": "20261204T200000",
                   "start_params": ";TZID=Europe/Madrid", "status": ""}
                  for i in range(200)]
        text = atlas_vigia.compose_weekly(
            events, [], now, "Europe/Madrid", {}, None, {}, None)
        self.assertLessEqual(len(text), 4000)
        self.assertIn("resumen recortado", text)


class WeeklyScheduleTests(unittest.TestCase):
    def make(self, now, events=None, error=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = atlas_vigia.StateDB(str(Path(tmp.name) / "v.db"))
        self.addCleanup(state.close)
        cfg = atlas_vigia.load_config("/no/existe")
        notifier = FakeNotifier()

        class Client:
            def __init__(self):
                self.calls = []

            def upcoming(self, **kwargs):
                self.calls.append(kwargs)
                if error:
                    raise error
                return events or []

            def todos(self, **kwargs):
                return []

        client = Client()
        vigia = atlas_vigia.Vigia(
            cfg, state, notifier, client=client, tz="Europe/Madrid",
            clock=lambda: now)
        return vigia, state, notifier, client

    def test_envia_el_viernes_a_las_18_una_vez(self):
        now = datetime.datetime(2026, 12, 4, 18, 0, tzinfo=TZ)
        vigia, state, notifier, client = self.make(now)
        vigia.maybe_weekly(now)
        vigia.maybe_weekly(now)
        self.assertEqual(len(notifier.sent), 1)
        self.assertIn("resumen semanal", notifier.sent[0])
        self.assertTrue(state.seen("weekly:2026-12-04"))

    def test_no_envia_antes_de_la_hora_ni_otro_dia(self):
        now = datetime.datetime(2026, 12, 4, 17, 59, tzinfo=TZ)
        vigia, state, notifier, client = self.make(now)
        vigia.maybe_weekly(now)
        self.assertEqual(notifier.sent, [])
        other = datetime.datetime(2026, 12, 3, 18, 0, tzinfo=TZ)
        vigia2, _, notifier2, _ = self.make(other)
        vigia2.maybe_weekly(other)
        self.assertEqual(notifier2.sent, [])

    def test_si_falla_la_agenda_envia_el_resto(self):
        now = datetime.datetime(2026, 12, 4, 18, 0, tzinfo=TZ)
        vigia, state, notifier, client = self.make(
            now, error=RuntimeError("caldav"))
        vigia.maybe_weekly(now)
        self.assertIn("Agenda: no disponible", notifier.sent[0])


if __name__ == "__main__":
    unittest.main()
