"""Graphe de conversation : Gemini est remplacé par des extractions écrites à la main."""

import os
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.genai import errors

import agent
import main
import rules
from test_calendar import SUNDAY, WEDNESDAY, CalendarCase, FakeCalendar, at

client = TestClient(main.app)


def post(message, session_id):
    return client.post("/chat", json={"message": message, "session_id": session_id})


class GraphCase(CalendarCase):
    def setUp(self):
        self.calendar = self.use(FakeCalendar())
        self.understood = {}
        patcher = patch.object(
            agent, "understand", lambda state: agent.Extraction(**self.understood)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        # SMTP_HOST vide : aucun email réel ne part des tests, même avec un .env chargé.
        env = patch.dict(os.environ, {"CONTACT_SALON": "01 99 00 12 34", "SMTP_HOST": ""})
        env.start()
        self.addCleanup(env.stop)
        self.session = self.id()  # une conversation neuve par test

    def say(self, message, **extraction):
        self.understood = extraction
        response = post(message, self.session)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["reply"]

    def full_request(self):
        return self.say(
            "Coupe mercredi 14h, Camille Durand, 06 12 34 56 78",
            date=str(WEDNESDAY), heure="14:00", prestation="coupe",
            nom="Camille Durand", contact="06 12 34 56 78",
        )


class CollectTest(GraphCase):
    def test_progressive_collection_never_asks_twice(self):
        first = self.say("Mercredi à 14h ?", date=str(WEDNESDAY), heure="14:00")
        self.assertIn("disponible", first)
        self.assertIn("prestation", first)
        second = self.say("Une coupe", prestation="coupe")
        self.assertIn("nom", second)
        self.assertNotIn("prestation", second)
        self.assertNotIn("quelle heure", second)
        third = self.say(
            "Camille Durand, 06 12 34 56 78", nom="Camille Durand", contact="06 12 34 56 78"
        )
        for detail in ("14:00", "60 minutes", "coupe", "Camille Durand", "06 12 34 56 78"):
            self.assertIn(detail, third)
        self.assertEqual(self.calendar.created, [])

    def test_date_without_time_asks_only_for_the_time(self):
        reply = self.say("mercredi après-midi", date=str(WEDNESDAY))
        self.assertIn("quelle heure", reply)
        self.assertNotIn("Quel jour", reply)

    def test_invented_name_and_contact_are_ignored(self):
        self.say("Mercredi 14h, une coupe", date=str(WEDNESDAY), heure="14:00",
                 prestation="coupe", nom="Jean Invente", contact="0600000000")
        reply = self.say("alors ?")
        self.assertIn("nom", reply)
        self.assertNotIn("récapitulatif", reply)

    def test_incomplete_contact_is_refused(self):
        reply = self.say("Mercredi 14h coupe, Camille, 123", date=str(WEDNESDAY), heure="14:00",
                         prestation="coupe", nom="Camille", contact="123")
        self.assertIn("téléphone", reply)
        self.assertNotIn("récapitulatif", reply)

    def test_model_side_answer_cannot_claim_anything(self):
        reply = self.say("alors ?", reponse="C'est réservé, votre créneau est disponible !")
        self.assertNotIn("réservé,", reply)
        reply = self.say("des tarifs ?", reponse="Je n'ai pas encore les tarifs.")
        self.assertIn("Je n'ai pas encore les tarifs.", reply)


class BookingFlowTest(GraphCase):
    def test_full_request_in_one_message_then_yes(self):
        recap = self.full_request()
        self.assertIn("Rien n'est encore réservé", recap)
        self.assertEqual(self.calendar.created, [])
        final = self.say("oui")
        self.assertIn("C'est réservé", final)
        for detail in ("14:00", "coupe", "Camille Durand", "06 12 34 56 78"):
            self.assertIn(detail, final)
        self.assertEqual(len(self.calendar.created), 1)
        self.assertIn("06 12 34 56 78", self.calendar.created[0]["description"])
        self.assertIn("coupe", self.calendar.created[0]["description"])
        self.say("oui")  # plus rien en attente
        self.assertEqual(len(self.calendar.created), 1)

    def test_hesitation_then_yes_needs_the_recap_again(self):
        self.full_request()
        reply = self.say("oui mais je vais réfléchir")
        self.assertIn("Rien n'est encore réservé", reply)
        self.assertEqual(self.calendar.created, [])

    def test_changing_time_updates_the_recap(self):
        self.full_request()
        reply = self.say("plutôt changer pour 15h", heure="15:00")
        self.assertIn("15:00", reply)
        self.assertEqual(self.calendar.created, [])

    def test_abandon_forgets_the_slot(self):
        self.full_request()
        self.assertIn("rien n'a été réservé", self.say("laissez tomber", abandon=True))
        self.say("oui")
        self.assertEqual(self.calendar.created, [])

    def test_yes_from_another_session_creates_nothing(self):
        self.full_request()
        self.session = "autre"
        self.say("oui")
        self.assertEqual(self.calendar.created, [])


class WebTest(GraphCase):
    def test_repeated_yes_after_a_lost_reply_recalls_the_booking(self):
        self.full_request()
        self.say("oui")
        reply = self.say("oui")
        self.assertIn("déjà enregistré", reply)
        self.assertIn("14:00", reply)
        self.assertEqual(len(self.calendar.created), 1)

    def test_two_visitors_never_share_information(self):
        self.say("mercredi 14h, Camille", date=str(WEDNESDAY), heure="14:00", nom="Camille")
        self.session = "second-visiteur"
        reply = self.say("une coupe", prestation="coupe")
        self.assertIn("Quel jour", reply)
        self.assertNotIn("Camille", str(agent.graph.get_state(
            {"configurable": {"thread_id": "second-visiteur"}}).values))

    def test_cors_allows_the_demo_page_only(self):
        def preflight(origin):
            return client.options("/chat", headers={
                "Origin": origin, "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type"})

        allowed = preflight("http://localhost:8080")
        self.assertEqual(allowed.headers["access-control-allow-origin"], "http://localhost:8080")
        self.assertNotIn("access-control-allow-origin", preflight("http://evil.example").headers)

    def test_unexpected_error_is_a_clean_reply_readable_by_the_widget(self):
        with patch.object(agent, "respond", side_effect=RuntimeError("secret interne")):
            response = client.post("/chat", json={"message": "a", "session_id": "b"},
                                   headers={"Origin": "http://localhost:8080"})
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("secret", response.text)
        self.assertIn("access-control-allow-origin", response.headers)


class Phase3SafetyTest(GraphCase):
    def test_partial_overlap_offers_alternatives_then_accepts_a_choice(self):
        self.calendar.busy.append((at(WEDNESDAY, "10:00"), at(WEDNESDAY, "11:00")))
        reply = self.say("mercredi 10h30, coupe, Alex, a@ex.fr", date=str(WEDNESDAY),
                         heure="10:30", prestation="coupe", nom="Alex", contact="a@ex.fr")
        self.assertIn("occupé", reply)
        self.assertIn("11:00", reply)
        self.say("oui")
        self.assertEqual(self.calendar.created, [])
        recap = self.say("11h alors", heure="11:00")  # la date est conservée
        self.assertIn("11:00", recap)
        self.assertIn("Rien n'est encore réservé", recap)

    def test_bare_yes_never_picks_a_slot_for_the_client(self):
        self.calendar.busy.append((at(WEDNESDAY, "10:00"), at(WEDNESDAY, "11:00")))
        self.say("mercredi 10h30, coupe, Alex, a@ex.fr", date=str(WEDNESDAY),
                 heure="10:30", prestation="coupe", nom="Alex", contact="a@ex.fr")
        # Le modèle choisit le premier créneau de la liste à partir d'un « oui ».
        reply = self.say("oui", date=str(WEDNESDAY), heure="09:00")
        self.assertIn("quelle heure", reply)
        self.assertNotIn("récapitulatif", reply)

    def test_closed_day(self):
        reply = self.say("dimanche 10h", date=str(SUNDAY), heure="10:00")
        self.assertIn("fermé le dimanche", reply)
        self.assertIn(rules.label(at(SUNDAY + timedelta(days=1), "10:00")), reply)
        self.say("oui")
        self.assertEqual(self.calendar.created, [])

    def test_slot_taken_between_recap_and_yes(self):
        self.full_request()
        self.calendar.busy.append((at(WEDNESDAY, "14:00"), at(WEDNESDAY, "15:00")))
        self.assertIn("plus disponible", self.say("oui"))
        self.assertEqual(self.calendar.created, [])


class CancellationTest(GraphCase):
    def assert_escalated(self, reply):
        self.assertIn("01 99 00 12 34", reply)
        self.assertIn("ne peux pas", reply)

    def test_code_detects_it_even_if_the_model_does_not(self):
        self.full_request()
        self.assert_escalated(self.say("Au fait, annulez mon rendez-vous de jeudi"))
        self.say("oui")  # le récapitulatif en attente est abandonné
        self.assertEqual(self.calendar.created, [])

    def test_model_detects_unusual_wording(self):
        self.say("Mercredi 14h", date=str(WEDNESDAY), heure="14:00")
        self.assert_escalated(
            self.say("mon créneau de jeudi, je préfère laisser tomber",
                     annulation_ou_modification=True)
        )
        self.assertEqual(self.calendar.created, [])

    def test_bare_yes_after_escalation_is_not_a_new_cancellation(self):
        self.say("Mercredi 14h", date=str(WEDNESDAY), heure="14:00")
        self.say("annulez mon rendez-vous de lundi")
        # Le modèle, influencé par l'historique, classe « oui » comme une annulation.
        reply = self.say("oui", annulation_ou_modification=True)
        self.assertNotIn("ne peux pas", reply)
        self.assertIn("prestation", reply)
        self.assertEqual(self.calendar.created, [])

    def test_yes_combined_with_cancellation_creates_nothing(self):
        self.full_request()
        self.assert_escalated(self.say("oui, et annulez l'ancien"))
        self.assertEqual(self.calendar.created, [])

    def test_detection_table(self):
        for text in ("Je veux annuler", "annulation svp", "je ne pourrai pas venir mardi",
                     "Pouvez-vous déplacer mon rendez-vous ?", "modifier ma réservation",
                     "supprimez mon rdv", "j'ai un empêchement"):
            self.assertTrue(rules.is_change_request(text, booked=False), text)
        for text in ("Je voudrais un rendez-vous", "changer pour 15h", "plutôt jeudi",
                     "je peux réserver à l'avance ?", "oui"):
            self.assertFalse(rules.is_change_request(text, booked=False), text)
        # Après une réservation, tout déplacement vise un rendez-vous existant.
        self.assertTrue(rules.is_change_request("on peut décaler à 15h ?", booked=True))


class GeminiErrorTest(unittest.TestCase):
    def test_missing_key(self):
        agent.get_client.cache_clear()
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}), patch.object(
            agent.calendar_tool, "timezone", side_effect=OSError
        ):
            response = post("Bonjour", "sans-cle")
        self.assertEqual(response.status_code, 503)
        self.assertIn("GEMINI_API_KEY", response.json()["detail"])

    def test_invalid_key(self):
        def fail(**kwargs):
            raise errors.APIError(400, {"error": {"message": "API key not valid."}})

        fake = SimpleNamespace(models=SimpleNamespace(generate_content=fail))
        with patch.object(agent, "get_client", lambda: fake), patch.object(
            agent.calendar_tool, "timezone", side_effect=OSError
        ):
            response = post("Bonjour", "mauvaise-cle")
        self.assertEqual(response.status_code, 502)
        self.assertIn("invalide", response.json()["detail"])

    def test_empty_message_rejected(self):
        self.assertEqual(post("", "vide").status_code, 422)


if __name__ == "__main__":
    unittest.main()
