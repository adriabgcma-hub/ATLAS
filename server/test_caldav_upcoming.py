import datetime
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
            calls.append(url)
            return propfind_xml(
                ["/remote.php/dav/calendars/u/personal/e.ics"])

        client._call = fake_call
        client._call_get = lambda url, timeout=20: vevent("e1", tomorrow())

        events = client.upcoming(days=2)

        self.assertEqual([e["uid"] for e in events], ["e1"])
        self.assertEqual(events[0]["calendar"], "Personal")
        self.assertFalse(any("trashbin" in url for url in calls))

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
