import datetime
import time
import unittest

from atlas_caldav import CalDAVClient, CalDAVError, _is_trashbin


def propfind_xml(hrefs):
    responses = "".join(
        f"<d:response><d:href>{href}</d:href></d:response>" for href in hrefs)
    return (f'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
            f"{responses}</d:multistatus>").encode()


def vevent(uid, start):
    return ("BEGIN:VCALENDAR\nBEGIN:VEVENT\n"
            f"UID:{uid}\nDTSTART:{start}\nDTEND:{start}\nSUMMARY:{uid}\n"
            "END:VEVENT\nEND:VCALENDAR\n")


def report_xml(ics):
    return ('<?xml version="1.0"?>'
            '<d:multistatus xmlns:d="DAV:" '
            'xmlns:c="urn:ietf:params:xml:ns:caldav">'
            "<d:response><d:propstat><d:prop>"
            f"<c:calendar-data>{ics}</c:calendar-data>"
            "</d:prop></d:propstat></d:response></d:multistatus>").encode()


def tomorrow():
    moment = (datetime.datetime.now(datetime.timezone.utc)
              + datetime.timedelta(days=1))
    return moment.strftime("%Y%m%dT%H%M%SZ")


class UpcomingTest(unittest.TestCase):
    def make_client(self):
        client = CalDAVClient("u", "p", base_url="http://hub.example/dav")
        client.home_set = "http://hub.example/dav/calendars/u/"
        client.calendars = [
            {"id": "/remote.php/dav/calendars/u/personal/", "name": "Personal"},
            {"id": "/remote.php/dav/calendars/u/trashbin/", "name": "trashbin"},
        ]
        return client

    def test_trashbin_is_detected(self):
        self.assertTrue(_is_trashbin({"id": "/a/trashbin/"}))
        self.assertFalse(_is_trashbin({"id": "/a/personal/"}))

    def test_skips_trashbin_and_returns_events(self):
        client = self.make_client()
        calls = []

        def fake_call(url, method, body=None, depth=None, timeout=20,
                      retries=3):
            calls.append((method, url))
            if method == "REPORT":
                raise CalDAVError("sin soporte")
            return propfind_xml(
                ["/remote.php/dav/calendars/u/personal/e.ics"])

        client._call = fake_call
        client._call_get = lambda url, timeout=20: vevent("e1", tomorrow())

        events = client.upcoming(days=2)

        self.assertEqual([e["uid"] for e in events], ["e1"])
        self.assertEqual(events[0]["calendar"], "Personal")
        self.assertFalse(any("trashbin" in url for _, url in calls))
        self.assertIn(("REPORT", calls[0][1]), calls)

    def test_report_path_avoids_get_per_event(self):
        client = self.make_client()
        client.calendars = [
            {"id": "/remote.php/dav/calendars/u/personal/", "name": "Personal"},
        ]
        gets = []

        def fake_call(url, method, body=None, depth=None, timeout=20,
                      retries=3):
            self.assertEqual(method, "REPORT")
            self.assertIn("time-range", body)
            return report_xml(vevent("r1", tomorrow()))

        client._call = fake_call
        client._call_get = lambda url, timeout=20: gets.append(url) or ""

        events = client.upcoming(days=2)

        self.assertEqual([e["uid"] for e in events], ["r1"])
        self.assertEqual(gets, [])

    def test_los_calendarios_se_consultan_en_paralelo(self):
        client = self.make_client()
        client.calendars = [
            {"id": "/remote.php/dav/calendars/u/a/", "name": "A"},
            {"id": "/remote.php/dav/calendars/u/b/", "name": "B"},
        ]

        def fake_call(url, method, body=None, depth=None, timeout=20,
                      retries=3):
            time.sleep(0.2)
            uid = "a-event" if "/a/" in url else "b-event"
            return report_xml(vevent(uid, tomorrow()))

        client._call = fake_call
        started = time.monotonic()
        events = client.upcoming(days=2)
        elapsed = time.monotonic() - started

        self.assertEqual(sorted(e["uid"] for e in events), ["a-event", "b-event"])
        self.assertLess(elapsed, 0.36)

    def test_rango_explicito_usa_las_fechas_pedidas(self):
        client = self.make_client()
        client.calendars = [
            {"id": "/remote.php/dav/calendars/u/personal/", "name": "Personal"},
        ]
        bodies = []

        def fake_call(url, method, body=None, depth=None, timeout=20,
                      retries=3):
            bodies.append(body)
            return report_xml(vevent("r1", "20261210T100000Z"))

        client._call = fake_call
        start = datetime.datetime(2026, 12, 7, tzinfo=datetime.timezone.utc)
        end = datetime.datetime(2026, 12, 14, tzinfo=datetime.timezone.utc)
        client.upcoming(start=start, end=end)

        self.assertTrue(bodies)
        self.assertIn('start="20261207T000000Z"', bodies[0])
        self.assertIn('end="20261214T000000Z"', bodies[0])

    def test_zero_deadline_returns_empty_without_calls(self):
        client = self.make_client()
        calls = []
        client._call = lambda *args, **kwargs: calls.append(args)
        self.assertEqual(client.upcoming(days=1, deadline_s=0), [])
        self.assertEqual(calls, [])

    def test_failed_get_does_not_drop_other_events(self):
        client = self.make_client()
        client.calendars = [
            {"id": "/remote.php/dav/calendars/u/personal/", "name": "Personal"},
        ]

        def fake_call(url, method, body=None, depth=None, timeout=20,
                      retries=3):
            if method == "REPORT":
                raise CalDAVError("sin soporte")
            return propfind_xml([
                "/remote.php/dav/calendars/u/personal/ok.ics",
                "/remote.php/dav/calendars/u/personal/bad.ics",
            ])

        def fake_get(url, timeout=20):
            if url.endswith("bad.ics"):
                raise CalDAVError("red")
            return vevent("ok", tomorrow())

        client._call = fake_call
        client._call_get = fake_get

        events = client.upcoming(days=2)

        self.assertEqual([e["uid"] for e in events], ["ok"])


if __name__ == "__main__":
    unittest.main()
