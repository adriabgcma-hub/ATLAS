import json
import socket
import unittest
from datetime import datetime, timedelta, timezone

import audit_hub as audit


class Ipv4FirstTest(unittest.TestCase):
    def test_ipv4_goes_first_and_order_is_kept(self):
        infos = [
            (socket.AF_INET6, 1, 6, "", ("fe80::1", 8765, 0, 0)),
            (socket.AF_INET, 1, 6, "", ("192.168.1.2", 8765)),
            (socket.AF_INET6, 1, 6, "", ("fe80::2", 8765, 0, 0)),
            (socket.AF_INET, 1, 6, "", ("10.0.0.2", 8765)),
        ]
        ordered = audit.ipv4_first(infos)
        families = [info[0] for info in ordered]
        self.assertEqual(families, [socket.AF_INET, socket.AF_INET,
                                    socket.AF_INET6, socket.AF_INET6])
        self.assertEqual(ordered[0][4][0], "192.168.1.2")
        self.assertEqual(ordered[3][4][0], "fe80::2")


class FreshnessTest(unittest.TestCase):
    def test_parses_utc_with_z(self):
        now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
        age = audit.freshness("2026-11-30T11:59:30Z", now)
        self.assertAlmostEqual(age, 30, delta=1)

    def test_invalid_returns_none(self):
        self.assertIsNone(audit.freshness("no-es-fecha"))
        self.assertIsNone(audit.freshness(None))


class HealthTest(unittest.TestCase):
    def test_ok(self):
        results = audit.evaluate_health(
            {"ok": True, "telegram": "enabled", "llm": "groq"})
        self.assertFalse([r for r in results if r.status == audit.FAIL])
        self.assertTrue(any(r.name == "health" and r.status == audit.OK
                            for r in results))

    def test_without_ok_fails(self):
        results = audit.evaluate_health({"ok": False})
        self.assertEqual(results[0].status, audit.FAIL)


class SystemTest(unittest.TestCase):
    def payload(self, **overrides):
        base = {
            "generated_at": datetime.now(timezone.utc).isoformat().replace(
                "+00:00", "Z"),
            "units": [{"unit": unit, "active": "active"}
                      for unit in audit.EXPECTED_ACTIVE],
            "services": [{"name": "nextcloud", "up": True},
                         {"name": "jellyfin", "up": True}],
            "resources": {
                "mem_used_pct": 40,
                "disk_root": {"total": 100, "free": 50},
            },
        }
        base.update(overrides)
        return base

    def test_all_good(self):
        results = audit.evaluate_system(self.payload())
        self.assertFalse([r for r in results if r.status == audit.FAIL])

    def test_missing_unit_fails(self):
        payload = self.payload()
        payload["units"] = [u for u in payload["units"]
                            if u["unit"] != "atlas-relay.service"]
        results = audit.evaluate_system(payload)
        self.assertTrue(any(r.status == audit.FAIL and "atlas-relay" in r.name
                            for r in results))

    def test_low_disk_fails(self):
        payload = self.payload()
        payload["resources"]["disk_root"]["free"] = 2
        results = audit.evaluate_system(payload)
        self.assertTrue(any(r.status == audit.FAIL and r.name == "disco"
                            for r in results))

    def test_stale_snapshot_fails(self):
        old = datetime.now(timezone.utc) - timedelta(minutes=10)
        payload = self.payload(generated_at=old.isoformat().replace(
            "+00:00", "Z"))
        results = audit.evaluate_system(payload)
        self.assertTrue(any(r.status == audit.FAIL and r.name == "snapshot"
                            for r in results))

    def test_service_down_is_warn(self):
        payload = self.payload(services=[{"name": "nextcloud", "up": False}])
        results = audit.evaluate_system(payload)
        self.assertTrue(any(r.status == audit.WARN and "nextcloud" in r.name
                            for r in results))


class ThermalTest(unittest.TestCase):
    def payload(self, level="ok", pkg=50.0, rpm=1300):
        return {"alerts": {"level": level}, "cpu": {"package_c": pkg},
                "fan": {"rpm": rpm}}

    def test_cool_ok(self):
        results = audit.evaluate_thermal(self.payload())
        self.assertFalse([r for r in results if r.status == audit.FAIL])

    def test_warm_warns(self):
        results = audit.evaluate_thermal(self.payload(level="warn", pkg=70))
        self.assertTrue(any(r.status == audit.WARN and r.name == "thermal.level"
                            for r in results))

    def test_hot_fails(self):
        results = audit.evaluate_thermal(self.payload(level="high", pkg=86))
        self.assertTrue(any(r.status == audit.FAIL for r in results))

    def test_fan_stopped_warns(self):
        results = audit.evaluate_thermal(self.payload(rpm=0))
        self.assertTrue(any(r.status == audit.WARN
                            and r.name == "thermal.ventilador"
                            for r in results))


class HistoryTest(unittest.TestCase):
    def test_empty_fails(self):
        results = audit.evaluate_history({"points": []})
        self.assertEqual(results[0].status, audit.FAIL)

    def test_fresh_ok_and_old_warns(self):
        now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
        fresh = {"points": [{"ts": int(now.timestamp()) - 60}]}
        old = {"points": [{"ts": int(now.timestamp()) - 7200}]}
        self.assertEqual(audit.evaluate_history(fresh, now)[0].status, audit.OK)
        self.assertEqual(audit.evaluate_history(old, now)[0].status, audit.WARN)


class SecretTest(unittest.TestCase):
    def test_detects_bot_token(self):
        text = "http://x/123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
        self.assertIn("token de bot", audit.secret_hits(text))

    def test_detects_env_markers(self):
        self.assertIn("TELEGRAM_BOT_TOKEN", audit.secret_hits("TELEGRAM_BOT_TOKEN=x"))

    def test_clean_payload(self):
        self.assertEqual(audit.secret_hits('{"ok": true, "bot": {"id": 123}}'), [])


class CalendarTest(unittest.TestCase):
    def test_events_ok(self):
        results = audit.evaluate_calendar({"events": [{"uid": "a"}]})
        self.assertEqual(results[0].status, audit.OK)

    def test_missing_events_fails(self):
        self.assertEqual(audit.evaluate_calendar({})[0].status, audit.FAIL)

    def test_not_configured_is_warn(self):
        client = FakeClient({"/v1/calendar/upcoming?days=1":
                             (501, {"ok": False,
                                    "error": "calendar_not_configured"})})
        results = audit.calendar_check(client)
        self.assertEqual(results[0].status, audit.WARN)


class FakeClient:
    def __init__(self, responses):
        self.responses = responses

    def get(self, path, headers=None, timeout=None):
        status, payload = self.responses[path]
        return status, {}, json.dumps(payload).encode(), 1.0

    def post_json(self, path, payload, timeout=None):
        status, body = self.responses[path]
        return status, {}, json.dumps(body).encode(), 1.0


class ContractTest(unittest.TestCase):
    def test_expected_error_passes(self):
        client = FakeClient({"/v1/nope": (404, {"ok": False,
                                                "error": "not_found"})})
        result = audit.error_contract(client, "not_found", "GET", "/v1/nope",
                                      None, 404, "not_found")
        self.assertEqual(result.status, audit.OK)

    def test_unexpected_code_fails(self):
        client = FakeClient({"/v1/nope": (200, {"ok": True})})
        result = audit.error_contract(client, "not_found", "GET", "/v1/nope",
                                      None, 404, "not_found")
        self.assertEqual(result.status, audit.FAIL)


if __name__ == "__main__":
    unittest.main()
