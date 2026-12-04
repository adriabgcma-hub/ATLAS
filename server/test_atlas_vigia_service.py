import datetime
import json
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


class BackoffTests(unittest.TestCase):
    def test_duplica_hasta_el_tope(self):
        backoff = atlas_vigia.Backoff(600)
        self.assertEqual(backoff.failure(), 600)
        self.assertTrue(backoff.entered)
        self.assertEqual(backoff.failure(), 1200)
        self.assertFalse(backoff.entered)
        self.assertEqual(backoff.failure(), 2400)
        self.assertEqual(backoff.failure(), 3600)
        self.assertEqual(backoff.failure(), 3600)
        backoff.reset()
        self.assertTrue(backoff.recovered)


class InboxTests(unittest.TestCase):
    def test_procesa_backup_y_actualiza_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            notifier = FakeNotifier()
            cfg = atlas_vigia.load_config("/no/existe")
            inbox = Path(tmp) / "inbox"
            inbox.mkdir()
            (inbox / "e1.json").write_text(json.dumps({
                "kind": "backup.ok", "at": "2026-12-01T03:00:00+00:00",
                "payload": {"stamp": "s", "bytes": 1024, "seconds": 5}}))
            vigia = atlas_vigia.Vigia(cfg, state, notifier, inbox=inbox)
            vigia.process_inbox()
            self.assertIn("Backup completado", notifier.sent[0])
            self.assertEqual(state.meta_get("last_backup")["kind"], "backup.ok")
            self.assertFalse((inbox / "e1.json").exists())
            state.close()

    def test_no_duplica_por_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            notifier = FakeNotifier()
            cfg = atlas_vigia.load_config("/no/existe")
            inbox = Path(tmp) / "inbox"
            inbox.mkdir()
            for name in ("a.json", "b.json"):
                (inbox / name).write_text(json.dumps({
                    "id": "evt-1", "kind": "backup.ok",
                    "payload": {"stamp": "s", "bytes": 1, "seconds": 1}}))
            vigia = atlas_vigia.Vigia(cfg, state, notifier, inbox=inbox)
            vigia.process_inbox()
            self.assertEqual(len(notifier.sent), 1)
            state.close()


class BriefingOnceTests(unittest.TestCase):
    def test_envia_una_vez_al_dia(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            notifier = FakeNotifier()
            cfg = atlas_vigia.load_config("/no/existe")
            vigia = atlas_vigia.Vigia(
                cfg, state, notifier, tz="Europe/Madrid",
                clock=lambda: datetime.datetime(2026, 12, 3, 7, 31,
                                                tzinfo=TZ))
            vigia.maybe_briefing()
            vigia.maybe_briefing()
            self.assertEqual(len(notifier.sent), 1)
            self.assertIn("resumen del 03/12/2026", notifier.sent[0])
            state.close()
