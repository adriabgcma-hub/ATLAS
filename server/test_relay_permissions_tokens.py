"""Permisos por canal, plan de cadenas difíciles y coste de tokens."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
import urllib.error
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
    brain = atlas_relay.Brain(cfg)
    brain._hefesto_journal = object()
    brain._hefesto_device = "mac-one"
    return brain


def make_job():
    return {"request_id": "req-1", "session_id": "ses-1", "source": "local",
            "chat_id": None, "deadline": time.monotonic() + 30}


def call(name, arguments):
    return {"id": "call-1",
            "function": {"name": name, "arguments": json.dumps(arguments)}}


class PermissionMatrixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-perms-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)

    def test_solo_terminal_y_archivos_confirman(self):
        flags = {t["id"]: t["requiresConfirmation"]
                 for t in atlas_relay.TOOL_DEFS + atlas_relay.HEFESTO_TOOLS}
        for tool in ("hefesto_terminal", "hefesto_list_dir", "hefesto_read_file",
                     "hefesto_write_file", "hefesto_rename"):
            self.assertTrue(flags[tool], tool)
        for tool in ("calendar_write", "hefesto_capture", "hefesto_keyboard",
                     "hefesto_media", "hefesto_windows"):
            self.assertFalse(flags[tool], tool)

    def test_calendar_write_no_pide_confirmacion(self):
        job = make_job()
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "execute_tool", return_value="creado"):
            result = self.brain._handle_tool_call(
                job, call("calendar_write", {"action": "create", "calendar": "Casa"}))
        self.assertEqual(result, "creado")
        ask.assert_not_called()

    def test_keyboard_media_windows_capture_sin_confirmacion(self):
        cases = [
            ("_keyboard", {"action": "type", "text": "hola"}, "hefesto.keyboard"),
            ("_media", {"action": "volume_up"}, "hefesto.media"),
            ("_windows", {"action": "move", "app": "Atlas", "place": "left"},
             "hefesto.windows"),
            ("_capture", {"target": "screen"}, "hefesto.capture"),
        ]
        for method, args, wire in cases:
            with self.subTest(method=method), \
                    mock.patch.object(self.brain, "ask_confirmation") as ask, \
                    mock.patch.object(self.brain, "_hefesto_submit",
                                      return_value=("inv-1", None)) as submit, \
                    mock.patch.object(self.brain, "_hefesto_wait",
                                      return_value={"text": "hecho"}):
                result = getattr(self.brain, method)(make_job(), args)
            self.assertEqual(result, "hecho")
            ask.assert_not_called()
            self.assertEqual(submit.call_args[0][0], wire)


class PlanTests(unittest.TestCase):
    STEPS = [
        {"tool": "hefesto_read_file", "arguments": {"path": "/Users/a/nota.txt"}},
        {"tool": "hefesto_terminal",
         "arguments": {"program": "/bin/echo", "args": ["hola"]}},
    ]

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-plan-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)

    def test_plan_aprobado_autoriza_el_paso_coincidente(self):
        job = make_job()
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="allow_once"):
            result = self.brain._handle_tool_call(
                job, call("atlas_plan", {"steps": self.STEPS}))
        self.assertIn("aprobado", result)
        self.assertEqual(len(job["plan"]), 2)
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "execute_tool",
                                  return_value="contenido"):
            result = self.brain._handle_tool_call(
                job, call("hefesto_read_file", {"path": "/Users/a/nota.txt"}))
        self.assertEqual(result, "contenido")
        ask.assert_not_called()

    def test_paso_fuera_del_plan_pide_confirmacion(self):
        job = make_job()
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="allow_once"):
            self.brain._handle_tool_call(job, call("atlas_plan",
                                                   {"steps": self.STEPS}))
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="deny") as ask, \
                mock.patch.object(self.brain, "execute_tool") as execute:
            result = self.brain._handle_tool_call(
                job, call("hefesto_read_file", {"path": "/Users/a/otro.txt"}))
        self.assertIn("denegada", result)
        ask.assert_called_once()
        execute.assert_not_called()

    def test_plan_denegado_no_autoriza(self):
        job = make_job()
        with mock.patch.object(self.brain, "ask_confirmation",
                               return_value="deny"):
            result = self.brain._handle_tool_call(
                job, call("atlas_plan", {"steps": self.STEPS}))
        self.assertIn("denegada", result)
        self.assertFalse(job.get("plan"))
        self.assertFalse(self.brain._plan_match(
            job, "hefesto_read_file", {"path": "/Users/a/nota.txt"}))

    def test_tarjeta_del_plan_tiene_resumen_propio(self):
        self.assertEqual(atlas_relay.tool_card_summary("atlas_plan", {}), "Plan")

    def test_plan_match_consume_una_sola_vez(self):
        job = make_job()
        job["plan"] = [{"tool": "hefesto_terminal",
                        "key": atlas_relay.plan_key(
                            {"program": "/bin/echo", "args": ["hola"]}),
                        "used": False}]
        args = {"program": "/bin/echo", "args": ["hola"]}
        self.assertTrue(self.brain._plan_match(job, "hefesto_terminal", args))
        self.assertFalse(self.brain._plan_match(job, "hefesto_terminal", args))

    def test_terminal_aprobado_no_vuelve_a_preguntar(self):
        job = make_job()
        job["plan"] = [{"tool": "hefesto_terminal",
                        "key": atlas_relay.plan_key(
                            {"program": "/bin/echo", "args": ["hola"]}),
                        "used": False}]
        with mock.patch.object(self.brain, "ask_confirmation") as ask, \
                mock.patch.object(self.brain, "_hefesto_submit",
                                  return_value=("inv-1", None)), \
                mock.patch.object(self.brain, "_hefesto_wait",
                                  return_value={"text": "hola"}):
            result = self.brain._terminal(
                job, {"program": "/bin/echo", "args": ["hola"]})
        self.assertEqual(result, "hola")
        ask.assert_not_called()

    def test_plan_exige_dos_pasos_y_tools_dificiles(self):
        with mock.patch.object(self.brain, "ask_confirmation") as ask:
            one = self.brain._handle_tool_call(
                make_job(), call("atlas_plan", {"steps": self.STEPS[:1]}))
            bad = self.brain._handle_tool_call(
                make_job(), call("atlas_plan", {"steps": [
                    {"tool": "hefesto_media", "arguments": {"action": "mute"}},
                    {"tool": "hefesto_media", "arguments": {"action": "next"}},
                ]}))
        self.assertIn("2", one)
        self.assertIn("no permitido", bad)
        ask.assert_not_called()


class TokenOptimizationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-tokens-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)

    def test_catalogo_compacto(self):
        payload = json.dumps(atlas_relay.tool_payload(
            atlas_relay.TOOL_DEFS + atlas_relay.HEFESTO_TOOLS), ensure_ascii=False)
        self.assertLessEqual(len(payload), 7000)

    def test_system_expone_actions_array(self):
        tool = next(t for t in atlas_relay.HEFESTO_TOOLS
                    if t["id"] == "hefesto_system")
        props = tool["schema"]["properties"]
        self.assertIn("actions", props)
        self.assertEqual(props["actions"]["maxItems"], 6)

    def test_groq_body_optimizado(self):
        self.brain.cfg["groq_keys"] = ["k"]
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({
            "choices": [{"message": {"content": "ok"}}], "usage": {}}).encode()
        with mock.patch("atlas_relay.urllib.request.urlopen",
                        return_value=response) as urlopen:
            self.brain.groq_completion([
                {"role": "system", "content": atlas_relay.SYSTEM_FIXED},
                {"role": "user", "content": "hola"},
            ])
        body = json.loads(urlopen.call_args[0][0].data)
        self.assertTrue(body["parallel_tool_calls"])
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertEqual(body["max_completion_tokens"], 600)

    def test_contexto_dinamico_al_final_sin_mutar_historial(self):
        history = [{"role": "user", "content": "hola"}]
        context = "Contexto actual: hoy."
        messages = atlas_relay.compose_messages(history, context)
        self.assertEqual(messages[0], {"role": "system",
                                       "content": atlas_relay.SYSTEM_FIXED})
        self.assertEqual(messages[-1]["role"], "user")
        self.assertTrue(messages[-1]["content"].startswith("hola"))
        self.assertTrue(messages[-1]["content"].endswith(context))
        self.assertEqual(history[0]["content"], "hola")

    def test_system_actions_batch(self):
        job = make_job()
        with mock.patch.object(self.brain, "_hefesto_submit",
                               side_effect=[("inv-1", None), ("inv-2", None)]) as submit, \
                mock.patch.object(self.brain, "_hefesto_wait",
                                  side_effect=[{"text": "cpu ok"},
                                               {"text": "batería ok"}]):
            result = self.brain._system(job, {"actions": ["cpu", "battery"]})
        self.assertIn("cpu ok", result)
        self.assertIn("batería ok", result)
        self.assertEqual(submit.call_count, 2)

    def test_system_action_simple_sigue_valiendo(self):
        with mock.patch.object(self.brain, "_hefesto_submit",
                               return_value=("inv-1", None)), \
                mock.patch.object(self.brain, "_hefesto_wait",
                                  return_value={"text": "os ok"}):
            result = self.brain._system(make_job(), {"action": "os"})
        self.assertEqual(result, "os ok")

    def test_respuesta_directa_solo_para_un_efecto_trivial(self):
        call_ = call("hefesto_open_url", {"url": "https://example.com"})
        self.assertEqual(
            atlas_relay.direct_reply([call_], "Abierta la web", "succeeded"),
            "Abierta la web")
        self.assertIsNone(
            atlas_relay.direct_reply([call_, call_], "Abierta la web", "succeeded"))
        self.assertIsNone(
            atlas_relay.direct_reply([call_], "Abierta la web", "failed"))
        listing = call("hefesto_windows", {"action": "list"})
        self.assertIsNone(
            atlas_relay.direct_reply([listing], "3 ventanas", "succeeded"))

    def test_apps_y_ventanas_no_cierran_el_turno(self):
        """Abrir o mover deja hablar al modelo para completar el resto."""
        for name, args in (
            ("hefesto_apps", {"action": "open", "name": "Spotify"}),
            ("hefesto_windows", {"action": "move", "app": "Spotify",
                                 "place": "center"}),
        ):
            with self.subTest(name=name):
                self.assertIsNone(atlas_relay.direct_reply(
                    [call(name, args)], "ok", "succeeded"))

    def test_peticion_con_varias_acciones_no_se_corta(self):
        call_ = call("hefesto_media", {"action": "volume_up"})
        self.assertEqual(
            atlas_relay.direct_reply([call_], "Volumen 2", "succeeded",
                                     "sube el volumen"),
            "Volumen 2")
        for text in ("sube el volumen y baja el brillo",
                     "abre Spotify, por favor",
                     "abre Spotify\ny pon música",
                     "sube el volumen e ilumina la pantalla"):
            with self.subTest(text=text):
                self.assertIsNone(atlas_relay.direct_reply(
                    [call_], "Volumen 2", "succeeded", text))

    def test_errores_con_mensaje_util(self):
        self.assertIn("limitado", atlas_relay.completion_error_text("http_429"))
        self.assertIn("dividir", atlas_relay.completion_error_text("max_turns"))
        self.assertEqual(atlas_relay.completion_error_text("unreachable"), "")

    def test_read_env_acepta_reasoning_y_max_tokens(self):
        with mock.patch.dict(os.environ, {
                "GROQ_REASONING_EFFORT": "medium",
                "GROQ_MAX_COMPLETION_TOKENS": "800",
                "RELAY_DATA_DIR": "temp/atlas-read-env"}):
            cfg = atlas_relay.read_env()
        self.assertEqual(cfg["groq_reasoning_effort"], "medium")
        self.assertEqual(cfg["groq_max_completion_tokens"], 800)

    def test_read_env_rechaza_reasoning_invalido(self):
        with mock.patch.dict(os.environ, {"GROQ_REASONING_EFFORT": "max"}):
            with self.assertRaises(SystemExit):
                atlas_relay.read_env()

    def test_error_http_429_deja_mensaje_util(self):
        self.brain.sessions["ses-1"] = {"id": "ses-1", "state": "thinking",
                                        "messages": [], "updated_at": ""}
        with mock.patch.object(self.brain, "_push_message") as push:
            self.brain._complete(
                "req-1", make_job(),
                atlas_relay.completion_error_text("http_429"), "http_429", None)
        self.assertEqual(self.brain.sessions["ses-1"]["state"], "failed")
        self.assertTrue(push.called)
        self.assertIn("limitado", push.call_args[0][3])

    def test_tope_de_resultado(self):
        capped = atlas_relay.cap_tool_result("hefesto_capture", "x" * 10000)
        self.assertLessEqual(len(capped), 4100)
        self.assertTrue(capped.endswith("(recortado)"))
        self.assertEqual(atlas_relay.cap_tool_result("hefesto_system", "corto"),
                         "corto")


class GroqRotationTests(unittest.TestCase):
    """Round-robin de claves y cadena de modelos ante 429."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="atlas-rotation-")
        self.addCleanup(self.temp.cleanup)
        self.brain = make_brain(self.temp.name)
        self.brain.cfg["groq_keys"] = ["k1", "k2", "k3"]
        self.brain.cfg["groq_fallback_models"] = []

    @staticmethod
    def ok_response():
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1,
                      "total_tokens": 4},
        }).encode()
        return response

    @staticmethod
    def http_error(code):
        return urllib.error.HTTPError("https://api.groq.com", code, "x", {}, None)

    def test_rotacion_round_robin_entre_claves(self):
        with mock.patch("atlas_relay.urllib.request.urlopen",
                        return_value=self.ok_response()) as urlopen:
            for _ in range(3):
                self.brain.groq_completion([{"role": "user", "content": "hola"}])
        auths = [c[0][0].headers["Authorization"]
                 for c in urlopen.call_args_list]
        self.assertEqual(auths, ["Bearer k1", "Bearer k2", "Bearer k3"])
        with open(self.brain.log_path, encoding="utf-8") as fh:
            logged = fh.read()
        for slot in ("key=1/3", "key=2/3", "key=3/3"):
            self.assertIn(slot, logged)

    def test_429_pasa_a_la_siguiente_clave(self):
        self.brain.cfg["groq_keys"] = ["k1", "k2"]
        with mock.patch("atlas_relay.urllib.request.urlopen",
                        side_effect=[self.http_error(429),
                                     self.ok_response()]) as urlopen:
            content, _calls, error, _usage = self.brain.groq_completion(
                [{"role": "user", "content": "hola"}])
        self.assertEqual((content, error), ("ok", None))
        self.assertEqual([c[0][0].headers["Authorization"]
                          for c in urlopen.call_args_list],
                         ["Bearer k1", "Bearer k2"])

    def test_todas_las_claves_429_pasa_al_siguiente_modelo(self):
        self.brain.cfg["groq_keys"] = ["k1"]
        self.brain.cfg["groq_fallback_models"] = ["m2"]
        messages = [{"role": "user", "content": "hola"}]
        with mock.patch("atlas_relay.urllib.request.urlopen",
                        side_effect=[self.http_error(429),
                                     self.ok_response()]) as urlopen:
            content, _calls, error, _usage = self.brain.groq_completion(messages)
        first = json.loads(urlopen.call_args_list[0][0][0].data)
        second = json.loads(urlopen.call_args_list[1][0][0].data)
        self.assertEqual((content, error), ("ok", None))
        self.assertEqual(first["model"], atlas_relay.DEFAULT_GROQ_MODEL)
        self.assertEqual(second["model"], "m2")
        self.assertEqual(first["messages"], second["messages"])
        self.assertEqual(self.brain.token_usage["by_model"]["m2"]["calls"], 1)
        self.assertNotIn(atlas_relay.DEFAULT_GROQ_MODEL,
                         self.brain.token_usage["by_model"])

    def test_cadena_agotada_devuelve_http_429(self):
        self.brain.cfg["groq_keys"] = ["k1", "k2"]
        self.brain.cfg["groq_fallback_models"] = ["m2", "m3"]
        with mock.patch("atlas_relay.urllib.request.urlopen",
                        side_effect=[self.http_error(429)] * 6) as urlopen:
            _content, _calls, error, _usage = self.brain.groq_completion(
                [{"role": "user", "content": "hola"}])
        self.assertEqual(error, "http_429")
        self.assertEqual(urlopen.call_count, 6)

    def test_5xx_no_cambia_de_modelo(self):
        self.brain.cfg["groq_keys"] = ["k1"]
        self.brain.cfg["groq_fallback_models"] = ["m2"]
        with mock.patch("atlas_relay.urllib.request.urlopen",
                        side_effect=[self.http_error(500)]) as urlopen:
            _content, _calls, error, _usage = self.brain.groq_completion(
                [{"role": "user", "content": "hola"}])
        self.assertEqual(error, "http_500")
        self.assertEqual(urlopen.call_count, 1)

    def test_modelo_de_cadena_retirado_se_salta(self):
        self.brain.cfg["groq_keys"] = ["k1"]
        self.brain.cfg["groq_fallback_models"] = ["m2", "m3"]
        with mock.patch("atlas_relay.urllib.request.urlopen",
                        side_effect=[self.http_error(429),
                                     self.http_error(404),
                                     self.ok_response()]) as urlopen:
            content, _calls, error, _usage = self.brain.groq_completion(
                [{"role": "user", "content": "hola"}])
        self.assertEqual((content, error), ("ok", None))
        last = json.loads(urlopen.call_args_list[-1][0][0].data)
        self.assertEqual(last["model"], "m3")

    def test_read_env_fallback_models(self):
        with mock.patch.dict(os.environ,
                             {"RELAY_DATA_DIR": "temp/atlas-fallback"}):
            cfg = atlas_relay.read_env()
        self.assertEqual(cfg["groq_fallback_models"],
                         list(atlas_relay.DEFAULT_GROQ_FALLBACK_MODELS))
        with mock.patch.dict(os.environ, {
                "GROQ_FALLBACK_MODELS": "",
                "RELAY_DATA_DIR": "temp/atlas-fallback"}):
            cfg = atlas_relay.read_env()
        self.assertEqual(cfg["groq_fallback_models"], [])


if __name__ == "__main__":
    unittest.main()
