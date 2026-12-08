"""Email de confirmation : le serveur SMTP est factice, rien ne part pendant les tests."""

import os
import smtplib
import unittest
from unittest.mock import patch

import notify
import rules
from test_calendar import WEDNESDAY
from test_chat import GraphCase

SMTP_ENV = {
    "SMTP_HOST": "smtp.test", "SMTP_PORT": "587", "SMTP_USER": "salon@test.fr",
    "SMTP_PASSWORD": "secret-de-test", "MAIL_FROM": "", "CONTACT_SALON": "01 99 00 12 34",
}


class FakeSMTP:
    sent: list = []
    error: Exception | None = None

    def __init__(self, host, port, timeout):
        self.tls = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self, context):
        self.tls = True

    def login(self, user, password):
        assert self.tls, "mot de passe envoyé sans chiffrement"

    def send_message(self, message, to_addrs):
        if FakeSMTP.error:
            raise FakeSMTP.error
        FakeSMTP.sent.append((message, to_addrs))


class MailCase(GraphCase):
    def setUp(self):
        super().setUp()
        FakeSMTP.sent, FakeSMTP.error = [], None
        for patcher in (patch.dict(os.environ, SMTP_ENV), patch.object(smtplib, "SMTP", FakeSMTP)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def request(self, contact="marie@example.com", nom="Marie Test", prestation="coupe"):
        return self.say(
            f"{prestation} mercredi 14h, {nom}, {contact}", date=str(WEDNESDAY), heure="14:00",
            prestation=prestation, nom=nom, contact=contact,
        )


class ConfirmationEmailTest(MailCase):
    def test_nothing_is_sent_before_the_yes(self):
        self.assertIn("confirmation sera envoyée à marie@example.com", self.request())
        self.assertEqual(FakeSMTP.sent, [])

    def test_yes_sends_one_email(self):
        self.request()
        reply = self.say("oui")
        self.assertIn("envoyé à marie@example.com", reply)
        self.say("oui")  # simple rappel : pas de second envoi
        self.assertEqual(len(FakeSMTP.sent), 1)
        message, recipients = FakeSMTP.sent[0]
        self.assertEqual(recipients, ["marie@example.com"])
        self.assertEqual(message["From"], "Salon Lumière <salon@test.fr>")
        body = message.get_content()
        for detail in ("14:00", "60 minutes", "coupe", "Marie Test", "01 99 00 12 34"):
            self.assertIn(detail, body)

    def test_phone_contact_gets_no_email(self):
        self.assertIn("Pas d'email", self.request(contact="06 12 34 56 78"))
        self.assertIn("C'est réservé", self.say("oui"))
        self.assertEqual(FakeSMTP.sent, [])

    def test_failure_keeps_the_booking_and_says_so(self):
        self.request()
        FakeSMTP.error = smtplib.SMTPException("refus")
        reply = self.say("oui")
        self.assertIn("C'est réservé", reply)
        self.assertIn("n'a pas pu être envoyé", reply)
        self.assertEqual(len(self.calendar.created), 1)

    def test_without_smtp_settings_nothing_is_promised(self):
        with patch.dict(os.environ, {"SMTP_HOST": ""}):
            self.assertNotIn("email", self.request().lower())
            self.assertNotIn("email", self.say("oui").lower())


class AbuseTest(MailCase):
    def test_address_cannot_smuggle_a_second_recipient(self):
        for address in ("a,victime@example.com", "a;b@example.com", "<x>@example.com", "a@b"):
            self.assertFalse(rules.is_email(address), address)
        self.assertTrue(rules.is_email("marie.test+rdv@mail.example.fr"))

    def test_free_text_cannot_carry_a_link_into_the_email(self):
        self.assertEqual(notify.letters_only("Gagnez sur http://spam.example/x?id=1"),
                         "Gagnez sur httpspamexamplexid")
        self.assertEqual(notify.letters_only("Anne-Marie O'Neil"), "Anne-Marie O'Neil")
        self.assertLessEqual(len(notify.letters_only("a" * 200)), 40)


if __name__ == "__main__":
    unittest.main()
