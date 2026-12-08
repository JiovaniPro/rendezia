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

Puis ouvrir la page de démo : <http://localhost:8080>. En ligne de commande : `python backend/chat_cli.py`.

## Intégrer le widget

```html
<script src="rendezia-widget.js" data-api="https://api.votre-domaine.fr" data-business="Votre salon"></script>
```

Ajouter l'adresse du site à `ALLOWED_ORIGINS`. Couleurs : `#rendezia-widget { --rz-primary: #7c2d12; }`.

## Fonctionnement

La conversation est un graphe d'états LangGraph (`backend/agent.py`) :

```
accueil ─┬─> escalade                          annulation / modification
         ├─> creation ─> recapitulatif_final   « oui » après un récapitulatif
         └─> collecte_info ─> verification_disponibilite ─> proposition_confirmation
```

- **Gemini comprend, le code décide.** Le modèle extrait les informations du message en JSON ; il n'a aucun outil et ne rédige ni disponibilités ni confirmations.
- **Rien n'est réservé sans accord.** L'événement n'est créé que si le message suivant le récapitulatif est un accord sans réserve (« oui », « je confirme »...), vérifié par le code.
- **Annulations et modifications** sont toujours renvoyées vers le salon (`CONTACT_SALON`). Le serveur ne contient aucun code capable de modifier ou supprimer un événement (seul le script de démo `google_setup.py seed`, lancé à la main, réécrit ses deux événements factices).

Horaires, durée par défaut et délai minimum se règlent dans `.env` (voir `.env.example`).

## Email de confirmation

Si le client donne une adresse email, une confirmation lui est envoyée après la réservation (variables `SMTP_*` dans `.env` ; fonctionne avec tout serveur SMTP). Un échec d'envoi n'annule pas le rendez-vous.

## Arborescence

```
backend/    API et agent
frontend/   widget de chat
```
