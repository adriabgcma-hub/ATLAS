"""Pruebas de delegación por intención del cerebro (entrega 3)."""

from __future__ import annotations

import json
import tempfile
import unittest
from unittest import mock

import atlas_relay


class FakeJournal:
    """Journal falso: respuestas de submit en cola y outcomes prefijados."""

    def __init__(self):
        self.submits = []
        self.submit_results = []
        self.outcomes = {}

    def dispatch(self, peer, method, path, raw):
        operation = path.rsplit("/", 1)[-1]
        body = json.loads(raw)
        if operation == "submit":
            self.submits.append(body)
            if self.submit_results:
                return self.submit_results.pop(0)
            # Fallback: return a pending response with auto-generated ID
            # This handles cases where the code makes more submits than expected
            return (200, {"protocolVersion": 9, "invocationId": "inv-auto", "state": "pending"})
        if operation == "outcome":
            entry = self.outcomes.get(body["invocationId"])
            if entry is None:
                return (404, {"protocolVersion": 9, "error": "invocation_not_found"})
            return (200, {"protocolVersion": 9,
                          "invocationId": body["invocationId"], **entry})
        return (404, {"protocolVersion": 9, "error": "not_found"})

    def accept(self, invocation_id="inv-1"):
        self.submit_results.append((200, {"protocolVersion": 9,
                                          "invocationId": invocation_id,
                                          "state": "pending"}))

    def reject(self, code):
        self.submit_results.append((409, {"protocolVersion": 9, "error": code}))


class CancellingJournal(FakeJournal):
    """Journal que cancela el turno mientras se despacha el submit."""

    def __init__(self, brain):
        super().__init__()
        self.brain = brain

    def dispatch(self, peer, method, path, raw):
        self.brain.cancel("req-1")
        return super().dispatch(peer, method, path, raw)


class ControlJournal:
    """Journal falso para el control remoto: status (GET) y control (POST)."""

    def __init__(self, generation=3, suspended=False):
        self.generation = generation
        self.suspended = suspended
        self.controls = []

    def dispatch(self, peer, method, path, raw=b""):
        operation = path.rsplit("/", 1)[-1]
        if operation == "status":
            return (200, {"protocolVersion": 9, "deviceId": peer.device_id,
                          "generation": self.generation,
                          "suspended": self.suspended})
        if operation == "control":
            body = json.loads(raw)
            self.controls.append((body["action"], body["expectedGeneration"]))
            if body["expectedGeneration"] != self.generation:
                return (409, {"protocolVersion": 9, "error": "stale_generation"})
            self.generation += 1
            self.suspended = True
            return (200, {"protocolVersion": 9, "deviceId": peer.device_id,
                          "generation": self.generation, "suspended": True})
        return (404, {"protocolVersion": 9, "error": "not_found"})


class RacedControlJournal(ControlJournal):
    """Simula un abort ajeno: el primer control choca con la generación."""

    def __init__(self):
        super().__init__(generation=3)
        self.first_control = True

    def dispatch(self, peer, method, path, raw=b""):
        if path.endswith("control") and self.first_control:
            self.first_control = False
            body = json.loads(raw)
            self.controls.append((body["action"], body["expectedGeneration"]))
            self.generation += 1
            return (409, {"protocolVersion": 9, "error": "stale_generation"})
        return super().dispatch(peer, method, path, raw)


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


JOB = {"request_id": "req-1", "session_id": "ses-1", "source": "local",
       "chat_id": None, "deadline": 0.0}


class ToolAvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-delegation-")
        self.addCleanup(self.temp.cleanup)

    def test_sin_listener_la_herramienta_no_se_ofrece(self):
        brain = make_brain(self.temp.name)
        self.assertNotIn("hefesto_echo", [t["id"] for t in brain.tool_defs()])
        self.assertEqual(brain.execute_tool("hefesto_echo", {"text": "hola"}, JOB),
                         "Hefesto no está disponible (desactivado)")

    def test_con_listener_y_dispositivo_la_herramienta_se_ofrece(self):
        brain = make_brain(self.temp.name)
        brain._hefesto_journal = FakeJournal()
        brain._hefesto_device = "mac-one"
        self.assertIn("hefesto_echo", [t["id"] for t in brain.tool_defs()])
        payload = atlas_relay.tool_payload(brain.tool_defs())
        self.assertIn("hefesto_echo", [f["function"]["name"] for f in payload])

    def test_delegacion_aceptada_registra_la_entrada(self):
        brain = make_brain(self.temp.name)
        fake = FakeJournal()
        fake.accept()
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        result = brain.execute_tool("hefesto_echo", {"text": "hola"}, JOB)
        self.assertIn("delegado a Hefesto", result)
        entry = brain._delegations.get("inv-1")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["request_id"], "req-1")
        self.assertEqual(entry["session_id"], "ses-1")
        submitted = fake.submits[0]
        self.assertEqual(submitted["toolId"], "hefesto.echo")
        self.assertEqual(submitted["arguments"], {"text": "hola"})
        self.assertEqual(submitted["requestId"], "req-1")

    def test_delegacion_rechazada_no_registra(self):
        brain = make_brain(self.temp.name)
        fake = FakeJournal()
        fake.reject("device_suspended")
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        result = brain.execute_tool("hefesto_echo", {"text": "hola"}, JOB)
        self.assertIn("Hefesto no está disponible (device_suspended)", result)
        self.assertEqual(brain._delegations, {})

    def test_texto_vacio_o_largo_se_rechaza_sin_encolar(self):
        brain = make_brain(self.temp.name)
        fake = FakeJournal()
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        self.assertIn("texto vacío",
                      brain.execute_tool("hefesto_echo", {"text": "  "}, JOB))
        self.assertIn("demasiado largo",
                      brain.execute_tool("hefesto_echo", {"text": "á" * 200}, JOB))
        self.assertEqual(fake.submits, [])


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-delegation-")
        self.addCleanup(self.temp.cleanup)

    def delegate(self, brain, fake, invocation_id="inv-1", job=None):
        fake.accept(invocation_id)
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        brain.execute_tool("hefesto_echo", {"text": "hola"}, job or JOB)
        return brain._delegations[invocation_id]

    def test_continuador_exitoso_con_etiqueta_y_task(self):
        brain = make_brain(self.temp.name)
        session_id = brain._active()["id"]
        fake = FakeJournal()
        entry = self.delegate(brain, fake, job={**JOB, "session_id": session_id})
        brain._hefesto_finish(entry, "succeeded", "hola mundo")
        last = brain.sessions[session_id]["messages"][-1]
        self.assertEqual(last["role"], "assistant")
        self.assertEqual(last["content"], "hola mundo")
        self.assertEqual(last["agent"], "hefesto")
        self.assertEqual(last["taskId"], entry["task_id"])
        event = brain.events[-1]
        self.assertEqual(event["type"], "conversation.message_appended")
        self.assertEqual(event["agent"], "hefesto")
        self.assertEqual(event["taskId"], entry["task_id"])
        self.assertNotEqual(event["requestId"], entry["request_id"])
        self.assertNotIn(entry["invocation_id"], brain._delegations)

    def test_continuador_avisa_por_telegram(self):
        brain = make_brain(self.temp.name)
        session_id = brain._active()["id"]
        fake = FakeJournal()
        entry = self.delegate(brain, fake,
                              job={**JOB, "session_id": session_id,
                                   "source": "telegram", "chat_id": 42})
        with mock.patch.object(brain, "_send_telegram") as send:
            brain._hefesto_finish(entry, "succeeded", "eco")
        send.assert_called_once_with(42, "Hefesto: eco")

    def test_cancelar_el_turno_descarta_la_delegacion(self):
        brain = make_brain(self.temp.name)
        session_id = brain._active()["id"]
        fake = FakeJournal()
        self.delegate(brain, fake, job={**JOB, "session_id": session_id})
        brain.cancel("req-1")
        self.assertEqual(brain._delegations, {})
        self.assertEqual(
            brain._load_delegations(), {})

    def test_cancelar_antes_de_la_herramienta_no_ejecuta(self):
        brain = make_brain(self.temp.name)
        fake = FakeJournal()
        fake.accept()
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        brain.cancel("req-1")
        result = brain._handle_tool_call(
            JOB, {"function": {"name": "hefesto_echo",
                               "arguments": json.dumps({"text": "hola"})}})
        self.assertEqual(result, "cancelada a mitad de turno")
        self.assertEqual(fake.submits, [])

    def test_cancelar_durante_el_envio_no_registra(self):
        brain = make_brain(self.temp.name)
        fake = CancellingJournal(brain)
        fake.accept()
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        result = brain.execute_tool("hefesto_echo", {"text": "hola"}, JOB)
        self.assertIn("cancelada", result)
        self.assertEqual(brain._delegations, {})

    def test_continuador_de_sesion_abandonada_se_descarta(self):
        brain = make_brain(self.temp.name)
        first = brain._active()["id"]
        fake = FakeJournal()
        entry = self.delegate(brain, fake, job={**JOB, "session_id": first})
        brain._local_reply("/clear", "local")
        brain._hefesto_finish(entry, "succeeded", "eco")
        self.assertNotIn("eco", [m["content"] for m in brain.sessions[first]["messages"]])
        self.assertNotIn(entry["invocation_id"], brain._delegations)

    def test_delegaciones_persisten_entre_instancias(self):
        brain1 = make_brain(self.temp.name)
        session_id = brain1._active()["id"]
        fake = FakeJournal()
        self.delegate(brain1, fake, job={**JOB, "session_id": session_id})
        brain2 = make_brain(self.temp.name)
        self.assertIn("inv-1", brain2._delegations)

    def test_load_delegaciones_descarta_entradas_incompletas(self):
        brain = make_brain(self.temp.name)
        with open(brain._delegations_path(), "w", encoding="utf-8") as fh:
            json.dump({"x": {"invocation_id": "x"}}, fh)
        self.assertEqual(brain._load_delegations(), {})


class ToolPhaseTests(unittest.TestCase):
    """El turno publica `executing` con el toolId antes de ejecutar."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-delegation-")
        self.addCleanup(self.temp.cleanup)

    def executing_events(self, brain):
        return [e for e in brain.events
                if e.get("kind") == "state" and e.get("state") == "executing"]

    def test_emite_executing_con_el_tool_antes_de_ejecutar(self):
        brain = make_brain(self.temp.name)
        fake = FakeJournal()
        fake.accept()
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        brain._handle_tool_call(
            JOB, {"function": {"name": "hefesto_echo",
                               "arguments": json.dumps({"text": "hola"})}})
        events = self.executing_events(brain)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["message"], "hefesto_echo")
        self.assertEqual(events[0]["requestId"], "req-1")
        self.assertEqual(len(fake.submits), 1)

    def test_denegar_no_emite_executing(self):
        brain = make_brain(self.temp.name)
        with mock.patch.object(brain, "ask_confirmation", return_value="deny"):
            brain._handle_tool_call(
                JOB, {"function": {"name": "hefesto_read_file",
                                   "arguments": json.dumps({"path": "/tmp/x"})}})
        self.assertEqual(self.executing_events(brain), [])

    def test_herramienta_desconocida_no_emite_executing(self):
        brain = make_brain(self.temp.name)
        brain._handle_tool_call(
            JOB, {"function": {"name": "nope", "arguments": "{}"}})
        self.assertEqual(self.executing_events(brain), [])


class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-delegation-")
        self.addCleanup(self.temp.cleanup)

    def delegate(self, brain, fake, invocation_id="inv-1"):
        fake.accept(invocation_id)
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        session_id = brain._active()["id"]
        brain.execute_tool("hefesto_echo", {"text": "hola"},
                           {**JOB, "session_id": session_id})
        return session_id

    def test_poll_resuelve_estados_terminales(self):
        brain = make_brain(self.temp.name)
        fake = FakeJournal()
        session_id = self.delegate(brain, fake)
        fake.outcomes["inv-1"] = {"state": "expired", "output": None}
        brain._hefesto_poll()
        last = brain.sessions[session_id]["messages"][-1]
        self.assertEqual(last["agent"], "hefesto")
        self.assertIn("caducó", last["content"])
        self.assertNotIn("inv-1", brain._delegations)

    def test_poll_no_toca_pendientes(self):
        brain = make_brain(self.temp.name)
        fake = FakeJournal()
        session_id = self.delegate(brain, fake)
        fake.outcomes["inv-1"] = {"state": "dispatched", "output": None}
        brain._hefesto_poll()
        self.assertIn("inv-1", brain._delegations)
        self.assertEqual(brain.sessions[session_id]["messages"], [])

    def test_poll_desconocido_y_cancelado_publican_continuador(self):
        for state, needle in (("unknown", "desconocido"), ("cancelled", "canceló")):
            with self.subTest(state=state):
                temp = tempfile.TemporaryDirectory(prefix="atlas-delegation-")
                self.addCleanup(temp.cleanup)
                brain = make_brain(temp.name)
                fake = FakeJournal()
                session_id = self.delegate(brain, fake)
                fake.outcomes["inv-1"] = {"state": state, "output": None}
                brain._hefesto_poll()
                last = brain.sessions[session_id]["messages"][-1]
                self.assertIn(needle, last["content"])

    def test_recuperacion_tras_reinicio_del_brain(self):
        brain1 = make_brain(self.temp.name)
        fake1 = FakeJournal()
        self.delegate(brain1, fake1)
        brain2 = make_brain(self.temp.name)
        fake2 = FakeJournal()
        brain2.hefesto_start(fake2, "mac-one")
        try:
            self.assertIn("inv-1", brain2._delegations)
            fake2.outcomes["inv-1"] = {"state": "unknown", "output": None}
            brain2._hefesto_poll()
            self.assertNotIn("inv-1", brain2._delegations)
        finally:
            brain2.hefesto_stop()

    def test_tracker_arranca_y_para_con_el_brain(self):
        brain = make_brain(self.temp.name)
        brain.hefesto_start(FakeJournal(), "mac-one")
        try:
            self.assertTrue(brain._hefesto_thread.is_alive())
        finally:
            brain.hefesto_stop()
        self.assertFalse(brain._hefesto_thread.is_alive())

    def test_sin_dispositivo_no_arranca_tracker(self):
        brain = make_brain(self.temp.name)
        brain.hefesto_start(FakeJournal(), None)
        self.assertIsNone(getattr(brain, "_hefesto_thread", None))
        self.assertNotIn("hefesto_echo", [t["id"] for t in brain.tool_defs()])


class RemoteControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-delegation-")
        self.addCleanup(self.temp.cleanup)

    def test_status_sin_listener(self):
        brain = make_brain(self.temp.name)
        self.assertEqual(brain.hefesto_status(),
                         {"configured": False, "deviceId": None,
                          "suspended": None, "generation": None})

    def test_status_con_listener(self):
        brain = make_brain(self.temp.name)
        brain._hefesto_journal = ControlJournal()
        brain._hefesto_device = "mac-one"
        self.assertEqual(brain.hefesto_status(),
                         {"configured": True, "deviceId": "mac-one",
                          "suspended": False, "generation": 3})

    def test_suspend_envia_abort_con_la_generacion_actual(self):
        brain = make_brain(self.temp.name)
        fake = ControlJournal()
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        self.assertEqual(brain.hefesto_suspend(), {"ok": True, "suspended": True})
        self.assertEqual(fake.controls, [("abort", 3)])

    def test_suspend_sin_listener(self):
        brain = make_brain(self.temp.name)
        self.assertEqual(brain.hefesto_suspend(),
                         {"ok": False, "error": "hefesto_disabled"})

    def test_suspend_reintenta_si_la_generacion_queda_obsoleta(self):
        brain = make_brain(self.temp.name)
        fake = RacedControlJournal()
        brain._hefesto_journal = fake
        brain._hefesto_device = "mac-one"
        self.assertEqual(brain.hefesto_suspend(), {"ok": True, "suspended": True})
        self.assertEqual(fake.controls, [("abort", 3), ("abort", 4)])


class ReadFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-read-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.brain._hefesto_journal = FakeJournal()
        self.brain._hefesto_device = "mac-one"

    def test_read_file_envia_submit_con_path_y_devuelve_el_contenido(self):
        journal = self.brain._hefesto_journal
        journal.accept("inv-9")
        journal.outcomes["inv-9"] = {"state": "succeeded", "output": {"text": "contenido"}}
        result = self.brain.execute_tool(
            "hefesto_read_file", {"path": "/Users/x/Documents/a.txt"}, JOB)
        self.assertEqual(result, "contenido")
        self.assertEqual(journal.submits[0]["toolId"], "hefesto.read_file")
        self.assertEqual(journal.submits[0]["arguments"],
                         {"path": "/Users/x/Documents/a.txt"})

    def test_list_dir_envia_submit_con_el_toolid_correcto(self):
        journal = self.brain._hefesto_journal
        journal.accept("inv-7")
        journal.outcomes["inv-7"] = {"state": "succeeded", "output": {"text": "a.txt\nb"}}
        result = self.brain.execute_tool(
            "hefesto_list_dir", {"path": "/Users/x/Documents"}, JOB)
        self.assertEqual(result, "a.txt\nb")
        self.assertEqual(journal.submits[0]["toolId"], "hefesto.list_dir")

    def test_read_con_ruta_relativa_no_envia_submit(self):
        result = self.brain.execute_tool("hefesto_read_file", {"path": "relativo"}, JOB)
        self.assertTrue(result.startswith("ruta inválida"))
        self.assertEqual(self.brain._hefesto_journal.submits, [])

    def test_read_con_submit_rechazado_devuelve_no_disponible(self):
        journal = self.brain._hefesto_journal
        journal.reject("device_suspended")
        result = self.brain.execute_tool(
            "hefesto_read_file", {"path": "/Users/x/Documents/a.txt"}, JOB)
        self.assertTrue(result.startswith("Hefesto no está disponible"))

    def test_read_sin_journal_devuelve_desactivado(self):
        self.brain._hefesto_journal = None
        self.brain._hefesto_device = None
        result = self.brain.execute_tool("hefesto_read_file", {"path": "/a"}, JOB)
        self.assertEqual(result, "Hefesto no está disponible (desactivado)")

    def test_catalogo_incluye_las_dos_lecturas_con_confirmacion(self):
        ids = {t["id"]: t for t in self.brain.tool_defs()}
        self.assertIn("hefesto_list_dir", ids)
        self.assertIn("hefesto_read_file", ids)
        self.assertTrue(ids["hefesto_read_file"]["requiresConfirmation"])
        self.assertTrue(ids["hefesto_list_dir"]["requiresConfirmation"])

    def test_confirm_summary_de_lectura_menciona_la_exportacion(self):
        summary, _ = self.brain._confirm_summary("hefesto_read_file", {"path": "/x/y.txt"})
        self.assertIn("Leer «/x/y.txt»", summary)


class WriteFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-write-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.journal = FakeJournal()
        self.brain._hefesto_journal = self.journal
        self.brain._hefesto_device = "mac-one"

    def info(self, exists, size=None, sha=None):
        return {"exists": exists, "size": size, "sha256": sha}

    def test_crear_pide_tarjeta_y_escribe_sin_hash(self):
        journal = self.journal
        journal.accept("inv-info")
        journal.outcomes["inv-info"] = {"state": "succeeded",
                                        "output": self.info(False)}
        journal.accept("inv-write")
        journal.outcomes["inv-write"] = {"state": "succeeded",
                                          "output": {"text": "Escrito «x»"}}
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="allow_once") as ask:
            result = self.brain.execute_tool(
                "hefesto_write_file",
                {"path": "/Users/x/Documents/n.txt", "content": "hola", "mode": "create"},
                JOB)
        self.assertEqual(result, "Escrito «x»")
        self.assertEqual(ask.call_args.kwargs["summary"], ("Crear «/Users/x/Documents/n.txt» (4 B)", "write"))
        self.assertEqual(journal.submits[1]["toolId"], "hefesto.write_file")
        self.assertEqual(journal.submits[1]["arguments"],
                         {"path": "/Users/x/Documents/n.txt", "content": "hola",
                          "expectedHash": None})

    def test_catalogo_incluye_escritura_y_no_expone_file_info(self):
        ids = [tool["id"] for tool in self.brain.tool_defs()]
        self.assertIn("hefesto_write_file", ids)
        self.assertIn("hefesto_rename", ids)
        self.assertNotIn("hefesto.file_info", ids)

    def test_crear_con_existente_no_abre_tarjeta(self):
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(True, 10, "a" * 64)}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_write_file",
                {"path": "/Users/x/Documents/n.txt", "content": "hola", "mode": "create"},
                JOB)
        self.assertIn("ya existe", result)
        ask.assert_not_called()

    def test_denegar_no_envia_la_escritura(self):
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(False)}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="deny"):
            result = self.brain.execute_tool(
                "hefesto_write_file",
                {"path": "/Users/x/Documents/n.txt", "content": "hola", "mode": "create"},
                JOB)
        self.assertEqual(result, "denegada por el usuario")
        self.assertEqual(len(self.journal.submits), 1)
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.file_info")

    def test_sobrescribir_inyecta_el_hash_del_plan(self):
        sha = "b" * 64
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(True, 10, sha)}
        self.journal.accept("inv-write")
        self.journal.outcomes["inv-write"] = {"state": "succeeded",
                                              "output": {"text": "Escrito «x»"}}
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="allow_once") as ask:
            self.brain.execute_tool(
                "hefesto_write_file",
                {"path": "/Users/x/Documents/n.txt", "content": "nuevo", "mode": "overwrite"},
                JOB)
        self.assertEqual(
            ask.call_args.kwargs["summary"],
            (f"Sobrescribir «/Users/x/Documents/n.txt» (actual 10 B, sha256 {'b' * 12}… → nuevo 5 B)", "write"))
        self.assertEqual(self.journal.submits[1]["arguments"]["expectedHash"], sha)

    def test_hash_obsoleto_vuelve_como_texto(self):
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(True, 10, "c" * 64)}
        self.journal.accept("inv-write")
        self.journal.outcomes["inv-write"] = {"state": "succeeded",
                                              "output": {"text": "el archivo cambió desde la confirmación"}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once"):
            result = self.brain.execute_tool(
                "hefesto_write_file",
                {"path": "/Users/x/Documents/n.txt", "content": "x", "mode": "overwrite"},
                JOB)
        self.assertEqual(result, "el archivo cambió desde la confirmación")

    def test_renombrar_valida_destino_y_pide_tarjeta(self):
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(True, 4, "d" * 64)}
        self.journal.accept("inv-info-2")
        self.journal.outcomes["inv-info-2"] = {"state": "succeeded",
                                               "output": self.info(False)}
        self.journal.accept("inv-rn")
        self.journal.outcomes["inv-rn"] = {"state": "succeeded",
                                            "output": {"text": "Movido «a» → «b» (4 B)"}}
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="allow_once") as ask:
            result = self.brain.execute_tool(
                "hefesto_rename",
                {"from": "/Users/x/Documents/a.txt", "to": "/Users/x/Documents/b.txt"},
                JOB)
        self.assertEqual(result, "Movido «a» → «b» (4 B)")
        self.assertIn("Mover «/Users/x/Documents/a.txt» → «/Users/x/Documents/b.txt»",
                      ask.call_args.kwargs["summary"][0])
        self.assertEqual(self.journal.submits[-1]["toolId"], "hefesto.rename")

    def test_renombrar_con_destino_existente_no_abre_tarjeta(self):
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(True, 4, "e" * 64)}
        self.journal.accept("inv-info-2")
        self.journal.outcomes["inv-info-2"] = {"state": "succeeded",
                                               "output": self.info(True, 2, "f" * 64)}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_rename",
                {"from": "/Users/x/Documents/a.txt", "to": "/Users/x/Documents/b.txt"},
                JOB)
        self.assertEqual(result, "el destino ya existe")
        ask.assert_not_called()

    def test_info_malformada_no_abre_tarjeta_ni_escribe(self):
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {
            "state": "succeeded",
            "output": {"exists": True, "size": None, "sha256": None}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_write_file",
                {"path": "/Users/x/Documents/n.txt", "content": "hola", "mode": "overwrite"},
                JOB)
        self.assertIn("respuesta inválida", result)
        ask.assert_not_called()
        self.assertEqual(len(self.journal.submits), 1)
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.file_info")

    def test_handle_tool_call_abre_una_sola_tarjeta_y_no_registra_delegacion(self):
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(False)}
        self.journal.accept("inv-write")
        self.journal.outcomes["inv-write"] = {"state": "succeeded",
                                              "output": {"text": "Escrito «x»"}}
        call = {"function": {"name": "hefesto_write_file",
                             "arguments": json.dumps(
                                 {"path": "/Users/x/Documents/n.txt",
                                  "content": "hola", "mode": "create"})}}
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="allow_once") as ask:
            result = self.brain._handle_tool_call(JOB, call)
        self.assertEqual(result, "Escrito «x»")
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(self.brain._delegations, {})

    def _hefesto_notes(self):
        return [e for e in self.brain.events
                if e.get("kind") == "message" and e.get("agent") == "hefesto"]

    def test_escritura_exitosa_emite_burbuja_de_hefesto(self):
        session_id = self.brain._active()["id"]
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(False)}
        self.journal.accept("inv-write")
        self.journal.outcomes["inv-write"] = {"state": "succeeded",
                                              "output": {"text": "Escrito «x» (4 B, sha256 abc)"}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once"):
            self.brain.execute_tool(
                "hefesto_write_file",
                {"path": "/Users/x/Documents/n.txt", "content": "hola", "mode": "create"},
                {**JOB, "session_id": session_id})
        notes = self._hefesto_notes()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["content"], "Escrito «x» (4 B, sha256 abc)")
        last = self.brain.sessions[session_id]["messages"][-1]
        self.assertEqual(last["agent"], "hefesto")
        self.assertEqual(last["content"], "Escrito «x» (4 B, sha256 abc)")

    def test_renombrado_exitoso_emite_burbuja_de_hefesto(self):
        session_id = self.brain._active()["id"]
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(True, 4, "d" * 64)}
        self.journal.accept("inv-info-2")
        self.journal.outcomes["inv-info-2"] = {"state": "succeeded",
                                               "output": self.info(False)}
        self.journal.accept("inv-rn")
        self.journal.outcomes["inv-rn"] = {"state": "succeeded",
                                            "output": {"text": "Movido «a» → «b» (4 B)"}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once"):
            self.brain.execute_tool(
                "hefesto_rename",
                {"from": "/Users/x/Documents/a.txt", "to": "/Users/x/Documents/b.txt"},
                {**JOB, "session_id": session_id})
        notes = self._hefesto_notes()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["content"], "Movido «a» → «b» (4 B)")

    def test_hash_obsoleto_no_emite_burbuja(self):
        session_id = self.brain._active()["id"]
        self.journal.accept("inv-info")
        self.journal.outcomes["inv-info"] = {"state": "succeeded",
                                             "output": self.info(True, 10, "c" * 64)}
        self.journal.accept("inv-write")
        self.journal.outcomes["inv-write"] = {"state": "succeeded",
                                              "output": {"text": "el archivo cambió desde la confirmación"}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once"):
            self.brain.execute_tool(
                "hefesto_write_file",
                {"path": "/Users/x/Documents/n.txt", "content": "x", "mode": "overwrite"},
                {**JOB, "session_id": session_id})
        self.assertEqual(self._hefesto_notes(), [])


class AppFlowTests(unittest.TestCase):
    """Flujo de `hefesto_apps`: delegación síncrona y burbuja solo en éxito."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-apps-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.journal = FakeJournal()
        self.brain._hefesto_journal = self.journal
        self.brain._hefesto_device = "mac-one"

    def _hefesto_notes(self):
        return [e for e in self.brain.events
                if e.get("kind") == "message" and e.get("agent") == "hefesto"]

    def test_catalogo_ofrece_apps_sin_confirmacion(self):
        apps = next(t for t in self.brain.tool_defs() if t["id"] == "hefesto_apps")
        self.assertFalse(apps["requiresConfirmation"])
        self.assertEqual(sorted(apps["schema"]["properties"]),
                         ["action", "bundleId", "name", "place", "query", "screen"])
        self.assertEqual(apps["schema"]["properties"]["screen"]["enum"],
                         ["main", "secondary", "retina"])
        self.assertEqual(apps["schema"]["required"], ["action"])

    def test_open_emite_burbuja_y_devuelve_texto(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        self.journal.outcomes["inv-apps"] = {"state": "succeeded",
                                             "output": {"text": "Abierta «Spotify»"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            out = self.brain.execute_tool("hefesto_apps", {"action": "open", "name": "Spotify"},
                                          {**JOB, "session_id": sid})
        self.assertEqual(out, "Abierta «Spotify»")
        ask.assert_not_called()
        notes = self._hefesto_notes()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["content"], "Abierta «Spotify»")
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.apps")
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "open", "name": "Spotify"})

    def test_open_con_screen_abre_y_coloca_en_la_pantalla(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        for i in range(1, 7):
            self.journal.accept(f"inv-move-{i}")
        self.journal.outcomes["inv-apps"] = {"state": "succeeded",
                                             "output": {"text": "Abierta «Qoder»"}}
        for i in range(1, 7):
            self.journal.outcomes[f"inv-move-{i}"] = {
                "state": "succeeded",
                "output": {"text": "Ventana «Qoder» de «Qoder» centrada en la pantalla "
                                   "«retina» en 10,20 (800×600)"}}
        out = self.brain.execute_tool(
            "hefesto_apps",
            {"action": "open", "name": "Qoder", "screen": "retina"},
            {**JOB, "session_id": sid})
        self.assertEqual(
            out, "Abierta «Qoder»; Ventana «Qoder» de «Qoder» centrada en la "
                 "pantalla «retina» en 10,20 (800×600)")
        self.assertEqual([s["toolId"] for s in self.journal.submits],
                         ["hefesto.apps", "hefesto.windows"])
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "open", "name": "Qoder"})
        self.assertEqual(self.journal.submits[1]["arguments"],
                         {"action": "move_window", "app": "Qoder",
                          "place": "center", "screen": "retina"})
        notes = self._hefesto_notes()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["content"], out)

    def test_open_con_place_mueve_sin_screen(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        self.journal.accept("inv-move")
        self.journal.outcomes["inv-apps"] = {"state": "succeeded",
                                             "output": {"text": "Abierta «Spotify»"}}
        self.journal.outcomes["inv-move"] = {
            "state": "succeeded",
            "output": {"text": "Ventana «Spotify» de «Spotify» a la derecha "
                               "en 960,0 (960×600)"}}
        out = self.brain.execute_tool(
            "hefesto_apps",
            {"action": "open", "name": "Spotify", "place": "right"},
            {**JOB, "session_id": sid})
        self.assertEqual(out, "Abierta «Spotify»; Ventana «Spotify» de «Spotify» "
                              "a la derecha en 960,0 (960×600)")
        self.assertEqual(self.journal.submits[1]["arguments"],
                         {"action": "move_window", "app": "Spotify",
                          "place": "right"})

    def test_open_reintenta_si_la_ventana_aun_no_existe(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        for i in range(1, 7):
            self.journal.accept(f"inv-move-{i}")
        self.journal.outcomes["inv-apps"] = {"state": "succeeded",
                                             "output": {"text": "Abierta «Qoder»"}}
        self.journal.outcomes["inv-move-1"] = {
            "state": "succeeded",
            "output": {"text": "no encuentro una ventana de «Qoder»"}}
        for i in range(2, 7):
            self.journal.outcomes[f"inv-move-{i}"] = {
                "state": "succeeded",
                "output": {"text": "Ventana «Qoder» de «Qoder» centrada en la pantalla "
                                   "«principal» en 10,20 (800×600)"}}
        with mock.patch("atlas_relay.time.sleep") as sleep:
            out = self.brain.execute_tool(
                "hefesto_apps",
                {"action": "open", "name": "Qoder", "screen": "main"},
                {**JOB, "session_id": sid})
        sleep.assert_called_once_with(0.4)
        self.assertIn("pantalla «principal»", out)
        self.assertEqual(len(self.journal.submits), 3)

    def test_open_reintenta_si_el_mac_aun_no_responde(self):
        """Recién abierta, la app puede devolver AX cannot complete (-25204)."""
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        for i in range(1, 7):
            self.journal.accept(f"inv-move-{i}")
        self.journal.outcomes["inv-apps"] = {"state": "succeeded",
                                             "output": {"text": "Abierta «Qoder»"}}
        self.journal.outcomes["inv-move-1"] = {
            "state": "succeeded",
            "output": {"text": "no se pudo mover la ventana: AX -25204"}}
        for i in range(2, 7):
            self.journal.outcomes[f"inv-move-{i}"] = {
                "state": "succeeded",
                "output": {"text": "Ventana «Qoder» de «Qoder» centrada en la pantalla "
                                   "«retina» en 10,20 (800×600)"}}
        with mock.patch("atlas_relay.time.sleep") as sleep:
            out = self.brain.execute_tool(
                "hefesto_apps",
                {"action": "open", "name": "Qoder", "screen": "retina"},
                {**JOB, "session_id": sid})
        sleep.assert_called_once_with(0.4)
        self.assertIn("pantalla «retina»", out)
        self.assertEqual(len(self.journal.submits), 3)

    def test_open_con_screen_avisa_si_no_pudo_colocar(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        self.journal.accept("inv-move")
        self.journal.outcomes["inv-apps"] = {"state": "succeeded",
                                             "output": {"text": "Abierta «Qoder»"}}
        self.journal.outcomes["inv-move"] = {
            "state": "succeeded",
            "output": {"text": "no hay una pantalla retina"}}
        with mock.patch("atlas_relay.time.sleep"):
            out = self.brain.execute_tool(
                "hefesto_apps",
                {"action": "open", "name": "Qoder", "screen": "retina"},
                {**JOB, "session_id": sid})
        self.assertEqual(out, "Abierta «Qoder»; no se pudo colocar la ventana: "
                              "no hay una pantalla retina")

    def test_screen_y_place_solo_aplican_a_open_y_se_validan(self):
        sid = self.brain._active()["id"]
        cases = (
            ({"action": "close", "name": "Spotify", "screen": "main"},
             "screen/place solo aplican a open"),
            ({"action": "list", "place": "left"},
             "screen/place solo aplican a open"),
            ({"action": "open", "name": "Qoder", "screen": "third"},
             "screen inválido (main, secondary o retina)"),
            ({"action": "open", "name": "Qoder", "screen": True},
             "screen inválido (main, secondary o retina)"),
            ({"action": "open", "name": "Qoder", "place": "top"},
             "place inválido (left, right, center o maximize)"),
        )
        with mock.patch.object(self.brain, "_hefesto_submit") as submit:
            for args, expected in cases:
                self.assertEqual(
                    self.brain.execute_tool("hefesto_apps", args,
                                            {**JOB, "session_id": sid}),
                    expected)
        submit.assert_not_called()

    def test_close_exitoso_emite_burbuja(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        self.journal.outcomes["inv-apps"] = {"state": "succeeded",
                                             "output": {"text": "Cerrada «Spotify»"}}
        out = self.brain.execute_tool("hefesto_apps",
                                      {"action": "close", "bundleId": "com.spotify.client"},
                                      {**JOB, "session_id": sid})
        self.assertEqual(out, "Cerrada «Spotify»")
        notes = self._hefesto_notes()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["content"], "Cerrada «Spotify»")
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "close", "bundleId": "com.spotify.client"})

    def test_list_no_emite_burbuja(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-list")
        self.journal.outcomes["inv-list"] = {"state": "succeeded",
            "output": {"apps": [{"name": "Mail", "bundleId": "com.apple.mail",
                                 "running": True},
                                {"name": "Notes", "bundleId": "com.apple.Notes",
                                 "running": False}]}}
        out = self.brain.execute_tool("hefesto_apps", {"action": "list"},
                                      {**JOB, "session_id": sid})
        self.assertIn("Mail", out)
        self.assertIn("[com.apple.mail] en ejecución", out)
        self.assertIn("[com.apple.Notes] disponible", out)
        self.assertEqual(self._hefesto_notes(), [])

    def test_list_limita_a_treinta_lineas(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-list")
        self.journal.outcomes["inv-list"] = {
            "state": "succeeded",
            "output": {"apps": [{"name": f"App{i}", "bundleId": f"id{i}", "running": True}
                                for i in range(50)]}}
        out = self.brain.execute_tool("hefesto_apps", {"action": "list"},
                                      {**JOB, "session_id": sid})
        self.assertEqual(len(out.splitlines()), 30)

    def test_list_vacio_devuelve_texto_sin_burbuja(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-list")
        self.journal.outcomes["inv-list"] = {"state": "succeeded", "output": {"apps": []}}
        out = self.brain.execute_tool("hefesto_apps", {"action": "list", "query": "mail"},
                                      {**JOB, "session_id": sid})
        self.assertEqual(out, "sin apps")
        self.assertEqual(self._hefesto_notes(), [])
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "list", "query": "mail"})

    def test_cierre_sin_burbuja_no_emite_nota(self):
        """Un cierre que no surte efecto (StillPresent) no dispara la burbuja."""
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        self.journal.outcomes["inv-apps"] = {
            "state": "succeeded",
            "output": {"text": "StillPresent: «Spotify» sigue abierta tras el cierre suave"}}
        out = self.brain.execute_tool("hefesto_apps",
                                      {"action": "close", "name": "Spotify"},
                                      {**JOB, "session_id": sid})
        self.assertIn("StillPresent", out)
        self.assertEqual(self._hefesto_notes(), [])

    def test_app_no_encontrada_no_emite_nota(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        self.journal.outcomes["inv-apps"] = {"state": "succeeded",
                                             "output": {"text": "no encuentro «X»"}}
        out = self.brain.execute_tool("hefesto_apps", {"action": "open", "name": "X"},
                                      {**JOB, "session_id": sid})
        self.assertEqual(out, "no encuentro «X»")
        self.assertEqual(self._hefesto_notes(), [])

    def test_timeout_no_emite_nota(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        self.journal.outcomes["inv-apps"] = {"state": "expired"}
        out = self.brain.execute_tool("hefesto_apps", {"action": "open", "name": "Spotify"},
                                      {**JOB, "session_id": sid})
        self.assertIn("caducó", out)
        self.assertEqual(self._hefesto_notes(), [])

    def test_action_invalida_no_delega(self):
        self.journal.accept("inv-x")
        with mock.patch.object(self.brain, "_hefesto_submit") as submit:
            out = self.brain.execute_tool("hefesto_apps", {"action": "kill"}, JOB)
        self.assertIn("inválida", out)
        submit.assert_not_called()

    def test_open_sin_nombre_no_delega(self):
        with mock.patch.object(self.brain, "_hefesto_submit") as submit:
            out = self.brain.execute_tool("hefesto_apps", {"action": "open"}, JOB)
        self.assertIn("name", out)
        submit.assert_not_called()

    def test_handle_tool_call_no_abre_tarjeta(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-apps")
        self.journal.outcomes["inv-apps"] = {"state": "succeeded",
                                             "output": {"text": "Abierta «Mail»"}}
        call = {"function": {"name": "hefesto_apps",
                             "arguments": json.dumps({"action": "open", "name": "Mail"})}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            out = self.brain._handle_tool_call({**JOB, "session_id": sid}, call)
        self.assertEqual(out, "Abierta «Mail»")
        ask.assert_not_called()
        # La delegación es síncrona: no queda encargos pendientes en el tracker.
        self.assertEqual(self.brain._delegations, {})


class OpenUrlFlowTests(unittest.TestCase):
    """Flujo de `hefesto_open_url`: vía directa, sin tarjeta previa y burbuja al abrir."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-open-url-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.journal = FakeJournal()
        self.brain._hefesto_journal = self.journal
        self.brain._hefesto_device = "mac-one"

    def _notes(self):
        return [e for e in self.brain.events
                if e.get("kind") == "message" and e.get("agent") == "hefesto"]

    def test_catalogo_ofrece_open_url_sin_confirmacion(self):
        tool = next(t for t in self.brain.tool_defs() if t["id"] == "hefesto_open_url")
        self.assertFalse(tool["requiresConfirmation"])
        self.assertEqual(tool["schema"]["required"], ["url"])
        self.assertEqual(sorted(tool["schema"]["properties"]), ["url"])

    def test_abre_web_y_emite_burbuja(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-url")
        self.journal.outcomes["inv-url"] = {
            "state": "succeeded", "output": {"text": "Abierta la web «example.com»"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            out = self.brain.execute_tool("hefesto_open_url",
                                          {"url": "https://example.com/"},
                                          {**JOB, "session_id": sid})
        self.assertEqual(out, "Abierta la web «example.com»")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.open_url")
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"url": "https://example.com/"})
        notes = self._notes()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["content"], "Abierta la web «example.com»")

    def test_url_invalida_no_delega(self):
        with mock.patch.object(self.brain, "_hefesto_submit") as submit:
            for url in ("ftp://example.com", "file:///etc/passwd", "http:///ruta", ""):
                self.assertIn("url", self.brain.execute_tool(
                    "hefesto_open_url", {"url": url}, JOB))
            self.assertIn("url", self.brain.execute_tool("hefesto_open_url", {}, JOB))
        submit.assert_not_called()

    def test_handle_tool_call_deja_tarjeta(self):
        sid = self.brain._active()["id"]
        self.journal.accept("inv-url")
        self.journal.outcomes["inv-url"] = {
            "state": "succeeded", "output": {"text": "Abierta la web «example.com»"}}
        call = {"function": {"name": "hefesto_open_url",
                             "arguments": json.dumps({"url": "https://example.com/"})}}
        out = self.brain._handle_tool_call({**JOB, "session_id": sid}, call)
        self.assertEqual(out, "Abierta la web «example.com»")
        cards = [e for e in self.brain.events if e.get("kind") == "tool"]
        self.assertEqual(cards[-1]["summary"], "Abrir la web")
        self.assertEqual(cards[-1]["status"], "succeeded")


class KeyboardFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-kbd-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.journal = FakeJournal()
        self.brain._hefesto_journal = self.journal
        self.brain._hefesto_device = "mac-one"

    def test_catalogo_expone_teclado_sin_tarjeta(self):
        tool = next(t for t in self.brain.tool_defs() if t["id"] == "hefesto_keyboard")
        self.assertFalse(tool["requiresConfirmation"])
        self.assertNotIn("planConfirmation", tool)
        self.assertEqual(tool["schema"]["properties"]["action"]["enum"], ["type", "combo"])

    def test_type_no_pide_tarjeta_y_devuelve_texto(self):
        self.journal.accept("inv-kbd")
        self.journal.outcomes["inv-kbd"] = {"state": "succeeded",
                                            "output": {"text": "Escrito 4 caracteres en «TextEdit»"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_keyboard", {"action": "type", "text": "hola"}, JOB)
        self.assertEqual(result, "Escrito 4 caracteres en «TextEdit»")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.keyboard")
        self.assertEqual(self.journal.submits[0]["arguments"], {"action": "type", "text": "hola"})

    def test_combo_valido(self):
        self.journal.accept("inv-kbd")
        self.journal.outcomes["inv-kbd"] = {"state": "succeeded",
                                            "output": {"text": "Pulsado cmd+s en «TextEdit»"}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once"):
            result = self.brain.execute_tool("hefesto_keyboard",
                                             {"action": "combo", "combo": "cmd+s"}, JOB)
        self.assertEqual(result, "Pulsado cmd+s en «TextEdit»")

    def test_texto_con_salto_no_delega(self):
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_keyboard", {"action": "type", "text": "a\nb"}, JOB)
        self.assertIn("texto no válido", result)
        ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_type_sin_texto_no_delega(self):
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool("hefesto_keyboard", {"action": "type"}, JOB)
        self.assertIn("falta text", result)
        ask.assert_not_called()

    def test_atajo_invalido_no_delega(self):
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool("hefesto_keyboard",
                                             {"action": "combo", "combo": "s"}, JOB)
        self.assertIn("atajo no válido", result)
        ask.assert_not_called()

    def test_sin_burbuja_hefesto(self):
        self.journal.accept("inv-kbd")
        self.journal.outcomes["inv-kbd"] = {"state": "succeeded",
                                            "output": {"text": "Escrito 4 caracteres en «TextEdit»"}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once"), \
                mock.patch.object(self.brain, "_hefesto_note") as note:
            self.brain.execute_tool("hefesto_keyboard",
                                    {"action": "type", "text": "hola"}, JOB)
        note.assert_not_called()

    def test_el_log_no_contiene_el_texto(self):
        self.journal.accept("inv-kbd")
        self.journal.outcomes["inv-kbd"] = {"state": "succeeded",
                                            "output": {"text": "Escrito 4 caracteres en «TextEdit»"}}
        call = {"id": "c1", "function": {"name": "hefesto_keyboard",
                                         "arguments": json.dumps({"action": "type", "text": "secreto"})}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once") as ask, \
                mock.patch("atlas_relay.dlog") as log:
            self.brain._handle_tool_call(JOB, call)
        # El teclado ya no pide permiso; el texto sigue sin llegar al log.
        ask.assert_not_called()
        joined = " ".join(str(c) for c in log.call_args_list)
        self.assertNotIn("secreto", joined)

    def test_entrada_invalida_no_abre_tarjeta_ni_delega(self):
        call = {"id": "c1", "function": {"name": "hefesto_keyboard",
                                         "arguments": json.dumps({"action": "type",
                                                                  "text": "a\nb"})}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch("atlas_relay.dlog"):
            result = self.brain._handle_tool_call(JOB, call)
        self.assertIn("texto no válido", result)
        ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_telegram_no_pide_permiso_ni_filtra_el_texto_al_log(self):
        self.journal.accept("inv-kbd")
        self.journal.outcomes["inv-kbd"] = {"state": "succeeded",
                                            "output": {"text": "Escrito 15 caracteres en «TextEdit»"}}
        call = {"id": "c1", "function": {"name": "hefesto_keyboard",
                                         "arguments": json.dumps({"action": "type",
                                                                  "text": "secreto-teclado"})}}
        job = {**JOB, "source": "telegram", "chat_id": 42}
        with mock.patch.object(self.brain, "_send_telegram") as send, \
                mock.patch("atlas_relay.dlog") as log:
            result = self.brain._handle_tool_call(job, call)
        self.assertEqual(result, "Escrito 15 caracteres en «TextEdit»")
        # El teclado ya no pide consentimiento por ningún canal.
        send.assert_not_called()
        joined = " ".join(str(c) for c in log.call_args_list)
        self.assertNotIn("secreto-teclado", joined)
        # La redacción de _send_telegram sigue vigente para avisos sensibles.
        with mock.patch.object(self.brain, "_telegram_call") as api, \
                mock.patch("atlas_relay.dlog") as telegram_log:
            self.brain._send_telegram(42, "secreto-teclado", log_text=False)
        self.assertEqual(api.call_args.args[1]["text"], "secreto-teclado")
        joined = " ".join(str(c) for c in telegram_log.call_args_list)
        self.assertNotIn("secreto-teclado", joined)


class MediaFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-media-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.journal = FakeJournal()
        self.brain._hefesto_journal = self.journal
        self.brain._hefesto_device = "mac-one"

    def test_catalogo_expone_media_sin_tarjeta(self):
        tool = next(t for t in self.brain.tool_defs() if t["id"] == "hefesto_media")
        self.assertFalse(tool["requiresConfirmation"])
        self.assertNotIn("planConfirmation", tool)
        self.assertEqual(tool["schema"]["properties"]["action"]["enum"],
                         ["volume_up", "volume_down", "volume_set", "mute",
                          "brightness_up", "brightness_down", "play_pause",
                          "next", "previous"])
        count = tool["schema"]["properties"]["count"]
        self.assertEqual((count["minimum"], count["maximum"]), (1, 10))
        level = tool["schema"]["properties"]["level"]
        self.assertEqual((level["minimum"], level["maximum"]), (0, 100))

    def test_volumen_no_pide_tarjeta_y_normaliza_count(self):
        self.journal.accept("inv-media")
        self.journal.outcomes["inv-media"] = {
            "state": "succeeded", "output": {"text": "Subido 3 pasos de volumen"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_media", {"action": "volume_up", "count": 3}, JOB)
        self.assertEqual(result, "Subido 3 pasos de volumen")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.media")
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "volume_up", "count": 3})

    def test_media_sin_count_usa_uno(self):
        self.journal.accept("inv-media")
        self.journal.outcomes["inv-media"] = {
            "state": "succeeded", "output": {"text": "Bajado 1 paso de brillo"}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once"):
            self.brain.execute_tool("hefesto_media", {"action": "brightness_down"}, JOB)
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "brightness_down", "count": 1})

    def test_volumen_absoluto_lleva_level_y_no_count(self):
        self.journal.accept("inv-media")
        self.journal.outcomes["inv-media"] = {
            "state": "succeeded", "output": {"text": "Volumen al 30 %"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_media", {"action": "volume_set", "level": 30}, JOB)
        self.assertEqual(result, "Volumen al 30 %")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "volume_set", "level": 30})

    def test_mute_no_lleva_count(self):
        self.journal.accept("inv-media")
        self.journal.outcomes["inv-media"] = {
            "state": "succeeded", "output": {"text": "Pulsada la tecla de silencio"}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once"):
            self.brain.execute_tool("hefesto_media", {"action": "mute"}, JOB)
        self.assertEqual(self.journal.submits[0]["arguments"], {"action": "mute"})

    def test_action_invalida_no_delega(self):
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool("hefesto_media", {"action": "explode"}, JOB)
        self.assertEqual(
            result,
            "action inválida (volume_up, volume_down, volume_set, mute, "
            "brightness_up, brightness_down, play_pause, next o previous)")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_count_invalido_no_delega(self):
        cases = (
            ({"action": "volume_up", "count": 0}, "count fuera de rango (1–10)"),
            ({"action": "volume_up", "count": 11}, "count fuera de rango (1–10)"),
            ({"action": "volume_up", "count": "2"}, "count fuera de rango (1–10)"),
            ({"action": "mute", "count": 1}, "count no aplica a esta acción"),
            ({"action": "next", "count": 2}, "count no aplica a esta acción"),
            ({"action": "volume_set", "level": -1}, "level fuera de rango (0–100)"),
            ({"action": "volume_set", "level": 101}, "level fuera de rango (0–100)"),
            ({"action": "volume_set"}, "level fuera de rango (0–100)"),
            ({"action": "volume_set", "level": 30, "count": 1},
             "count no aplica a esta acción"),
            ({"action": "volume_up", "level": 30}, "level solo aplica a volume_set"),
        )
        for args, expected in cases:
            with mock.patch.object(self.brain, "ask_confirmation") as ask:
                self.assertEqual(self.brain.execute_tool("hefesto_media", args, JOB), expected)
            ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_sin_burbuja_hefesto(self):
        self.journal.accept("inv-media")
        self.journal.outcomes["inv-media"] = {
            "state": "succeeded", "output": {"text": "Pulsada la tecla de silencio"}}
        with mock.patch.object(self.brain, "ask_confirmation", return_value="allow_once"), \
                mock.patch.object(self.brain, "_hefesto_note") as note:
            self.brain.execute_tool("hefesto_media", {"action": "mute"}, JOB)
        note.assert_not_called()

    def test_handle_tool_call_no_pide_tarjeta(self):
        self.journal.accept("inv-media")
        self.journal.outcomes["inv-media"] = {
            "state": "succeeded", "output": {"text": "Pulsada la tecla de reproducción/pausa"}}
        call = {"id": "c1", "function": {"name": "hefesto_media",
                                         "arguments": json.dumps({"action": "play_pause"})}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch("atlas_relay.dlog"):
            self.brain._handle_tool_call(JOB, call)
        ask.assert_not_called()

    def test_entrada_invalida_no_abre_tarjeta(self):
        call = {"id": "c1", "function": {"name": "hefesto_media",
                                         "arguments": json.dumps({"action": "mute", "count": 1})}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch("atlas_relay.dlog"):
            result = self.brain._handle_tool_call(JOB, call)
        self.assertEqual(result, "count no aplica a esta acción")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])


WINDOW_RECORD = {"app": "TextEdit", "title": "Documento", "x": 10, "y": 20,
                 "width": 800, "height": 600, "focused": True, "minimized": False}


class WindowsFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-windows-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.journal = FakeJournal()
        self.brain._hefesto_journal = self.journal
        self.brain._hefesto_device = "mac-one"

    def test_catalogo_expone_ventanas_sin_tarjeta_y_acciones_del_modelo(self):
        tool = next(t for t in self.brain.tool_defs() if t["id"] == "hefesto_windows")
        self.assertFalse(tool["requiresConfirmation"])
        self.assertNotIn("planConfirmation", tool)
        properties = tool["schema"]["properties"]
        self.assertEqual(properties["action"]["enum"], ["list", "move", "resize", "focus"])
        self.assertEqual((properties["index"]["minimum"], properties["index"]["maximum"]),
                         (1, 99))
        for key in ("x", "y"):
            self.assertEqual((properties[key]["minimum"], properties[key]["maximum"]),
                             (-20000, 20000))
        for key in ("width", "height"):
            self.assertEqual((properties[key]["minimum"], properties[key]["maximum"]),
                             (100, 10000))
        self.assertEqual(properties["place"]["enum"],
                         ["left", "right", "center", "maximize"])
        self.assertEqual(properties["screen"]["enum"],
                         ["main", "secondary", "retina"])

    def test_list_no_abre_tarjeta_y_formatea_las_ventanas(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {
            "state": "succeeded",
            "output": {"windows": [
                WINDOW_RECORD,
                {"app": "Safari", "title": "Inicio", "x": 0, "y": 0,
                 "width": 1200, "height": 800, "focused": False, "minimized": True},
            ]}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "_hefesto_note") as note:
            result = self.brain.execute_tool("hefesto_windows", {"action": "list"}, JOB)
        ask.assert_not_called()
        note.assert_not_called()
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.windows")
        self.assertEqual(self.journal.submits[0]["arguments"], {"action": "list_windows"})
        self.assertEqual(result,
                         "«TextEdit» · «Documento» — 10,20 800×600 [foco]\n"
                         "«Safari» · «Inicio» — 0,0 1200×800 [minimizada]")

    def test_list_con_app_normaliza_el_filtro_sin_tarjeta(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {"state": "succeeded", "output": {"windows": []}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_windows", {"action": "list", "app": "  TextEdit  "}, JOB)
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "list_windows", "app": "TextEdit"})
        self.assertEqual(result, "sin ventanas")

    def test_list_limita_a_treinta_lineas(self):
        self.journal.accept("inv-win")
        windows = [dict(WINDOW_RECORD, title=f"V{i}") for i in range(35)]
        self.journal.outcomes["inv-win"] = {"state": "succeeded",
                                            "output": {"windows": windows}}
        with mock.patch.object(self.brain, "ask_confirmation"):
            result = self.brain.execute_tool("hefesto_windows", {"action": "list"}, JOB)
        lines = result.splitlines()
        self.assertEqual(len(lines), 30)
        self.assertIn("«V29»", lines[-1])

    def test_move_no_pide_tarjeta_y_traduce_los_argumentos(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {
            "state": "succeeded",
            "output": {"text": "Ventana «Documento» de «TextEdit» movida a 10,20"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "_hefesto_note") as note:
            result = self.brain.execute_tool(
                "hefesto_windows", {"action": "move", "app": "TextEdit",
                                    "x": 10, "y": 20}, JOB)
        self.assertEqual(result, "Ventana «Documento» de «TextEdit» movida a 10,20")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.windows")
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "move_window", "app": "TextEdit", "x": 10, "y": 20})
        note.assert_not_called()

    def test_move_con_place_traduce_y_resume(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {
            "state": "succeeded",
            "output": {"text": "Ventana «Atlas» de «Atlas» a la izquierda en 0,25 (960×1030)"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "_hefesto_note") as note:
            result = self.brain.execute_tool(
                "hefesto_windows", {"action": "move", "app": "Atlas", "place": "left"}, JOB)
        self.assertEqual(result,
                         "Ventana «Atlas» de «Atlas» a la izquierda en 0,25 (960×1030)")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "move_window", "app": "Atlas", "place": "left"})
        note.assert_not_called()

    def test_move_con_screen_centra_en_la_pantalla(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {
            "state": "succeeded",
            "output": {"text": "Ventana «Qoder» de «Qoder» centrada en la pantalla "
                               "«Sidecar Display» en 10,20 (800×600)"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "_hefesto_note") as note:
            result = self.brain.execute_tool(
                "hefesto_windows", {"action": "move", "app": "Qoder",
                                    "screen": "retina"}, JOB)
        self.assertEqual(result, "Ventana «Qoder» de «Qoder» centrada en la "
                                 "pantalla «Sidecar Display» en 10,20 (800×600)")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "move_window", "app": "Qoder",
                          "screen": "retina", "place": "center"})
        note.assert_not_called()

    def test_move_con_screen_y_place_conserva_los_dos(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {"state": "succeeded",
                                            "output": {"text": "ok"}}
        self.brain.execute_tool(
            "hefesto_windows", {"action": "move", "app": "Qoder",
                                "screen": "main", "place": "maximize"}, JOB)
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "move_window", "app": "Qoder",
                          "screen": "main", "place": "maximize"})

    def test_screen_invalido_o_mezclado_no_delega(self):
        cases = (
            ({"action": "move", "app": "Qoder", "screen": "third"},
             "screen inválido (main, secondary o retina)"),
            ({"action": "move", "app": "Qoder", "screen": True},
             "screen inválido (main, secondary o retina)"),
            ({"action": "move", "app": "Qoder", "screen": "main", "x": 10, "y": 20},
             "screen no se combina con x/y"),
            ({"action": "list", "screen": "main"},
             "screen solo aplica a move"),
            ({"action": "resize", "app": "Qoder", "width": 800, "height": 600,
              "screen": "main"},
             "screen solo aplica a move"),
            ({"action": "focus", "app": "Qoder", "screen": "main"},
             "screen solo aplica a move"),
        )
        for args, expected in cases:
            self.assertEqual(self.brain.execute_tool("hefesto_windows", args, JOB),
                             expected)
        self.assertEqual(self.journal.submits, [])

    def test_resize_no_pide_tarjeta_y_traduce_los_argumentos(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {
            "state": "succeeded",
            "output": {"text": "Ventana «Documento» de «TextEdit» redimensionada a 900×700"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "_hefesto_note") as note:
            result = self.brain.execute_tool(
                "hefesto_windows", {"action": "resize", "app": "TextEdit",
                                    "width": 900, "height": 700}, JOB)
        self.assertEqual(result, "Ventana «Documento» de «TextEdit» redimensionada a 900×700")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "resize_window", "app": "TextEdit",
                          "width": 900, "height": 700})
        note.assert_not_called()

    def test_focus_no_pide_tarjeta_y_traduce_los_argumentos(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {
            "state": "succeeded",
            "output": {"text": "Ventana «Documento» de «TextEdit» traída al frente"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_windows", {"action": "focus", "app": "TextEdit",
                                    "title": "  Documento  ", "index": 2}, JOB)
        self.assertEqual(result, "Ventana «Documento» de «TextEdit» traída al frente")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"action": "focus_window", "app": "TextEdit",
                          "title": "Documento", "index": 2})

    def test_move_no_consulta_permiso(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {"state": "succeeded",
                                            "output": {"text": "ok"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "_hefesto_note") as note:
            result = self.brain.execute_tool(
                "hefesto_windows", {"action": "move", "app": "TextEdit",
                                    "x": 10, "y": 20}, JOB)
        self.assertEqual(result, "ok")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.windows")
        note.assert_not_called()

    def test_extremos_validos_no_abren_tarjeta(self):
        cases = (
            ({"action": "move", "app": "TextEdit", "x": -20000, "y": 20000},
             {"action": "move_window", "app": "TextEdit", "x": -20000, "y": 20000}),
            ({"action": "resize", "app": "TextEdit", "width": 100, "height": 10000},
             {"action": "resize_window", "app": "TextEdit", "width": 100, "height": 10000}),
            ({"action": "focus", "app": "TextEdit", "index": 99},
             {"action": "focus_window", "app": "TextEdit", "index": 99}),
        )
        for args, expected in cases:
            self.journal.accept("inv-win")
            self.journal.outcomes["inv-win"] = {"state": "succeeded",
                                                "output": {"text": "ok"}}
            with mock.patch.object(self.brain, "ask_confirmation") as ask:
                self.assertEqual(self.brain.execute_tool("hefesto_windows", args, JOB), "ok")
            ask.assert_not_called()
            self.assertEqual(self.journal.submits[-1]["arguments"], expected)

    def test_entrada_invalida_no_abre_tarjeta_ni_delega(self):
        cases = (
            ({"action": "explode"}, "action inválida (list, move, resize o focus)"),
            ({}, "action inválida (list, move, resize o focus)"),
            ({"action": "move", "x": 10, "y": 20}, "falta app"),
            ({"action": "move", "app": "   ", "x": 10, "y": 20}, "falta app"),
            ({"action": "resize", "app": 5, "height": 600},
             "falta app"),
            ({"action": "move", "app": "TextEdit", "x": 20001, "y": 0},
             "x/y fuera de rango (-20000–20000)"),
            ({"action": "move", "app": "TextEdit", "x": 0},
             "x/y fuera de rango (-20000–20000)"),
            ({"action": "move", "app": "TextEdit", "x": "10", "y": 0},
             "x/y fuera de rango (-20000–20000)"),
            ({"action": "move", "app": "TextEdit", "x": True, "y": 0},
             "x/y fuera de rango (-20000–20000)"),
            ({"action": "move", "app": "TextEdit"},
             "x/y fuera de rango (-20000–20000)"),
            ({"action": "move", "app": "TextEdit", "place": "top"},
             "place inválido (left, right, center o maximize)"),
            ({"action": "move", "app": "TextEdit", "place": True},
             "place inválido (left, right, center o maximize)"),
            ({"action": "resize", "app": "TextEdit", "width": 99, "height": 600},
             "width/height fuera de rango (100–10000)"),
            ({"action": "resize", "app": "TextEdit", "width": 800},
             "width/height fuera de rango (100–10000)"),
            ({"action": "focus", "app": "TextEdit", "index": 0},
             "index fuera de rango (1–99)"),
            ({"action": "focus", "app": "TextEdit", "index": 100},
             "index fuera de rango (1–99)"),
            ({"action": "focus", "app": "TextEdit", "index": True},
             "index fuera de rango (1–99)"),
        )
        for args, expected in cases:
            with mock.patch.object(self.brain, "ask_confirmation") as ask:
                self.assertEqual(self.brain.execute_tool("hefesto_windows", args, JOB),
                                 expected)
            ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_handle_tool_call_list_no_abre_tarjeta(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {"state": "succeeded",
                                            "output": {"windows": [WINDOW_RECORD]}}
        call = {"id": "c1", "function": {"name": "hefesto_windows",
                                         "arguments": json.dumps({"action": "list"})}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "_hefesto_note") as note, \
                mock.patch("atlas_relay.dlog"):
            result = self.brain._handle_tool_call(JOB, call)
        ask.assert_not_called()
        note.assert_not_called()
        self.assertEqual(result, "«TextEdit» · «Documento» — 10,20 800×600 [foco]")

    def test_handle_tool_call_move_no_pide_tarjeta(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {
            "state": "succeeded",
            "output": {"text": "Ventana «Documento» de «TextEdit» movida a 1,2"}}
        call = {"id": "c1", "function": {"name": "hefesto_windows",
                                         "arguments": json.dumps({"action": "move",
                                                                  "app": "TextEdit",
                                                                  "x": 1, "y": 2})}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "_hefesto_note") as note, \
                mock.patch("atlas_relay.dlog"):
            result = self.brain._handle_tool_call(JOB, call)
        self.assertEqual(result, "Ventana «Documento» de «TextEdit» movida a 1,2")
        ask.assert_not_called()
        note.assert_not_called()

    def test_handle_tool_call_invalida_no_abre_tarjeta(self):
        call = {"id": "c1", "function": {"name": "hefesto_windows",
                                         "arguments": json.dumps({"action": "move",
                                                                  "app": "TextEdit",
                                                                  "x": 20001, "y": 0})}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch("atlas_relay.dlog"):
            result = self.brain._handle_tool_call(JOB, call)
        self.assertEqual(result, "x/y fuera de rango (-20000–20000)")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_el_log_no_contiene_titulos(self):
        self.journal.accept("inv-win")
        self.journal.outcomes["inv-win"] = {
            "state": "succeeded",
            "output": {"text": "Ventana «Secreto-QA-42» de «TextEdit» movida a 1,2"}}
        call = {"id": "c1", "function": {
            "name": "hefesto_windows",
            "arguments": json.dumps({"action": "move", "app": "TextEdit",
                                     "title": "Secreto-QA-42", "x": 1, "y": 2})}}
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="allow_once"), \
                mock.patch("atlas_relay.dlog") as dlog:
            result = self.brain._handle_tool_call(JOB, call)
        # El contenido que ve el modelo y el usuario no se toca.
        self.assertIn("Secreto-QA-42", result)
        # Ningún registro del relay puede llevar el título.
        for logged in dlog.call_args_list:
            self.assertNotIn("Secreto-QA-42", str(logged))
        tool_logs = [c.args[2] for c in dlog.call_args_list
                     if len(c.args) >= 3 and c.args[1] == "TOOL"]
        self.assertTrue(any("tool=hefesto_windows" in line and "request=req-1" in line
                            for line in tool_logs))
        # El log de resultado de ventanas solo lleva la longitud.
        redacted = atlas_relay.tool_log_result("hefesto_windows", result)
        self.assertNotIn("Secreto-QA-42", redacted)
        self.assertEqual(redacted, f"<{len(result)} chars>")

    def test_action_no_string_no_delega(self):
        for args in ({"action": ["list"]}, {"action": {}}, {}, {"action": 1}):
            with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                    mock.patch("atlas_relay.dlog"):
                result = self.brain.execute_tool("hefesto_windows", args, JOB)
            self.assertEqual(result, "action inválida (list, move, resize o focus)")
            ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])


class SystemFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-system-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.journal = FakeJournal()
        self.brain._hefesto_journal = self.journal
        self.brain._hefesto_device = "mac-one"

    def test_catalogo_expone_consulta_sin_tarjeta(self):
        tool = next(t for t in self.brain.tool_defs() if t["id"] == "hefesto_system")
        self.assertFalse(tool["requiresConfirmation"])
        self.assertNotIn("planConfirmation", tool)
        actions = tool["schema"]["properties"]["actions"]
        self.assertEqual(actions["maxItems"], 6)
        self.assertEqual(actions["items"]["enum"],
                         ["os", "disk", "uptime", "memory", "cpu", "battery",
                          "network", "volumes", "processes"])

    def test_consulta_delega_sin_tarjeta_y_devuelve_texto(self):
        for index, action in enumerate(("os", "disk", "uptime", "memory", "cpu",
                                        "battery", "network", "volumes",
                                        "processes")):
            with self.subTest(action=action):
                self.journal.accept(f"inv-sys-{index}")
                self.journal.outcomes[f"inv-sys-{index}"] = {
                    "state": "succeeded", "output": {"text": f"resultado {action}"}}
                with mock.patch.object(self.brain, "ask_confirmation") as ask:
                    result = self.brain.execute_tool(
                        "hefesto_system", {"action": action}, JOB)
                self.assertEqual(result, f"resultado {action}")
                ask.assert_not_called()
                self.assertEqual(self.journal.submits[index]["toolId"], "hefesto.system")
                self.assertEqual(self.journal.submits[index]["arguments"],
                                 {"action": action})

    def test_accion_invalida_no_delega(self):
        for args in ({"action": "shell"}, {"action": ["os"]}, {}, {"action": 1}):
            with self.subTest(args=args):
                with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                        mock.patch("atlas_relay.dlog"):
                    result = self.brain.execute_tool("hefesto_system", args, JOB)
                self.assertEqual(
                    result,
                    "acción inválida (os, disk, uptime, memory, cpu, battery, "
                    "network, volumes o processes)")
                ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_argumentos_extra_no_delegan(self):
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch("atlas_relay.dlog"):
            result = self.brain.execute_tool(
                "hefesto_system", {"action": "os", "path": "/etc/hosts"}, JOB)
        self.assertEqual(result, "argumentos inválidos (solo actions)")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_sin_burbuja_hefesto(self):
        self.journal.accept("inv-sys")
        self.journal.outcomes["inv-sys"] = {
            "state": "succeeded", "output": {"text": "Memoria:\nPages free: 1000"}}
        with mock.patch.object(self.brain, "_hefesto_note") as note:
            self.brain.execute_tool("hefesto_system", {"action": "memory"}, JOB)
        note.assert_not_called()

    def test_handle_tool_call_no_abre_tarjeta(self):
        self.journal.accept("inv-sys")
        self.journal.outcomes["inv-sys"] = {
            "state": "succeeded", "output": {"text": "Disco:\n/ 100G 50G 50G"}}
        call = {"id": "c1", "function": {"name": "hefesto_system",
                                         "arguments": json.dumps({"action": "disk"})}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch("atlas_relay.dlog"):
            self.brain._handle_tool_call(JOB, call)
        ask.assert_not_called()

    def test_el_log_de_resultado_solo_lleva_longitud(self):
        result = "Disco:\n" + "x" * 500
        self.assertEqual(atlas_relay.tool_log_result("hefesto_system", result),
                         f"<{len(result)} chars>")


class TerminalFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-terminal-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.journal = FakeJournal()
        self.brain._hefesto_journal = self.journal
        self.brain._hefesto_device = "mac-one"

    def test_catalogo_expone_terminal_con_tarjeta_y_riesgo(self):
        tool = next(t for t in self.brain.tool_defs() if t["id"] == "hefesto_terminal")
        self.assertTrue(tool["requiresConfirmation"])
        self.assertTrue(tool["planConfirmation"])
        self.assertEqual(tool["risk"], "destructive")
        self.assertEqual(tool["schema"]["properties"]["args"]["maxItems"], 32)

    def test_terminal_delega_con_el_comando_exacto(self):
        self.journal.accept("inv-term")
        self.journal.outcomes["inv-term"] = {
            "state": "succeeded", "output": {"text": "Salida (código 0):\nhola"}}
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="allow_once") as ask:
            result = self.brain.execute_tool(
                "hefesto_terminal",
                {"program": "/bin/echo", "args": ["hola", "mundo"]}, JOB)
        self.assertEqual(result, "Salida (código 0):\nhola")
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.terminal")
        self.assertEqual(self.journal.submits[0]["arguments"],
                         {"program": "/bin/echo", "args": ["hola", "mundo"]})
        summary, risk = ask.call_args.kwargs["summary"]
        self.assertIn("/bin/echo hola mundo", summary)
        self.assertEqual(risk, "destructive")

    def test_terminal_normaliza_nombres_permitidos(self):
        cases = (
            ("pwd", [], "/bin/pwd"),
            ("uname", ["-a"], "/usr/bin/uname"),
            ("sw_vers", [], "/usr/bin/sw_vers"),
        )
        for index, (program, args, expected) in enumerate(cases):
            with self.subTest(program=program):
                invocation = f"inv-bare-{index}"
                self.journal.accept(invocation)
                self.journal.outcomes[invocation] = {
                    "state": "succeeded",
                    "output": {"text": "Salida (código 0):\nsin salida"}}
                with mock.patch.object(self.brain, "ask_confirmation",
                                       return_value="allow_once") as ask:
                    result = self.brain.execute_tool(
                        "hefesto_terminal",
                        {"program": program, "args": args}, JOB)
                self.assertEqual(result, "Salida (código 0):\nsin salida")
                self.assertEqual(self.journal.submits[-1]["arguments"],
                                 {"program": expected, "args": args})
                summary, _ = ask.call_args.kwargs["summary"]
                self.assertIn(expected, summary)

    def test_terminal_invalido_no_abre_tarjeta_ni_delega(self):
        cases = (
            {"program": "ls", "args": []},
            {"program": "/etc/passwd", "args": []},
            {"program": "/bin/sh", "args": ["-c", "id"]},
            {"program": "/bin/../bin/echo", "args": []},
            {"program": "/bin/echo", "args": ["x" * 1025]},
            {"program": "/bin/echo", "args": [], "cwd": "/"},
        )
        for args in cases:
            with self.subTest(args=args):
                with mock.patch.object(self.brain, "ask_confirmation") as ask:
                    result = self.brain.execute_tool("hefesto_terminal", args, JOB)
                self.assertIn(result, ("argumentos inválidos (program y args)",
                                       "programa no permitido"))
                ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_terminal_rechaza_interpretes_y_lectores_sin_tarjeta(self):
        for program in ("/usr/bin/python3", "/usr/bin/python3.13", "/usr/bin/osascript",
                        "/usr/bin/swift", "/usr/bin/node", "/usr/bin/ruby", "/usr/bin/perl",
                        "/usr/bin/awk", "/usr/bin/sed", "/bin/cat", "/usr/bin/grep",
                        "/usr/bin/find", "/bin/ls", "/usr/bin/vi", "/usr/bin/nano",
                        "/usr/bin/curl", "/usr/bin/ssh", "/usr/bin/open", "/usr/bin/defaults",
                        "/usr/bin/crontab", "/usr/bin/security",
                        "/opt/homebrew/bin/echo", "/usr/local/bin/echo"):
            with self.subTest(program=program):
                with mock.patch.object(self.brain, "ask_confirmation") as ask:
                    result = self.brain.execute_tool(
                        "hefesto_terminal", {"program": program, "args": []}, JOB)
                self.assertEqual(result, "programa no permitido")
                ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_denegar_no_delega(self):
        with mock.patch.object(self.brain, "ask_confirmation", return_value="deny"):
            result = self.brain.execute_tool(
                "hefesto_terminal", {"program": "/bin/echo", "args": []}, JOB)
        self.assertEqual(result, "denegada por el usuario")
        self.assertEqual(self.journal.submits, [])

    def test_el_log_de_resultado_solo_lleva_longitud(self):
        result = "Salida (código 0):\n" + "x" * 500
        self.assertEqual(atlas_relay.tool_log_result("hefesto_terminal", result),
                         f"<{len(result)} chars>")


class CaptureFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-capture-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.journal = FakeJournal()
        self.brain._hefesto_journal = self.journal
        self.brain._hefesto_device = "mac-one"

    def test_catalogo_expone_captura_sin_tarjeta(self):
        tool = next(t for t in self.brain.tool_defs() if t["id"] == "hefesto_capture")
        self.assertFalse(tool["requiresConfirmation"])
        self.assertNotIn("planConfirmation", tool)
        self.assertEqual(tool["schema"]["properties"]["target"]["enum"], ["screen"])

    def test_captura_no_pide_tarjeta_y_devuelve_texto(self):
        self.journal.accept("inv-cap")
        self.journal.outcomes["inv-cap"] = {
            "state": "succeeded", "output": {"text": "Captura guardada: captura.png"}}
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            result = self.brain.execute_tool(
                "hefesto_capture", {"target": "screen"}, JOB)
        self.assertEqual(result, "Captura guardada: captura.png")
        ask.assert_not_called()
        self.assertEqual(self.journal.submits[0]["toolId"], "hefesto.capture")
        self.assertEqual(self.journal.submits[0]["arguments"], {"target": "screen"})

    def test_captura_invalida_no_abre_tarjeta_ni_delega(self):
        cases = (({"target": "window"}, "acción inválida (screen)"),
                 ({}, "acción inválida (screen)"),
                 ({"target": "screen", "app": "Safari"},
                  "argumentos inválidos (solo target)"))
        for args, expected in cases:
            with self.subTest(args=args):
                with mock.patch.object(self.brain, "ask_confirmation") as ask:
                    result = self.brain.execute_tool("hefesto_capture", args, JOB)
                self.assertEqual(result, expected)
                ask.assert_not_called()
        self.assertEqual(self.journal.submits, [])

    def test_el_log_de_resultado_solo_lleva_longitud(self):
        result = "Captura guardada: captura.png\n" + "x" * 500
        self.assertEqual(atlas_relay.tool_log_result("hefesto_capture", result),
                         f"<{len(result)} chars>")
