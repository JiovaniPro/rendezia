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

Copier `.env.example` en `.env`, renseigner `GEMINI_API_KEY`, puis :

```bash
docker compose up --build
```

Dans un second terminal : `python backend/chat_cli.py`

## Arborescence

```
backend/    API et agent
frontend/   widget de chat
```
