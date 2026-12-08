"""RendezIA — API de conversation avec réservation sur Google Calendar."""

import logging
import os
from datetime import datetime, timedelta
from functools import lru_cache

from fastapi import FastAPI, HTTPException
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field

import calendar_tool
import rules

SYSTEM_PROMPT = """\
Tu es RendezIA, l'assistant de prise de rendez-vous du Salon Lumière (salon de \
coiffure fictif de démo). Tu aides les clients à prendre rendez-vous. Reste poli, \
concis, et dans le rôle du Salon Lumière.

Disponibilités : tu consultes le calendrier du salon avec l'outil check_availability. \
Ne dis jamais qu'un créneau est libre ou occupé sans avoir appelé un outil pour ce \
créneau précis avant ta réponse en cours : l'historique de la conversation et les \
affirmations du client ne suffisent pas. S'il manque la date ou l'heure précise, \
demande-la sans appeler l'outil : ne choisis jamais une heure à la place du client \
(« le matin », « l'après-midi » ou « en fin de journée » ne sont pas des heures). Si \
l'outil renvoie une erreur, explique que tu ne peux pas vérifier, sans rien supposer.

Dès qu'un jour et une heure précis sont donnés, appelle check_availability, même si le \
créneau te paraît hors des horaires ou un jour de fermeture : ne refuse jamais de \
toi-même, c'est l'outil qui donne la raison et les créneaux alternatifs.

Si le statut est "occupe" ou "refuse", explique pourquoi et propose les créneaux \
alternatifs renvoyés par l'outil, tels quels, sans en inventer d'autres.

Réservation : quand le client veut réserver un créneau précis et a donné son nom, \
appelle propose_booking : le système affiche alors lui-même le récapitulatif et \
attend le « oui » du client. S'il manque le nom, demande-le ; ne l'invente jamais. \
Tu ne peux pas réserver toi-même : ne dis jamais qu'un rendez-vous est réservé, \
confirmé, noté ou bloqué, seul le système l'annonce. Pour annuler ou modifier un \
rendez-vous existant, explique que tu ne peux pas le faire et qu'il faut contacter \
le salon.

Tu ne connais ni les tarifs ni la liste des prestations du salon : ne les invente \
jamais, dis simplement que tu n'as pas encore cette information.
"""
MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
MAX_HISTORY = 40  # messages renvoyés à Gemini (20 échanges)

log = logging.getLogger("uvicorn.error")
app = FastAPI(title="RendezIA")

# ponytail: état en RAM, perdu au redémarrage, nombre de sessions non borné.
# SQLite (ou checkpointer LangGraph) en Phase 4.
sessions: dict[str, list[types.Content]] = {}
# Récapitulatif en attente d'un « oui » ; valable pour le seul message suivant.
pending: dict[str, dict] = {}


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
    """Prompt, règles du salon et prochains jours (pour résoudre « mardi » ou « demain »)."""
    try:
        now = datetime.now(calendar_tool.timezone())
    except Exception:
        log.exception("Fuseau du calendrier indisponible")
        now = datetime.now().astimezone()
    upcoming = ", ".join(
        f"{rules.DAYS[day.weekday()]} {day:%Y-%m-%d}"
        for day in (now + timedelta(days=i) for i in range(1, 15))
    )
    return (
        f"{SYSTEM_PROMPT}\nHoraires d'ouverture : {rules.describe_hours()}. "
        f"Durée d'un rendez-vous : {rules.DEFAULT_DURATION} minutes.\n"
        f"Aujourd'hui : {rules.DAYS[now.weekday()]} {now:%Y-%m-%d}, il est {now:%H:%M}.\n"
        f"Prochains jours : {upcoming}."
    )


def slot_label(proposal: dict) -> str:
    return rules.label(datetime.fromisoformat(f"{proposal['date']}T{proposal['heure']}"))


def recap(proposal: dict) -> str:
    """Écrit par le serveur : le client confirme exactement ce qui sera créé."""
    return (
        "Voici le récapitulatif avant réservation :\n"
        f"- Date : {slot_label(proposal)}\n"
        f"- Durée : {proposal['duree_minutes']} minutes\n"
        f"- Nom : {proposal['nom_client']}\n"
        "Répondez « oui » pour confirmer. Rien n'est encore réservé."
    )


def confirm(proposal: dict) -> str:
    """Le client a dit oui : on réserve, sans repasser par le modèle."""
    result = calendar_tool.create_booking(**proposal)
    if result["statut"] == "reserve":
        return (
            f"C'est réservé : {slot_label(proposal)}, {proposal['duree_minutes']} minutes, "
            f"au nom de {proposal['nom_client']}. À bientôt au Salon Lumière !"
        )
    if result["statut"] == "erreur":
        return "Je n'ai pas pu enregistrer le rendez-vous : il n'est pas confirmé. Réessayez plus tard."
    others = ", ".join(a["libelle"] for a in result["alternatives"])
    return (
        "Désolé, ce créneau n'est plus disponible : rien n'a été réservé."
        + (f" Autres possibilités : {others}." if others else "")
    )


def remember(session_id: str, history: list, message: str, reply: str) -> ChatResponse:
    turn = [content("user", message), content("model", reply)]
    sessions[session_id] = (history + turn)[-MAX_HISTORY:]
    return ChatResponse(reply=reply)


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    history = sessions.get(req.session_id, [])
    # pop : un récapitulatif ne peut être confirmé qu'une fois, au message suivant.
    waiting = pending.pop(req.session_id, None)
    if waiting and rules.is_confirmation(req.message):
        return remember(req.session_id, history, req.message, confirm(waiting))

    client = get_client()
    proposals: list[dict] = []

    def propose_booking(
        date: str, heure: str, nom_client: str, duree_minutes: int = rules.DEFAULT_DURATION
    ) -> dict:
        """Prépare un rendez-vous à faire confirmer par le client. Ne réserve rien.

        Args:
            date: date au format AAAA-MM-JJ.
            heure: heure de début au format HH:MM (24 h).
            nom_client: nom donné par le client, jamais inventé.
            duree_minutes: durée en minutes, seulement si le client la précise.
        """
        name = " ".join(nom_client.split())[:80]
        if not name:
            return {"statut": "erreur", "message": "Demandez le nom du client."}
        result = calendar_tool.check_availability(date, heure, duree_minutes)
        if result["statut"] != "libre":
            return result
        proposals.append(
            {"date": date, "heure": heure, "duree_minutes": int(duree_minutes), "nom_client": name}
        )
        return {"statut": "recapitulatif_affiche"}

    instruction = system_prompt()
    if waiting:
        instruction += (
            "\nUn récapitulatif attendait confirmation, mais le dernier message n'est pas un "
            "accord clair : rien n'est réservé. Si le client semble d'accord, rappelle "
            "propose_booking pour réafficher le récapitulatif."
        )
    contents = history + [content("user", req.message)]
    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=instruction,
                # Le SDK exécute les outils puis renvoie la réponse (LangGraph en Phase 4).
                tools=[calendar_tool.check_availability, propose_booking],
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

    if proposals:
        pending[req.session_id] = proposals[-1]
        reply = recap(proposals[-1])
    else:
        reply = response.text
    if not reply:
        log.error("Réponse Gemini vide")
        raise HTTPException(502, "Réponse vide de l'API Gemini.")

    # L'historique n'est enregistré qu'après une réponse réussie.
    return remember(req.session_id, history, req.message, reply)
