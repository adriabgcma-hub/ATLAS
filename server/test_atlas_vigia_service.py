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


class BackupAlertsTests(unittest.TestCase):
    def make(self, tmp, skipped=True):
        state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
        notifier = FakeNotifier()
        cfg = atlas_vigia.load_config("/no/existe")
        cfg["hub"]["backup"]["notifySkipped"] = skipped
        inbox = Path(tmp) / "inbox"
        inbox.mkdir()
        vigia = atlas_vigia.Vigia(cfg, state, notifier, inbox=inbox)
        return vigia, state, notifier

    def test_omision_avisa_por_defecto(self):
        with tempfile.TemporaryDirectory() as tmp:
            vigia, state, notifier = self.make(tmp)
            (vigia.inbox / "e.json").write_text(json.dumps({
                "kind": "backup.skipped",
                "at": "2026-12-06T02:50:00+00:00",
                "payload": {"reason": "no_card"}}))
            vigia.process_inbox()
            self.assertIn("ninguna unidad", notifier.sent[0])
            self.assertEqual(state.meta_get("last_backup")["kind"],
                             "backup.skipped")
            state.close()

    def test_omision_silenciosa_si_se_desactiva(self):
        with tempfile.TemporaryDirectory() as tmp:
            vigia, state, notifier = self.make(tmp, skipped=False)
            (vigia.inbox / "e.json").write_text(json.dumps({
                "kind": "backup.skipped",
                "at": "2026-12-06T02:50:00+00:00",
                "payload": {"reason": "no_card"}}))
            vigia.process_inbox()
            self.assertEqual(notifier.sent, [])
            self.assertEqual(state.meta_get("last_backup")["kind"],
                             "backup.skipped")
            state.close()

    def test_no_duplica_el_fallo_del_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            vigia, state, notifier = self.make(tmp)
            event = {"kind": "backup.failed", "payload": {"error": "export"}}
            vigia._dispatch_backup(event)
            vigia._dispatch_backup({"kind": "backup.failed",
                                    "payload": {"error": "unidad"}})
            self.assertEqual(len(notifier.sent), 1)
            state.close()


class RotationTests(unittest.TestCase):
    def test_alterna_por_semanas(self):
        rotation = {"units": ["SD", "USB"], "anchor": "2026-12-06"}
        self.assertEqual(atlas_vigia.rotation_units(
            rotation, datetime.date(2026, 12, 6)), ("SD", "USB"))
        self.assertEqual(atlas_vigia.rotation_units(
            rotation, datetime.date(2026, 12, 13)), ("USB", "SD"))

    def test_si_falto_la_tarjeta_no_dice_llevar(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            notifier = FakeNotifier()
            cfg = atlas_vigia.load_config("/no/existe")
            state.meta_set("last_backup", {
                "kind": "backup.skipped",
                "at": "2026-12-06T02:50:00+00:00",
                "reason": "no_card"})
            vigia = atlas_vigia.Vigia(
                cfg, state, notifier, tz="Europe/Madrid",
                clock=lambda: datetime.datetime(2026, 12, 6, 10, 5,
                                                tzinfo=TZ))
            vigia.maybe_rotation()
            self.assertIn("conecta la unidad USB", notifier.sent[0])
            self.assertNotIn("llévate", notifier.sent[0])
            state.close()

    def test_con_copia_ok_explica_la_rotacion(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            notifier = FakeNotifier()
            cfg = atlas_vigia.load_config("/no/existe")
            state.meta_set("last_backup", {
                "kind": "backup.ok",
                "at": "2026-12-06T02:50:00+00:00"})
            vigia = atlas_vigia.Vigia(
                cfg, state, notifier, tz="Europe/Madrid",
                clock=lambda: datetime.datetime(2026, 12, 6, 10, 5,
                                                tzinfo=TZ))
            vigia.maybe_rotation()
            text = notifier.sent[0]
            self.assertIn("se hizo en la unidad SD", text)
            self.assertIn("Conecta la unidad USB", text)
            self.assertIn("Llévate la SD", text)
            self.assertIn("domingo 13/12", text)
            state.close()

    def test_envia_una_vez_el_domingo(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "v.db"))
            notifier = FakeNotifier()
            cfg = atlas_vigia.load_config("/no/existe")
            now = [datetime.datetime(2026, 12, 6, 9, 59, tzinfo=TZ)]
            vigia = atlas_vigia.Vigia(
                cfg, state, notifier, tz="Europe/Madrid",
                clock=lambda: now[0])
            vigia.maybe_rotation()
            self.assertEqual(notifier.sent, [])
            now[0] = datetime.datetime(2026, 12, 6, 10, 5, tzinfo=TZ)
            vigia.maybe_rotation()
            vigia.maybe_rotation()
            self.assertEqual(len(notifier.sent), 1)
            self.assertIn("Conecta la unidad USB", notifier.sent[0])
            self.assertIn("llévate la SD", notifier.sent[0])
            now[0] = datetime.datetime(2026, 12, 13, 10, 5, tzinfo=TZ)
            vigia.maybe_rotation()
            self.assertIn("Conecta la unidad SD", notifier.sent[1])
            self.assertIn("llévate la USB", notifier.sent[1])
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
