import unittest

import atlas_caldav


class ExpandTests(unittest.TestCase):
    def test_report_con_expand_anade_elemento(self):
        client = atlas_caldav.CalDAVClient("u", "p", base_url="http://hub/dav")
        bodies = []

        def fake_call(url, method, body=None, depth=None, timeout=20, retries=3):
            bodies.append(body)
            return (b'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
                    b'xmlns:c="urn:ietf:params:xml:ns:caldav"></d:multistatus>')

        client._call = fake_call
        client._calendar_report("http://hub/dav/cal/", "20260101T000000Z",
                                "20260103T000000Z", timeout=5, expand=True)
        self.assertIn("<C:expand", bodies[0])

    def test_recurrence_id_se_parsea(self):
        parsed = atlas_caldav.parse_vevent(
            "UID:x\n"
            "RECURRENCE-ID;TZID=Europe/Madrid:20261109T103000\n"
            "DTSTART;TZID=Europe/Madrid:20261109T103000\n"
            "SUMMARY:Clase\n")
        self.assertEqual(parsed["recurrence_id"], "20261109T103000")
        self.assertIn("Europe/Madrid", parsed["recurrence_params"])
