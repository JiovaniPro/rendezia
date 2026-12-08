"""RendezIA — API de conversation (Phase 1 : sans calendrier)."""

import logging
import os
from functools import lru_cache

from fastapi import FastAPI, HTTPException
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field

SYSTEM_PROMPT = (
    "Tu es RendezIA, l'assistant de prise de rendez-vous du Salon Lumière "
    "(salon de coiffure fictif de démo). Tu aides les clients à prendre "
    "rendez-vous. Pour l'instant tu n'as pas encore accès au calendrier réel : "
    "ne confirme jamais de date ni d'heure, ne dis jamais qu'un créneau est "
    "disponible ou non. Si on te demande un rendez-vous, réponds que tu "
    "vérifies la disponibilité et reviens vers le client, sans donner de "
    "réponse définitive. Reste poli, concis, et dans le rôle du Salon Lumière. "
    # Ajout : sans cette règle, le modèle inventait jours de fermeture et tarifs.
    "Tu ne connais ni les horaires d'ouverture, ni les jours de fermeture, ni les "
    "tarifs, ni la liste des prestations du salon : ne les invente jamais et ne "
    "les suppose pas, dis simplement que tu n'as pas encore cette information."
)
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
    return genai.Client(api_key=key)


def content(role: str, text: str) -> types.Content:
    return types.Content(role=role, parts=[types.Part(text=text)])


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    client = get_client()
    history = sessions.get(req.session_id, [])
    contents = history + [content("user", req.message)]
    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=contents,
            config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT),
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
