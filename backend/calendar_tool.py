"""Lecture de Google Calendar : outil check_availability de RendezIA."""

import logging
import os
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials

API = "https://www.googleapis.com/calendar/v3"
SCOPE_READONLY = "https://www.googleapis.com/auth/calendar.readonly"
# Hors du repo : contient client_secret.json et token.json.
SECRETS_DIR = Path(os.getenv("RENDEZIA_SECRETS_DIR") or Path.home() / ".rendezia")
TOKEN_FILE = SECRETS_DIR / "token.json"
CALENDAR_ID = os.getenv("GOOGLE_CALENDAR_ID") or "primary"

log = logging.getLogger("uvicorn.error")


@lru_cache
def session() -> AuthorizedSession:
    # Le jeton d'accès est rafraîchi automatiquement à partir du refresh token.
    return AuthorizedSession(Credentials.from_authorized_user_file(TOKEN_FILE, [SCOPE_READONLY]))


@lru_cache
def timezone() -> ZoneInfo:
    """Fuseau du calendrier lui-même : rien à configurer."""
    response = session().get(f"{API}/calendars/{quote(CALENDAR_ID)}", timeout=15)
    response.raise_for_status()
    return ZoneInfo(response.json()["timeZone"])


def is_busy(start: datetime, end: datetime) -> bool:
    response = session().post(
        f"{API}/freeBusy",
        json={
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "items": [{"id": CALENDAR_ID}],
        },
        timeout=15,
    )
    response.raise_for_status()
    calendar = response.json()["calendars"][CALENDAR_ID]
    if calendar.get("errors"):
        # Sans cette vérification, un calendrier introuvable paraîtrait libre.
        raise RuntimeError(f"freeBusy : {calendar['errors']}")
    return bool(calendar["busy"])


def check_availability(date: str, heure: str, duree_minutes: int = 60) -> dict:
    """Vérifie dans le calendrier du salon si un créneau est libre ou occupé. Ne réserve rien.

    Args:
        date: date du créneau au format AAAA-MM-JJ.
        heure: heure de début au format HH:MM (24 h).
        duree_minutes: durée en minutes (60 si le client ne précise pas).
    """
    slot = {"date": date, "heure": heure, "duree_minutes": duree_minutes}

    def result(statut: str, **extra) -> dict:
        log.info("check_availability(%s, %s, %s) -> %s %s", date, heure, duree_minutes, statut, extra or "")
        return {**slot, "statut": statut, **extra}

    try:
        naive = datetime.strptime(f"{date} {heure}", "%Y-%m-%d %H:%M")
        duration = int(duree_minutes)
    except (ValueError, TypeError):
        return result("erreur", message="Date ou heure illisible (AAAA-MM-JJ et HH:MM).")
    if not 5 <= duration <= 480:
        return result("erreur", message="Durée invalide.")

    try:
        start = naive.replace(tzinfo=timezone())
        if start < datetime.now(start.tzinfo):
            return result("erreur", message="Ce créneau est dans le passé.")
        busy = is_busy(start, start + timedelta(minutes=duration))
    except Exception:
        log.exception("Calendrier inaccessible")
        return result("erreur", message="Calendrier inaccessible, disponibilité inconnue.")
    return result("occupe" if busy else "libre")
