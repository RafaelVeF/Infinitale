"""Moteur de règles déterministe d'Infinitale (PV, Or, Lieu, Inventaire, Relations, Dialogue)."""

from dataclasses import dataclass, field
import json
import re
from typing import Any

GOLD_ITEM_RE = re.compile(r"^\d*\s*pi[èe]ces?\s+d['’]or$\vert{}^or$", re.IGNORECASE)

# Table de conversion ASCII -> Fraktur gras (Gothique Unicode)
_GOTHIC_UPPER = "𝔄𝔅ℭ𝔇𝔈𝔉𝔊ℌℑ𝔍𝔎𝔏𝔐𝔑𝔒𝔓𝔔ℜ𝔖𝔗𝔘𝔙𝔚𝔛𝔜ℨ"
_GOTHIC_LOWER = "𝔞𝔟𝔠𝔡𝔢𝔣𝔤𝔥𝔦𝔧𝔨𝔩𝔪𝔫𝔬𝔭𝔮𝔯𝔰𝔱𝔲𝔳𝔴𝔵𝔶𝔷"
_ACCENT_FOLD = str.maketrans(
    "àâäéèêëîïôöùûüçÀÂÄÉÈÊËÎÏÔÖÙÛÜÇ",
    "aaaeeeeiioouuucAAAEEEEIIOOUUUC",
)


def to_gothic(text: str) -> str:
    """Convertit les lettres latines en caractères gothiques Fraktur."""
    folded = text.translate(_ACCENT_FOLD)
    out: list[str] = []
    for ch in folded:
        if "A" <= ch <= "Z":
            out.append(_GOTHIC_UPPER[ord(ch) - ord("A")])
        elif "a" <= ch <= "z":
            out.append(_GOTHIC_LOWER[ord(ch) - ord("a")])
        else:
            out.append(ch)
    return "".join(out)


def stylize_dropcap(text: str) -> str:
    """Met en valeur la première lettre d'une narration en lettrine gothique colorée."""
    stripped = text.lstrip()
    if not stripped:
        return text
    lead_ws = text[: len(text) - len(stripped)]
    first = stripped[0]
    rest = stripped[1:]
    if first.isalpha():
        gothic_first = to_gothic(first.upper())
        return f"{lead_ws}[bold #a5c4ff on #0d152a] {gothic_first} [/bold #a5c4ff on #0d152a] {rest}"
    return text


def relation_status(score: int) -> tuple[str, str]:
    """Retourne (libellé, couleur hex) pour un score de relation entre -100 et +100."""
    if score <= -60:
        return ("Haine jurée", "#d9536f")
    if score <= -20:
        return ("Hostile", "#c46b7d")
    if score < 20:
        return ("Neutre", "#8b9bb8")
    if score < 60:
        return ("Amical", "#7aa2f7")
    return ("Dévoué", "#73b89a")


def relation_gauge(score: int, width: int = 12) -> str:
    """Rend une jauge visuelle centrée pour une relation (-100 à +100)."""
    clamped = max(-100, min(100, score))
    ratio = (clamped + 100) / 200.0
    filled = int(round(ratio * width))
    empty = width - filled
    _, color = relation_status(clamped)
    return f"[{color}]{'━' * filled}[/{color}][#1a1f30]{'─' * empty}[/#1a1f30]"


@dataclass
class PlayerState:
    """État structuré du personnage joueur."""

    name: str = "Héros"
    hp: int = 20
    max_hp: int = 20
    gold: int = 0
    turn: int = 1
    location: str = "Cave humide"
    inventory: list[str] = field(default_factory=lambda: ["Bougie", "Briquet de silex"])
    relations: dict[str, dict[str, Any]] = field(default_factory=dict)
    history: list[str] = field(default_factory=lambda: ["Réveil dans une cave humide."])
    scene_tag: str = "cave"
    dialogue_with: str | None = None
    is_dead: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Sérialise l'état du joueur pour la sauvegarde."""
        return {
            "name": self.name,
            "hp": self.hp,
            "max_hp": self.max_hp,
            "gold": self.gold,
            "turn": self.turn,
            "location": self.location,
            "inventory": list(self.inventory),
            "relations": {k: dict(v) for k, v in self.relations.items()},
            "history": list(self.history),
            "scene_tag": self.scene_tag,
            "dialogue_with": self.dialogue_with,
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
        raw_rel = data.get("relations")
        relations: dict[str, dict[str, Any]] = {}
        if isinstance(raw_rel, dict):
            for npc_name, info in raw_rel.items():
                if isinstance(info, dict):
                    relations[str(npc_name)] = {
                        "score": max(-100, min(100, int(info.get("score", 0)))),
                        "note": str(info.get("note", "")),
                    }
        raw_hist = data.get("history")
        history = (
            [str(h) for h in raw_hist if str(h).strip()]
            if isinstance(raw_hist, list)
            else ["Réveil dans une cave humide."]
        )
        raw_dlg = data.get("dialogue_with")
        dialogue_with = str(raw_dlg).strip() if isinstance(raw_dlg, str) and raw_dlg.strip() else None
        return cls(
            name=str(data.get("name", "Héros")),
            hp=hp,
            max_hp=max_hp,
            gold=max(0, int(data.get("gold", 0))),
            turn=max(1, int(data.get("turn", 1))),
            location=str(data.get("location", "Cave humide")),
            inventory=inventory,
            relations=relations,
            history=history,
            scene_tag=str(data.get("scene_tag", "cave")),
            dialogue_with=dialogue_with,
            is_dead=bool(data.get("is_dead", hp <= 0)),
        )

    def hp_bar(self, width: int = 12) -> str:
        """Génère une barre de vie visuelle sobre."""
        ratio = self.hp / max(1, self.max_hp)
        filled = int(round(ratio * width))
        empty = width - filled
        color = "#6ea894" if ratio > 0.5 else ("#c4a862" if ratio > 0.25 else "#d9536f")
        return f"[{color}]{'█' * filled}[/{color}][#1a1f30]{'░' * empty}[/#1a1f30]"

    def format_hud_card(self) -> str:
        """Formate la fiche compacte affichée dans le panneau latéral droit."""
        return (
            f"[bold #dce6f9]{self.name}[/bold #dce6f9]  "
            f"[dim]Tour {self.turn}[/dim]\n"
            f"PV  {self.hp_bar()} [b]{self.hp}/{self.max_hp}[/b]\n"
            f"Or  [bold #c4a862]{self.gold} po[/bold #c4a862]  |  "
            f"Sac [bold #88a8e8]{len(self.inventory)}[/bold #88a8e8]  |  "
            f"PNJ [bold #a5b4fc]{len(self.relations)}[/bold #a5b4fc]\n"
            f"[dim]Lieu :[/dim] [bold #a5c4ff]{self.location}[/bold #a5c4ff]"
        )

    def state_context_for_llm(self) -> str:
        """Résumé compact injecté dans le prompt utilisateur pour guider le MJ."""
        inv_text = ", ".join(self.inventory) if self.inventory else "aucun objet"
        if self.relations:
            rel_parts = []
            for npc, info in list(self.relations.items())[:8]:
                score = info.get("score", 0)
                label, _ = relation_status(score)
                rel_parts.append(f"{npc}({score:+d}:{label})")
            rel_text = ", ".join(rel_parts)
        else:
            rel_text = "aucune"
        dlg_text = self.dialogue_with or "aucun"
        return (
            f"[ÉTAT ACTUEL : Tour={self.turn}, PV={self.hp}/{self.max_hp}, Or={self.gold}, "
            f"Lieu={self.location}, Dialogue={dlg_text}, Inventaire=[{inv_text}], Relations=[{rel_text}]]"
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
    """Applique les effets d'un tour à PlayerState et retourne les notifications."""
    events: list[str] = []
    state.turn += 1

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

    # 4. Tag visuel de scène
    scene_tag = effects.get("scene_tag")
    if isinstance(scene_tag, str) and scene_tag.strip():
        state.scene_tag = scene_tag.strip().lower()[:30]

    # 5. Phase de dialogue active (ou fin de dialogue)
    if "dialogue_with" in effects:
        raw_dlg = effects.get("dialogue_with")
        new_dlg = str(raw_dlg).strip()[:35] if isinstance(raw_dlg, str) and raw_dlg.strip() else None
        if new_dlg != state.dialogue_with:
            if new_dlg:
                events.append(f"Dialogue : {new_dlg}")
            elif state.dialogue_with:
                events.append(f"Fin du dialogue ({state.dialogue_with})")
            state.dialogue_with = new_dlg

    # 6. Ajout d'objets
    add_items = effects.get("add_items")
    if isinstance(add_items, list):
        existing_lower = {i.lower() for i in state.inventory}
        for item in add_items:
            name = str(item).strip()
            if not name or GOLD_ITEM_RE.match(name):
                continue
            if name.lower() not in existing_lower:
                state.inventory.append(name)
                existing_lower.add(name.lower())
                events.append(f"+ Objet : {name}")

    # 7. Retrait d'objets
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

    # 8. Relations PNJ / Créatures (avec renommage automatique si identité révélée)
    rel_deltas = effects.get("relations_delta")
    if isinstance(rel_deltas, list):
        for entry in rel_deltas:
            if not isinstance(entry, dict):
                continue
            npc = str(entry.get("name", "")).strip()[:35]
            if not npc:
                continue
            rename_from = str(entry.get("rename_from", "")).strip()
            delta_r = int(entry.get("delta", 0)) if isinstance(entry.get("delta"), (int, float)) else 0
            note = str(entry.get("note", "")).strip()[:80]

            migrated_data: dict[str, Any] | None = None
            if rename_from and rename_from.lower() != npc.lower():
                old_key = next((k for k in state.relations if k.lower() == rename_from.lower()), None)
                if old_key is not None:
                    migrated_data = state.relations.pop(old_key)
                    events.append(f"Identité révélée : {old_key} -> {npc}")
                    if state.dialogue_with and state.dialogue_with.lower() == old_key.lower():
                        state.dialogue_with = npc

            existing_key = next((k for k in state.relations if k.lower() == npc.lower()), None)
            key = existing_key or npc
            base = migrated_data or state.relations.get(key, {"score": 0, "note": ""})
            new_score = max(-100, min(100, int(base["score"]) + delta_r))
            state.relations[key] = {
                "score": new_score,
                "note": note or base.get("note", ""),
            }
            label, _ = relation_status(new_score)
            if delta_r != 0:
                events.append(f"Relation {key} ({delta_r:+d} -> {label})")
            elif existing_key is None and migrated_data is None:
                events.append(f"Rencontre : {key} ({label})")

    # 9. Mort du personnage
    if state.hp <= 0 or bool(effects.get("game_over", False)):
        state.hp = 0
        state.is_dead = True
        state.dialogue_with = None
        events.append("MORT DU PERSONNAGE")

    for ev in events:
        state.history.append(f"[Tour {state.turn}] {ev}")
    if len(state.history) > 50:
        state.history = state.history[-50:]

    return events