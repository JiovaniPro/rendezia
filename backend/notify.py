"""Email de confirmation au client, par SMTP (bibliothèque standard)."""

import logging
import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr

import rules

BUSINESS = "Salon Lumière"
log = logging.getLogger("uvicorn.error")


def enabled() -> bool:
    return bool(os.getenv("SMTP_HOST", "").strip())


def letters_only(text: str) -> str:
    """Le nom et la prestation viennent du client : ni lien, ni adresse, ni long message."""
    kept = "".join(c for c in text if c.isalpha() or c in " -'’")
    return " ".join(kept.split())[:40]


def _message(booking: dict) -> EmailMessage:
    when = rules.label(datetime.fromisoformat(f"{booking['date']}T{booking['heure']}"))
    contact = os.getenv("CONTACT_SALON", "").strip()
    message = EmailMessage()
    message["Subject"] = f"Votre rendez-vous au {BUSINESS} : {when}"
    sender = os.getenv("MAIL_FROM", "").strip() or os.getenv("SMTP_USER", "")
    message["From"] = formataddr((BUSINESS, sender))
    message["To"] = booking["contact"]
    message.set_content(
        f"Bonjour {letters_only(booking['nom_client'])},\n\n"
        f"Votre rendez-vous au {BUSINESS} est confirmé.\n\n"
        f"Date : {when}\n"
        f"Durée : {booking['duree_minutes']} minutes\n"
        f"Prestation : {letters_only(booking['prestation'])}\n\n"
        f"Pour l'annuler ou le déplacer, contactez le salon"
        f"{f' au {contact}' if contact else ''}.\n\n"
        "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.\n\n"
        f"{BUSINESS} — réservation par RendezIA\n"
    )
    return message


def send_confirmation(booking: dict) -> bool:
    """Envoie l'email ; ne lève jamais : le rendez-vous reste réservé quoi qu'il arrive."""
    try:
        host, port = os.environ["SMTP_HOST"].strip(), int(os.getenv("SMTP_PORT") or 587)
        context = ssl.create_default_context()
        if port == 465:  # TLS dès la connexion
            server = smtplib.SMTP_SSL(host, port, timeout=10, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=10)
        with server:
            if port != 465:
                server.starttls(context=context)  # jamais de mot de passe en clair
            server.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
            server.send_message(_message(booking), to_addrs=[booking["contact"]])
    except Exception:
        log.exception("Email de confirmation non envoyé")
        return False
    log.info("Email de confirmation envoyé")  # sans l'adresse du client
    return True
