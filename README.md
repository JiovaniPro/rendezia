# RendezIA

> **Statut : en développement**

Agent IA de prise de rendez-vous par chat web, pour les PME (salon, cabinet, artisan, coach).

## Objectif

Permettre à un client de réserver un rendez-vous en discutant avec un agent, qui vérifie la disponibilité réelle sur Google Calendar avant de proposer un créneau.

## Stack

- Python + FastAPI
- LangGraph (orchestration de l'agent)
- API Gemini (LLM)
- Google Calendar API (disponibilités)
- SQLite (stockage local)
- Widget de chat HTML/JS vanilla, embarquable par `<script>`
- Docker (exécution locale)

## Lancer le projet

1. Copier `.env.example` en `.env` et renseigner `GEMINI_API_KEY`.
2. Dans Google Cloud : activer l'API Google Calendar, créer un identifiant OAuth « Application de bureau » et enregistrer le fichier sous `~/.rendezia/client_secret.json` (hors du repo).
3. Autoriser une fois le compte du calendrier (lecture et création d'événements) :

```bash
pip install -r backend/requirements.txt
python backend/google_setup.py login votre-compte@gmail.com
```

4. Lancer :

```bash
docker compose up --build
```

Dans un second terminal : `python backend/chat_cli.py`

## Réservation

L'agent affiche un récapitulatif ; l'événement n'est créé que si le message suivant du client est un accord sans réserve (« oui », « je confirme »...). Cette vérification est faite par le code, pas par le modèle.

Horaires, durée par défaut et délai minimum se règlent dans `.env` (voir `.env.example`).

## Arborescence

```
backend/    API et agent
frontend/   widget de chat
```
