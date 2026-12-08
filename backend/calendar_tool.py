"""Google Calendar : disponibilité (check_availability) et réservation (create_booking)."""

import logging
import os
from datetime import datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from threading import Lock
from urllib.parse import quote
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials

import rules

API = "https://www.googleapis.com/calendar/v3"
SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
]
# Hors du repo : contient client_secret.json et token.json.
SECRETS_DIR = Path(os.getenv("RENDEZIA_SECRETS_DIR") or Path.home() / ".rendezia")
TOKEN_FILE = SECRETS_DIR / "token.json"
CALENDAR_ID = os.getenv("GOOGLE_CALENDAR_ID") or "primary"

log = logging.getLogger("uvicorn.error")
# ponytail: verrou en mémoire (un seul processus) pour que deux clients ne prennent pas
# le même créneau. Avec plusieurs processus, il faudra un verrou partagé.
_booking_lock = Lock()


@lru_cache
def session() -> AuthorizedSession:
    # Le jeton d'accès est rafraîchi automatiquement à partir du refresh token.
    return AuthorizedSession(Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES))


@lru_cache
def timezone() -> ZoneInfo:
    """Fuseau du calendrier lui-même : rien à configurer."""
    response = session().get(f"{API}/calendars/{quote(CALENDAR_ID)}", timeout=15)
    response.raise_for_status()
    return ZoneInfo(response.json()["timeZone"])


def busy_periods(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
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
    return [
        (datetime.fromisoformat(p["start"]), datetime.fromisoformat(p["end"]))
        for p in calendar["busy"]
    ]


def _parse(date: str, heure: str, duree_minutes) -> tuple[datetime, timedelta]:
    naive = datetime.strptime(f"{date} {heure}", "%Y-%m-%d %H:%M")
    minutes = int(duree_minutes)
    if not 5 <= minutes <= 480:
        raise ValueError("durée")
    return naive.replace(tzinfo=timezone()), timedelta(minutes=minutes)


def _suggestions(start: datetime, duration: timedelta, now: datetime) -> list[dict]:
    window = datetime.combine(max(start.date(), now.date()), time(0), start.tzinfo)
    busy = busy_periods(window, window + timedelta(days=15))
    return [
        {"date": f"{s:%Y-%m-%d}", "heure": f"{s:%H:%M}", "libelle": rules.label(s)}
        for s in rules.alternatives(start, duration, busy, now)
    ]


def _evaluate(start: datetime, duration: timedelta) -> dict:
    now = datetime.now(start.tzinfo)
    reason = rules.violation(start, start + duration, now)
    if reason:
        return {"statut": "refuse", "raison": reason,
                "alternatives": _suggestions(start, duration, now)}
    if busy_periods(start, start + duration):
        return {"statut": "occupe", "alternatives": _suggestions(start, duration, now)}
    return {"statut": "libre"}


def check_availability(date: str, heure: str, duree_minutes: int = rules.DEFAULT_DURATION) -> dict:
    """Vérifie si un créneau est réservable. Ne réserve rien.

    Args:
        date: date du créneau au format AAAA-MM-JJ.
        heure: heure de début au format HH:MM (24 h).
        duree_minutes: durée en minutes, seulement si le client la précise.

    Returns:
        statut "libre", "occupe", "refuse" (avec la raison) ou "erreur" ; pour "occupe"
        et "refuse", des créneaux alternatifs déjà vérifiés.
    """
    try:
        start, duration = _parse(date, heure, duree_minutes)
        result = _evaluate(start, duration)
    except (ValueError, TypeError):
        result = {"statut": "erreur", "message": "Date (AAAA-MM-JJ), heure (HH:MM) ou durée illisible."}
    except Exception:
        log.exception("Calendrier inaccessible")
        result = {"statut": "erreur", "message": "Calendrier inaccessible, disponibilité inconnue."}
    log.info("check_availability(%s, %s, %s) -> %s", date, heure, duree_minutes, result["statut"])
    return {"date": date, "heure": heure, "duree_minutes": duree_minutes, **result}


def create_booking(
    date: str, heure: str, duree_minutes: int, nom_client: str,
    prestation: str = "", contact: str = "",
) -> dict:
    """Crée l'événement. Réservé au serveur, après confirmation explicite du client.

    La disponibilité est revérifiée juste avant l'écriture.
    """
    with _booking_lock:
        result = check_availability(date, heure, duree_minutes)
        if result["statut"] != "libre":
            return result
        try:
            start, duration = _parse(date, heure, duree_minutes)
            zone = str(start.tzinfo)
            response = session().post(
                f"{API}/calendars/{quote(CALENDAR_ID)}/events",
                json={
                    "summary": f"RDV {nom_client} (RendezIA)",
                    "description": "Rendez-vous réservé par le client via RendezIA.\n"
                    f"Prestation : {prestation}\nContact : {contact}",
                    "start": {"dateTime": start.isoformat(), "timeZone": zone},
                    "end": {"dateTime": (start + duration).isoformat(), "timeZone": zone},
                },
                timeout=15,
            )
            response.raise_for_status()
        except Exception:
            log.exception("Création de l'événement impossible")
            return {"statut": "erreur"}
    log.info("create_booking(%s, %s, %s) -> reserve %s", date, heure, duree_minutes, response.json()["id"])
    return {"statut": "reserve", "event_id": response.json()["id"]}
