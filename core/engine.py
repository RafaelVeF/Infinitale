"""Moteur de règles déterministe d'Infinitale (PV, Or, Lieu, Inventaire, État)."""

from dataclasses import dataclass, field
import json
from typing import Any


@dataclass
class PlayerState:
    """État structuré du personnage joueur."""

    name: str = "Héros"
    hp: int = 20
    max_hp: int = 20
    gold: int = 0
    location: str = "Cave humide"
    inventory: list[str] = field(default_factory=lambda: ["Bougie", "Briquet de silex"])
    scene_tag: str = "cave"
    is_dead: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Sérialise l'état du joueur pour la sauvegarde."""
        return {
            "name": self.name,
            "hp": self.hp,
            "max_hp": self.max_hp,
            "gold": self.gold,
            "location": self.location,
            "inventory": list(self.inventory),
            "scene_tag": self.scene_tag,
            "is_dead": self.is_dead,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlayerState":
        """Reconstruit un PlayerState depuis un dictionnaire de sauvegarde."""
        max_hp = int(data.get("max_hp", 20))
        hp = max(0, min(max_hp, int(data.get("hp", max_hp))))
        raw_inv = data.get("inventory")
        inventory = (
            [str(item) for item in raw_inv if str(item).strip()]
            if isinstance(raw_inv, list)
            else ["Bougie", "Briquet de silex"]
        )
        return cls(
            name=str(data.get("name", "Héros")),
            hp=hp,
            max_hp=max_hp,
            gold=max(0, int(data.get("gold", 0))),
            location=str(data.get("location", "Cave humide")),
            inventory=inventory,
            scene_tag=str(data.get("scene_tag", "cave")),
            is_dead=bool(data.get("is_dead", hp <= 0)),
        )

    def format_hud(self) -> str:
        """Formate la barre de statut affichée en permanence en haut du jeu."""
        hp_color = "#00ff00" if self.hp > self.max_hp * 0.4 else "#ffaa00"
        if self.hp <= self.max_hp * 0.2:
            hp_color = "#ff3333"

        inv_text = ", ".join(self.inventory) if self.inventory else "Vide"
        return (
            f"[b]{self.name}[/b]  │  "
            f"PV : [{hp_color}][b]{self.hp}/{self.max_hp}[/b][/{hp_color}]  │  "
            f"Or : [b]{self.gold}[/b]  │  "
            f"Lieu : [b]{self.location}[/b]\n"
            f"[dim]Inventaire :[/dim] {inv_text}"
        )

    def state_context_for_llm(self) -> str:
        """Résumé compact injecté dans le prompt utilisateur pour guider le MJ."""
        inv_text = ", ".join(self.inventory) if self.inventory else "aucun objet"
        return (
            f"[ÉTAT ACTUEL : PV={self.hp}/{self.max_hp}, Or={self.gold}, "
            f"Lieu={self.location}, Inventaire=[{inv_text}]]"
        )


def parse_state_header(raw_header: str) -> dict[str, Any]:
    """Extrait un objet JSON valide depuis la première ligne renvoyée par le LLM."""
    cleaned = raw_header.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return {}

    try:
        parsed = json.loads(cleaned[start : end + 1])
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def apply_turn_effects(state: PlayerState, effects: dict[str, Any]) -> list[str]:
    """Applique les effets d'un tour à PlayerState et retourne les notifications terminal."""
    events: list[str] = []

    if not effects:
        return events

    # 1. Variation de PV
    hp_delta = effects.get("hp_delta", 0)
    if isinstance(hp_delta, (int, float)) and int(hp_delta) != 0:
        delta = int(hp_delta)
        old_hp = state.hp
        state.hp = max(0, min(state.max_hp, state.hp + delta))
        actual = state.hp - old_hp
        if actual > 0:
            events.append(f"+{actual} PV ({state.hp}/{state.max_hp})")
        elif actual < 0:
            events.append(f"{actual} PV ({state.hp}/{state.max_hp})")

    # 2. Variation d'or
    gold_delta = effects.get("gold_delta", 0)
    if isinstance(gold_delta, (int, float)) and int(gold_delta) != 0:
        delta_g = int(gold_delta)
        old_gold = state.gold
        state.gold = max(0, state.gold + delta_g)
        actual_g = state.gold - old_gold
        if actual_g > 0:
            events.append(f"+{actual_g} Or")
        elif actual_g < 0:
            events.append(f"{actual_g} Or")

    # 3. Changement de lieu
    new_location = effects.get("location")
    if isinstance(new_location, str) and new_location.strip():
        clean_loc = new_location.strip()[:45]
        if clean_loc.lower() != state.location.lower():
            state.location = clean_loc
            events.append(f"Lieu : {state.location}")

    # 4. Tag visuel de scène (prépare le Commit 2)
    scene_tag = effects.get("scene_tag")
    if isinstance(scene_tag, str) and scene_tag.strip():
        state.scene_tag = scene_tag.strip().lower()[:30]

    # 5. Ajout d'objets
    add_items = effects.get("add_items")
    if isinstance(add_items, list):
        existing_lower = {i.lower() for i in state.inventory}
        for item in add_items:
            name = str(item).strip()
            if name and name.lower() not in existing_lower:
                state.inventory.append(name)
                existing_lower.add(name.lower())
                events.append(f"+ Objet : {name}")

    # 6. Retrait d'objets
    remove_items = effects.get("remove_items")
    if isinstance(remove_items, list):
        to_remove = {str(i).strip().lower() for i in remove_items if str(i).strip()}
        if to_remove:
            kept: list[str] = []
            for inv_item in state.inventory:
                if inv_item.lower() in to_remove:
                    events.append(f"- Objet : {inv_item}")
                else:
                    kept.append(inv_item)
            state.inventory = kept

    # 7. Mort du personnage
    if state.hp <= 0 or bool(effects.get("game_over", False)):
        state.hp = 0
        state.is_dead = True
        events.append("MORT DU PERSONNAGE")

    return events