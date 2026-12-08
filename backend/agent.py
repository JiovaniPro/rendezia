"""Graphe de conversation de RendezIA (LangGraph).

Partage des rôles : Gemini comprend le message (extraction en JSON, aucun outil),
le graphe décide, et le code rédige tout ce qui engage le salon.

    accueil ─┬─> escalade                       (annulation / modification)
             ├─> creation ─> recapitulatif_final (« oui » après un récapitulatif)
             └─> collecte_info ─> verification_disponibilite ─> proposition_confirmation

Chaque message est un passage dans le graphe ; les informations déjà données sont
conservées entre les messages par le checkpointer, ce qui forme la boucle de collecte.
"""

import logging
import os
import re
from datetime import datetime, timedelta
from functools import lru_cache
from typing import TypedDict

from fastapi import HTTPException
from google import genai
from google.genai import errors, types
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

import calendar_tool
import notify
import rules

MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
MAX_HISTORY = 12  # messages donnés à Gemini comme contexte
FIELDS = ("date", "heure", "prestation", "nom", "contact")

log = logging.getLogger("uvicorn.error")

PROMPT = """\
Tu analyses les messages reçus par RendezIA, l'assistant de prise de rendez-vous du \
Salon Lumière (salon de coiffure fictif de démo). Tu ne réponds pas au client : tu \
remplis le JSON demandé à partir de son DERNIER message, l'historique servant \
seulement à le comprendre.

- date : AAAA-MM-JJ. heure : HH:MM. Seulement si le client les donne ; « le matin », \
« l'après-midi » ou « en fin de journée » ne sont pas des heures. S'il choisit un des \
créneaux proposés (« le premier », « 11h »), renvoie la date et l'heure de ce créneau.
- prestation : ce que le client veut faire (« coupe », « coloration »...), en quelques mots.
- nom, contact (téléphone ou email) : recopiés tels que le client les a écrits. \
N'oublie jamais le nom, même donné seul ou sans « je m'appelle » : dans « Léa Martin, \
06 00 00 00 00 », nom = « Léa Martin ».
- annulation_ou_modification : true s'il veut annuler, déplacer ou modifier un \
rendez-vous DÉJÀ enregistré au salon. Changer d'avis sur la demande en cours de \
préparation n'en est pas une.
- abandon : true s'il renonce à la demande en cours.
- reponse : seulement s'il pose une question annexe ou salue, une phrase polie de \
réponse. Tu ne connais ni les tarifs ni la liste des prestations. Ne pose aucune \
question et ne parle jamais de disponibilité ni de réservation.

Laisse à null tout ce que le message ne contient pas. N'invente rien.
"""


class Extraction(BaseModel):
    date: str | None = None
    heure: str | None = None
    prestation: str | None = None
    nom: str | None = None
    contact: str | None = None
    annulation_ou_modification: bool = False
    abandon: bool = False
    reponse: str | None = None


class State(TypedDict, total=False):
    message: str
    history: list[tuple[str, str]]
    infos: dict  # informations collectées
    checked: str  # dernier créneau annoncé comme disponible
    proposal: dict | None  # récapitulatif affiché à ce tour
    waiting: dict | None  # récapitulatif du tour précédent
    booked: bool  # une réservation a été faite dans cette conversation
    last_booking: dict  # la dernière, pour la rappeler
    next: str
    prefix: str  # réponse à une question annexe
    reply: str


@lru_cache
def get_client() -> genai.Client:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        log.error("GEMINI_API_KEY absente")
        raise HTTPException(503, "GEMINI_API_KEY absente : ajoutez-la dans .env puis relancez.")
    # Réessaie les erreurs passagères de Gemini (503, 429...), avec un délai maximal
    # par essai (en millisecondes) pour ne jamais laisser un visiteur sans réponse.
    options = types.HttpOptions(timeout=15_000, retry_options=types.HttpRetryOptions(attempts=3))
    return genai.Client(api_key=key, http_options=options)


def _now() -> datetime:
    try:
        return datetime.now(calendar_tool.timezone())
    except Exception:
        log.exception("Fuseau du calendrier indisponible")
        return datetime.now().astimezone()


def understand(state: State) -> Extraction:
    """Seul appel à Gemini : un par message."""
    client = get_client()
    now = _now()
    upcoming = ", ".join(
        f"{rules.DAYS[day.weekday()]} {day:%Y-%m-%d}"
        for day in (now + timedelta(days=i) for i in range(1, 15))
    )
    instruction = (
        f"{PROMPT}\nAujourd'hui : {rules.DAYS[now.weekday()]} {now:%Y-%m-%d}, {now:%H:%M}.\n"
        f"Prochains jours : {upcoming}.\n"
        f"Horaires du salon : {rules.describe_hours()}.\n"
        f"Déjà connu : {state.get('infos') or 'rien'}."
    )
    contents = [
        types.Content(role=role, parts=[types.Part(text=text)])
        for role, text in [*state.get("history", []), ("user", state["message"])]
    ]
    try:
        response = client.models.generate_content(
            model=MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=instruction,
                response_mime_type="application/json",
                response_schema=Extraction,
            ),
        )
        return Extraction.model_validate_json(response.text)
    except errors.APIError as e:
        log.error("Erreur Gemini %s : %s", e.code, e.message)
        if e.code in (401, 403) or "API key" in (e.message or ""):
            raise HTTPException(502, "Clé GEMINI_API_KEY invalide ou refusée : vérifiez .env.")
        if e.code == 429:
            raise HTTPException(429, "Quota Gemini atteint : réessayez plus tard.")
        raise HTTPException(502, "L'assistant est momentanément indisponible, réessayez dans un instant.")
    except Exception:
        log.exception("Gemini injoignable ou réponse illisible")
        raise HTTPException(502, "API Gemini injoignable.")


# --- Validation de ce que le modèle a extrait ---

def _squash(text: str) -> str:
    return re.sub(r"[\s.\-()]", "", text.casefold())


def _clean(field: str, value: str, said: str) -> str | None:
    """Valeur nettoyée, ou None si elle est illisible ou absente des propos du client."""
    value = " ".join(value.split())[:80]
    if field in ("date", "heure"):
        pattern = "%Y-%m-%d" if field == "date" else "%H:%M"
        try:
            return datetime.strptime(value, pattern).strftime(pattern)
        except ValueError:
            return None
    # Un nom ou un contact inventé par le modèle ne doit jamais atteindre le calendrier.
    if field == "nom" and not all(word in said.casefold() for word in value.casefold().split()):
        return None
    if field == "contact":
        phone = re.fullmatch(r"\+?[\d\s.\-()]+", value) and 8 <= sum(c.isdigit() for c in value) <= 15
        if not (rules.is_email(value) or phone) or _squash(value) not in _squash(said):
            return None
    return value or None


def _safe_answer(text: str | None) -> str:
    """Le texte libre du modèle ne peut rien promettre ni redemander."""
    forbidden = r"réserv|confirm|annul|modifi|supprim|déplac|disponib|libre|occup|\?"
    if not text or re.search(forbidden, text.casefold()):
        return ""
    return " ".join(text.split())[:300] + " "


# --- Textes écrits par le code ---

def _day(date: str) -> str:
    return rules.label(datetime.fromisoformat(date)).split(" à ")[0]


def _slot(infos: dict) -> str:
    return rules.label(datetime.fromisoformat(f"{infos['date']}T{infos['heure']}"))


def _question(infos: dict) -> str:
    """La prochaine information manquante, et elle seule."""
    date, heure = infos.get("date"), infos.get("heure")
    if not date and not heure:
        return "Quel jour et à quelle heure souhaitez-vous venir ?"
    if not date:
        return f"Quel jour souhaitez-vous venir à {heure} ?"
    if not heure:
        return f"À quelle heure souhaitez-vous venir le {_day(date)} ?"
    if not infos.get("prestation"):
        return "Pour quelle prestation (par exemple une coupe ou une coloration) ?"
    if not infos.get("nom") and not infos.get("contact"):
        return "À quel nom, et à quel téléphone ou email le salon peut-il vous joindre ?"
    if not infos.get("nom"):
        return "À quel nom ?"
    return "À quel numéro de téléphone ou email le salon peut-il vous joindre ?"


def _details(booking: dict) -> str:
    return (
        f"- Date : {_slot(booking)}\n"
        f"- Durée : {booking['duree_minutes']} minutes\n"
        f"- Prestation : {booking['prestation']}\n"
        f"- Nom : {booking['nom_client']}\n"
        f"- Contact : {booking['contact']}\n"
    )


def _unavailable(infos: dict, result: dict) -> dict:
    """Créneau refusé : propose les alternatives et oublie l'heure (puis le jour au besoin)."""
    why = result.get("raison", "il est déjà occupé")
    others = result.get("alternatives", [])
    text = f"Le {_slot(infos)} n'est pas possible : {why}."
    if others:
        text += " Voici d'autres créneaux :\n" + "\n".join(f"- {a['libelle']}" for a in others)
        text += "\nLequel vous convient ?"
    kept = {k: v for k, v in infos.items() if k != "heure"}
    if not any(a["date"] == infos["date"] for a in others):
        kept.pop("date", None)
    return {"infos": kept, "checked": "", "reply": text}


# --- Nœuds ---

def accueil(state: State) -> dict:
    # Un récapitulatif ne vaut que pour le message qui le suit immédiatement.
    return {"waiting": state.get("proposal"), "proposal": None, "next": "", "prefix": "", "reply": ""}


def route_accueil(state: State) -> str:
    if rules.is_change_request(state["message"], state.get("booked", False)):
        return "escalade"
    if rules.is_confirmation(state["message"]):
        if state.get("waiting"):
            return "creation"
        # « oui » répété (réponse perdue côté navigateur) : rappeler, ne rien recréer.
        if state.get("booked") and not state.get("infos", {}).get("date"):
            return "rappel"
    return "collecte_info"


def rappel(state: State) -> dict:
    return {"reply": "Votre rendez-vous est déjà enregistré :\n" + _details(state["last_booking"]).strip()}


def collecte_info(state: State) -> dict:
    found = understand(state)
    # Un simple « oui » ne choisit aucun créneau à la place du client, et n'est pas une
    # demande d'annulation même si l'historique en contient une.
    if rules.is_confirmation(state["message"]):
        found.date = found.heure = None
        found.annulation_ou_modification = False
    if found.annulation_ou_modification:
        return {"next": "escalade"}
    infos = dict(state.get("infos", {}))
    prefix = _safe_answer(found.reponse)
    if found.abandon:
        kept = {k: v for k, v in infos.items() if k in ("nom", "contact")}
        return {"infos": kept, "checked": "", "next": "memoire",
                "reply": "D'accord, rien n'a été réservé. Je reste à votre disposition."}

    said = " ".join([t for r, t in state.get("history", []) if r == "user"] + [state["message"]])
    new, rejected = False, []
    for field in FIELDS:
        raw = getattr(found, field)
        if not raw:
            continue
        value = _clean(field, raw, said)
        if value:
            infos[field], new = value, True
        else:
            rejected.append(field)
    # Noms de champs seulement : pas de données personnelles dans les journaux.
    log.info("collecte_info : reçus=%s rejetés=%s",
             [f for f in FIELDS if getattr(found, f)], rejected)
    rejected_contact = "contact" in rejected

    if rejected_contact and not infos.get("contact"):
        prefix += "Ce contact ne semble pas complet. "
    if infos.get("date") and infos.get("heure"):
        return {"infos": infos, "prefix": prefix, "next": "verification_disponibilite"}
    if state.get("booked") and not new:
        reply = prefix or "Avec plaisir, à bientôt au Salon Lumière !"
    else:
        reply = prefix + _question(infos)
    return {"infos": infos, "next": "memoire", "reply": reply.strip()}


def verification_disponibilite(state: State) -> dict:
    infos = state["infos"]
    result = calendar_tool.check_availability(infos["date"], infos["heure"], rules.DEFAULT_DURATION)
    if result["statut"] == "erreur":
        return {"next": "memoire", "reply": "Je n'arrive pas à consulter le calendrier : "
                "je ne peux pas vérifier ce créneau pour le moment."}
    if result["statut"] != "libre":
        refused = _unavailable(infos, result)
        return {**refused, "next": "memoire", "reply": state["prefix"] + refused["reply"]}
    if all(infos.get(field) for field in FIELDS):
        return {"next": "proposition_confirmation"}
    slot = f"{infos['date']} {infos['heure']}"
    announce = f"Le {_slot(infos)} est disponible (rien n'est encore réservé). "
    return {
        "checked": slot,
        "next": "memoire",
        "reply": state["prefix"] + ("" if state.get("checked") == slot else announce) + _question(infos),
    }


def proposition_confirmation(state: State) -> dict:
    """propose_booking : affiche le récapitulatif, ne réserve rien."""
    infos = state["infos"]
    proposal = {
        "date": infos["date"],
        "heure": infos["heure"],
        "duree_minutes": rules.DEFAULT_DURATION,
        "nom_client": infos["nom"],
        "prestation": infos["prestation"],
        "contact": infos["contact"],
    }
    mail = ""
    if notify.enabled():
        mail = (
            f"Une confirmation sera envoyée à {proposal['contact']}.\n"
            if rules.is_email(proposal["contact"])
            else "Pas d'email avec un numéro : donnez une adresse email pour en recevoir un.\n"
        )
    reply = (
        f"{state['prefix']}Voici le récapitulatif avant réservation :\n{_details(proposal)}"
        f"{mail}Répondez « oui » pour confirmer. Rien n'est encore réservé."
    )
    return {"proposal": proposal, "reply": reply}


def creation(state: State) -> dict:
    """Atteint seulement par un « oui » vérifié par le code (route_accueil)."""
    booking = state["waiting"]
    result = calendar_tool.create_booking(**booking)
    if result["statut"] == "reserve":
        return {"next": "recapitulatif_final"}
    if result["statut"] == "erreur":
        return {"next": "memoire", "reply": "Je n'ai pas pu enregistrer le rendez-vous : "
                "il n'est pas confirmé. Réessayez plus tard."}
    refused = _unavailable(state["infos"], result)
    return {**refused, "next": "memoire",
            "reply": "Désolé, ce créneau n'est plus disponible : rien n'a été réservé. "
            + refused["reply"]}


def recapitulatif_final(state: State) -> dict:
    infos, booking = state["infos"], state["waiting"]
    # L'événement existe déjà : un échec d'envoi ne l'annule pas, il est seulement signalé.
    mail = ""
    if notify.enabled() and rules.is_email(booking["contact"]):
        mail = (
            f"Un email de confirmation a été envoyé à {booking['contact']} (regardez aussi vos spams).\n"
            if notify.send_confirmation(booking)
            else "L'email de confirmation n'a pas pu être envoyé : notez bien la date.\n"
        )
    return {
        "reply": f"C'est réservé !\n{_details(booking)}{mail}À bientôt au Salon Lumière !",
        "infos": {"nom": infos["nom"], "contact": infos["contact"]},
        "checked": "",
        "booked": True,
        "last_booking": state["waiting"],
    }


def escalade(state: State) -> dict:
    """Annulation et modification : toujours un humain. Le serveur ne sait pas le faire."""
    contact = os.getenv("CONTACT_SALON", "").strip()
    where = f" au {contact}" if contact else " directement"
    return {
        "reply": "Je ne peux pas annuler ni modifier un rendez-vous existant : "
        f"merci de contacter le salon{where}. Je n'ai rien changé au calendrier."
    }


def memoire(state: State) -> dict:
    turn = [("user", state["message"]), ("model", state["reply"])]
    return {"history": (state.get("history", []) + turn)[-MAX_HISTORY:]}


def _build():
    graph = StateGraph(State)
    for node in (accueil, collecte_info, verification_disponibilite, proposition_confirmation,
                 creation, recapitulatif_final, rappel, escalade, memoire):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "accueil")
    graph.add_conditional_edges(
        "accueil", route_accueil, ["escalade", "creation", "rappel", "collecte_info"]
    )
    after = lambda state: state["next"]
    graph.add_conditional_edges(
        "collecte_info", after, ["escalade", "verification_disponibilite", "memoire"]
    )
    graph.add_conditional_edges(
        "verification_disponibilite", after, ["proposition_confirmation", "memoire"]
    )
    graph.add_conditional_edges("creation", after, ["recapitulatif_final", "memoire"])
    for node in ("proposition_confirmation", "recapitulatif_final", "rappel", "escalade"):
        graph.add_edge(node, "memoire")
    graph.add_edge("memoire", END)
    # ponytail: état en RAM, perdu au redémarrage, nombre de conversations non borné.
    # Passer à SqliteSaver (langgraph-checkpoint-sqlite) quand il faudra le conserver.
    return graph.compile(checkpointer=InMemorySaver())


graph = _build()


def respond(session_id: str, message: str) -> str:
    config = {"configurable": {"thread_id": session_id}}
    return graph.invoke({"message": message}, config)["reply"]
