"""Règles métier (configurables par variables d'environnement) et détection du « oui »."""

import os
import re
import unicodedata
from datetime import datetime, time, timedelta

DAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre")
SLOT_STEP = timedelta(minutes=30)


def parse_days(spec: str) -> set[int]:
    """« lun-sam » ou « mar,jeu,sam » -> numéros de jours (lundi = 0)."""
    index = {day[:3]: number for number, day in enumerate(DAYS)}
    result = set()
    for part in spec.lower().split(","):
        first, _, last = part.strip().partition("-")
        result.update(range(index[first], index[last or first] + 1))
    return result


def parse_hours(spec: str) -> list[tuple[time, time]]:
    """« 09:00-19:00 » ou « 09:00-12:00,14:00-19:00 » (pause déjeuner)."""
    return [
        tuple(time.fromisoformat(bound.strip()) for bound in part.split("-"))
        for part in spec.split(",")
    ]


# Une valeur illisible fait échouer le démarrage, plutôt que d'ouvrir à n'importe quelle heure.
OPEN_DAYS = parse_days(os.getenv("OPENING_DAYS") or "lun-sam")
OPEN_HOURS = parse_hours(os.getenv("OPENING_HOURS") or "09:00-19:00")
DEFAULT_DURATION = int(os.getenv("DEFAULT_DURATION_MINUTES") or 60)
MIN_NOTICE = timedelta(minutes=int(os.getenv("MIN_NOTICE_MINUTES") or 120))


def label(start: datetime) -> str:
    return (f"{DAYS[start.weekday()]} {start.day} {MONTHS[start.month - 1]} {start.year} "
            f"à {start:%H:%M}")


def describe_hours() -> str:
    days = ", ".join(DAYS[number] for number in sorted(OPEN_DAYS))
    hours = " et ".join(f"{a:%H:%M}-{b:%H:%M}" for a, b in OPEN_HOURS)
    return f"{days}, de {hours}"


def violation(start: datetime, end: datetime, now: datetime) -> str | None:
    """Raison du refus d'un créneau, ou None s'il respecte les règles."""
    if start < now:
        return "ce créneau est dans le passé"
    if start < now + MIN_NOTICE:
        return f"il faut réserver au moins {int(MIN_NOTICE.total_seconds() // 60)} minutes à l'avance"
    if start.weekday() not in OPEN_DAYS:
        return f"le salon est fermé le {DAYS[start.weekday()]}"
    inside = start.date() == end.date() and any(
        opening <= start.time() and end.time() <= closing for opening, closing in OPEN_HOURS
    )
    if not inside:
        return f"le rendez-vous ne tient pas dans les horaires d'ouverture ({describe_hours()})"
    return None


def alternatives(start, duration, busy, now, limit=3) -> list[datetime]:
    """Créneaux libres les plus proches : le même jour d'abord, sinon les jours suivants."""
    picked: list[datetime] = []
    first_day = max(start.date(), now.date())
    wanted = start.hour * 60 + start.minute
    for offset in range(14):
        day = first_day + timedelta(days=offset)
        free = []
        for opening, closing in OPEN_HOURS:
            slot = datetime.combine(day, opening, start.tzinfo)
            while slot + duration <= datetime.combine(day, closing, start.tzinfo):
                overlaps = any(slot < b_end and slot + duration > b_start for b_start, b_end in busy)
                if not overlaps and not violation(slot, slot + duration, now):
                    free.append(slot)
                slot += SLOT_STEP
        free.sort(key=lambda s: (abs(s.hour * 60 + s.minute - wanted), s))
        picked += free[: limit - len(picked)]
        if len(picked) >= 2:
            break
    return sorted(picked)


# Une confirmation ne contient QUE des mots d'accord et des politesses :
# toute réserve (« mais », « non », une autre heure, une question) la disqualifie.
_AGREE = ("oui", "ouais", "ok", "okay", "d accord", "daccord", "je confirme", "confirme",
          "je valide", "valide", "c est bon", "c est parfait", "parfait", "ca marche",
          "ca me va", "allez y", "vas y", "bien sur", "absolument")
_FILLERS = ("merci", "beaucoup", "s il vous plait", "svp", "pour moi", "super", "tres bien",
            "c est", "alors", "le rendez vous", "rdv")


def is_email(text: str) -> bool:
    """Une seule adresse : ni virgule ni chevrons qui ajouteraient un destinataire."""
    return bool(re.fullmatch(r"[A-Za-z0-9._%+'-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}", text))


def _plain(text: str) -> str:
    """Minuscules, sans accents ni ponctuation."""
    ascii_text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", ascii_text).split())


# Toujours une annulation, quel que soit le contexte.
_CANCEL = r"\b(annul|decommand|supprim|empechement)|\b(pourrai|pourrais|peux|pourra) (pas|plus) venir"
# Un déplacement ne vise un rendez-vous existant que dans certains contextes.
_MOVE = r"\b(modifi|deplac|decal|report|chang|repouss)|\bavance[rz]\b"
_MY_BOOKING = r"\b(mon|ma|mes|notre) (ancien |ancienne |prochain |prochaine )?(rendez vous|rdv|reservation)"


def is_change_request(text: str, booked: bool) -> bool:
    """Demande d'annulation ou de modification : à transmettre à un humain.

    Avant toute réservation, « changer pour 15h » ajuste la demande en cours.
    """
    plain = _plain(text)
    if re.search(_CANCEL, plain):
        return True
    return bool(re.search(_MOVE, plain)) and (booked or bool(re.search(_MY_BOOKING, plain)))


def is_confirmation(text: str) -> bool:
    if "?" in text:
        return False
    plain = f" {_plain(text)} "
    agreed = False
    # Les expressions les plus longues d'abord (« c est bon » avant « c est »).
    for phrase in sorted(_AGREE + _FILLERS, key=len, reverse=True):
        while f" {phrase} " in plain:
            plain = plain.replace(f" {phrase} ", " ", 1)
            agreed = agreed or phrase in _AGREE
    return agreed and not plain.strip()
