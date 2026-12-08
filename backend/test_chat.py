import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from google.genai import errors

import main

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


if __name__ == "__main__":
    unittest.main()
