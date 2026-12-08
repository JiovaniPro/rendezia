"""Autorisation Google, à lancer sur la machine (pas dans Docker).

    python backend/google_setup.py login COMPTE   # une fois : jeton en lecture seule
    python backend/google_setup.py seed COMPTE    # démo : crée 2 rendez-vous factices
"""

import sys
from datetime import datetime, time, timedelta

from google.auth.transport.requests import AuthorizedSession
from google_auth_oauthlib.flow import InstalledAppFlow

from calendar_tool import API, SCOPE_READONLY, SECRETS_DIR, TOKEN_FILE

SCOPE_EVENTS = "https://www.googleapis.com/auth/calendar.events"


def authorize(account: str, scopes: list[str]):
    """Ouvre le navigateur et refuse tout autre compte que celui attendu."""
    flow = InstalledAppFlow.from_client_secrets_file(SECRETS_DIR / "client_secret.json", scopes)
    credentials = flow.run_local_server(
        port=0, prompt="consent", access_type="offline", login_hint=account
    )
    response = AuthorizedSession(credentials).get(f"{API}/calendars/primary", timeout=15)
    if not response.ok:
        sys.exit(
            f"Google refuse l'accès au calendrier ({response.status_code}) : "
            f"{response.json()['error']['message']}\n"
            "Vérifiez que l'API Google Calendar est activée dans le projet, et que la case "
            "d'accès à l'agenda est cochée sur l'écran d'autorisation."
        )
    calendar = response.json()
    if calendar["id"].lower() != account.lower():
        sys.exit(f"Compte autorisé : {calendar['id']}, attendu : {account}. Rien n'a été fait.")
    return credentials, calendar


def login(account: str) -> None:
    credentials, calendar = authorize(account, [SCOPE_READONLY])
    TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
    print(f"OK : jeton enregistré dans {TOKEN_FILE} (fuseau {calendar['timeZone']})")


def seed(account: str) -> None:
    # Le droit d'écriture ne sert qu'ici : ce jeton n'est jamais enregistré.
    credentials, calendar = authorize(account, [SCOPE_READONLY, SCOPE_EVENTS])
    http = AuthorizedSession(credentials)
    events_url = f"{API}/calendars/primary/events"
    tomorrow = datetime.now().date() + timedelta(days=1)

    for day, hour in ((tomorrow, 10), (tomorrow + timedelta(days=1), 15)):
        start = datetime.combine(day, time(hour))
        event = {
            "id": f"demo{start:%Y%m%d%H%M}",  # identifiant fixe : pas de doublon
            "status": "confirmed",
            "summary": "RendezIA démo - créneau occupé",
            "start": {"dateTime": start.isoformat(), "timeZone": calendar["timeZone"]},
            "end": {
                "dateTime": (start + timedelta(hours=1)).isoformat(),
                "timeZone": calendar["timeZone"],
            },
        }
        response = http.post(events_url, json=event, timeout=15)
        if response.status_code == 409:
            response = http.put(f"{events_url}/{event['id']}", json=event, timeout=15)
        response.raise_for_status()
        print(f"Occupé : {start:%Y-%m-%d de %H:%M} à {start + timedelta(hours=1):%H:%M}")


if __name__ == "__main__":
    commands = {"login": login, "seed": seed}
    if len(sys.argv) != 3 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    commands[sys.argv[1]](sys.argv[2])
