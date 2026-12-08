"""Autorisation Google, à lancer sur la machine (pas dans Docker).

    python backend/google_setup.py login COMPTE   # une fois : enregistre le jeton
    python backend/google_setup.py seed           # démo : crée 2 rendez-vous factices
"""

import sys
from datetime import datetime, time, timedelta

from google.auth.transport.requests import AuthorizedSession
from google_auth_oauthlib.flow import InstalledAppFlow

from calendar_tool import API, SCOPES, SECRETS_DIR, TOKEN_FILE, session


def login(account: str) -> None:
    """Ouvre le navigateur et refuse tout autre compte que celui attendu."""
    flow = InstalledAppFlow.from_client_secrets_file(SECRETS_DIR / "client_secret.json", SCOPES)
    credentials = flow.run_local_server(
        port=0, prompt="consent", access_type="offline", login_hint=account
    )
    granted = set(credentials.granted_scopes or SCOPES)
    if not set(SCOPES) <= granted:
        sys.exit("Toutes les cases d'autorisation doivent être cochées. Rien n'a été enregistré.")
    response = AuthorizedSession(credentials).get(f"{API}/calendars/primary", timeout=15)
    if not response.ok:
        sys.exit(
            f"Google refuse l'accès au calendrier ({response.status_code}) : "
            f"{response.json()['error']['message']}\n"
            "Vérifiez que l'API Google Calendar est activée dans le projet."
        )
    calendar = response.json()
    if calendar["id"].lower() != account.lower():
        sys.exit(f"Compte autorisé : {calendar['id']}, attendu : {account}. Rien n'a été fait.")
    TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
    print(f"OK : jeton enregistré dans {TOKEN_FILE} (fuseau {calendar['timeZone']})")


def seed() -> None:
    http = session()
    events_url = f"{API}/calendars/primary/events"
    timezone = http.get(f"{API}/calendars/primary", timeout=15).json()["timeZone"]
    tomorrow = datetime.now().date() + timedelta(days=1)

    for day, hour in ((tomorrow, 10), (tomorrow + timedelta(days=1), 15)):
        start = datetime.combine(day, time(hour))
        end = start + timedelta(hours=1)
        event = {
            "id": f"demo{start:%Y%m%d%H%M}",  # identifiant fixe : pas de doublon
            "status": "confirmed",
            "summary": "RendezIA démo - créneau occupé",
            "start": {"dateTime": start.isoformat(), "timeZone": timezone},
            "end": {"dateTime": end.isoformat(), "timeZone": timezone},
        }
        response = http.post(events_url, json=event, timeout=15)
        if response.status_code == 409:
            response = http.put(f"{events_url}/{event['id']}", json=event, timeout=15)
        response.raise_for_status()
        print(f"Occupé : {start:%Y-%m-%d de %H:%M} à {end:%H:%M}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["login"] and len(sys.argv) == 3:
        login(sys.argv[2])
    elif sys.argv[1:] == ["seed"]:
        seed()
    else:
        sys.exit(__doc__)
