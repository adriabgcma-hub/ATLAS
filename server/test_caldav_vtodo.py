import datetime
import unittest

from atlas_caldav import CalDAVClient, CalDAVError, parse_vtodo, split_vtodos

VTODO = """BEGIN:VCALENDAR
BEGIN:VTODO
UID:r1
SUMMARY:Llamar al dentista
DUE;TZID=Europe/Madrid:20261205T173000
STATUS:NEEDS-ACTION
PRIORITY:5
END:VTODO
END:VCALENDAR
"""


class VTodoParseTests(unittest.TestCase):
    def test_parsea_campos(self):
        items = split_vtodos(VTODO)
        self.assertEqual(len(items), 1)
        todo = parse_vtodo(items[0])
        self.assertEqual(todo["uid"], "r1")
        self.assertEqual(todo["summary"], "Llamar al dentista")
        self.assertEqual(todo["due"], "20261205T173000")
        self.assertIn("TZID=Europe/Madrid", todo["due_params"])
        self.assertEqual(todo["status"], "NEEDS-ACTION")
        self.assertEqual(todo["priority"], "5")

    def test_sin_uid_se_ignora(self):
        self.assertIsNone(parse_vtodo("SUMMARY:Sin uid"))

    def test_despliega_lineas_y_lee_rrule(self):
        ical = ("BEGIN:VTODO\nUID:r2\nSUMMARY:Regar\n plants\n"
                "DUE;VALUE=DATE:20261206\nRRULE:FREQ=WEEKLY\nEND:VTODO\n")
        todo = parse_vtodo(split_vtodos(ical)[0])
        self.assertEqual(todo["summary"], "Regarplants")
        self.assertEqual(todo["due"], "20261206")
        self.assertIn("VALUE=DATE", todo["due_params"])
        self.assertEqual(todo["rrule"], "FREQ=WEEKLY")

    def test_recurrence_id(self):
        ical = ("BEGIN:VTODO\nUID:r3\nRECURRENCE-ID;TZID=Europe/Madrid:"
                "20261205T170000\nDUE:20261205T170000Z\nEND:VTODO\n")
        todo = parse_vtodo(split_vtodos(ical)[0])
        self.assertEqual(todo["recurrence_id"], "20261205T170000")
        self.assertIn("TZID=Europe/Madrid", todo["recurrence_params"])


def report(ics):
    return ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
            'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response>'
            f'<d:propstat><d:prop><c:calendar-data>{ics}</c:calendar-data>'
            '</d:prop></d:propstat></d:response></d:multistatus>').encode()


def due_in(days=1):
    moment = (datetime.datetime.now(datetime.timezone.utc)
              + datetime.timedelta(days=days))
    return moment.strftime("%Y%m%dT%H%M%SZ")


class TodosTests(unittest.TestCase):
    def client(self):
        c = CalDAVClient("u", "p", base_url="http://hub/dav")
        c.home_set = "http://hub/dav/calendars/u/"
        c.calendars = [
            {"id": "/dav/calendars/u/recordatorios/", "name": "Recordatorios"},
            {"id": "/dav/calendars/u/personal/", "name": "Personal"},
        ]
        c.components = {
            "/dav/calendars/u/recordatorios/": {"VTODO"},
            "/dav/calendars/u/personal/": {"VEVENT"},
        }
        return c

    def test_solo_calendarios_vtodo(self):
        c = self.client()
        calls = []

        def fake(url, method, body=None, depth=None, timeout=20, retries=3):
            calls.append(url)
            return report("BEGIN:VTODO\nUID:t1\nSUMMARY:Hoy\n"
                          f"DUE:{due_in()}\nEND:VTODO\n")

        c._call = fake
        items = c.todos()
        self.assertEqual([t["uid"] for t in items], ["t1"])
        self.assertTrue(all("recordatorios" in url for url in calls))

    def test_fallback_sin_expand(self):
        c = self.client()
        seen = []

        def fake(url, method, body=None, depth=None, timeout=20, retries=3):
            seen.append("expand" in body)
            if "expand" in body:
                raise CalDAVError("400")
            return report("BEGIN:VTODO\nUID:t1\nSUMMARY:Hoy\n"
                          f"DUE:{due_in()}\nEND:VTODO\n")

        c._call = fake
        self.assertEqual(len(c.todos()), 1)
        self.assertEqual(seen, [True, False])

    def test_sin_componentes_usa_nombre(self):
        c = self.client()
        c.components = {}
        c.calendars = [
            {"id": "/dav/calendars/u/reminders/", "name": "Reminders"},
            {"id": "/dav/calendars/u/personal/", "name": "Personal"},
        ]
        calls = []
        c._call = lambda url, *a, **k: calls.append(url) or report(
            f"BEGIN:VTODO\nUID:t1\nDUE:{due_in()}\nEND:VTODO\n")
        c.todos()
        self.assertTrue(any("reminders" in url for url in calls))
        self.assertFalse(any("personal" in url for url in calls))

    def test_calendario_por_configuracion(self):
        c = self.client()
        calls = []
        c._call = lambda url, *a, **k: calls.append(url) or report(
            f"BEGIN:VTODO\nUID:t1\nDUE:{due_in()}\nEND:VTODO\n")
        c.todos(calendars=["Personal"])
        self.assertTrue(calls)
        self.assertTrue(all("personal" in url for url in calls))


class DiscoverComponentsTests(unittest.TestCase):
    def test_guarda_componentes_e_incluye_calendario_solo_vtodo(self):
        c = CalDAVClient("u", "p", base_url="http://hub/dav")
        bodies = []

        def fake(url, method, body=None, depth=None, timeout=20, retries=3):
            bodies.append(body or "")
            if "current-user-principal" in (body or ""):
                return ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
                        '<d:response><d:propstat><d:prop>'
                        '<d:current-user-principal><d:href>/dav/principals/u/'
                        '</d:href></d:current-user-principal>'
                        '</d:prop></d:propstat></d:response>'
                        '</d:multistatus>').encode()
            if "calendar-home-set" in (body or ""):
                return ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
                        'xmlns:c="urn:ietf:params:xml:ns:caldav">'
                        '<d:response><d:propstat><d:prop>'
                        '<c:calendar-home-set><d:href>/dav/calendars/u/'
                        '</d:href></c:calendar-home-set>'
                        '</d:prop></d:propstat></d:response>'
                        '</d:multistatus>').encode()
            return ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
                    'xmlns:c="urn:ietf:params:xml:ns:caldav">'
                    '<d:response><d:href>/dav/calendars/u/</d:href></d:response>'
                    '<d:response><d:href>/dav/calendars/u/reminders/</d:href>'
                    '<d:propstat><d:prop><d:displayname>Reminders</d:displayname>'
                    '<c:supported-calendar-component-set>'
                    '<c:comp name="VTODO"/></c:supported-calendar-component-set>'
                    '</d:prop></d:propstat></d:response>'
                    '<d:response><d:href>/dav/calendars/u/personal/</d:href>'
                    '<d:propstat><d:prop><d:displayname>Personal</d:displayname>'
                    '<d:resourcetype><c:calendar/></d:resourcetype>'
                    '<c:supported-calendar-component-set>'
                    '<c:comp name="VEVENT"/></c:supported-calendar-component-set>'
                    '</d:prop></d:propstat></d:response>'
                    '</d:multistatus>').encode()

        c._call = fake
        calendars = c.discover()
        names = [item["name"] for item in calendars]
        self.assertIn("Reminders", names)
        self.assertEqual(c.components["/dav/calendars/u/reminders/"], {"VTODO"})
        self.assertEqual(c.components["/dav/calendars/u/personal/"], {"VEVENT"})
        self.assertTrue(any("supported-calendar-component-set" in body
                            for body in bodies))


if __name__ == "__main__":
    unittest.main()
