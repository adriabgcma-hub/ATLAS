import datetime
import unittest
from zoneinfo import ZoneInfo

import atlas_vigia

TZ = ZoneInfo("Europe/Madrid")


def event(uid, start, summary="Clase"):
    return {"uid": uid, "summary": summary, "calendar": "Eventos",
            "start": start, "start_params": ";TZID=Europe/Madrid",
            "recurrence_id": "", "status": ""}


class PlannerTests(unittest.TestCase):
    def test_recordatorio_en_ventana(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        items = atlas_vigia.plan_reminders(
            [event("a", "20261203T093000")], now, [30], [], set(), 5)
        self.assertEqual(len(items), 1)
        self.assertIn("En 30 min", atlas_vigia.format_reminder(
            items[0]["event"], items[0]["start"], 30))

    def test_no_avisa_en_silencio(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        self.assertEqual(atlas_vigia.plan_reminders(
            [event("a", "20261203T093000")], now, [30],
            ["08:00", "10:00"], set(), 5), [])

    def test_no_repite_la_misma_clave(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        items = atlas_vigia.plan_reminders(
            [event("a", "20261203T093000")], now, [30], [], set(), 5)
        seen = {items[0]["key"]}
        self.assertEqual(atlas_vigia.plan_reminders(
            [event("a", "20261203T093000")], now, [30], [], seen, 5), [])

    def test_todo_el_dia_no_avisa(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        all_day = event("a", "20261203")
        all_day["start_params"] = ";VALUE=DATE"
        self.assertEqual(atlas_vigia.plan_reminders(
            [all_day], now, [30], [], set(), 5), [])

    def test_evento_tarde_se_avisa_si_queda_tiempo(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        items = atlas_vigia.plan_reminders(
            [event("a", "20261203T091000")], now, [30], [], set(), 5)
        self.assertEqual(len(items), 1)

    def test_cancelado_no_avisa(self):
        now = datetime.datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
        cancelled = event("a", "20261203T093000")
        cancelled["status"] = "CANCELLED"
        self.assertEqual(atlas_vigia.plan_reminders(
            [cancelled], now, [30], [], set(), 5), [])
