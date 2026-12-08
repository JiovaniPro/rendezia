import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import calendar_tool

TOMORROW = (date.today() + timedelta(days=1)).isoformat()


def fake_session(calendar_payload):
    """Session Google factice : répond à freeBusy et mémorise la requête."""
    sent = []

    def post(url, json, timeout):
        sent.append(json)
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"calendars": {calendar_tool.CALENDAR_ID: calendar_payload}},
        )

    return SimpleNamespace(post=post, sent=sent)


def check(payload, jour=TOMORROW, heure="10:00", duree=60):
    session = fake_session(payload)
    with patch.object(calendar_tool, "session", lambda: session), patch.object(
        calendar_tool, "timezone", lambda: ZoneInfo("Europe/Paris")
    ):
        return calendar_tool.check_availability(jour, heure, duree), session.sent


class AvailabilityTest(unittest.TestCase):
    def test_busy(self):
        result, _ = check({"busy": [{"start": "x", "end": "y"}]})
        self.assertEqual(result["statut"], "occupe")

    def test_free_queries_the_requested_slot_in_calendar_timezone(self):
        result, sent = check({"busy": []}, heure="10:30", duree=45)
        self.assertEqual(result["statut"], "libre")
        self.assertTrue(sent[0]["timeMin"].startswith(f"{TOMORROW}T10:30:00+0"))
        self.assertTrue(sent[0]["timeMax"].startswith(f"{TOMORROW}T11:15:00+0"))

    def test_calendar_error_is_never_reported_as_free(self):
        result, _ = check({"errors": [{"reason": "notFound"}], "busy": []})
        self.assertEqual(result["statut"], "erreur")

    def test_missing_token_is_never_reported_as_free(self):
        with patch.object(calendar_tool, "TOKEN_FILE", calendar_tool.SECRETS_DIR / "absent.json"):
            calendar_tool.session.cache_clear()
            calendar_tool.timezone.cache_clear()
            result = calendar_tool.check_availability(TOMORROW, "10:00")
        self.assertEqual(result["statut"], "erreur")

    def test_past_or_invalid_requests(self):
        for kwargs in (
            {"jour": "2020-01-01"},
            {"jour": "mardi"},
            {"heure": "25:00"},
            {"duree": 0},
        ):
            result, sent = check({"busy": []}, **kwargs)
            self.assertEqual(result["statut"], "erreur", kwargs)
            self.assertEqual(sent, [], kwargs)


if __name__ == "__main__":
    unittest.main()
