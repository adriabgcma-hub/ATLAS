import json
import tempfile
import unittest
from pathlib import Path

import atlas_vigia


class ConfigTests(unittest.TestCase):
    def test_defaults_si_no_hay_fichero(self):
        cfg = atlas_vigia.load_config("/no/existe/vigia.json")
        self.assertEqual(cfg["reminders"]["offsets"], [30])
        self.assertEqual(cfg["briefing"]["at"], "07:30")

    def test_rechaza_hora_invalida(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vigia.json"
            path.write_text(json.dumps({"briefing": {"at": "25:99"}}))
            with self.assertRaises(atlas_vigia.ConfigError):
                atlas_vigia.load_config(str(path))


class StateTests(unittest.TestCase):
    def test_dedupe_y_meta(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "vigia.db"))
            self.assertFalse(state.seen("k"))
            state.mark("k")
            self.assertTrue(state.seen("k"))
            state.meta_set("last_backup", {"kind": "backup.ok"})
            self.assertEqual(state.meta_get("last_backup")["kind"], "backup.ok")
            state.close()

    def test_contadores_por_dia(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "vigia.db"))
            state.bump_action("2026-12-03", "ssh")
            state.bump_action("2026-12-03", "ssh")
            state.bump_action("2026-12-03", "sudo")
            self.assertEqual(state.actions("2026-12-03"),
                             {"ssh": 2, "sudo": 1})
            state.close()

    def test_idempotencia_de_eventos(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = atlas_vigia.StateDB(str(Path(tmp) / "vigia.db"))
            self.assertFalse(state.event_seen("evt-1"))
            state.mark_event("evt-1")
            self.assertTrue(state.event_seen("evt-1"))
            state.close()
