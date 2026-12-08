"""RendezIA — API de conversation. La logique est dans agent.py."""

import logging
import os

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

import agent

log = logging.getLogger("uvicorn.error")
app = FastAPI(title="RendezIA")

# CORS : quels sites ont le droit d'appeler l'API depuis un navigateur.
# Par défaut, seule la page de démo locale. Au déploiement (Phase 8), lister dans .env
# les adresses exactes des sites qui embarquent le widget, sans « / » final :
#     ALLOWED_ORIGINS=https://www.mon-salon.fr,https://mon-salon.fr
# Éviter « * » : n'importe quel site pourrait alors afficher l'agent sur votre agenda.
# CORS ne protège que contre les navigateurs, pas contre les appels directs à l'API.
ALLOWED_ORIGINS = [
    origin.strip()
    for origin in (
        os.getenv("ALLOWED_ORIGINS") or "http://localhost:8080,http://127.0.0.1:8080"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["POST"],
    allow_headers=["Content-Type"],
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str = Field(min_length=1, max_length=100)


class ChatResponse(BaseModel):
    reply: str


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    try:
        return ChatResponse(reply=agent.respond(req.session_id, req.message))
    except HTTPException:
        raise
    except Exception:
        # Transformée ici pour que la réponse porte les en-têtes CORS.
        log.exception("Erreur imprévue")
        raise HTTPException(500, "Un souci technique est survenu, réessayez dans un instant.")
