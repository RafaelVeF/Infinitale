from dataclasses import dataclass, field
from enum import Enum, auto
from random import Random


GRID_SIZE = 3
Cell = tuple[int, int]


class Phase(Enum):
    PLAYER = auto()
    PLAYER_ROLL = auto()
    CAST = auto()
    ENEMY_ROLL = auto()
    DODGE = auto()
    IMPACT = auto()
    VICTORY = auto()
    DEFEAT = auto()


class Action(Enum):
    STRIKE = "Attaque"
    RAY = "Sort · Rayon (3 mana)"
    ITEM = "Objets"
    GUARD = "Garde · Rempart"


ENEMIES = ("warden", "revenant", "cultist")


@dataclass(frozen=True)
class Encounter:
    name: str
    kind: str = "warden"
    description: str = ""

    @classmethod
    def from_payload(cls, payload: object) -> "Encounter | None":
        if not isinstance(payload, dict):
            return None
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            return None
        kind = payload.get("kind")
        description = payload.get("description")
        return cls(
            " ".join(name.split())[:48],
            kind if kind in ENEMIES else "warden",
            " ".join(description.split())[:400] if isinstance(description, str) else "",
        )


@dataclass(frozen=True)
class Effect:
    kind: str
    cells: tuple[Cell, ...]
    damage: int = 0
    delay: float = 0
    turns: int = 1
    blocks: bool = False


@dataclass(frozen=True)
class ItemImpact:
    damage: int = 0
    healing: int = 0
    consume: bool = False

    @classmethod
    def from_payload(cls, payload: dict) -> "ItemImpact":
        def bounded(key: str, cap: int) -> int:
            value = payload.get(key)
            return max(0, min(cap, value)) if type(value) is int else 0
        return cls(bounded("damage", 12), bounded("healing", 10), payload.get("consume") is True)


@dataclass
class CryptDuel:
    hp: int = 20
    max_hp: int = 20
    mana: int = 10
    max_mana: int = 10
    pattern_offset: int = 0
    enemy_hp: int = 36
    inventory: list[str] = field(default_factory=list)
    item_index: int = -1
    item_impact: ItemImpact = field(default_factory=ItemImpact)
    position: Cell = (1, 2)
    phase: Phase = Phase.PLAYER
    effects: list[tuple[int, Effect]] = field(default_factory=list)
    incoming: list[Effect] = field(default_factory=list)
    rng: Random = field(default_factory=Random, repr=False)
    player_roll: int = 0
    enemy_roll: int = 0
    wave: int = 0
    wave_count: int = 0
    action: Action | None = None
    shield: int = 0
    turn: int = 1
    message: str = "Le geôlier des chaînes te barre la route."

    history: list[tuple[int, str, str]] = field(default_factory=list)

    def record(self, kind: str, message: str) -> None:
        self.history.append((self.turn, kind, message))

    def move(self, dx: int, dy: int) -> bool:
        if self.phase not in (Phase.PLAYER, Phase.DODGE) or abs(dx) + abs(dy) != 1:
            return False
        x, y = self.position
        target = (x + dx, y + dy)
        if not all(0 <= coordinate < GRID_SIZE for coordinate in target):
            return False
        if any(effect.blocks and target in effect.cells for _, effect in self.effects):
            return False
        self.position = target
        return True

    def choose(self, action: Action) -> bool:
        if self.phase is not Phase.PLAYER:
            return False
        if action is Action.RAY and self.mana < 3:
            self.message = "Il te faut 3 mana pour lancer le rayon."
            return False
        if action is Action.ITEM and not 0 <= self.item_index < len(self.inventory):
            return False
        self.action = action
        self.player_roll = self.rng.randint(1, 20)
        self.phase = Phase.PLAYER_ROLL
        self.message = "Le destin juge ton geste."
        return True

    def begin_cast(self) -> None:
        if self.phase is Phase.PLAYER_ROLL and self.action is not None:
            self.record("roll", f"Ton d20 : {self.player_roll}/20")
            self.phase = Phase.CAST
            self.message = f"D20 · {self.player_roll} · {self.action.value}"

    def resolve_action(self) -> None:
        if self.phase is not Phase.CAST:
            return
        previous_hp = self.enemy_hp
        bonus = -2 if self.player_roll == 1 else self.player_roll // 5
        if self.action is Action.STRIKE:
            self.enemy_hp = max(0, self.enemy_hp - (12 if self.player_roll == 20 else 6 + bonus))
        elif self.action is Action.RAY:
            self.mana -= 3
            self.enemy_hp = max(0, self.enemy_hp - (20 if self.player_roll == 20 else 10 + bonus))
        elif self.action is Action.ITEM:
            item = self.inventory[self.item_index]
            effect = self.item_impact
            damage = max(0, effect.damage + bonus) if effect.damage else 0
            healing = min(effect.healing, self.max_hp - self.hp)
            self.enemy_hp = max(0, self.enemy_hp - damage)
            self.hp += healing
            if effect.consume:
                self.inventory.pop(self.item_index)
            outcome = "objet consommé" if effect.consume else "objet conservé"
            self.message = f"{item} · {damage} dégâts · +{healing} PV · {outcome}"
            self.record("item", f"{item} : {outcome}. Soin réel : +{healing} PV.")
            if not damage and not healing:
                self.record("item", "Aucun effet utile sur ce tour.")
        elif self.action is Action.GUARD:
            self.shield = 4 + bonus
            x, y = self.position
            # Reserve at least one escape route by leaving the perpendicular axis open.
            wall = ((x + 1 if x < 2 else x - 1), y) if self.turn % 2 else (
                x, (y + 1 if y < 2 else y - 1)
            )
            self.effects.append((self.turn + 1, Effect("wall", (wall,), turns=1, blocks=True)))

            self.record("effect", f"Garde : {self.shield} points de bouclier. Un rempart apparaît.")

        if self.enemy_hp < previous_hp:
            self.record("hit", f"Ennemi : −{previous_hp - self.enemy_hp} PV.")
        if self.action is Action.RAY:
            self.record("effect", "Rayon : −3 mana.")
        if self.enemy_hp == 0:
            self.record("effect", "Victoire.")
            self.phase = Phase.VICTORY
            self.message = "Le geôlier tombe. Victoire."
            return

        self.enemy_roll = self.rng.randint(1, 20)
        self.wave = 0
        self.wave_count = 8 if self.enemy_roll == 20 else 1 + (self.enemy_roll - 1) // 5
        self.phase = Phase.ENEMY_ROLL
        if self.action is not Action.ITEM:
            self.message = "L'adversaire invoque le destin."

    def begin_wave(self) -> None:
        if self.phase not in (Phase.ENEMY_ROLL, Phase.IMPACT):
            return
        if self.phase is Phase.ENEMY_ROLL:
            self.record("roll", f"D20 adverse : {self.enemy_roll}/20 · {self.wave_count} vague(s).")
        self.wave += 1
        x, y = self.position
        cells = tuple((cx, cy) for cy in range(GRID_SIZE) for cx in range(GRID_SIZE))
        blocked = {cell for _, effect in self.effects if effect.blocks for cell in effect.cells}
        neighbors = [cell for cell in cells if cell not in blocked
                     and abs(cell[0] - x) + abs(cell[1] - y) == 1]
        refuge = self.rng.choice(neighbors) if neighbors else self.position
        pattern = (self.turn + self.wave + self.pattern_offset) % 4
        kind = ("chain", "zone", "spikes", "lightning")[pattern]
        extra = []
        roll = self.enemy_roll
        if roll == 1:
            targets, kind, damage, delay = (self.position,), "chain", 2, 1.65
        elif roll == 20:
            # One reachable refuge per wave, even with a rempart on the floor.
            targets = tuple(cell for cell in cells if cell != refuge)
            damage, delay = 5, max(0.65, 1.14 - self.wave * 0.06)
            if self.wave in (2, 6):
                wall = next((cell for cell in reversed(cells) if cell not in blocked
                             and cell != refuge and cell != self.position
                             and abs(cell[0] - x) + abs(cell[1] - y) > 1), None)
                if wall is not None:
                    self.effects.append((self.turn + 1, Effect("wall", (wall,), blocks=True)))
                    self.record("effect", "Un mur ennemi bloque une case.")
            # Lingering flames cannot invalidate the only safe tile.
            self.effects = [(expires, effect) for expires, effect in self.effects
                            if not effect.damage or refuge not in effect.cells]
        else:
            damage, delay = 3 + roll // 4, 1.38 - roll * 0.024
            if pattern == 0:
                targets = tuple(cell for cell in cells if cell[1] == y)
            elif pattern == 1:
                targets = tuple(cell for cell in cells if abs(cell[0] - x) + abs(cell[1] - y) <= 1)
            elif pattern == 2:
                targets = tuple(cell for cell in cells if cell[0] == x)
            else:
                targets = (self.position,)
            targets = tuple(cell for cell in targets if cell != refuge)
            if pattern == 1 and roll >= 11 and refuge != self.position:
                extra.append(Effect("flame", (self.position,), damage=2, turns=2))
        self.incoming = [Effect(kind, targets, damage, delay), *extra]
        self.phase = Phase.DODGE
        self.message = f"D20 · {roll}   |   Vague {self.wave}/{self.wave_count}   |   Quitte les cases rouges !"

    def impact(self) -> None:
        if self.phase is not Phase.DODGE:
            return
        hazards = self.incoming + [effect for _, effect in self.effects]
        damage = sum(effect.damage for effect in hazards if self.position in effect.cells)
        absorbed = min(damage, self.shield)
        self.shield -= absorbed
        damage -= absorbed
        lost = min(damage, self.hp)
        self.hp -= lost
        if lost:
            result = f"Tu perds {lost} PV."
        elif absorbed:
            result = "Attaque bloquée."
        else:
            result = "Esquive réussie."
        if absorbed:
            result += f" Bouclier : {absorbed} absorbés."
        self.record("hurt" if lost else "effect", f"Vague {self.wave}/{self.wave_count} · {result}")
        if any(effect.turns > 1 for effect in self.incoming):
            self.record("effect", "Une flamme persiste sur le plateau.")
        self.message = f"Tu encaisses {damage} dégâts." if damage else "Tu évites les dégâts."
        self.effects.extend((self.turn + effect.turns, effect)
                            for effect in self.incoming if effect.turns > 1)
        self.phase = Phase.IMPACT

    def finish_enemy_turn(self) -> None:
        if self.phase is not Phase.IMPACT:
            return
        if self.hp and self.wave < self.wave_count:
            self.begin_wave()
            return
        self.incoming.clear()
        self.shield = 0
        expired = {effect.kind for expires, effect in self.effects if expires <= self.turn + 1}
        if "wall" in expired:
            self.record("effect", "Un rempart disparaît.")
        if "flame" in expired:
            self.record("effect", "Une flamme s’éteint.")
        self.effects = [(expires, effect) for expires, effect in self.effects if expires > self.turn + 1]
        if self.hp == 0:
            self.record("hurt", "Défaite.")
            self.phase = Phase.DEFEAT
            self.message = "Tu succombes sous les chaînes. Défaite."
        else:
            self.turn += 1
            self.phase = Phase.PLAYER
