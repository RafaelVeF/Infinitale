import json
import os
import time
from typing import Any

from core.engine import PlayerState

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
SAVES_DIR = os.path.join(DATA_DIR, "saves")
SETTINGS_PATH = os.path.join(DATA_DIR, "ai_settings.json")


def ensure_saves_dir() -> None:
    os.makedirs(SAVES_DIR, exist_ok=True)


def load_ai_settings() -> dict:
    """Charge la configuration IA persistée localement si elle existe."""
    if not os.path.exists(SETTINGS_PATH):
        return {}
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_ai_settings(settings: dict) -> None:
    """Persiste la configuration IA (provider, api_base, model, api_key)."""
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=4, ensure_ascii=False)


def create_new_save(character_name: str = "Hero") -> tuple[str, dict]:
    ensure_saves_dir()
    save_id = str(int(time.time()))
    save_path = os.path.join(SAVES_DIR, f"{save_id}.json")
    player = PlayerState(name=character_name)

    initial_data: dict[str, Any] = {
        "id": save_id,
        "name": character_name,
        "player_state": player.to_dict(),
        "story_content": "",
        "llm_context": [],
        "updated_at": int(time.time()),
    }

    with open(save_path, "w", encoding="utf-8") as f:
        json.dump(initial_data, f, indent=4, ensure_ascii=False)

    return save_id, initial_data


def update_save(
    save_id: str,
    story_content: str,
    llm_context: list[dict],
    player_state: PlayerState | None = None,
) -> dict | None:
    """Met à jour l'état du joueur, la narration et le contexte LLM d'une sauvegarde."""
    data = load_save(save_id)
    if data is None:
        return None
    data["story_content"] = story_content
    data["llm_context"] = llm_context
    if player_state is not None:
        data["player_state"] = player_state.to_dict()
        data["name"] = player_state.name
    data["updated_at"] = int(time.time())

    save_path = os.path.join(SAVES_DIR, f"{save_id}.json")
    with open(save_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
    return data


def delete_save(save_id: str) -> bool:
    """Supprime un slot de sauvegarde par son identifiant."""
    save_path = os.path.join(SAVES_DIR, f"{save_id}.json")
    if os.path.exists(save_path):
        os.remove(save_path)
        return True
    return False


def list_saves() -> list[dict]:
    ensure_saves_dir()
    saves = []
    for filename in os.listdir(SAVES_DIR):
        if filename.endswith(".json"):
            filepath = os.path.join(SAVES_DIR, filename)
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict) and data.get("id"):
                        saves.append(data)
            except Exception:
                pass
    saves.sort(key=lambda s: int(s.get("updated_at", 0)), reverse=True)
    return saves


def load_save(save_id: str) -> dict | None:
    save_path = os.path.join(SAVES_DIR, f"{save_id}.json")
    if os.path.exists(save_path):
        with open(save_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None