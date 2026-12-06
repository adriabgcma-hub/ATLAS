"""Pruebas offline de las tarjetas de herramientas del chat (sin red)."""

from __future__ import annotations

import unittest

import atlas_relay


class ToolResultStatusTests(unittest.TestCase):
    def test_exito_por_defecto(self):
        self.assertEqual(atlas_relay.tool_result_status("creado en Deberes"), "succeeded")

    def test_denegacion_y_caducidad(self):
        self.assertEqual(atlas_relay.tool_result_status("denegada por el usuario"),
                         "rejected")
        self.assertEqual(atlas_relay.tool_result_status("caducada sin respuesta"),
                         "cancelled")
        self.assertEqual(atlas_relay.tool_result_status("cancelada a mitad de turno"),
                         "cancelled")

    def test_fallos_estables(self):
        for text in ("herramienta desconocida",
                     "Hefesto no está disponible (offline)",
                     "calendario no disponible (red)",
                     "no se pudo pulsar la tecla del sistema: sin foco",
                     "fecha inválida (YYYY-MM-DD o YYYY-MM-DDTHH:MM)"):
            self.assertEqual(atlas_relay.tool_result_status(text), "failed", text)


class ShouldShowToolCardTests(unittest.TestCase):
    def test_las_lecturas_triviales_no_dejan_tarjeta(self):
        for name in ("calendar_read", "hefesto_system", "hefesto_list_dir",
                     "hefesto_read_file"):
            self.assertFalse(
                atlas_relay.should_show_tool_card(name, {}, "succeeded"), name)

    def test_un_error_siempre_deja_tarjeta(self):
        self.assertTrue(
            atlas_relay.should_show_tool_card("calendar_read", {}, "failed"))

    def test_las_listas_no_dejan_tarjeta(self):
        self.assertFalse(
            atlas_relay.should_show_tool_card("hefesto_apps", {"action": "list"},
                                             "succeeded"))
        self.assertFalse(
            atlas_relay.should_show_tool_card("hefesto_windows", {"action": "list"},
                                             "succeeded"))

    def test_los_efectos_dejan_tarjeta(self):
        for name in ("calendar_write", "hefesto_write_file", "hefesto_rename",
                     "hefesto_keyboard", "hefesto_media", "hefesto_terminal",
                     "hefesto_capture", "hefesto_echo", "hefesto_open_url"):
            self.assertTrue(
                atlas_relay.should_show_tool_card(name, {}, "succeeded"), name)


class ToolCardSummaryTests(unittest.TestCase):
    def test_calendario_sin_titulo_del_evento(self):
        summary = atlas_relay.tool_card_summary(
            "calendar_write",
            {"action": "create", "calendar": "Deberes", "summary": "Muy privado"},
        )
        self.assertEqual(summary, "Crear evento en Deberes")
        self.assertNotIn("Muy privado", summary)

    def test_teclado_y_terminal_no_filtran_contenido(self):
        teclado = atlas_relay.tool_card_summary(
            "hefesto_keyboard", {"action": "type", "text": "contraseña"})
        self.assertEqual(teclado, "Teclear en la app en primer plano")
        self.assertNotIn("contraseña", teclado)
        terminal = atlas_relay.tool_card_summary(
            "hefesto_terminal", {"program": "/bin/echo", "args": ["hola"]})
        self.assertEqual(terminal, "Ejecutar comando")
        self.assertNotIn("/bin/echo", terminal)

    def test_archivos_sin_rutas(self):
        self.assertEqual(
            atlas_relay.tool_card_summary(
                "hefesto_write_file", {"path": "/Users/adria/privado.txt"}),
            "Escribir archivo")
        self.assertEqual(
            atlas_relay.tool_card_summary(
                "hefesto_rename", {"from": "/a", "to": "/b"}),
            "Mover archivo")

    def test_multimedia_y_ventanas_describen_la_accion(self):
        self.assertEqual(
            atlas_relay.tool_card_summary("hefesto_media",
                                          {"action": "volume_up", "count": 2}),
            "Subir el volumen (2 pasos)")
        self.assertEqual(
            atlas_relay.tool_card_summary("hefesto_media",
                                          {"action": "volume_set", "level": 30}),
            "Volumen al 30 %")
        self.assertEqual(
            atlas_relay.tool_card_summary("hefesto_windows",
                                          {"action": "focus", "app": "Safari"}),
            "Traer al frente la ventana de Safari")
        self.assertEqual(
            atlas_relay.tool_card_summary("hefesto_windows",
                                          {"action": "move", "app": "Safari",
                                           "place": "left"}),
            "Mover la ventana de Safari a la izquierda")
        self.assertEqual(
            atlas_relay.tool_card_summary("hefesto_windows",
                                          {"action": "move", "app": "Safari",
                                           "screen": "retina"}),
            "Mover la ventana de Safari en la pantalla retina")
        self.assertEqual(
            atlas_relay.tool_card_summary("hefesto_apps",
                                          {"action": "open", "name": "Qoder",
                                           "screen": "secondary"}),
            "Abrir Qoder en la pantalla secundaria")

    def test_abrir_web_no_filtra_la_url(self):
        summary = atlas_relay.tool_card_summary(
            "hefesto_open_url", {"url": "https://example.com/?token=secreto"})
        self.assertEqual(summary, "Abrir la web")
        self.assertNotIn("token", summary)


if __name__ == "__main__":
    unittest.main()
