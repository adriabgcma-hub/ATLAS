import unittest

import atlas_vigia


class SshTests(unittest.TestCase):
    def test_login_aceptado(self):
        events = atlas_vigia.parse_journal_entry({
            "_SYSTEMD_UNIT": "ssh.service", "SYSLOG_IDENTIFIER": "sshd",
            "MESSAGE": "Accepted publickey for adria_admin from 10.0.0.5 "
                       "port 5522 ssh2: ED25519 SHA256:abc",
            "__CURSOR": "c1",
        })
        self.assertEqual(events[0]["kind"], "ssh")
        self.assertEqual(events[0]["payload"]["user"], "adria_admin")
        self.assertEqual(events[0]["payload"]["ip"], "10.0.0.5")
        self.assertEqual(events[0]["journal_cursor"], "c1")


class SudoTests(unittest.TestCase):
    def test_interactivo_y_no_interactivo(self):
        interactive = atlas_vigia.parse_journal_entry({
            "SYSLOG_IDENTIFIER": "sudo",
            "MESSAGE": "adria_admin : TTY=pts/0 ; PWD=/home/adria_admin ; "
                       "USER=root ; COMMAND=/usr/bin/systemctl restart atlas-relay",
        })[0]
        self.assertEqual(interactive["kind"], "sudo")
        self.assertTrue(interactive["payload"]["interactive"])
        self.assertEqual(interactive["payload"]["command"],
                         "/usr/bin/systemctl restart atlas-relay")

        background = atlas_vigia.parse_journal_entry({
            "SYSLOG_IDENTIFIER": "sudo",
            "MESSAGE": "adria_admin : TTY=unknown ; PWD=/opt/atlas/repo ; "
                       "USER=atlas ; COMMAND=/usr/bin/git pull",
        })[0]
        self.assertFalse(background["payload"]["interactive"])


class UnitTests(unittest.TestCase):
    def test_relay_iniciado(self):
        events = atlas_vigia.parse_journal_entry({
            "_SYSTEMD_UNIT": "atlas-relay.service",
            "SYSLOG_IDENTIFIER": "systemd",
            "MESSAGE": "Started ATLAS relay (cerebro HTTP + Telegram, solo stdlib).",
        })
        self.assertEqual(events[0]["kind"], "relay")
        self.assertEqual(events[0]["payload"]["action"], "started")

    def test_watchdog(self):
        events = atlas_vigia.parse_journal_entry({
            "_SYSTEMD_UNIT": "atlas-health.service",
            "SYSLOG_IDENTIFIER": "atlas-healthcheck",
            "MESSAGE": "relay reiniciado",
        })
        self.assertEqual(events[0]["kind"], "watchdog")


class WindowTests(unittest.TestCase):
    def test_agrupa_y_vacia(self):
        now = [0.0]
        group = atlas_vigia.WindowGroup(60, clock=lambda: now[0])
        self.assertTrue(group.add("ip", {"kind": "sudo", "payload": {"ip": "1"}}))
        self.assertFalse(group.add("ip", {"kind": "sudo", "payload": {"ip": "1"}}))
        self.assertFalse(group.add("ip", {"kind": "sudo", "payload": {"ip": "1"}}))
        self.assertEqual(group.flush(), [])
        now[0] = 61.0
        flushed = group.flush()
        self.assertEqual(len(flushed), 1)
        self.assertEqual(flushed[0]["payload"]["count"], 3)
        self.assertTrue(flushed[0]["payload"]["more"])
        self.assertEqual(group.flush(), [])

    def test_si_el_primero_ya_se_envio_solo_cuenta_los_extra(self):
        now = [0.0]
        group = atlas_vigia.WindowGroup(60, clock=lambda: now[0])
        self.assertTrue(group.add("ip", {"kind": "ssh", "payload": {"ip": "1"}},
                                  already_sent=True))
        self.assertFalse(group.add("ip", {"kind": "ssh", "payload": {"ip": "1"}}))
        now[0] = 61.0
        flushed = group.flush()
        self.assertEqual(flushed[0]["payload"]["count"], 1)
        self.assertTrue(flushed[0]["payload"]["more"])

    def test_lista_los_comandos_agrupados(self):
        now = [0.0]
        group = atlas_vigia.WindowGroup(60, clock=lambda: now[0])
        group.add("sudo", {"kind": "sudo", "payload": {"command": "uno"}})
        group.add("sudo", {"kind": "sudo", "payload": {"command": "dos"}})
        now[0] = 61.0
        flushed = group.flush()
        self.assertEqual(flushed[0]["payload"]["commands"], ["uno", "dos"])
