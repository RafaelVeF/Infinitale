from itertools import groupby
from math import cos, pi, sin
import os
import sys
from pathlib import Path
from time import monotonic

from PIL import Image, ImageDraw, ImageFilter, ImageOps
import numpy as np
from rich.cells import cell_len
from rich.style import Style
from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.color import Color
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import RichLog, Static

from ai.llm_client import assess_combat_item
from ai.combat_portraits import load_enemy_portrait
from core.combat import Action, CryptDuel, Encounter, GRID_SIZE, GroundAttack, ItemImpact, Phase
from core.engine import to_gothic


WIDTH, HEIGHT = 360, 210
CAST_SECONDS = 0.55
ROLL_SPIN = 0.55
ROLL_SECONDS = 1.85
IVORY = "#e9e1d3"
TORCHES = ((93, 52, 1), (267, 52, 1), (20, 200, 1.4), (340, 200, 1.4))


# Braille maps two columns of four dots to one terminal cell.
BRAILLE_DOTS = np.array([[1, 8], [2, 16], [4, 32], [64, 128]], dtype=np.uint8)


def render_braille(image: Image.Image, width: int, height: int, portrait: tuple[Text, ...] = ()) -> Text:
    scaled = image.resize((width * 2, height * 4), Image.Resampling.BILINEAR)
    pixels = np.asarray(scaled).reshape(height, 4, width, 2, 3)
    visible = pixels.max(axis=-1) >= 70
    codes = (visible * BRAILLE_DOTS[:, None, :]).sum(axis=(1, 3))
    red, green, blue = (pixels[..., channel].astype(np.int16) for channel in range(3))
    warm = ((red - blue >= 68) & visible).any(axis=(1, 3))
    danger = ((red - green >= 85) & visible).any(axis=(1, 3))
    fog = ((blue - red >= 15) & visible).any(axis=(1, 3))
    peak = pixels.max(axis=(1, 3, 4))
    palette = np.select((danger, warm, fog, peak < 130, peak < 192), (3, 2, 1, 4, 5))
    colors = (IVORY, "#44465a", "#ffca81", "#ff616a", "#74647e", "#b3a0b7")

    text = Text(no_wrap=True, end="")
    for y, (row_codes, row_colors) in enumerate(zip(codes.tolist(), palette.tolist())):
        if y:
            text.append("\n")
        row = Text()
        for color, cells in groupby(zip(row_colors, row_codes), key=lambda cell: cell[0]):
            row.append("".join(chr(0x2800 + code) if code else " " for _, code in cells),
                       style=colors[color])
        if y < len(portrait):
            left = (width - len(portrait[y])) // 2
            text.append_text(row[:left])
            text.append_text(portrait[y])
            text.append_text(row[left + len(portrait[y]):])
        else:
            text.append_text(row)
    return text


def image_rows(sprite: Image.Image, width: int, height: int, *, gold: bool = False,
               opacity: float = 1.0) -> tuple[Text, ...]:
    """Draw independent top and bottom colors in each terminal cell."""
    pixels = ImageOps.contain(sprite.convert("RGBA"), (width, height * 2), Image.Resampling.LANCZOS)
    if gold:
        alpha = pixels.getchannel("A")
        gray = ImageOps.grayscale(pixels).filter(ImageFilter.UnsharpMask(radius=1, percent=135, threshold=2))
        gray = gray.point(lambda value: round(255 * (value / 255) ** 0.74))
        pixels = ImageOps.colorize(gray, "#000000", "#ffe29b", mid="#9a671b")
        pixels.putalpha(alpha.point(lambda value: round(value * opacity)))
    canvas = Image.new("RGBA", (width, height * 2), "#000000")
    canvas.alpha_composite(pixels, ((width - pixels.width) // 2, (height * 2 - pixels.height) // 2))
    rgb = np.asarray(canvas.convert("RGB"))
    return tuple(
        Text.assemble(*[
            ("▀", Style(color="#%02x%02x%02x" % tuple(top), bgcolor="#%02x%02x%02x" % tuple(bottom)))
            for top, bottom in zip(rgb[y], rgb[y + 1])
        ])
        for y in range(0, height * 2, 2)
    )


DIGITS = (
    ("111", "101", "101", "101", "111"), ("010", "110", "010", "010", "111"),
    ("111", "001", "111", "100", "111"), ("111", "001", "111", "001", "111"),
    ("101", "101", "111", "001", "001"), ("111", "100", "111", "001", "111"),
    ("111", "100", "111", "101", "111"), ("111", "001", "010", "010", "010"),
    ("111", "101", "111", "101", "111"), ("111", "101", "111", "001", "111"),
)


def die_panel(face: int, allied: bool, settled: bool, elapsed: float, columns: int) -> Text:
    caption = "Ton lancer" if allied else "Lancer adverse"
    status = "Vingt naturel !" if settled and face == 20 else "Résultat" if settled else ""
    canvas = Image.new("RGB", (78, 40))
    draw = ImageDraw.Draw(canvas)
    motion = 0 if settled else max(0, 1 - elapsed / ROLL_SPIN)
    angle = pi / 6 + motion * 2 * pi * 1.35
    center_x = 39 + 14 * motion * sin(elapsed * 12)
    center_y = 21 - 5 * motion * abs(sin(elapsed * 17))
    radius_x = 29 - 8 * motion * abs(cos(elapsed * 19))
    points = [(center_x + radius_x * cos(angle + i * pi / 3),
               center_y + 18 * sin(angle + i * pi / 3)) for i in range(6)]
    inner = [(center_x + radius_x * .59 * cos(angle + i * pi / 3),
              center_y + 11 * sin(angle + i * pi / 3)) for i in (0, 2, 4)]
    rim = "#ffda84" if settled else "#cf983f"
    draw.polygon(points, fill="#33230f", outline=rim, width=2)
    draw.polygon([points[0], points[1], points[2], inner[1], inner[0]], fill="#775020")
    draw.polygon([points[2], points[3], points[4], inner[2], inner[1]], fill="#49300f")
    draw.polygon(inner, fill="#201408", outline="#ac7830")
    for vertex, anchor in zip((0, 2, 4), inner):
        draw.line([points[vertex], anchor], fill=rim)
    digits = [DIGITS[int(digit)] for digit in str(face)]
    unit = 3
    x0 = round(center_x - (len(digits) * 4 - 1) * unit / 2)
    y0 = round(center_y - 7)
    for index, digit in enumerate(digits):
        for row, pattern in enumerate(digit):
            for column, bit in enumerate(pattern):
                if bit == "1":
                    x = x0 + (index * 4 + column) * unit
                    y = y0 + row * unit
                    draw.rectangle((x, y, x + unit - 1, y + unit - 1), fill="#fff1bc")
    width = max(1, min(columns, 64))
    height = max(1, round(width * 40 / 156))
    text = Text(caption + "\n", style="bold #f2e7d5", justify="center")
    for row in image_rows(canvas, width, height):
        text.append_text(row)
        text.append("\n")
    text.append(status, style="bold #ffda84")
    return text


def project(column: float, row: float) -> tuple[int, int]:
    depth = row / (5 - row)
    return round(180 + (column - 1.5) * (48 + 32 * depth)), round(52 + 90 * depth)


def draw_ground_attack(draw: ImageDraw.ImageDraw, attack: GroundAttack,
                       progress: float, *, armed: bool = False) -> None:
    if attack.kind == "scythe":
        reach, angle, spread = attack.sector(progress)
        angles = [angle - spread + 2 * spread * i / 12 for i in range(13)]
        outline = [project(max(0, min(3, attack.x + cos(a)*distance)),
                           max(0, min(3, attack.y + sin(a)*distance)))
                   for distance, arc in ((reach + attack.radius, angles),
                                         (max(0, reach - attack.radius), reversed(angles)))
                   for a in arc]
        draw.polygon(outline, fill=(215,68,33,160) if attack.active_at(progress) else None,
                     outline="#e84f5b", width=2)
        return
    active = armed or attack.starts <= progress <= attack.ends
    if progress > attack.ends and not armed:
        return
    x, y = attack.x, attack.y
    radius = attack.radius
    edge = "#ff8861" if active else "#bb6243"
    if attack.kind == "beam":
        points = ([(x - radius, 0), (x + radius, 0), (x + radius, 3), (x - radius, 3)]
                  if attack.vertical else
                  [(0, y - radius), (3, y - radius), (3, y + radius), (0, y + radius)])
        outline = [project(max(0, min(3, px)), max(0, min(3, py))) for px, py in points]
        if active:
            draw.polygon(outline, fill=(225, 75, 35, 205))
            axis = [project(x, 0), project(x, 3)] if attack.vertical else [project(0, y), project(3, y)]
            draw.line(axis, fill="#ffe5ae", width=4)
        draw.line(outline + outline[:1], fill=edge, width=2)
        return
    if attack.kind == "trap":
        outline = [project(x + dx * radius, y + dy * radius)
                   for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        draw.polygon(outline, fill=(96, 37, 27, 180) if active else None, outline=edge, width=2)
        for offset in (-.20, 0, .20):
            px, py = project(x + offset, y)
            draw.polygon([(px - 3, py + 2), (px, py - (11 if active else 4)), (px + 3, py + 2)],
                         fill="#ffc496" if active else edge)
        return
    outline = [project(x + cos(i * pi / 8) * radius, y + sin(i * pi / 8) * radius)
               for i in range(16)]
    draw.line(outline + outline[:1], fill=edge, width=2)
    if active:
        draw.polygon(outline, fill=(206, 61, 25, 150))
        px, py = project(x, y)
        spread = max(4, round(radius * 28))
        height = 13 + spread + int(4 * sin(progress * 46 + x))
        draw.polygon([(px - spread, py), (px - spread // 2, py - height // 2),
                      (px, py - height), (px + spread // 2, py - height // 2),
                      (px + spread, py)], fill="#fb714c", outline="#ffcb78")
        draw.line([(px, py - 1), (px + 1, py - height // 2)], fill="#fff1b1", width=3)


def tile_corners(column: int, row: int) -> list[tuple[int, int]]:
    return [
        project(column, row),
        project(column + 1, row),
        project(column + 1, row + 1),
        project(column, row + 1),
    ]


def draw_brazier(draw: ImageDraw.ImageDraw, x: int, y: int, scale: float) -> None:
    for left, top, right, bottom in (
        (-15, -3, 15, 0), (-11, -7, 11, -5), (-11, -29, 11, -27),
        (-14, -34, 14, -31), (-17, -39, 17, -36),
        (-8, -27, -5, -7), (-2, -27, 2, -7), (5, -27, 8, -7),
    ):
        draw.rectangle((x + left * scale, y + top * scale,
                        x + right * scale, y + bottom * scale), fill=IVORY)
    draw.polygon([(x - 13 * scale, y - 46 * scale),
                  (x + 13 * scale, y - 46 * scale),
                  (x + 8 * scale, y - 40 * scale),
                  (x - 8 * scale, y - 40 * scale)], fill=IVORY)


def build_floor() -> Image.Image:
    floor = Image.new("RGB", (WIDTH, HEIGHT), "#000000")
    draw = ImageDraw.Draw(floor)
    corners = [project(0, 0), project(3, 0), project(3, 3), project(0, 3)]
    draw.line(
        [(x + (-5 if x < 180 else 5), y + (-4 if y < 100 else 4))
         for x, y in corners + corners[:1]],
        fill=IVORY,
        width=2,
    )

    for row in range(GRID_SIZE):
        for column in range(GRID_SIZE):
            tile = tile_corners(column, row)
            draw.polygon(tile, fill="#080709", outline=IVORY, width=2)

            x, y = project(column + 0.5, row + 0.5)
            radius = (12, 16, 23)[row]
            draw.line([(x + dx * radius, y + dy * radius) for dx, dy in (
                (0, -1), (.27, -.27), (1, 0), (.27, .27), (0, 1),
                (-.27, .27), (-1, 0), (-.27, -.27), (0, -1),
            )], fill=IVORY, width=2)

            for px, py in tile:
                dx = 1 if px < x else -1
                dy = 1 if py < y else -1
                draw.polygon([
                    (px + dx * 5, py + dy * 4),
                    (px + dx * 15, py + dy * 4),
                    (px + dx * 9, py + dy * 6),
                    (px + dx * 6, py + dy * 12),
                ], fill=IVORY)

    for x, y, scale in TORCHES:
        draw_brazier(draw, x, y, scale)
    return floor


class ArenaScreen(ModalScreen[CryptDuel]):
    """Run the crypt encounter and render its current phase."""

    DEFAULT_CSS = """
    ArenaScreen {
        align: center middle;
        background: #000000;
    }

    ArenaScreen #combat-layout {
        width: 100%;
        max-width: 140;
        height: auto;
        max-height: 100%;
        overflow-y: auto;
    }

    ArenaScreen #combat-layout.wide {
        layout: horizontal;
        height: 100%;
        align: center middle;
    }

    ArenaScreen #combat-layout.wide #arena-panel {
        width: 1fr;
    }

    ArenaScreen #combat-journal {
        height: 6;
        border: round #806437;
        padding: 0 1;
    }

    ArenaScreen #combat-layout.wide #combat-journal {
        width: 31;
        height: 100%;
        max-height: 32;
        margin-left: 1;
    }

    ArenaScreen #combat-journal-heading {
        color: #dec69e;
        text-style: bold;
    }

    ArenaScreen #combat-history {
        height: 1fr;
        background: #000000;
    }

    ArenaScreen #arena-panel {
        width: 106;
        max-width: 100%;
        height: auto;
        max-height: 100%;
        overflow-y: auto;
        padding: 0;

        background: #000000;
    }

    ArenaScreen Static {
        text-align: center;
        width: 100%;
    }

    ArenaScreen #arena-title {
        color: #dec69e;
        text-style: bold;
    }

    ArenaScreen #arena-actions {
        border: none;
        link-style: none;
        link-style-hover: none;
        background: #000000;
        padding: 0 1;
    }

    ArenaScreen #arena-message {
        color: #dec69e;
    }

    ArenaScreen #arena-controls {
        color: #aa9cb8;
    }
    """

    BINDINGS = [
        Binding("up,z,w", "step(0,-1)", "Haut", show=False, priority=True),
        Binding("down,s", "step(0,1)", "Bas", show=False, priority=True),
        Binding("left,q,a", "step(-1,0)", "Gauche", show=False, priority=True),
        Binding("right,d", "step(1,0)", "Droite", show=False, priority=True),
        Binding("1", "pick(0)", "Attaque", show=False),
        Binding("2", "pick(1)", "Sort", show=False),
        Binding("3", "pick(2)", "Objet", show=False),
        Binding("4", "pick(3)", "Garde", show=False),
        Binding("tab", "next_action", "Action suivante", show=False, priority=True),
        Binding("enter", "confirm", "Valider", show=False),
        Binding("r", "retry", "Rejouer", show=False),
        Binding("space", "dash", "Ruée", show=False, priority=True),
        Binding("escape", "leave", "Retour", show=False, priority=True),
    ]

    def __init__(self, encounter: Encounter | None = None, duel: CryptDuel | None = None) -> None:
        super().__init__()
        self.duel = duel or CryptDuel()
        self.practice_inventory = list(self.duel.inventory)
        self.encounter = encounter or Encounter("Le geôlier des chaînes")
        self.practice = encounter is None
        self.intro_frame = 9 if self.practice else 0
        self.enemy_sprite = None
        self._portrait_cache = {}
        self.portrait_ready_at = 0.0
        self.frame = 0
        self._scene_tick = 0
        self._journal_cursor = 0
        self.floor = build_floor()
        self._geometry = (0, 0)
        self._die_display = None
        self.selection = 0
        self.cast_started = 0.0
        self.roll_started = 0.0
        self.wave_started = 0.0
        self.motion_until = 0.0
        self.motion_speed = 0.0
        self.wave_simulated_at = 0.0
        self.motion_direction = (0, -1)
        self.last_direction = (0, -1)
        self.item_menu = False
        self.item_selection = 0
        self.assessing_item = False

    def compose(self) -> ComposeResult:
        with Vertical(id="combat-layout"):
            with Vertical(id="arena-panel"):
                yield Static(to_gothic(self.encounter.name), id="arena-title", markup=False)
                yield Static(id="arena-hud")
                yield Static(id="arena-view")
                yield Static(id="arena-message")
                yield Static(id="arena-actions")
                yield Static("Flèches / ZQSD · Échap", id="arena-controls")
            with Vertical(id="combat-journal"):
                yield Static(to_gothic("Journal du combat"), id="combat-journal-heading")
                yield RichLog(id="combat-history", wrap=True, auto_scroll=True, min_width=1)

    def on_mount(self) -> None:
        if self.encounter.description:
            self.fetch_portrait()
        self.refresh_battle()
        self.set_interval(1 / 30, self.animate_scene)

    @work(exclusive=True, group="enemy_portrait")
    async def fetch_portrait(self) -> None:
        root = Path(__file__).resolve().parent.parent / "assets" / "combat"
        if getattr(sys, "frozen", False):
            root = Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Infinitale" / "combat"
        try:
            portrait = await load_enemy_portrait(root / "generated", self.encounter)
            self.enemy_sprite = portrait
            self.portrait_ready_at = monotonic()
            self._portrait_cache.clear()
        except (OSError, ValueError):
            return
        self.draw_arena()

    def on_resize(self) -> None:
        if self.is_mounted:
            self.refresh_battle()

    def action_leave(self) -> None:
        if self.item_menu and not self.assessing_item:
            self.item_menu = False
            self.refresh_battle()
            return
        self.dismiss(self.duel)

    def action_step(self, delta_column: int, delta_row: int) -> None:
        if self.item_menu and self.duel.inventory and not self.assessing_item:
            self.item_selection = (self.item_selection + delta_column + delta_row) % len(self.duel.inventory)
            self.refresh_battle()
            return
        if self.intro_frame < 9 or self.assessing_item:
            return
        direction = (delta_column, delta_row)
        if self.duel.phase is Phase.DODGE:
            now = monotonic()
            self.advance_wave_clock(now)
            self.last_direction = direction
            if self.motion_speed <= 10 or now >= self.motion_until:
                self.motion_direction = direction
                self.motion_speed = 7.2
                self.motion_until = now + .13
        else:
            previous_hp = self.duel.hp
            if self.duel.move(*direction):
                self.last_direction = direction
                if self.duel.hp != previous_hp:
                    self.refresh_battle()
                else:
                    self.draw_arena()

    def action_dash(self) -> None:
        if self.duel.phase is not Phase.DODGE or not self.duel.dash_available:
            return
        now = monotonic()
        self.advance_wave_clock(now)
        self.duel.dash_available = False
        self.motion_direction = self.last_direction
        self.motion_speed = 12.5
        self.motion_until = now + .13

    def reset_wave_clock(self) -> None:
        self.wave_started = self.wave_simulated_at = monotonic()
        self.motion_until = self.wave_started
        self.motion_speed = 0

    def advance_wave_clock(self, now: float | None = None) -> None:
        duration = self.duel.incoming[0].delay
        end = min(self.wave_started + duration, monotonic() if now is None else now)
        active_until = min(end, self.motion_until)
        while self.wave_simulated_at < active_until:
            tick = min(active_until, self.wave_simulated_at + 1 / 120)
            distance = (tick - self.wave_simulated_at) * self.motion_speed
            self.duel.move_free(*self.motion_direction, distance)
            self.duel.advance_projectiles((tick - self.wave_started) / duration,
                                          protected=self.motion_speed > 10)
            self.wave_simulated_at = tick
        if end > self.wave_simulated_at:
            self.duel.advance_projectiles((end - self.wave_started) / duration)
            self.wave_simulated_at = end

    def action_next_action(self) -> None:
        if self.item_menu:
            self.action_step(0, 1)
        elif self.duel.phase is Phase.PLAYER and not self.assessing_item:
            self.selection = (self.selection + 1) % len(Action)
            self.refresh_battle()

    def action_confirm(self) -> None:
        if self.item_menu:
            if not self.assessing_item and self.duel.inventory:
                self.use_item(self.item_selection)
            return
        self.action_pick(self.selection)

    def action_pick(self, index: int) -> None:
        if self.intro_frame < 9 or self.duel.phase is not Phase.PLAYER or self.assessing_item:
            return
        if self.item_menu:
            return
        self.selection = index
        action = tuple(Action)[index]
        if action is Action.ITEM:
            self.item_selection = 0
            self.item_menu = True
            self.refresh_battle()
            return
        self.start_action(action)

    def start_action(self, action: Action) -> None:
        if self.duel.choose(action):
            self.roll_started = monotonic()
            self.set_timer(ROLL_SECONDS, self.finish_player_roll)
        self.refresh_battle()

    @work(exclusive=True, group="combat_item")
    async def use_item(self, index: int) -> None:
        if self.assessing_item:
            return
        self.assessing_item = True
        self.duel.message = "Le maître du jeu évalue ton objet…"
        self.refresh_battle()
        try:
            payload = await assess_combat_item(self.duel.inventory[index], self.encounter.name,
                                               self.duel.hp, self.duel.max_hp)
        except (OSError, ValueError):
            payload = {}
        finally:
            self.assessing_item = False
        if (type(payload.get("damage")) is not int or type(payload.get("healing")) is not int
                or type(payload.get("consume")) is not bool):
            self.duel.message = "L’objet n’a pas pu être évalué. Tu gardes ton tour."
            self.refresh_battle()
            return
        self.duel.item_index = index
        self.duel.item_impact = ItemImpact.from_payload(payload)
        self.item_menu = False
        self.start_action(Action.ITEM)

    def finish_player_roll(self) -> None:
        self.duel.begin_cast()
        self.cast_started = monotonic()
        self.refresh_battle()
        self.set_timer(CAST_SECONDS, self.finish_cast)

    def finish_cast(self) -> None:
        self.duel.resolve_action()
        if self.duel.phase is Phase.ENEMY_ROLL:
            self.roll_started = monotonic()
            self.set_timer(ROLL_SECONDS, self.finish_enemy_roll)
        self.refresh_battle()

    def finish_enemy_roll(self) -> None:
        self.duel.begin_wave()
        self.reset_wave_clock()
        self.refresh_battle()
        self.set_timer(self.duel.incoming[0].delay, self.resolve_attack)

    def action_retry(self) -> None:
        if self.practice and self.duel.phase in (Phase.VICTORY, Phase.DEFEAT):
            self.duel = CryptDuel(inventory=list(self.practice_inventory))
            self.query_one("#combat-history", RichLog).clear()
            self._journal_cursor = 0
            self.refresh_battle()

    def resolve_attack(self) -> None:
        self.advance_wave_clock(self.wave_started + self.duel.incoming[0].delay)
        self.duel.impact()
        self.refresh_battle()
        self.set_timer(0.43, self.finish_attack)

    def finish_attack(self) -> None:
        self.duel.finish_enemy_turn()
        if self.duel.phase is Phase.DODGE:
            self.reset_wave_clock()
        self.refresh_battle()
        if self.duel.phase is Phase.DODGE:
            self.set_timer(self.duel.incoming[0].delay, self.resolve_attack)

    def refresh_battle(self) -> None:
        self.query_one("#combat-layout").set_class(self.size.width >= 100, "wide")
        duel = self.duel
        journal = self.query_one("#combat-history", RichLog)
        colors = {"roll": "#ffda84", "hit": "#f2cd88", "hurt": "#ff8290",
                  "item": "#9cc9bb", "effect": "#c4b8cb"}
        for turn, kind, message in duel.history[self._journal_cursor:]:
            entry = Text(f"T{turn}  ", style="#97828e")
            entry.append(message, style=colors[kind])
            journal.write(entry)
        self._journal_cursor = len(duel.history)
        hud = Text(f"TOUR {duel.turn}  ", style="bold #dec69e")
        compact = self.query_one("#arena-panel").size.width < 68
        for label, value, maximum, color in (
            ("VIE", duel.hp, duel.max_hp, "#ff6d86"),
            ("MANA", duel.mana, duel.max_mana, "#86aaff"),
            ("ENNEMI", duel.enemy_hp, duel.max_enemy_hp, "#efae58"),
        ):
            width = 8 if compact else 12
            filled = min(width, round(width * value / max(1, maximum)))
            hud.append(f"  {label} ", style=f"bold {color}")
            hud.append("━" * filled, style=f"bold {color}")
            hud.append("━" * (width - filled), style="#504455")
            hud.append(f" {value}/{maximum}  ", style="bold #f2e7db")
        self.query_one("#arena-hud", Static).update(hud)
        self.query_one("#arena-message", Static).update(Text(duel.message))
        menu = Text(justify="center")
        controls = "Flèches / ZQSD · Échap"
        if self.item_menu:
            menu.append("INVENTAIRE", style="bold #e7c89b")
            if duel.inventory:
                first = max(0, self.item_selection - 1)
                for index in range(first, min(first + 3, len(duel.inventory))):
                    active = index == self.item_selection
                    menu.append(f"\n{'›' if active else ' '} {duel.inventory[index][:48]}",
                                style="bold black on #ffca81" if active else IVORY)
            else:
                menu.append("\nTon sac est vide.", style=IVORY)
            controls = "Flèches choisir · Entrée utiliser · Échap revenir"
        elif duel.phase is Phase.PLAYER:
            menu.append(to_gothic("Choisis ta prochaine action") + "\n", style="bold #e3dcd4")
            labels = ("Attaquer", "Magie", "Objets", "Garde")
            columns = 2 if self.query_one("#arena-panel").size.width < 76 else 4
            for first in range(0, len(labels), columns):
                row = labels[first:first + columns]
                for line in range(3):
                    if first or line:
                        menu.append("\n")
                    for offset, label in enumerate(row):
                        if offset:
                            menu.append(" ")
                        index = first + offset
                        active = index == self.selection
                        if line == 0:
                            card = "╔══════════════╗" if active else "┌──────────────┐"
                        elif line == 2:
                            card = "╚══════════════╝" if active else "└──────────────┘"
                        else:
                            title = f"{index + 1} {to_gothic(label)}"
                            padding = 14 - cell_len(title)
                            edge = "║" if active else "│"
                            card = edge + " " * (padding // 2) + title + " " * (padding - padding // 2) + edge
                        style = Style.parse("bold #f4ede3" if active else "#aaa3a6")
                        menu.append(card, style + Style(underline=False, meta={"@click": f"screen.pick({index})"}))
            descriptions = ("Frappe à la lame", "Rayon · 3 mana",
                            f"Inventaire · {len(duel.inventory)} objet(s)", "Bouclier et rempart")
            menu.append(f"\n{descriptions[self.selection]}", style="#baa9c2")
            controls = "Tab choisir · Entrée valider · Flèches bouger · Échap"
        elif duel.phase in (Phase.VICTORY, Phase.DEFEAT):
            controls = "R Rejouer · Échap" if self.practice else "Échap · Reprendre le récit"
        menu_widget = self.query_one("#arena-actions", Static)
        menu_widget.display = bool(menu)
        menu_widget.update(menu)
        self.query_one("#arena-controls", Static).update(controls)
        self.draw_arena()

    def animate_scene(self) -> None:
        if self.duel.phase is Phase.DODGE:
            self.advance_wave_clock()
            self.draw_arena()
            return
        if self.duel.phase in (Phase.PLAYER_ROLL, Phase.ENEMY_ROLL):
            self.draw_arena()
            return
        self._scene_tick += 1
        if self._scene_tick % 4:
            return
        self.frame += 1
        if self.intro_frame < 9:
            self.intro_frame += 1
        self.draw_arena()

    def draw_arena(self) -> None:
        view = self.query_one("#arena-view", Static)
        if view.size.width < 1:
            return

        if self.intro_frame < 4:
            flash = ("#514852", "#161216", "#3b323d", "#000000")[self.intro_frame]
            self.styles.background = Color.parse(flash)
            view.update("")
            self._geometry = (0, 0)
            return
        self.styles.background = Color.parse("#000000")
        rolling = self.duel.phase in (Phase.PLAYER_ROLL, Phase.ENEMY_ROLL)
        if rolling:
            allied = self.duel.phase is Phase.PLAYER_ROLL
            elapsed = monotonic() - self.roll_started
            settled = elapsed >= ROLL_SPIN
            result = self.duel.player_roll if allied else self.duel.enemy_roll
            face = result if settled else (int(elapsed * 24) * 7 + 4) % 20 + 1
            geometry = ("die",)
            changed = geometry != self._geometry
            self._geometry = geometry
            columns = min(view.size.width, max(24, (self.size.height - 7) * 3))
            display = (face, allied, settled, columns, 0 if settled else int(elapsed * 20))
            if changed or display != self._die_display:
                resize = self._die_display is None or self._die_display[3] != columns
                self._die_display = display
                view.update(die_panel(face, allied, settled, elapsed, columns), layout=changed or resize)
            return

        image = self.floor.copy()
        draw = ImageDraw.Draw(image, "RGBA")
        for side in (-1, 1):
            for band in range(3):
                points = []
                for distance in range(0, 27, 3):
                    x = distance if side == 1 else WIDTH - 1 - distance
                    y = 93 + band * 12 + sin(distance / 8 + self.frame / 9 + band) * 4
                    points.append((x, y))
                draw.line(points, fill=(63, 66, 88, 235), width=2)

        effects = self.duel.incoming + [effect for _, effect in self.duel.effects]
        for effect in effects:
            for column, row in effect.cells:
                corners = tile_corners(column, row)
                x, y = project(column + 0.5, row + 0.5)
                if effect.blocks:
                    draw.rectangle((x - 13, y - 11, x + 13, y + 3),
                                   fill="#44465a", outline="#aaa6ba", width=2)
                    draw.line((x - 12, y - 5, x + 12, y - 5), fill=IVORY)
                    continue
                if self.duel.phase is Phase.IMPACT:
                    draw.polygon(corners, fill=(137, 24, 34, 160))
                draw.line(corners + corners[:1], fill="#e84f5b", width=4)
                if effect.kind == "flame":
                    draw.polygon([(x - 8, y + 5), (x - 10, y - 3), (x - 4, y - 9),
                                  (x - 1, y - 4), (x + 3, y - 15), (x + 9, y - 3),
                                  (x + 7, y + 5)], fill="#fb995c")
                elif effect.kind == "lightning":
                    draw.line([(x + 4, y - 13), (x - 4, y - 2), (x + 4, y - 3),
                               (x - 3, y + 9)], fill=IVORY, width=3)
                elif effect.kind == "spikes":
                    for offset in (-7, 0, 7):
                        draw.polygon([(x + offset - 3, y + 6), (x + offset, y - 10),
                                      (x + offset + 3, y + 6)], fill="#e84f5b")
                else:
                    draw.line([(x - 6, y - 6), (x + 6, y + 6)], fill="#e84f5b", width=3)
                    draw.line([(x - 6, y + 6), (x + 6, y - 6)], fill="#e84f5b", width=3)

        for trap in self.duel.traps:
            draw_ground_attack(draw, trap, self.duel.wave_progress, armed=True)
        for attack in self.duel.ground_attacks:
            if self.duel.phase is not Phase.IMPACT or attack.kind != "trap":
                draw_ground_attack(draw, attack, self.duel.wave_progress)
        for wall in self.duel.barriers:
            footprint = [project(px, py) for px, py in (
                (wall.left, wall.top), (wall.right, wall.top),
                (wall.right, wall.bottom), (wall.left, wall.bottom),
            )]
            crest = [(px, py - 14) for px, py in footprint]
            draw.polygon(footprint, fill="#352a25", outline="#cfaa7b")
            draw.polygon([footprint[3], footprint[2], crest[2], crest[3]],
                         fill="#63564f", outline="#d1af88", width=2)
            draw.polygon([footprint[1], footprint[2], crest[2], crest[1]],
                         fill="#473f3c", outline="#a48b72")
            draw.polygon(crest, fill="#807069", outline="#e5c597", width=2)

        for shot in self.duel.projectiles:
            progress = self.duel.wave_progress
            if progress > shot.launch + shot.duration:
                continue
            if progress < shot.launch:
                sx, sy = shot.start
                px, py = project(min(2.94, max(.06, sx)), min(2.94, max(.06, sy)))
                draw.ellipse((px - 4, py - 4, px + 4, py + 4), outline="#ed9364", width=2)
                continue
            sx, sy = shot.point(progress)
            if not (0 <= sx <= 3 and 0 <= sy <= 3):
                continue
            px, py = project(sx, sy)
            tail = project(*shot.point(max(shot.launch, progress - .072)))
            if shot.kind == "arrows":
                draw.line([tail, (px, py)], fill="#fbad6d", width=3)
                draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill=IVORY)
            elif shot.kind == "ricochet":
                draw.line([tail, (px, py)], fill="#fbad6d", width=4)
                draw.polygon([(px, py - 5), (px + 5, py), (px, py + 5), (px - 5, py)],
                             fill="#fff1bc", outline="#e6774b")
            elif shot.kind == "spiral":
                draw.line([tail, (px, py)], fill="#ca6947", width=3)
                draw.ellipse((px - 4, py - 4, px + 4, py + 4), fill="#ffb766", outline="#fff1c1")
            elif shot.kind == "orbs":
                draw.ellipse((px - 7, py - 6, px + 7, py + 6), outline="#eb676d", width=3)
                draw.ellipse((px - 3, py - 3, px + 3, py + 3), fill="#ffbf90")
            else:
                draw.line([tail, (px, py)], fill="#ce5a62", width=4)
                draw.arc((px - 10, py - 7, px + 10, py + 7), 15, 310, fill=IVORY, width=3)

        column, row = self.duel.position
        x, y = project(*self.duel.point)
        if self.duel.phase in (Phase.DODGE, Phase.IMPACT):
            dashing = self.duel.phase is Phase.DODGE and self.motion_speed > 10 and monotonic() < self.motion_until
            rim = "#fff6d5" if dashing else "#ff6767" if self.duel.projectile_hits or self.duel.ground_damage else "#ffcf88"
            if dashing:
                dx, dy = self.motion_direction
                trail = project(max(0, min(3, self.duel.point[0] - dx * .28)),
                                max(0, min(3, self.duel.point[1] - dy * .28)))
                draw.line([trail, (x, y)], fill="#ffcf88", width=4)
            draw.polygon([(x, y - 10), (x + 9, y - 4), (x, y + 3), (x - 9, y - 4)],
                         fill="#382413", outline=rim, width=3)
            draw.point((x, y - 4), fill=IVORY)
        else:
            draw.line(tile_corners(column, row) + [project(column, row)], fill="#dfad66", width=3)
            draw.ellipse((x - 10, y - 4, x + 10, y + 4), fill="#17100a", outline="#eab673", width=2)
            draw.polygon([(x - 8, y), (x - 4, y - 13), (x + 4, y - 13), (x + 8, y)],
                         fill="#211915", outline="#ffcf88", width=2)
            draw.ellipse((x - 4, y - 19, x + 4, y - 11), fill="#ffcf88")

        if self.duel.phase is Phase.CAST:
            progress = min(1.0, (monotonic() - self.cast_started) / CAST_SECONDS)
            if self.duel.action is Action.STRIKE:
                draw.line((156, 45, 156 + 48 * progress, 45 - 28 * progress),
                          fill="#f3ede4", width=5)
            elif self.duel.action is Action.RAY:
                draw.line((x, y - 11, x + (180 - x) * progress,
                           y - 11 + (38 - y) * progress), fill="#ffca81", width=5)
            else:
                radius = 8 + 14 * progress
                draw.ellipse((x - radius, y - 12 - radius, x + radius, y - 12 + radius),
                             outline="#ffca81", width=3)

        for index, (x, y, scale) in enumerate(TORCHES[:max(0, self.intro_frame - 4)]):
            sway = 3 * sin(self.frame * 0.45 + index)
            base = y - 46 * scale
            silhouette = [
                (-8, 0), (-13, -7), (-10, -20), (-6, -12),
                (-4, -19), (-6, -25), (sway, -35), (sway + 2, -23),
                (6, -17), (9, -23), (13, -12), (11, -5), (7, 0),
            ]
            draw.polygon([(x + dx * scale, base + dy * scale) for dx, dy in silhouette],
                         fill=IVORY)
            draw.polygon([(x - 3 * scale, base), (x - 6 * scale, base - 5 * scale),
                          (x + sway * scale, base - 16 * scale),
                          (x + 5 * scale, base - 6 * scale), (x + 3 * scale, base)],
                         fill="#564137")

        if self.intro_frame < 8:
            limit = (self.intro_frame - 4) * HEIGHT // 3
            draw.rectangle((0, limit, WIDTH, HEIGHT), fill="#000000")

        menu_room = 13 if self.item_menu else 16 if view.size.width < 76 else 12
        journal_room = 6 if self.size.width < 100 and self.size.height >= 23 else 0
        available_height = max(1, self.size.height - menu_room - journal_room)
        width = min(view.size.width, 106, max(1, available_height * WIDTH * 2 // HEIGHT))
        height = max(1, round(HEIGHT * width / (WIDTH * 2)))
        geometry = (width, height)
        changed = geometry != self._geometry
        self._geometry = geometry
        portrait = ()
        if self.enemy_sprite is not None and self.intro_frame >= 8 and self.duel.enemy_hp and height >= 5:
            size = (max(2, round(width * .32)), max(1, height * 51 // HEIGHT))
            fade = max(0, min(8, int((monotonic() - self.portrait_ready_at) * 8)))
            key = (*size, fade)
            if fade:
                if key not in self._portrait_cache:
                    self._portrait_cache = {key: image_rows(self.enemy_sprite, *size, gold=True, opacity=fade / 8)}
                portrait = self._portrait_cache[key]
        view.update(render_braille(image, width, height, portrait), layout=changed)
