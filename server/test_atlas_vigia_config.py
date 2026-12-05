import json
import tempfile
import unittest
from pathlib import Path

import atlas_vigia


class ConfigTests(unittest.TestCase):
    def load(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "v.json"
            path.write_text(json.dumps(data))
            return atlas_vigia.load_config(str(path))

    def test_defaults_nuevos(self):
        cfg = self.load({})
        self.assertTrue(cfg["todos"]["enabled"])
        self.assertEqual(cfg["todos"]["advanceMinutes"], 10)
        self.assertEqual(cfg["hub"]["health"]["intervalMinutes"], 5)
        self.assertEqual(cfg["briefing"]["weekly"]["weekday"], "friday")
        self.assertEqual(cfg["briefing"]["weekly"]["at"], "18:00")

    def test_rechaza_hora_semanal(self):
        with self.assertRaises(atlas_vigia.ConfigError):
            self.load({"briefing": {"weekly": {"at": "25:00"}}})

    def test_rechaza_dia_semanal(self):
        with self.assertRaises(atlas_vigia.ConfigError):
            self.load({"briefing": {"weekly": {"weekday": "lunesx"}}})

    def test_rechaza_umbral_ram(self):
        with self.assertRaises(atlas_vigia.ConfigError):
            self.load({"hub": {"health": {"ramUsedPct": 150}}})

    def test_rechaza_intervalo(self):
        with self.assertRaises(atlas_vigia.ConfigError):
            self.load({"hub": {"health": {"intervalMinutes": 0}}})

    def test_rechaza_avance_negativo(self):
        with self.assertRaises(atlas_vigia.ConfigError):
            self.load({"todos": {"advanceMinutes": -1}})


if __name__ == "__main__":
    unittest.main()
