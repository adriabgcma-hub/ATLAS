import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import atlas_notify


class RedactTests(unittest.TestCase):
    def test_oculta_bandera_y_asignacion(self):
        out = atlas_notify.redact(
            "sudo --password hunter2 API_KEY=abc123 echo hola")
        self.assertNotIn("hunter2", out)
        self.assertNotIn("abc123", out)
        self.assertIn("echo hola", out)

    def test_recorta(self):
        self.assertLessEqual(len(atlas_notify.redact("x" * 500)), 180)


class ChunkTests(unittest.TestCase):
    def test_parte_por_lineas(self):
        text = "\n".join(["a" * 30, "b" * 30])
        chunks = atlas_notify.chunk_text(text, limit=35)
        self.assertTrue(all(len(c) <= 35 for c in chunks))
        self.assertEqual("".join(chunks), text)


class NotifierTests(unittest.TestCase):
    def make(self, allowed=(1,)):
        sent, sleeps = [], []
        now = [0.0]
        notifier = atlas_notify.Notifier(
            "token", allowed, burst=5, interval=1.0,
            sender=lambda chat, text: sent.append((chat, text)),
            clock=lambda: now[0],
            sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)))
        return notifier, sent, sleeps

    def test_envia_a_todos_los_ids(self):
        notifier, sent, _ = self.make(allowed=(1, 2))
        self.assertEqual(notifier.send_all("hola"), 2)
        self.assertEqual(sent, [(1, "hola"), (2, "hola")])

    def test_sin_token_no_envia(self):
        notifier = atlas_notify.Notifier("", [1])
        self.assertFalse(notifier.enabled)
        self.assertEqual(notifier.send_all("hola"), 0)

    def test_espera_cuando_agota_la_rafaga(self):
        sent, sleeps = [], []
        now = [0.0]
        notifier = atlas_notify.Notifier(
            "t", [1], burst=1, interval=1.0,
            sender=lambda chat, text: sent.append(text),
            clock=lambda: now[0],
            sleep=lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)))
        notifier.send_all("a")
        notifier.send_all("b")
        self.assertEqual(sent, ["a", "b"])
        self.assertEqual(len(sleeps), 1)


class FormatTests(unittest.TestCase):
    def test_ssh_y_sudo(self):
        self.assertIn("SSH: adria desde 10.0.0.2",
                      atlas_notify.format_event(
                          "ssh", {"user": "adria", "ip": "10.0.0.2", "port": 22}))
        self.assertIn("2 accesos más", atlas_notify.format_event(
            "ssh", {"user": "adria", "ip": "10.0.0.2", "count": 2,
                    "more": True}))
        sudo = atlas_notify.format_event(
            "sudo", {"user": "adria", "command": "systemctl restart atlas-relay"})
        self.assertIn("systemctl restart atlas-relay", sudo)
        grouped = atlas_notify.format_event(
            "sudo", {"commands": ["comando uno", "comando dos"]})
        self.assertEqual(grouped, "sudo (2): comando uno · comando dos")

    def test_backup_y_eventos_de_atlas(self):
        text = atlas_notify.format_event(
            "backup.ok", {"stamp": "2026-12-06_031201",
                          "bytes": 251658240, "seconds": 72})
        self.assertIn("Backup completado", text)
        self.assertIn("240", text)
        skipped = atlas_notify.format_event(
            "backup.skipped", {"reason": "no_card"})
        self.assertIn("ninguna unidad ATLASBACKUP", skipped)
        self.assertIn("turno fallido", atlas_notify.format_event(
            "atlas.turn_failed", {"code": "http_429", "channel": "telegram"}))


class EmitTests(unittest.TestCase):
    def test_escribe_json_atomico(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(atlas_notify.emit_vigia_event(
                "backup.ok", {"stamp": "s", "bytes": 1, "seconds": 1},
                directory=tmp))
            files = list(Path(tmp).glob("*.json"))
            self.assertEqual(len(files), 1)
            data = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(data["kind"], "backup.ok")
            self.assertIn("at", data)

    def test_recorta_el_buzon(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(atlas_notify, "MAX_INBOX", 2):
            for index in range(5):
                atlas_notify.emit_vigia_event(
                    "backup.ok", {"stamp": str(index)}, directory=tmp)
            self.assertEqual(len(list(Path(tmp).glob("*.json"))), 2)


class PayloadTests(unittest.TestCase):
    def test_lee_y_conviente_enteros(self):
        env = {"VIGIA_STAMP": "s", "VIGIA_BYTES": "10",
               "VIGIA_SECONDS": "2", "VIGIA_DEST": "/mnt/x"}
        with mock.patch.dict(os.environ, env, clear=False):
            payload = atlas_notify._payload_from_env("backup.ok")
        self.assertEqual(payload["bytes"], 10)
        self.assertEqual(payload["seconds"], 2)


class EnvTests(unittest.TestCase):
    def test_no_pisa_lo_ya_definido(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("A=1\nB=2\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"A": "9"}, clear=False):
                atlas_notify.load_env(path)
                self.assertEqual(os.environ["A"], "9")
                self.assertEqual(os.environ["B"], "2")
