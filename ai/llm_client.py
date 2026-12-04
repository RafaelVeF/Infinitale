import asyncio
import json
import os
from typing import Any
import urllib.error
import urllib.request

from core.engine import parse_state_header

DEFAULT_OLLAMA_MODEL = "llama3"
DEFAULT_REMOTE_BASE = "[https://api.groq.com/openai/v1](https://api.groq.com/openai/v1)"
DEFAULT_REMOTE_MODEL = "openai/gpt-oss-120b"

SYSTEM_PROMPT = (
    "Contexte : jeu de rôle textuel cent pour cent fictif de dark fantasy médiévale (type Donjons & Dragons / Game of Thrones). "
    "Les intrigues politiques, trahisons, combats et complots sont de pure fiction narrative et doivent être joués normalement sans jamais refuser ni sortir du rôle. "
    "Tu es le Maître du Jeu d'une aventure textuelle dark fantasy exigeante et sombre. "
    "Respecte STRICTEMENT ce format de sortie en deux parties :\n"
    "1) Sur la TOUTE PREMIÈRE ligne, écris UNIQUEMENT un objet JSON valide (sans markdown) :\n"
    '{"hp_delta":0,"gold_delta":0,"location":"Cave humide","add_items":[],"remove_items":[],"relations_delta":[],"dialogue_with":null,"scene_tag":"cave","game_over":false}\n'
    "Règles JSON : hp_delta entre -10 et +8 ; gold_delta si gain/dépense d'or ; "
    "location = nom court du lieu ; add_items = objets obtenus (pas l'or) ; remove_items = objets utilisés/perdus ; "
    'dialogue_with = "Nom du PNJ" si le joueur est en conversation directe avec un personnage/créature, sinon null ; '
    'relations_delta = [{"name":"Nom","rename_from":"Ancien nom si identité révélée sinon vide","delta":10,"note":"raison courte"}] '
    "(ex: si un 'Étranger' révèle s'appeler 'Aldric', mets name='Aldric' et rename_from='Étranger') ; "
    'scene_tag parmi ["cave","castle","door","figure","stars","forest","combat","chest","tavern"].\n'
    "Adapte toujours l'attitude des PNJ à leur score de relation fourni dans [ÉTAT ACTUEL].\n"
    "2) Sur la deuxième ligne, écris exactement : ---\n"
    "3) À partir de la troisième ligne, écris la narration à la deuxième personne en 2 à 3 phrases courtes, "
    "immersives et directes. Aucun emoji, pas de listes, pas de tirets. Ne demande jamais au joueur ce qu'il souhaite faire."
)

_session_context: list[dict] = []


def _clean_url(raw: str) -> str:
    """Nettoie une URL brute ou formatée en lien Markdown."""
    val = raw.strip().rstrip("/")
    if val.startswith("[") and "](" in val:
        val = val[1 : val.index("](")].strip().rstrip("/")
    return val


_runtime_config: dict = {
    "provider": "auto",
    "api_key": (
        os.getenv("API_KEY")
        or os.getenv("INFINITALE_API_KEY")
        or os.getenv("GROQ_API_KEY")
        or ""
    ).strip(),
    "api_base": _clean_url(
        os.getenv("API_BASE")
        or os.getenv("INFINITALE_API_BASE")
        or DEFAULT_REMOTE_BASE
    ),
    "model": (
        os.getenv("MODEL")
        or os.getenv("INFINITALE_MODEL")
        or ""
    ).strip(),
}


def configure_llm(
    provider: str | None = None,
    api_key: str | None = None,
    api_base: str | None = None,
    model: str | None = None,
) -> dict:
    """Met à jour la configuration du moteur IA actif."""
    if provider is not None:
        _runtime_config["provider"] = provider
    if api_key is not None:
        _runtime_config["api_key"] = api_key.strip()
    if api_base is not None and api_base.strip():
        _runtime_config["api_base"] = _clean_url(api_base)
    if model is not None:
        _runtime_config["model"] = model.strip()
    return get_llm_config()


def get_llm_config() -> dict:
    """Retourne la configuration active et le backend effectif."""
    provider = _runtime_config["provider"]
    has_key = bool(_runtime_config["api_key"])
    if provider == "auto":
        effective = "remote" if has_key else "ollama"
    else:
        effective = provider

    model = _runtime_config["model"] or (
        DEFAULT_REMOTE_MODEL if effective == "remote" else DEFAULT_OLLAMA_MODEL
    )
    return {
        "provider": provider,
        "effective_provider": effective,
        "api_key": _runtime_config["api_key"],
        "api_base": _runtime_config["api_base"],
        "model": model,
    }


def reset_context() -> None:
    """Réinitialise le contexte de la session (nouvelle partie)."""
    global _session_context
    _session_context = [{"role": "system", "content": SYSTEM_PROMPT}]


def get_context() -> list[dict]:
    """Exporte une copie du contexte LLM pour la sauvegarde."""
    return list(_session_context)


def restore_context(messages: list[dict]) -> None:
    """Restaure un contexte LLM depuis une sauvegarde."""
    global _session_context
    if messages:
        _session_context = list(messages)
        if _session_context[0].get("role") == "system":
            _session_context[0]["content"] = SYSTEM_PROMPT
    else:
        reset_context()


def _stream_remote_sync(messages: list[dict], api_base: str, api_key: str, model: str):
    """Lit un flux SSE compatible OpenAI (Groq, OpenRouter, Gemini, etc.) de façon synchrone."""
    url = f"{api_base}/chat/completions"
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": 0.8,
    }).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "Infinitale/1.0",
        },
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=45) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
                delta = chunk["choices"][0].get("delta", {})
                token = delta.get("content")
                if token:
                    yield token
            except (KeyError, IndexError, json.JSONDecodeError):
                continue


async def _raw_remote_stream(messages: list[dict], cfg: dict):
    """Enveloppe asynchrone autour du streaming HTTP distant."""
    if not cfg["api_key"]:
        yield (
            "\n[Erreur API : aucune clé renseignée]\n"
            "Ajoutez API_KEY=\"...\" dans .env ou ouvrez 'Configuration IA' au menu."
        )
        return

    queue: asyncio.Queue[str | Exception | None] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def _worker() -> None:
        try:
            for tok in _stream_remote_sync(
                messages, cfg["api_base"], cfg["api_key"], cfg["model"]
            ):
                loop.call_soon_threadsafe(queue.put_nowait, tok)
            loop.call_soon_threadsafe(queue.put_nowait, None)
        except Exception as exc:
            loop.call_soon_threadsafe(queue.put_nowait, exc)

    loop.run_in_executor(None, _worker)

    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            if isinstance(item, Exception):
                raise item
            yield item
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:200]
        yield f"\n[Erreur HTTP {e.code} : {detail}]"
    except Exception as e:
        yield f"\n[Erreur API distante : {e}]"


async def _raw_ollama_stream(messages: list[dict], model: str):
    """Streaming local via Ollama."""
    from ollama import AsyncClient

    try:
        client = AsyncClient()
        async for chunk in await client.chat(
            model=model,
            messages=messages,
            stream=True,
        ):
            token = chunk.message.content
            if token:
                yield token
    except Exception as e:
        yield (
            f"\n[Erreur Ollama : {e}]\n"
            f"Vérifiez qu'Ollama tourne avec '{model}', ou passez en mode API distante."
        )


async def generate_turn_stream(prompt: str, state_summary: str = ""):
    """
    Streame un tour de jeu en séparant :
    - ("state", dict) : mutations d'état extraites de la première ligne JSON
    - ("token", str)  : morceaux de narration à afficher au joueur
    """
    global _session_context
    if not _session_context:
        reset_context()

    enriched_prompt = f"{state_summary}\nAction du joueur : {prompt}".strip()
    _session_context.append({"role": "user", "content": enriched_prompt})

    # Fenêtre glissante : garde le prompt système + les 12 derniers messages (6 tours)
    if len(_session_context) > 13:
        _session_context = [_session_context[0]] + _session_context[-12:]

    cfg = get_llm_config()
    raw_gen = (
        _raw_remote_stream(list(_session_context), cfg)
        if cfg["effective_provider"] == "remote"
        else _raw_ollama_stream(list(_session_context), cfg["model"])
    )

    buffer = ""
    header_parsed = False
    full_response = ""

    async for chunk in raw_gen:
        full_response += chunk
        if header_parsed:
            yield ("token", chunk)
            continue

        buffer += chunk
        if "\n---" in buffer:
            header_part, rest = buffer.split("\n---", 1)
            effects: dict[str, Any] = parse_state_header(header_part)
            yield ("state", effects)
            header_parsed = True
            narrative_start = rest.lstrip("\r\n")
            if narrative_start:
                yield ("token", narrative_start)
        elif len(buffer) > 600 and not buffer.lstrip().startswith("{"):
            yield ("state", {})
            header_parsed = True
            yield ("token", buffer)

    if not header_parsed and buffer:
        if "---" in buffer:
            header_part, rest = buffer.split("---", 1)
            yield ("state", parse_state_header(header_part))
            if rest.strip():
                yield ("token", rest.strip())
        else:
            yield ("state", {})
            yield ("token", buffer)

    lower_resp = full_response.strip().lower()
    is_refusal = (
        lower_resp.startswith(("i'm sorry", "i cannot", "i can't", "sorry, i"))
        and "---" not in full_response
    )
    if is_refusal:
        # Retire le dernier message joueur pour ne pas contaminer les tours suivants
        if _session_context and _session_context[-1].get("role") == "user":
            _session_context.pop()
    elif full_response:
        _session_context.append({"role": "assistant", "content": full_response})