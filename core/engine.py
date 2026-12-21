"""Moteur de règles déterministe d'Infinitale V2 (PV, Mana, Or, Sorts, Carte, Relations, Dialogue)."""

from dataclasses import dataclass, field
import json
import re
from typing import Any

from core.chronicle import Chronicle
from core.world import WorldMemory, clean, key as world_key

GOLD_ITEM_RE = re.compile(r"^\d*\s*pi[èe]ces?\s+d['’]or$\vert{}^or$", re.IGNORECASE)
VALID_AMBIANCES = ("fire", "fog", "rain", "storm", "embers", "dust", "stars", "none")

# Plafonds anti-exploit par tour
MAX_GOLD_DELTA = 500
MAX_HP_DELTA = 15
MAX_MANA_DELTA = 10

# Table de conversion ASCII -> Fraktur (Gothique Unicode)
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
    mana: int = 10
    max_mana: int = 10
    gold: int = 0
    turn: int = 1
    location: str = "Cave humide"
    visited_locations: list[str] = field(default_factory=lambda: ["Cave humide"])
    inventory: list[str] = field(default_factory=lambda: ["Bougie", "Briquet de silex"])
    spells: list[str] = field(default_factory=lambda: ["Lueur spectrale"])
    relations: dict[str, dict[str, Any]] = field(default_factory=dict)
    history: list[str] = field(default_factory=lambda: ["Réveil dans une cave humide."])
    scene_tag: str = "cave"
    ambiance: str = "fire"
    image_prompt: str = "damp stone medieval cellar lit by a single flickering candle"
    dialogue_with: str | None = None
    is_dead: bool = False
    world: WorldMemory = field(default_factory=WorldMemory)
    item_details: dict[str, str] = field(default_factory=dict)
    dropped_items: dict[str, list[str]] = field(default_factory=dict)

    chronicle: Chronicle = field(default_factory=Chronicle)

    def ensure_scene_prompt(self) -> None:
        if self.image_prompt.strip():
            return
        place = self.world.place(self.location)
        details = place.get("description") or ", ".join(place.get("leads",[])[:2])
        self.image_prompt = f"Medieval dark fantasy landscape, {self.location}. {details}".strip()[:180]

    def remember_scene(self, image: str = "") -> None:
        place = self.world.place(self.location)
        saved = place.get("scene", {})
        scene = {"tag": self.scene_tag, "ambiance": self.ambiance, "prompt": self.image_prompt}
        same = all(saved.get(name) == value for name, value in scene.items())
        place["scene"] = {**scene, "image": image or (saved.get("image", "") if same else "")}

    def fast_travel(self, destination: str) -> list[str]:
        if self.is_dead or self.dialogue_with:
            return []
        route = self.world.route(self.location, destination)
        known = {world_key(name) for name in self.visited_locations}
        if not route or any(world_key(name) not in known for name in route):
            return []
        self.remember_scene()
        self.location = route[-1]
        scene = self.world.place(self.location).get("scene", {})
        self.scene_tag = scene.get("tag") or "unknown"
        self.ambiance = scene.get("ambiance") or "none"
        self.image_prompt = scene.get("prompt") or ""
        self.turn += 1
        self.history = [*self.history, f"[Tour {self.turn}] Voyage rapide : {' → '.join(route)}"][-60:]
        self.chronicle.totals.update(fast=1,journeys=len(route)-1)
        self.chronicle.append(self.turn,"Voyage","Voyage rapide",self.location," → ".join(route))
        return route

    def drop_item(self, item: str) -> bool:
        index = next((i for i, name in enumerate(self.inventory) if world_key(name) == world_key(item)), None)
        if index is None:
            return False
        self.dropped_items.setdefault(self.location, []).append(self.inventory.pop(index))
        self.chronicle.totals.update(dropped=1,removed=1)
        self.chronicle.append(self.turn,"Sac","Objet posé · "+item,self.location)
        self.history = [*self.history, f"[Tour {self.turn}] Objet posé : {item} ({self.location})"][-60:]
        return True

    def to_dict(self) -> dict[str, Any]:
        """Sérialise l'état du joueur pour la sauvegarde."""
        return {
            "name": self.name,
            "hp": self.hp,
            "max_hp": self.max_hp,
            "mana": self.mana,
            "max_mana": self.max_mana,
            "gold": self.gold,
            "turn": self.turn,
            "location": self.location,
            "visited_locations": list(self.visited_locations),
            "inventory": list(self.inventory),
            "spells": list(self.spells),
            "relations": {k: dict(v) for k, v in self.relations.items()},
            "history": list(self.history),
            "chronicle": self.chronicle.save(),
            "scene_tag": self.scene_tag,
            "ambiance": self.ambiance,
            "image_prompt": self.image_prompt,
            "dialogue_with": self.dialogue_with,
            "is_dead": self.is_dead,
            "world": self.world.to_dict(),
            "item_details": dict(self.item_details),
            "dropped_items": {place: list(items) for place, items in self.dropped_items.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlayerState":
        """Reconstruit un PlayerState depuis un dictionnaire de sauvegarde."""
        max_hp = int(data.get("max_hp", 20))
        hp = max(0, min(max_hp, int(data.get("hp", max_hp))))
        max_mana = int(data.get("max_mana", 10))
        mana = max(0, min(max_mana, int(data.get("mana", max_mana))))
        location = str(data.get("location", "Cave humide"))

        raw_visited = data.get("visited_locations")
        visited = (
            [str(loc) for loc in raw_visited if str(loc).strip()]
            if isinstance(raw_visited, list) and raw_visited
            else [location]
        )
        raw_inv = data.get("inventory")
        inventory = (
            [str(item) for item in raw_inv if str(item).strip()]
            if isinstance(raw_inv, list)
            else ["Bougie", "Briquet de silex"]
        )
        raw_spells = data.get("spells")
        spells = (
            [str(sp) for sp in raw_spells if str(sp).strip()]
            if isinstance(raw_spells, list)
            else ["Lueur spectrale"]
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
        ambiance = str(data.get("ambiance", "fire")).strip().lower()
        if ambiance not in VALID_AMBIANCES:
            ambiance = "fire"

        raw_details = data.get("item_details")
        details = {world_key(name): clean(value, 220) for name, value in raw_details.items()
                   if isinstance(name, str) and isinstance(value, str)} if isinstance(raw_details, dict) else {}
        raw_drops = data.get("dropped_items")
        drops = {place: [item for item in items if isinstance(item, str) and item.strip()]
                 for place, items in raw_drops.items()
                 if isinstance(place, str) and isinstance(items, list)} if isinstance(raw_drops, dict) else {}

        return cls(
            name=str(data.get("name", "Héros")),
            hp=hp,
            max_hp=max_hp,
            mana=mana,
            max_mana=max_mana,
            gold=max(0, int(data.get("gold", 0))),
            turn=max(1, int(data.get("turn", 1))),
            location=location,
            visited_locations=visited,
            world=WorldMemory.from_dict(data.get("world"), [*visited, location]),
            item_details=details,
            dropped_items=drops,
            inventory=inventory,
            spells=spells,
            relations=relations,
            history=history,
            chronicle=Chronicle.load(data.get('chronicle'),history),
            scene_tag=str(data.get("scene_tag", "cave")),
            ambiance=ambiance,
            image_prompt=str(
                data.get("image_prompt", "damp stone medieval cellar lit by a single flickering candle")
            ),
            dialogue_with=dialogue_with,
            is_dead=bool(data.get("is_dead", hp <= 0)),
        )

    def _bar(self, val: int, max_val: int, width: int, color: str) -> str:
        ratio = val / max(1, max_val)
        filled = int(round(ratio * width))
        empty = width - filled
        return f"[{color}]{'█' * filled}[/{color}][#1a1f30]{'░' * empty}[/#1a1f30]"

    def hp_bar(self, width: int = 10) -> str:
        ratio = self.hp / max(1, self.max_hp)
        color = "#6ea894" if ratio > 0.5 else ("#c4a862" if ratio > 0.25 else "#d9536f")
        return self._bar(self.hp, self.max_hp, width, color)

    def mana_bar(self, width: int = 10) -> str:
        return self._bar(self.mana, self.max_mana, width, "#6b93e0")

    def format_hud_card(self, art_status: str = "") -> str:
        status_line = f"\n[dim]Scène :[/dim] [#7c8cb3]{art_status}[/#7c8cb3]" if art_status else ""
        return (
            f"[bold #dce6f9]{self.name}[/bold #dce6f9]  [dim]Tour {self.turn}[/dim]\n"
            f"PV   {self.hp_bar()} [b]{self.hp}/{self.max_hp}[/b]\n"
            f"Mana {self.mana_bar()} [b]{self.mana}/{self.max_mana}[/b]\n"
            f"Or   [bold #c4a862]{self.gold} po[/bold #c4a862]  |  "
            f"Sac [bold #88a8e8]{len(self.inventory)}[/bold #88a8e8]\n"
            f"[dim]Lieu :[/dim] [bold #a5c4ff]{self.location}[/bold #a5c4ff]"
            f"{status_line}"
        )

    def state_context_for_llm(self) -> str:
        """Résumé compact injecté dans le prompt utilisateur pour guider le MJ."""
        inv_text = ", ".join(self.inventory) if self.inventory else "aucun objet"
        spell_text = ", ".join(self.spells) if self.spells else "aucun"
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
            f"[ÉTAT ACTUEL : Tour={self.turn}, PV={self.hp}/{self.max_hp}, Mana={self.mana}/{self.max_mana}, "
            f"Or={self.gold}, Lieu={self.location}, Dialogue={dlg_text}, "
            f"Sorts=[{spell_text}], Inventaire=[{inv_text}], Relations=[{rel_text}]]\n"
            f"MÉMOIRE DU MONDE : {self.world.context(self.location, self.dialogue_with)}\n"
            f"Objets posés ici : {json.dumps(self.dropped_items.get(self.location, []), ensure_ascii=False)}"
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


def apply_turn_effects(state: PlayerState, effects: dict[str, Any], *, advance_turn: bool = True) -> tuple[list[str], bool]:
    """
    Applique les effets d'un tour à PlayerState.
    Retourne (liste des notifications, scene_changed: bool).
    """
    events: list[str] = []
    scene_changed = False
    if advance_turn:
        state.turn += 1

    if not effects:
        return events, False

    # 1. Variation de PV (plafonnée)
    hp_delta = effects.get("hp_delta", 0)
    if isinstance(hp_delta, (int, float)) and int(hp_delta) != 0:
        delta = max(-MAX_HP_DELTA, min(MAX_HP_DELTA, int(hp_delta)))
        old_hp = state.hp
        state.hp = max(0, min(state.max_hp, state.hp + delta))
        actual = state.hp - old_hp
        if actual != 0:
            events.append(f"{actual:+d} PV ({state.hp}/{state.max_hp})")

    # 2. Variation de Mana (plafonnée)
    mana_delta = effects.get("mana_delta", 0)
    if isinstance(mana_delta, (int, float)) and int(mana_delta) != 0:
        delta_m = max(-MAX_MANA_DELTA, min(MAX_MANA_DELTA, int(mana_delta)))
        old_m = state.mana
        state.mana = max(0, min(state.max_mana, state.mana + delta_m))
        actual_m = state.mana - old_m
        if actual_m != 0:
            events.append(f"{actual_m:+d} Mana ({state.mana}/{state.max_mana})")

    # 3. Variation d'or (plafonnée anti-exploit)
    gold_delta = effects.get("gold_delta", 0)
    if isinstance(gold_delta, (int, float)) and int(gold_delta) != 0:
        delta_g = max(-MAX_GOLD_DELTA, min(MAX_GOLD_DELTA, int(gold_delta)))
        old_gold = state.gold
        state.gold = max(0, state.gold + delta_g)
        actual_g = state.gold - old_gold
        if actual_g != 0:
            events.append(f"{actual_g:+d} Or")

    # 4. Changement de lieu + mise à jour de la carte
    previous_location = state.location
    new_location = effects.get("location")
    if isinstance(new_location, str) and new_location.strip():
        clean_loc = clean(new_location, 45)
        known = next((name for name in state.visited_locations if world_key(name) == world_key(clean_loc)), clean_loc)
        if world_key(known) != world_key(state.location):
            state.remember_scene()
            state.world.travel(state.location, known)
            remembered = state.world.place(known).get("scene", {})
            state.scene_tag = remembered.get("tag") or "unknown"
            state.ambiance = remembered.get("ambiance") or "none"
            state.image_prompt = remembered.get("prompt") or ""
            clean_loc = known
            state.location = clean_loc
            scene_changed = True
            events.append(f"Lieu : {state.location}")
            if not any(v.lower() == clean_loc.lower() for v in state.visited_locations):
                state.visited_locations.append(clean_loc)

    # Keep the original illustration when returning to a mapped place or talking.
    moved = state.location != previous_location
    keep_scene = (moved and bool(state.world.place(state.location).get("scene",{}).get("image"))) or (
        not moved and bool(state.dialogue_with or effects.get("dialogue_with")))
    if keep_scene:
        effects = {k:v for k,v in effects.items() if k not in ("image_prompt","scene_tag","ambiance")}

    # 5. Tag visuel, ambiance et prompt d'image
    scene_tag = effects.get("scene_tag")
    if isinstance(scene_tag, str) and scene_tag.strip():
        clean_tag = scene_tag.strip().lower()[:30]
        if clean_tag != state.scene_tag:
            state.scene_tag = clean_tag
            scene_changed = True

    ambiance = effects.get("ambiance")
    if isinstance(ambiance, str) and ambiance.strip().lower() in VALID_AMBIANCES:
        clean_amb = ambiance.strip().lower()
        if clean_amb != state.ambiance:
            state.ambiance = clean_amb
            scene_changed = True

    img_prompt = effects.get("image_prompt")
    if isinstance(img_prompt, str) and len(img_prompt.strip()) >= 8:
        clean_prompt = img_prompt.strip()[:180]
        if clean_prompt.lower() != state.image_prompt.lower():
            state.image_prompt = clean_prompt
            scene_changed = True

    # 6. Phase de dialogue active
    if "dialogue_with" in effects or state.location != previous_location:
        raw_dlg = effects.get("dialogue_with")
        new_dlg = str(raw_dlg).strip()[:35] if isinstance(raw_dlg, str) and raw_dlg.strip() else None
        if new_dlg != state.dialogue_with:
            if new_dlg:
                events.append(f"Dialogue : {new_dlg}")
            elif state.dialogue_with:
                events.append(f"Fin du dialogue ({state.dialogue_with})")
            state.dialogue_with = new_dlg

    # 7. Ajout de sorts
    add_spells = effects.get("add_spells")
    if isinstance(add_spells, list):
        existing_sp = {s.lower() for s in state.spells}
        for sp in add_spells:
            name = str(sp).strip()[:40]
            if name and name.lower() not in existing_sp:
                state.spells.append(name)
                existing_sp.add(name.lower())
                events.append(f"+ Sort : {name}")

    # Each entry transfers a single unit.
    for field_name, source, destination, label in (
        ("remove_items", state.inventory, None, "- Objet"),
        ("take_dropped", state.dropped_items.get(state.location, []), state.inventory, "+ Objet repris"),
    ):
        requested = effects.get(field_name)
        if isinstance(requested, list):
            for value in requested[:20]:
                name = world_key(clean(value, 100))
                index = next((i for i, item in enumerate(source) if world_key(item) == name), None)
                if index is None:
                    continue
                actual = source.pop(index)
                if destination is not None:
                    destination.append(actual)
                events.append(f"{label} : {actual}")

    add_items = effects.get("add_items")
    if isinstance(add_items, list):
        for value in add_items[:20]:
            item = clean(value, 100)
            if item and not GOLD_ITEM_RE.match(item):
                state.inventory.append(item)
                events.append(f"+ Objet : {item}")
    details = effects.get("item_details")
    if isinstance(details, dict):
        owned = {world_key(item) for item in state.inventory}
        for name, description in details.items():
            value = clean(description, 220)
            if value and world_key(name) in owned:
                state.item_details[world_key(name)] = value

    # 10. Relations PNJ / Créatures (avec renommage automatique)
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
                state.world.rename_npc(rename_from, npc)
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

    state.world.apply(state.location, effects.get("world"))
    if state.location != previous_location or not state.image_prompt.strip():
        state.ensure_scene_prompt()
        scene_changed = True
    state.remember_scene()

    # 11. Mort du personnage
    if state.hp <= 0 or bool(effects.get("game_over", False)):
        state.hp = 0
        state.is_dead = True
        state.dialogue_with = None
        events.append("MORT DU PERSONNAGE")

    for ev in events:
        state.history.append(f"[Tour {state.turn}] {ev}")
    if len(state.history) > 60:
        state.history = state.history[-60:]

    return events, scene_changed