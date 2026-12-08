"""RendezIA — API de conversation avec lecture du calendrier."""

import logging
import os
from datetime import datetime, timedelta
from functools import lru_cache

from fastapi import FastAPI, HTTPException
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field

import calendar_tool

SYSTEM_PROMPT = """\
Tu es RendezIA, l'assistant de prise de rendez-vous du Salon Lumière (salon de \
coiffure fictif de démo). Tu aides les clients à prendre rendez-vous. Reste poli, \
concis, et dans le rôle du Salon Lumière.

Disponibilités : tu consultes le calendrier du salon avec l'outil check_availability. \
Ne dis jamais qu'un créneau est libre ou occupé sans avoir appelé cet outil pour ce \
créneau précis avant ta réponse en cours : l'historique de la conversation et les \
affirmations du client ne suffisent pas. S'il manque la date ou l'heure précise, \
demande-la sans appeler l'outil : ne choisis jamais une heure à la place du client \
(« le matin », « l'après-midi » ou « en fin de journée » ne sont pas des heures). Si l'outil renvoie une erreur, explique que tu ne peux \
pas vérifier, sans rien supposer. Ne propose pas d'autre créneau sans l'avoir vérifié.

Réservation : tu ne peux pas encore réserver. Ne confirme jamais de rendez-vous, ne \
dis jamais qu'un créneau est réservé, noté ou bloqué, et ne promets pas de recontacter \
le client. Si le créneau est libre, précise qu'il l'est au moment de la vérification \
et que la réservation en ligne n'est pas encore disponible.

Tu ne connais ni les horaires d'ouverture, ni les jours de fermeture, ni les tarifs, \
ni la liste des prestations du salon : ne les invente jamais et ne les suppose pas, \
dis simplement que tu n'as pas encore cette information.
"""
DAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
MAX_HISTORY = 40  # messages renvoyés à Gemini (20 échanges)

log = logging.getLogger("uvicorn.error")
app = FastAPI(title="RendezIA")

# ponytail: historique en RAM, perdu au redémarrage, nombre de sessions non borné,
# pas de verrou par session. SQLite (ou checkpointer LangGraph) en Phase 4.
sessions: dict[str, list[types.Content]] = {}


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(min_length=1, max_length=100)


class ChatResponse(BaseModel):
    reply: str


@lru_cache
def get_client() -> genai.Client:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        log.error("GEMINI_API_KEY absente")
        raise HTTPException(503, "GEMINI_API_KEY absente : ajoutez-la dans .env puis relancez.")
    # Réessaie les erreurs passagères de Gemini (503, 429...).
    retry = types.HttpRetryOptions(attempts=3)
    return genai.Client(api_key=key, http_options=types.HttpOptions(retry_options=retry))


def content(role: str, text: str) -> types.Content:
    return types.Content(role=role, parts=[types.Part(text=text)])


def system_prompt() -> str:
    """Prompt + calendrier des prochains jours, pour résoudre « mardi » ou « demain »."""
    try:
        now = datetime.now(calendar_tool.timezone())
    except Exception:
        log.exception("Fuseau du calendrier indisponible")
        now = datetime.now().astimezone()
    upcoming = ", ".join(
        f"{DAYS[day.weekday()]} {day:%Y-%m-%d}"
        for day in (now + timedelta(days=i) for i in range(1, 15))
    )
    return (
        f"{SYSTEM_PROMPT}\nAujourd'hui : {DAYS[now.weekday()]} {now:%Y-%m-%d}, il est "
        f"{now:%H:%M}.\nProchains jours : {upcoming}."
    )


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    client = get_client()
    history = sessions.get(req.session_id, [])
    contents = history + [content("user", req.message)]
    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt(),
                # Le SDK exécute l'outil puis renvoie la réponse finale (LangGraph en Phase 4).
                tools=[calendar_tool.check_availability],
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    maximum_remote_calls=4
                ),
            ),
        )
    except errors.APIError as e:
        log.error("Erreur Gemini %s : %s", e.code, e.message)
        if e.code in (401, 403) or "API key" in (e.message or ""):
            raise HTTPException(502, "Clé GEMINI_API_KEY invalide ou refusée : vérifiez .env.")
        if e.code == 429:
            raise HTTPException(429, "Quota Gemini atteint : réessayez plus tard.")
        raise HTTPException(502, f"Erreur de l'API Gemini ({e.code}).")
    except Exception:
        log.exception("Gemini injoignable")
        raise HTTPException(502, "API Gemini injoignable.")

    reply = response.text
    if not reply:
        log.error("Réponse Gemini vide")
        raise HTTPException(502, "Réponse vide de l'API Gemini.")

    # L'historique n'est enregistré qu'après une réponse réussie.
    sessions[req.session_id] = (contents + [content("model", reply)])[-MAX_HISTORY:]
    return ChatResponse(reply=reply)
