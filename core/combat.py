from collections import Counter
from dataclasses import dataclass, field, replace
from enum import Enum, auto
from math import atan2, cos, hypot, pi, sin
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


FALLEN_ANGEL = "fallen_angel"
ENEMIES = ("warden", "revenant", "cultist", FALLEN_ANGEL)
from core.encounters import Profile, RANKS, FINISHERS

ANGEL_NAME = "L’Ange déchu"
ANGEL_FINALE = ("lances", "mirrors", "scythe", "crossfire", "cascade", "beam",
                "spiral", "boomerang", "pinball")
SIGNATURES = {
    "warden": ("arrows", "barriers", "lances", "blades"),
    "revenant": ("orbs", "spiral", "traps", "boomerang"),
    "cultist": ("beam", "mirrors", "pillars", "crossfire"),
}


@dataclass(frozen=True)
class Encounter:
    name: str
    kind: str = "warden"
    description: str = ""
    profile: Profile = Profile()

    @classmethod
    def from_payload(cls, payload: object, location: str = "") -> "Encounter | None":
        if not isinstance(payload, dict):
            return None
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            return None
        kind = payload.get("kind")
        description = payload.get("description")
        if kind == FALLEN_ANGEL:
            return cls(ANGEL_NAME, FALLEN_ANGEL)
        kind = kind if kind in ENEMIES else "warden"
        return cls(
            " ".join(name.split())[:48], kind,
            (" ".join(description.split())[:400] if isinstance(description,str) else "") or name.strip()[:48],
            Profile.parse(payload,kind,f"{location} {name} {description}"),
        )


class ContactRule(Enum):
    ALWAYS = "Contact"
    MOVING = "Immobile pour esquiver"
    STILL = "Bouge pour esquiver"

    def hurts(self, moving: bool, steady: float) -> bool:
        return self is ContactRule.ALWAYS or (steady >= .075 and moving == (self is ContactRule.MOVING))


@dataclass(frozen=True)
class Effect:
    kind: str
    cells: tuple[Cell, ...]
    damage: int = 0
    delay: float = 0
    turns: int = 1
    blocks: bool = False


@dataclass(frozen=True)
class GroundAttack:
    kind: str
    x: float
    y: float
    radius: float
    starts: float
    ends: float
    damage: int
    vertical: bool = False
    expires: int = 0
    rule: ContactRule = ContactRule.ALWAYS

    def active_at(self, progress: float) -> bool:
        if self.kind == "scythe":
            return any(start <= progress <= end for start, end in ((.30,.46),(.57,.71),(.81,.96)))
        return self.starts <= progress <= self.ends

    def sector(self, progress: float) -> tuple[float, float, float]:
        return .25 + progress * 2.45, -.94 + progress * 1.88, .60

    def covers(self, point: tuple[float, float], progress: float = 0.0) -> bool:
        dx, dy = point[0] - self.x, point[1] - self.y
        if self.kind == "scythe":
            reach, angle, spread = self.sector(progress)
            delta = (atan2(dy, dx) - angle + pi) % (2 * pi) - pi
            return abs(hypot(dx, dy) - reach) <= self.radius and abs(delta) <= spread
        if self.kind == "beam":
            return abs(dx if self.vertical else dy) <= self.radius
        if self.kind == "trap":
            return abs(dx) <= self.radius and abs(dy) <= self.radius
        return hypot(dx, dy) <= self.radius


@dataclass(frozen=True)
class Barrier:
    left: float
    top: float
    right: float
    bottom: float

    def covers(self, point: tuple[float, float]) -> bool:
        x, y = point
        return self.left <= x <= self.right and self.top <= y <= self.bottom


@dataclass(frozen=True)
class Projectile:
    kind: str
    start: tuple[float, float]
    end: tuple[float, float]
    launch: float
    duration: float
    radius: float
    damage: int
    curve: float = 0
    rule: ContactRule = ContactRule.ALWAYS
    path: tuple[tuple[float, float], ...] = ()

    def point(self, progress: float) -> tuple[float, float]:
        t = min(1.0, max(0.0, (progress - self.launch) / self.duration))
        x, y = self.start
        if self.path:
            if self.kind == "pinball":
                t = t ** 1.66
            lengths = [hypot(b[0]-a[0], b[1]-a[1]) for a, b in zip(self.path, self.path[1:])]
            remaining = t * sum(lengths)
            for a, b, length in zip(self.path, self.path[1:], lengths):
                if length and remaining <= length:
                    fraction = remaining / length
                    return a[0] + (b[0]-a[0])*fraction, a[1] + (b[1]-a[1])*fraction
                remaining -= length
            return self.path[-1]
        if self.kind == "boomerang":
            dx, dy = self.end[0] - x, self.end[1] - y
            return x + dx * sin(pi * t), y + dy * t
        if self.kind == "ricochet":
            vx, vy = self.end
            return tuple(3 - abs((origin + velocity * t) % 6 - 3)
                         for origin, velocity in ((x, vx), (y, vy)))
        if self.kind == "spiral":
            angle = self.end[0] + t * pi * 1.65
            radius = .14 + self.end[1] * t
            return x + cos(angle) * radius, y + sin(angle) * radius
        dx, dy = self.end[0] - x, self.end[1] - y
        return x + dx * t, y + dy * t + sin(t * pi) * self.curve

    def touches(self, player: tuple[float, float], previous: float, progress: float) -> bool:
        if progress < self.launch or previous > self.launch + self.duration:
            return False
        x, y = self.point(max(previous, self.launch))
        end_x, end_y = self.point(min(progress, self.launch + self.duration))
        px, py = player
        dx, dy = end_x - x, end_y - y
        length_squared = dx * dx + dy * dy
        along = min(1, max(0, ((px - x) * dx + (py - y) * dy) / length_squared)) if length_squared else 0
        return hypot(px - x - along * dx, py - y - along * dy) <= self.radius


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
    enemy_kind: str = "warden"
    rank: str = "normal"
    awakened: bool = False
    angel_finale_started: bool = False
    angel_finale_active: bool = False
    enemy_hp: int = 48
    max_enemy_hp: int = 48
    inventory: list[str] = field(default_factory=list)
    item_index: int = -1
    item_impact: ItemImpact = field(default_factory=ItemImpact)
    position: Cell = (1, 2)
    phase: Phase = Phase.PLAYER
    effects: list[tuple[int, Effect]] = field(default_factory=list)
    incoming: list[Effect] = field(default_factory=list)
    projectiles: list[Projectile] = field(default_factory=list)
    ground_attacks: list[GroundAttack] = field(default_factory=list)
    traps: list[GroundAttack] = field(default_factory=list)
    barriers: list[Barrier] = field(default_factory=list)
    ground_damage: int = 0
    projectile_hits: set[int] = field(default_factory=set)
    wave_progress: float = 0.0
    last_motion_point: tuple[float, float] | None = None
    moving: bool = False
    steady_motion: float = 0.0
    cursor: tuple[float, float] | None = None
    dash_available: bool = True
    rng: Random = field(default_factory=Random, repr=False)
    player_roll: int = 0
    enemy_roll: int = 0
    wave: int = 0
    wave_count: int = 0
    wave_patterns: list[str] = field(default_factory=list)
    action: Action | None = None
    shield: int = 0
    turn: int = 1
    message: str = "Le geôlier des chaînes te barre la route."

    metrics: Counter = field(default_factory=Counter)
    history: list[tuple[int, str, str]] = field(default_factory=list)

    @classmethod
    def for_encounter(cls, encounter: Encounter, **player) -> "CryptDuel":
        rank = "normal" if encounter.kind == FALLEN_ANGEL else encounter.profile.rank
        hp = 72 if encounter.kind == FALLEN_ANGEL else RANKS[rank][1]
        return cls(rank=rank, enemy_kind=encounter.kind, pattern_offset=ENEMIES.index(encounter.kind),
                   enemy_hp=hp, max_enemy_hp=hp, **player)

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
        self.cursor = None
        if self.phase is Phase.PLAYER:
            damage = max((trap.damage for trap in self.traps if trap.covers(self.point)), default=0)
            if damage:
                lost = min(damage, self.hp)
                self.hp -= lost
                self.message = f"Piège à pics : −{lost} PV."
                self.record("hurt", self.message)
                if self.hp == 0:
                    self.phase = Phase.DEFEAT
                    self.record("hurt", "Défaite.")
        return True

    @property
    def point(self) -> tuple[float, float]:
        if self.cursor is not None:
            return self.cursor
        return self.position[0] + .5, self.position[1] + .5

    def move_free(self, dx: int, dy: int, distance: float = .38) -> bool:
        if abs(dx) + abs(dy) != 1:
            return False
        return self.move_vector(dx, dy, distance)

    def move_vector(self, dx: float, dy: float, distance: float) -> bool:
        if self.phase is not Phase.DODGE or distance <= 0 or not (dx or dy):
            return False
        length = hypot(dx, dy)
        dx, dy = dx / length, dy / length
        blocked = {cell for _, effect in self.effects if effect.blocks for cell in effect.cells}
        moved = False
        while distance > 0:
            step = min(.08, distance)
            distance -= step
            for axis, delta in enumerate((dx * step, dy * step)):
                x, y = self.point
                if axis == 0:
                    x = min(2.87, max(.13, x + delta))
                else:
                    y = min(2.87, max(.13, y + delta))
                target = (x, y)
                tile = (int(x), int(y))
                if target != self.point and tile not in blocked and not any(
                    wall.covers(target) for wall in self.barriers
                ):
                    self.cursor, self.position = target, tile
                    moved = True
        return moved

    def advance_projectiles(self, progress: float, *, protected: bool = False) -> None:
        if self.phase is not Phase.DODGE:
            return
        progress = min(1.0, progress)
        if progress <= self.wave_progress:
            return
        duration = self.incoming[0].delay if self.incoming else 2
        seconds = (progress - self.wave_progress) * duration
        previous = self.last_motion_point or self.point
        moving = hypot(self.point[0] - previous[0], self.point[1] - previous[1]) > seconds * .04
        self.steady_motion = self.steady_motion + seconds if moving == self.moving else seconds
        self.moving = moving
        self.last_motion_point = self.point
        for index, shot in enumerate(self.projectiles):
            if shot.kind in ("lance", "lance_locked") and self.wave_progress < shot.launch - .14:
                dx, dy = self.point[0] - shot.start[0], self.point[1] - shot.start[1]
                reach = 4.6 / max(.05, hypot(dx, dy))
                self.projectiles[index] = replace(
                    shot, kind="lance_locked" if progress >= shot.launch - .14 else "lance",
                    end=(shot.start[0] + dx*reach, shot.start[1] + dy*reach),
                )
        if not protected:
            for index, shot in enumerate(self.projectiles):
                if (index not in self.projectile_hits and shot.rule.hurts(moving, self.steady_motion)
                        and shot.touches(self.point, self.wave_progress, progress)):
                    self.projectile_hits.add(index)
        for attack in self.ground_attacks:
            active = (attack.active_at(progress) if attack.kind == "scythe" else
                      self.wave_progress < attack.ends and progress >= attack.starts)
            if active and attack.rule.hurts(moving, self.steady_motion) and attack.covers(self.point, progress):
                self.ground_damage = max(self.ground_damage, attack.damage)
        for trap in self.traps:
            if trap.covers(self.point):
                self.ground_damage = max(self.ground_damage, trap.damage)
        self.wave_progress = progress

    def ground_pattern(self, kind: str, roll: int, refuge: Cell) -> None:
        damage = 2 + roll // 10
        safe = (refuge[0] + .5, refuge[1] + .5)
        if kind == "scythe":
            self.ground_attacks.append(GroundAttack(kind, .05, 1.5, .37, .25, 1.0, 5))
            return
        if kind == "cascade":
            # A sweep of staggered impacts leaves one whole edge open.
            mirror = self.rng.randrange(2)
            for column in range(3):
                for row in (0, 1, 2):
                    x = .4 + column * .74
                    if mirror:
                        x = 3 - x
                    start = .34 + column * .21 + row * .027
                    self.ground_attacks.append(GroundAttack("meteor", x, .5 + row, .42,
                                                            start, start + .16, 5))
            return
        if kind == "pillars":
            safe = self.rng.choice(((.30, .30), (2.70, .30), (.30, 2.70), (2.70, 2.70)))
            count = self.rng.randint(3, 10)
            spots = [(x, y) for x in (.46, 1.15, 1.85, 2.54)
                     for y in (.46, 1.15, 1.85, 2.54)
                     if hypot(x - safe[0], y - safe[1]) > .75]
            for i, (x, y) in enumerate(self.rng.sample(spots, count)):
                radius = self.rng.uniform(.19, .45)
                start = .46 + .12 * (i % 3)
                self.ground_attacks.append(GroundAttack(kind, x, y, radius, start, start + .20, damage))
        elif kind == "beam":
            count = self.rng.randint(2, 6)
            # All beams share a marked central corridor. Alternating sets can use either axis.
            vertical = bool(self.rng.randrange(2))
            lanes = (.19, .51, .79, 2.21, 2.49, 2.81)
            for i, offset in enumerate(self.rng.sample(lanes, count)):
                start = .49 + .12 * (i % 3)
                self.ground_attacks.append(GroundAttack(kind, offset, offset, self.rng.uniform(.11, .26),
                                                        start, start + .18, damage, vertical))
        elif kind == "barriers":
            if not self.barriers:
                edges = [Barrier(.12, offset, .44, offset + length)
                         for offset, length in ((.15, .55), (1.05, .75), (2.1, .6))]
                edges += [Barrier(2.56, offset, 2.88, offset + length)
                          for offset, length in ((.22, .62), (1.1, .77), (2.1, .67))]
                edges = [wall for wall in edges if not wall.covers(self.point)]
                self.barriers = self.rng.sample(edges, self.rng.randint(1, min(3, len(edges))))
                self.record("effect", f"{len(self.barriers)} mur(s) dressé(s) jusqu’à la fin du tour.")
            x, y = self.point
            self.ground_attacks.append(GroundAttack("pillars", x, y, .43, .64, .88, damage))
        elif kind == "traps":
            existing = {(trap.x, trap.y) for trap in self.traps}
            spots = [(x + .5, y + .5) for x in range(GRID_SIZE) for y in range(GRID_SIZE)
                     if (x + .5, y + .5) not in existing and (x + .5, y + .5) != safe]
            if len(self.traps) < 3:
                for x, y in self.rng.sample(spots, min(3 - len(self.traps), self.rng.randint(1, 3))):
                    self.ground_attacks.append(GroundAttack("trap", x, y, .34, .58, 1.01, 2))
            else:
                x, y = self.point
                self.ground_attacks.append(GroundAttack("pillars", x, y, .37, .64, .89, damage))

    def ranged_pattern(self, kind: str, difficulty: int) -> list[Projectile]:
        x, y = self.point
        damage = 2 + difficulty // 10
        if kind == "lances":
            count = 3 + difficulty // 6
            return [Projectile("lance", (-.17 if i % 2 == 0 else 3.17, self.rng.uniform(.25, 2.75)),
                               self.point, .71 + i * .025, .15, .12, damage,
                               rule=ContactRule.MOVING if i % 2 == 0 else ContactRule.ALWAYS)
                    for i in range(count)]
        if kind == "mirrors":
            return [Projectile(kind, (.1, y), (0, 0), .30 + i * .10, .45, .16, 5,
                               rule=ContactRule.STILL,
                               path=((.1, y), (2.65, y + slope), (.16, y + 2*slope)))
                    for i, (y, slope) in enumerate(((.25,.41),(1.72,-.34),(2.13,.33)))]
        if kind == "pinball":
            vx, vy = 1.0, self.rng.uniform(.70,.95)
            px, py = .17, .32
            route = [(px,py)]
            for _ in range(11):
                tx = ((3 if vx > 0 else 0)-px)/vx
                ty = ((3 if vy > 0 else 0)-py)/vy
                travel = min(tx,ty)
                px, py = max(0,min(3,px+vx*travel)), max(0,min(3,py+vy*travel))
                route.append((px,py))
                if tx <= ty:
                    vx = -vx
                if ty <= tx:
                    vy = -vy
            return [Projectile(kind, route[0], route[-1], .23, .73, .13, 6, path=tuple(route))]
        if kind == "crossfire":
            gap_x, gap_y = self.rng.choice((.65, 1.5, 2.35)), self.rng.choice((.65, 1.5, 2.35))
            lanes = (.30, .65, 1.0, 1.35, 1.7, 2.05, 2.4, 2.75)
            return [
                Projectile(kind, start, end, launch, .37, .13, 5)
                for lane in lanes
                for gap, launch, start, end in (
                    (gap_y, .25, (-.2, lane), (3.2, lane)),
                    (gap_x, .56, (lane, 3.2), (lane, -.2)),
                )
                if abs(lane - gap) > .37
            ]
        if kind == "boomerang":
            return [Projectile(kind, (edge, row), (target, 3-row), launch, .61, .17, 5)
                    for edge, target, row, launch in ((-.2, 2.53, .28, .24), (3.2, .47, 2.72, .31),
                                                       (-.2, 2.34, 1.90, .37))]
        if kind == "ricochet":
            return [Projectile(kind, (.2, .28), (5.8, 4.3), .25, .66, .16, damage),
                    Projectile(kind, (2.8, 2.72), (-4.2, -5.7), .38, .56, .16, damage)]
        if kind == "spiral":
            count = 4 + difficulty // 10
            rotation = self.rng.uniform(0, 2 * pi)
            return [Projectile(kind, (1.5, 1.5), (rotation + i * 2 * pi / count, 2.1),
                               .36 + i * .018, .52, .11, min(2, damage))
                    for i in range(count)]
        if kind == "arrows":
            lanes = (.30, .65, 1.0, 1.35, 1.7, 2.05, 2.4, 2.75)
            gap = self.rng.choice((.65, 1.5, 2.35))
            if abs(gap - y) < .24:
                gap = 1.5 if y < 1 else .65
            start_x, end_x = self.rng.choice(((-.2, 3.2), (3.2, -.2)))
            travel = self.rng.uniform(.51, .60)
            return [Projectile(kind, (start_x, row), (end_x, row), .24 + .035 * i,
                               travel, .12, damage)
                    for i, row in enumerate(lanes) if abs(row - gap) > .42]
        if kind == "orbs":
            count = self.rng.randint(3, 5 if difficulty >= 11 else 4)
            entry, exit_y = self.rng.choice(((-.2, 3.24), (3.2, -.24)))
            travel = self.rng.uniform(.53, .63)
            return [Projectile(kind, (1.5, entry), (column, exit_y), .23 + i * .041,
                               travel, .15, damage, curve=.27 if entry < 0 else -.27)
                    for i, column in enumerate(j * 3 / (count - 1) for j in range(count))]
        edge = -.2 if x > 1.5 else 3.2
        return [Projectile(kind, (edge, -.17), (3 - edge, 2.95), .28, .60, .20, damage, curve=.27),
                Projectile(kind, (3 - edge, 3.15), (edge, max(.15, y - .5)),
                           .40, .55, .19, damage)]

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
        self.metrics[self.action.name.lower()] += 1
        self.metrics.update(crits=int(self.player_roll==20),fumbles=int(self.player_roll==1))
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
            self.metrics.update(healed=healing,consumed=int(effect.consume))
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

        self.angel_finale_active = (self.enemy_kind == FALLEN_ANGEL
                                   and not self.angel_finale_started
                                   and self.enemy_hp <= self.max_enemy_hp // 3)
        if self.angel_finale_active:
            self.enemy_hp = max(1, self.enemy_hp)
            self.angel_finale_started = True

        if self.rank == "boss" and not self.awakened and self.enemy_hp*2 <= self.max_enemy_hp:
            self.awakened = True
            self.enemy_hp = max(1,self.enemy_hp)
            self.record("effect","Phase II · L’adversaire se déchaîne.")
        if self.enemy_hp < previous_hp:
            self.record("hit", f"Ennemi : −{previous_hp - self.enemy_hp} PV.")
        if self.action is Action.RAY:
            self.record("effect", "Rayon : −3 mana.")
        if self.enemy_hp == 0:
            self.record("effect", "Victoire.")
            self.phase = Phase.VICTORY
            self.message = "Ton adversaire tombe. Victoire."
            return

        self.enemy_roll = 20 if self.angel_finale_active else self.rng.randint(1, 20)
        if self.angel_finale_active:
            self.record("roll", "Jugement final : le D20 adverse est verrouillé sur 20.")
        self.wave = 0
        self.wave_count = 12 if self.enemy_roll == 20 else 1 + (self.enemy_roll - 1) // 3 + (self.enemy_roll >= 17)
        self.phase = Phase.ENEMY_ROLL
        if self.enemy_roll > 1 and self.enemy_roll < 20:
            self.wave_count += int(self.rank == "elite" or self.rank == "boss") + int(self.awakened)
        if self.action is not Action.ITEM:
            self.message = "L'adversaire invoque le destin."

    def begin_wave(self) -> None:
        if self.phase not in (Phase.ENEMY_ROLL, Phase.IMPACT):
            return
        if self.phase is Phase.ENEMY_ROLL:
            self.metrics.update(enemy20=int(self.enemy_roll==20))
            basic = ["pillars", "arrows", "beam", "orbs", "barriers", "blades", "spiral", "traps", "ricochet"]
            elite = ["cascade", "crossfire", "boomerang", "lances", "mirrors", "scythe", "pinball"]
            if self.angel_finale_active:
                self.wave_patterns = list(ANGEL_FINALE)
            elif self.enemy_roll == 20:
                self.wave_patterns = elite + self.rng.sample(basic, 2)
                self.wave_patterns.remove("pinball")
                self.rng.shuffle(self.wave_patterns)
                self.wave_patterns.append("pinball")
            else:
                self.wave_patterns = basic + (elite if self.enemy_roll >= 15 else ["lances"] if self.enemy_roll >= 7 else [])
                self.rng.shuffle(self.wave_patterns)
                if self.enemy_kind == FALLEN_ANGEL:
                    signatures = (("lances", "scythe", "pillars") if self.enemy_hp > self.max_enemy_hp * 2 // 3
                                  else ("mirrors", "spiral", "beam", "orbs"))
                    self.wave_patterns = list(dict.fromkeys([*signatures, *self.wave_patterns]))
                else:
                    signatures = [kind for kind in SIGNATURES.get(self.enemy_kind, ())
                                  if kind in self.wave_patterns]
                    self.rng.shuffle(signatures)
                    self.wave_patterns = list(dict.fromkeys([*signatures, *self.wave_patterns]))
            if self.awakened and 5 <= self.enemy_roll < 20:
                moves = list(FINISHERS[self.enemy_kind])
                self.rng.shuffle(moves)
                self.wave_patterns = list(dict.fromkeys(moves + self.wave_patterns))
            self.record("roll", f"D20 adverse : {self.enemy_roll}/20 · {self.wave_count} vague(s).")
        self.wave += 1
        self.wave_progress = 0.0
        self.last_motion_point = self.point
        self.moving = False
        self.steady_motion = 0.0
        self.projectile_hits.clear()
        self.projectiles.clear()
        self.ground_attacks.clear()
        self.ground_damage = 0
        self.dash_available = True
        x, y = self.position
        cells = tuple((cx, cy) for cy in range(GRID_SIZE) for cx in range(GRID_SIZE))
        blocked = {cell for _, effect in self.effects if effect.blocks for cell in effect.cells}
        neighbors = [cell for cell in cells if cell not in blocked
                     and abs(cell[0] - x) + abs(cell[1] - y) == 1]
        refuge = self.rng.choice(neighbors) if neighbors else self.position
        floor_slots = {i for i in range(1, self.wave_count + 1) if (i + self.pattern_offset) % 4 == 0}
        if self.enemy_roll == 20 and self.wave_count in floor_slots:
            floor_slots.remove(self.wave_count)
            floor_slots.add(self.wave_count - 1)
        floor_waves = sum(i < self.wave for i in floor_slots)
        pattern = (self.turn + self.wave + self.pattern_offset) % 4
        kind = ("chain", "zone", "spikes", "lightning")[
            (self.turn + floor_waves) % 4 if self.enemy_roll == 20 else pattern
        ]
        extra = []
        roll = self.enemy_roll
        if roll == 1:
            targets, kind, damage, delay = (self.position,), "chain", 2, 2.1
        elif self.wave not in floor_slots and (roll >= 5 or self.wave > 1):
            index = self.wave - 1 - floor_waves
            kind = self.wave_patterns[index % len(self.wave_patterns)]
            if kind in ("arrows", "orbs", "blades", "spiral", "ricochet", "crossfire", "boomerang", "lances", "mirrors", "pinball"):
                self.projectiles = self.ranged_pattern(kind, roll)
            else:
                self.ground_pattern(kind, roll, refuge)
            targets, damage, delay = (), 0, 2.48 - roll * .019
            if roll >= 15:
                delay -= min(.27, .10 + self.wave * .018)
            if kind in ("lances", "pinball"):
                delay = 4.24 if kind == "lances" else 4.35
        elif roll == 20:
            # One reachable refuge per wave, even with a rempart on the floor.
            targets = tuple(cell for cell in cells if cell != refuge)
            damage, delay = 5, max(1.32, 1.89 - self.wave * .043)
            if self.wave in (4, 8):
                wall = next((cell for cell in reversed(cells) if cell not in blocked
                             and cell != refuge and cell != self.position
                             and abs(cell[0] - x) + abs(cell[1] - y) > 1), None)
                if wall is not None:
                    self.effects.append((self.turn + 1, Effect("wall", (wall,), blocks=True)))
                    self.record("effect", "Un mur ennemi bloque une case.")
            # A tile refuge stays safe even when previous waves left traps behind.
            safe = (refuge[0] + .5, refuge[1] + .5)
            self.traps = [trap for trap in self.traps if not trap.covers(safe)]
            # Lingering flames cannot invalidate the only safe tile.
            self.effects = [(expires, effect) for expires, effect in self.effects
                            if not effect.damage or refuge not in effect.cells]
        else:
            damage, delay = 2 + roll // 6, 2.0 - roll * .022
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
        attack = {"arrows": "Volée de flèches", "orbs": "Orbes maudits", "blades": "Lames tournoyantes",
                  "chain": "Balayage de chaînes", "zone": "Déflagration", "spikes": "Pics", "lightning": "Foudre",
                  "pillars": "Colonnes de flammes", "beam": "Rayons funestes", "barriers": "Remparts mouvants",
                  "spiral": "Spirale d’orbes", "traps": "Pièges à pics", "ricochet": "Éclats à ricochet",
                  "cascade": "Pluie d’impacts", "crossfire": "Volées croisées",
                  "boomerang": "Orbes boomerangs", "lances": "Lances croisées",
                  "mirrors": "Galerie des miroirs", "pinball": "Balle ricochet",
                  "scythe": "Faux de flamme"}[kind]
        self.message = f"Vague {self.wave}/{self.wave_count} · {attack} · Espace : ruée"
        rules = sorted({shot.rule.value for shot in self.projectiles if shot.rule is not ContactRule.ALWAYS})
        if rules:
            self.message = f"Vague {self.wave}/{self.wave_count} · {attack} · {' / '.join(rules)}"
        self.record("effect", f"Vague {self.wave}/{self.wave_count} : {attack}.")

    def impact(self) -> None:
        if self.phase is not Phase.DODGE:
            return
        self.advance_projectiles(1)
        hazards = self.incoming + [effect for _, effect in self.effects]
        damage = max(
            max((effect.damage for effect in hazards if self.position in effect.cells), default=0),
            max((self.projectiles[i].damage for i in self.projectile_hits), default=0),
            self.ground_damage,
        )
        absorbed = min(damage, self.shield)
        self.shield -= absorbed
        damage -= absorbed
        lost = min(damage, self.hp)
        self.hp -= lost
        self.metrics.update(waves=1,dodged=int(not damage and not absorbed),blocked=absorbed)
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
        self.message = result
        self.effects.extend((self.turn + effect.turns, effect)
                            for effect in self.incoming if effect.turns > 1)
        newly_armed = [attack for attack in self.ground_attacks if attack.kind == "trap"]
        if newly_armed:
            self.traps.extend(replace(attack, expires=self.turn + 1) for attack in newly_armed)
            self.record("effect", f"{len(newly_armed)} piège(s) armé(s) jusqu’à la fin de la prochaine riposte.")
        self.phase = Phase.IMPACT

    def finish_enemy_turn(self) -> None:
        if self.phase is not Phase.IMPACT:
            return
        if self.hp and self.wave < self.wave_count:
            self.begin_wave()
            return
        self.angel_finale_active = False
        self.incoming.clear()
        self.projectiles.clear()
        self.ground_attacks.clear()
        if self.barriers:
            self.record("effect", "Les murs de la riposte s’effondrent.")
        self.barriers.clear()
        if any(trap.expires <= self.turn for trap in self.traps):
            self.record("effect", "Les anciens pièges à pics se rétractent.")
        self.traps = [trap for trap in self.traps if trap.expires > self.turn]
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
