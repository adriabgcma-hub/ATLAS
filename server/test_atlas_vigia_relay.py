import tempfile
import time
import unittest
from unittest import mock

import atlas_relay


def make_brain(data_dir):
    cfg = {
        "token": "", "allowed": set(), "groq_keys": [],
        "groq_model": atlas_relay.DEFAULT_GROQ_MODEL,
        "groq_temperature": 0.7, "timezone": "Europe/Madrid",
        "caldav_user": "", "caldav_password": "",
        "editable": set(), "editable_names": [],
        "host": "127.0.0.1", "port": 8765,
        "data_dir": data_dir, "cors_origin": "",
    }
    return atlas_relay.Brain(cfg)


class RelayEventTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-vigia-relay-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.session = self.brain._active()

    def test_turno_fallido_emite_evento(self):
        job = {"request_id": "req-1", "session_id": self.session["id"],
               "source": "local", "chat_id": None,
               "deadline": time.monotonic() + 60}
        with mock.patch.object(atlas_relay.atlas_notify,
                               "emit_vigia_event") as emit:
            self.brain._complete("req-1", job, "", "http_429")
        emit.assert_called_once()
        self.assertEqual(emit.call_args.args[0], "atlas.turn_failed")

    def test_hefesto_desconocido_emite_evento(self):
        entry = {"invocation_id": "inv-1",
                 "session_id": self.session["id"], "task_id": "tsk-1",
                 "chat_id": None}
        with mock.patch.object(atlas_relay.atlas_notify,
                               "emit_vigia_event") as emit:
            self.brain._hefesto_finish(entry, "unknown", None)
        emit.assert_called_once()
        self.assertEqual(emit.call_args.args[0], "atlas.hefesto_unknown")
