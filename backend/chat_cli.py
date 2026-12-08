"""Discuter avec RendezIA dans le terminal (serveur lancé sur le port 8000)."""

import json
import urllib.error
import urllib.request
import uuid

URL = "http://localhost:8000/chat"
session_id = str(uuid.uuid4())

print("RendezIA — Salon Lumière (ligne vide pour quitter)")
while message := input("\nVous : ").strip():
    request = urllib.request.Request(
        URL,
        data=json.dumps({"message": message, "session_id": session_id}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            print("RendezIA :", json.load(response)["reply"])
    except urllib.error.HTTPError as e:
        print(f"Erreur {e.code} :", e.read().decode())
    except OSError as e:
        print("Serveur injoignable (docker compose up ?) :", e)
