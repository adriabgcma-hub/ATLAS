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


class FakeClient:
    def __init__(self, items=None, error=None):
        self.items = items or []
        self.error = error
        self.calls = []

    def todos(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return list(self.items)


def todo(uid="t1", due="20261205T173000", summary="Dentista",
         params=";TZID=Europe/Madrid"):
    return {"uid": uid, "summary": summary, "due": due,
            "due_params": params, "start": "", "start_params": "",
            "status": "", "completed": "", "rrule": "",
            "calendar": "Recordatorios"}


class TodoPlannerTests(unittest.TestCase):
    def test_avisa_diez_minutos_antes(self):
        now = datetime.datetime(2026, 12, 5, 17, 20, tzinfo=TZ)
        items = atlas_vigia.plan_todo_alerts([todo()], now, 10, 10, [], set())
        self.assertEqual(len(items), 1)
        self.assertIn("vence a las 17:30", atlas_vigia.format_todo_alert(
            items[0]["todo"], items[0]["due"], items[0]["late"]))

    def test_avisa_tarde_dentro_de_la_gracia(self):
        now = datetime.datetime(2026, 12, 5, 17, 35, tzinfo=TZ)
        items = atlas_vigia.plan_todo_alerts([todo()], now, 10, 10, [], set())
        self.assertTrue(items[0]["late"])
        self.assertIn("venció a las 17:30", atlas_vigia.format_todo_alert(
            items[0]["todo"], items[0]["due"], True))

    def test_no_avisa_todo_el_dia(self):
        now = datetime.datetime(2026, 12, 5, 9, 0, tzinfo=TZ)
        self.assertEqual(atlas_vigia.plan_todo_alerts(
            [todo(due="20261205", params=";VALUE=DATE")],
            now, 10, 10, [], set()), [])

    def test_respeta_silencio(self):
        now = datetime.datetime(2026, 12, 5, 23, 5, tzinfo=TZ)
        self.assertEqual(atlas_vigia.plan_todo_alerts(
            [todo(due="20261205T231000")], now, 10, 10,
            ["23:00", "07:00"], set()), [])

    def test_completado_no_avisa(self):
        item = todo()
        item["status"] = "COMPLETED"
        now = datetime.datetime(2026, 12, 5, 17, 20, tzinfo=TZ)
        self.assertEqual(atlas_vigia.plan_todo_alerts(
            [item], now, 10, 10, [], set()), [])

    def test_dedupe(self):
        now = datetime.datetime(2026, 12, 5, 17, 20, tzinfo=TZ)
        items = atlas_vigia.plan_todo_alerts([todo()], now, 10, 10, [], set())
        self.assertEqual(atlas_vigia.plan_todo_alerts(
            [todo()], now, 10, 10, [], {items[0]["key"]}), [])

    def test_resumen_hoy_y_atrasado(self):
        now = datetime.datetime(2026, 12, 5, 10, 0, tzinfo=TZ)
        items = [todo("a", "20261205T170000"), todo("b", "20261204T170000")]
        line = atlas_vigia.todo_summary_lines(
            items, now, "Europe/Madrid", 14, 5)[0]
        self.assertIn("1 para hoy (Dentista)", line)
        self.assertIn("1 atrasado (Dentista)", line)

    def test_resumen_omite_si_no_hay_nada(self):
        now = datetime.datetime(2026, 12, 5, 10, 0, tzinfo=TZ)
        self.assertEqual(atlas_vigia.todo_summary_lines(
            [], now, "Europe/Madrid", 14, 5), [])

    def test_resumen_recorta_y_agrupa(self):
        now = datetime.datetime(2026, 12, 5, 10, 0, tzinfo=TZ)
        items = [todo(str(i), "20261205T170000", "X" * 80) for i in range(7)]
        line = atlas_vigia.todo_summary_lines(
            items, now, "Europe/Madrid", 14, 2)[0]
        self.assertIn("7 para hoy", line)
        self.assertIn("+5 más", line)
        self.assertIn("X…", line)


class TodoServiceTests(unittest.TestCase):
    def make(self, items, now, error=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = atlas_vigia.StateDB(str(Path(tmp.name) / "v.db"))
        self.addCleanup(state.close)
        cfg = atlas_vigia.load_config("/no/existe")
        notifier = FakeNotifier()
        client = FakeClient(items, error)
        vigia = atlas_vigia.Vigia(
            cfg, state, notifier, client=client, tz="Europe/Madrid",
            clock=lambda: now)
        return vigia, state, notifier, client

    def test_poll_omite_recurrentes_y_avisa_una_vez(self):
        now = datetime.datetime(2026, 12, 5, 17, 20, tzinfo=TZ)
        recurring = todo("r", "20261205T173000")
        recurring["rrule"] = "FREQ=WEEKLY"
        normal = todo("n", "20261205T173000")
        vigia, state, notifier, client = self.make(
            [recurring, normal], now)
        vigia.poll_todos(now)
        self.assertEqual([item["uid"] for item in vigia.todos], ["n"])
        self.assertTrue(any("recurrentes" in text for text in notifier.sent))
        self.assertTrue(state.meta_get("todos:rrule_notice"))
        vigia.fire_todo_alerts(now)
        vigia.fire_todo_alerts(now)
        alerts = [text for text in notifier.sent
                  if text.startswith("Recordatorio:")]
        self.assertEqual(len(alerts), 1)

    def test_aviso_unico_tras_tres_fallos(self):
        now = datetime.datetime(2026, 12, 5, 12, 0, tzinfo=TZ)
        vigia, state, notifier, client = self.make(
            [], now, error=RuntimeError("caldav"))
        for _ in range(3):
            vigia.poll_todos(now)
        self.assertEqual(
            len([t for t in notifier.sent if "no se pudieron leer" in t]), 1)

    def test_resumen_incluye_recordatorios(self):
        now = datetime.datetime(2026, 12, 5, 7, 30, tzinfo=TZ)
        vigia, state, notifier, client = self.make([todo()], now)
        vigia.todos = [todo(due="20261205T170000")]
        text = atlas_vigia.compose_briefing(
            [], now, "Europe/Madrid", {"relay": "active"}, None, {},
            todos=vigia.todos)
        self.assertIn("Recordatorios: 1 para hoy (Dentista)", text)


if __name__ == "__main__":
    unittest.main()
