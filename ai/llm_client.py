import asyncio
import json
import os
import urllib.error
import urllib.request

DEFAULT_OLLAMA_MODEL = "llama3"
DEFAULT_REMOTE_BASE = "https://api.groq.com/openai/v1"
DEFAULT_REMOTE_MODEL = "openai/gpt-oss-120b"

SYSTEM_PROMPT = (
    "Tu es le Maître du Jeu d'une aventure textuelle médiévale-fantastique. "
    "Réponds TOUJOURS en 2-3 phrases courtes maximum, de manière immersive et directe. "
    "Pas de listes, pas de tirets, uniquement de la narration à la deuxième personne. "
    "Ne demande jamais au joueur ce qu'il souhaite faire."
)

_session_context: list[dict] = []

_runtime_config: dict = {
    "provider": "auto",  # "auto" | "ollama" | "remote"
    "api_key": (
        os.getenv("API_KEY")
        or os.getenv("INFINITALE_API_KEY")
        or os.getenv("GROQ_API_KEY")
        or ""
    ).strip(),
    "api_base": (
        os.getenv("API_BASE")
        or os.getenv("INFINITALE_API_BASE")
        or DEFAULT_REMOTE_BASE
    ).strip(),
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
        _runtime_config["api_base"] = api_base.strip().rstrip("/")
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
    else:
        reset_context()


def _stream_remote_sync(messages: list[dict], api_base: str, api_key: str, model: str):
    """Lit un flux SSE compatible OpenAI (Groq, OpenRouter, Gemini, etc.) de façon synchrone."""
    url = f"{api_base}/chat/completions"
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": 0.85,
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


async def _stream_remote(messages: list[dict], cfg: dict):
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

    full_response = ""
    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            if isinstance(item, Exception):
                raise item
            full_response += item
            yield item

        if full_response:
            _session_context.append({"role": "assistant", "content": full_response})
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:200]
        yield f"\n[Erreur HTTP {e.code} : {detail}]"
    except Exception as e:
        yield f"\n[Erreur API distante : {e}]"


async def _stream_ollama(messages: list[dict], model: str):
    """Streaming local via Ollama."""
    from ollama import AsyncClient

    full_response = ""
    try:
        client = AsyncClient()
        async for chunk in await client.chat(
            model=model,
            messages=messages,
            stream=True,
        ):
            token = chunk.message.content
            if token:
                full_response += token
                yield token

        if full_response:
            _session_context.append({"role": "assistant", "content": full_response})
    except Exception as e:
        yield (
            f"\n[Erreur Ollama : {e}]\n"
            f"Vérifiez qu'Ollama tourne avec '{model}', ou passez en mode API distante."
        )


async def generate_response_stream(prompt: str):
    """
    Générateur asynchrone : yield les tokens au fur et à mesure (Ollama local ou API distante).
    """
    global _session_context
    if not _session_context:
        reset_context()

    _session_context.append({"role": "user", "content": prompt})
    cfg = get_llm_config()

    if cfg["effective_provider"] == "remote":
        async for token in _stream_remote(list(_session_context), cfg):
            yield token
    else:
        async for token in _stream_ollama(list(_session_context), cfg["model"]):
            yield token