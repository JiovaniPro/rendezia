import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import calendar_tool
import rules

PARIS = ZoneInfo("Europe/Paris")


def next_weekday(weekday):
    day = date.today() + timedelta(days=7)
    return day + timedelta(days=(weekday - day.weekday()) % 7)


WEDNESDAY, SATURDAY, SUNDAY = next_weekday(2), next_weekday(5), next_weekday(6)


def at(day, hhmm):
    return datetime.fromisoformat(f"{day}T{hhmm}").replace(tzinfo=PARIS)


class FakeCalendar:
    """Session Google factice : périodes occupées et événements créés."""

    def __init__(self, *busy, errors=None):
        self.busy, self.errors, self.created = list(busy), errors, []

    def post(self, url, json, timeout):
        if url.endswith("/freeBusy"):
            start = datetime.fromisoformat(json["timeMin"])
            end = datetime.fromisoformat(json["timeMax"])
            calendar = {
                "busy": [
                    {"start": a.isoformat(), "end": b.isoformat()}
                    for a, b in self.busy
                    if a < end and b > start
                ]
            }
            if self.errors:
                calendar["errors"] = self.errors
            payload = {"calendars": {calendar_tool.CALENDAR_ID: calendar}}
        else:
            self.created.append(json)
            self.busy.append(
                (at_iso(json["start"]["dateTime"]), at_iso(json["end"]["dateTime"]))
            )
            payload = {"id": "evt1"}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)


def at_iso(value):
    return datetime.fromisoformat(value)


class CalendarCase(unittest.TestCase):
    def use(self, calendar):
        for name, value in (("session", lambda: calendar), ("timezone", lambda: PARIS)):
            patcher = patch.object(calendar_tool, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return calendar


def times(result):
    return [(a["date"], a["heure"]) for a in result["alternatives"]]


class AvailabilityTest(CalendarCase):
    def test_free(self):
        self.use(FakeCalendar())
        result = calendar_tool.check_availability(str(WEDNESDAY), "10:00")
        self.assertEqual(result["statut"], "libre")

    def test_partial_overlap_is_busy_and_offers_close_slots_same_day(self):
        self.use(FakeCalendar((at(WEDNESDAY, "10:00"), at(WEDNESDAY, "11:00"))))
        result = calendar_tool.check_availability(str(WEDNESDAY), "10:30")
        self.assertEqual(result["statut"], "occupe")
        self.assertEqual(
            times(result),
            [(str(WEDNESDAY), "09:00"), (str(WEDNESDAY), "11:00"), (str(WEDNESDAY), "11:30")],
        )

    def test_full_day_falls_back_to_next_day(self):
        self.use(FakeCalendar((at(WEDNESDAY, "09:00"), at(WEDNESDAY, "19:00"))))
        result = calendar_tool.check_availability(str(WEDNESDAY), "14:00")
        thursday = str(WEDNESDAY + timedelta(days=1))
        self.assertEqual(times(result), [(thursday, "13:30"), (thursday, "14:00"), (thursday, "14:30")])

    def test_closed_day_and_outside_hours_are_refused_with_alternatives(self):
        self.use(FakeCalendar())
        sunday = calendar_tool.check_availability(str(SUNDAY), "10:00")
        self.assertEqual(sunday["statut"], "refuse")
        self.assertIn("dimanche", sunday["raison"])
        self.assertTrue(all(d != str(SUNDAY) for d, _ in times(sunday)))
        # 18:30 + 60 min dépasse la fermeture de 19:00.
        late = calendar_tool.check_availability(str(SATURDAY), "18:30")
        self.assertEqual(late["statut"], "refuse")
        self.assertEqual(times(late)[-1], (str(SATURDAY), "18:00"))

    def test_minimum_notice(self):
        now = at(WEDNESDAY, "10:00")
        self.assertIsNotNone(rules.violation(at(WEDNESDAY, "11:30"), at(WEDNESDAY, "12:30"), now))
        self.assertIsNone(rules.violation(at(WEDNESDAY, "12:00"), at(WEDNESDAY, "13:00"), now))

    def test_calendar_error_is_never_reported_as_free(self):
        self.use(FakeCalendar(errors=[{"reason": "notFound"}]))
        result = calendar_tool.check_availability(str(WEDNESDAY), "10:00")
        self.assertEqual(result["statut"], "erreur")

    def test_invalid_requests(self):
        self.use(FakeCalendar())
        for args in (("mardi", "10:00"), (str(WEDNESDAY), "25:00"), (str(WEDNESDAY), "10:00", 0)):
            self.assertEqual(calendar_tool.check_availability(*args)["statut"], "erreur", args)


class BookingTest(CalendarCase):
    def test_creates_event(self):
        calendar = self.use(FakeCalendar())
        result = calendar_tool.create_booking(str(WEDNESDAY), "14:00", 60, "Camille")
        self.assertEqual(result["statut"], "reserve")
        event = calendar.created[0]
        self.assertEqual(event["summary"], "RDV Camille (RendezIA)")
        self.assertEqual(at_iso(event["start"]["dateTime"]), at(WEDNESDAY, "14:00"))
        self.assertEqual(at_iso(event["end"]["dateTime"]), at(WEDNESDAY, "15:00"))

    def test_never_creates_over_a_partial_overlap_or_outside_hours(self):
        calendar = self.use(FakeCalendar((at(WEDNESDAY, "14:00"), at(WEDNESDAY, "15:00"))))
        for day, hour in ((WEDNESDAY, "13:30"), (WEDNESDAY, "14:30"), (SUNDAY, "10:00")):
            result = calendar_tool.create_booking(str(day), hour, 60, "Camille")
            self.assertNotEqual(result["statut"], "reserve")
        self.assertEqual(calendar.created, [])


class ConfirmationTest(unittest.TestCase):
    def test_clear_agreement(self):
        for text in ("oui", "Oui !", "OK", "d'accord", "Je confirme", "oui merci",
                     "c'est bon pour moi", "Oui, je confirme.", "ça marche", "vas-y"):
            self.assertTrue(rules.is_confirmation(text), text)

    def test_anything_else_is_not_a_confirmation(self):
        for text in ("non", "oui mais plutôt 15h", "oui ?", "ok ?", "pas d'accord", "merci",
                     "je ne confirme pas", "oui... enfin je vais réfléchir", "c'est pas bon",
                     "attendez", "Camille", "c'est combien", ""):
            self.assertFalse(rules.is_confirmation(text), text)


if __name__ == "__main__":
    unittest.main()
