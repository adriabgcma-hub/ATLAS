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


class BackupJournalTests(unittest.TestCase):
    def entry(self, message, micros):
        return {"_SYSTEMD_UNIT": "atlas-backup.service",
                "MESSAGE": message, "__REALTIME_TIMESTAMP": str(micros)}

    def test_ultimo_ok_con_tamano(self):
        outcome = atlas_vigia.parse_backup_journal([
            self.entry("[atlas-backup 03:36:45] tamaño del backup: 237M",
                       1795919805000000),
            self.entry("[atlas-backup 03:37:20] backup completado",
                       1795919840000000),
        ])
        self.assertEqual(outcome["kind"], "backup.ok")
        self.assertEqual(outcome["size_text"], "237M")
        self.assertTrue(outcome["at"].startswith("2026-11-29"))

    def test_omitido_por_falta_de_tarjeta(self):
        outcome = atlas_vigia.parse_backup_journal([
            self.entry("[atlas-backup 03:00:01] unidad ATLASBACKUP no "
                       "presente; nada que hacer", 1795919801000000)])
        self.assertEqual(outcome["kind"], "backup.skipped")
        self.assertEqual(outcome["reason"], "no_card")

    def test_error(self):
        outcome = atlas_vigia.parse_backup_journal([
            self.entry("[atlas-backup 03:10:00] ERROR: export vacío de "
                       "mariadb-data; aborto", 1795919801000000),
            self.entry("Failed to start Backup de Atlas Hub.",
                       1795919803000000),
        ])
        self.assertEqual(outcome["kind"], "backup.failed")
        self.assertIn("export vacío", outcome["error"])

    def test_conserva_el_ultimo_ok(self):
        outcome, last_ok = atlas_vigia.parse_backup_journal_history([
            self.entry("[atlas-backup 03:37:20] backup completado",
                       1795919840000000),
            self.entry("[atlas-backup 03:00:01] unidad ATLASBACKUP no "
                       "presente; nada que hacer", 1796513600000000),
        ])
        self.assertEqual(outcome["kind"], "backup.skipped")
        self.assertEqual(last_ok["kind"], "backup.ok")

    def test_fallo_sin_linea_especifica(self):
        outcome = atlas_vigia.parse_backup_journal([
            self.entry("[atlas-backup 03:37:20] backup completado",
                       1795919840000000),
            self.entry("Failed to start Backup de Atlas Hub.",
                       1796513600000000),
        ])
        self.assertEqual(outcome["kind"], "backup.failed")
        self.assertIn("atlas-backup", outcome["error"])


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
