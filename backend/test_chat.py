import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from google.genai import errors

import main
from test_calendar import WEDNESDAY, CalendarCase, FakeCalendar

client = TestClient(main.app)


class FakeGemini:
    def __init__(self, error=None):
        self.error = error
        self.calls = []
        self.models = self

    def generate_content(self, *, model, contents, config):
        self.calls.append([(c.role, c.parts[0].text) for c in contents])
        if self.error:
            raise self.error
        return SimpleNamespace(text=f"réponse {len(self.calls)}")


def post(message, session_id="s1"):
    return client.post("/chat", json={"message": message, "session_id": session_id})


class ChatTest(unittest.TestCase):
    def setUp(self):
        main.sessions.clear()
        main.get_client.cache_clear()
        # Jamais d'appel au vrai calendrier depuis les tests.
        timezone = patch.object(main.calendar_tool, "timezone", lambda: ZoneInfo("Europe/Paris"))
        timezone.start()
        self.addCleanup(timezone.stop)

    def test_history_is_kept_per_session(self):
        fake = FakeGemini()
        with patch.object(main, "get_client", lambda: fake):
            self.assertEqual(post("Bonjour").json(), {"reply": "réponse 1"})
            post("mardi après-midi")
            post("Salut", session_id="s2")
        self.assertEqual(
            fake.calls[1],
            [("user", "Bonjour"), ("model", "réponse 1"), ("user", "mardi après-midi")],
        )
        self.assertEqual(fake.calls[2], [("user", "Salut")])

    def test_missing_key(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            res = post("Bonjour")
        self.assertEqual(res.status_code, 503)
        self.assertIn("GEMINI_API_KEY", res.json()["detail"])

    def test_invalid_key_is_reported_and_history_stays_clean(self):
        error = errors.APIError(400, {"error": {"message": "API key not valid."}})
        with patch.object(main, "get_client", lambda: FakeGemini(error)):
            res = post("Bonjour")
        self.assertEqual(res.status_code, 502)
        self.assertIn("invalide", res.json()["detail"])
        self.assertFalse(main.sessions.get("s1"))

    def test_empty_message_rejected(self):
        self.assertEqual(post("").status_code, 422)


class ProposingGemini:
    """Faux modèle qui appelle propose_booking à chaque tour et prétend avoir réservé."""

    def __init__(self):
        self.models = self

    def generate_content(self, *, model, contents, config):
        tools = {tool.__name__: tool for tool in config.tools}
        tools["propose_booking"](str(WEDNESDAY), "14:00", "Camille")
        return SimpleNamespace(text="C'est réservé !")


class BookingFlowTest(CalendarCase):
    def setUp(self):
        main.sessions.clear()
        main.pending.clear()
        self.calendar = self.use(FakeCalendar())
        patcher = patch.object(main, "get_client", lambda: ProposingGemini())
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_first_request_only_shows_a_server_written_recap(self):
        reply = post("Réservez mercredi 14h, je suis Camille, je confirme").json()["reply"]
        self.assertIn("Rien n'est encore réservé", reply)
        self.assertIn("14:00", reply)
        self.assertEqual(self.calendar.created, [])

    def test_yes_creates_exactly_one_event_without_the_model(self):
        post("mercredi 14h, Camille")
        with patch.object(main, "get_client", side_effect=AssertionError("modèle appelé")):
            reply = post("oui").json()["reply"]
        self.assertIn("C'est réservé", reply)
        self.assertEqual(len(self.calendar.created), 1)
        post("oui")  # le créneau est désormais occupé : pas de second événement
        self.assertEqual(len(self.calendar.created), 1)

    def test_yes_from_another_session_creates_nothing(self):
        post("mercredi 14h, Camille")
        post("oui", session_id="autre")
        self.assertEqual(self.calendar.created, [])

    def test_hesitation_creates_nothing(self):
        post("mercredi 14h, Camille")
        post("oui mais je vais réfléchir")
        self.assertEqual(self.calendar.created, [])


if __name__ == "__main__":
    unittest.main()
