import asyncio
from dataclasses import dataclass
from math import atan2, cos, degrees, pi, sin
from pathlib import Path
import os
import sys
from time import perf_counter

import pygame as pg

from ai.combat_portraits import load_combat_sprite
from ai.llm_client import assess_combat_item
from core.combat import FALLEN_ANGEL, Action, ContactRule, CryptDuel, Encounter, GroundAttack, ItemImpact, Phase

from core.encounters import TRACKS, THEMES, RANKS
from ui.apparition import Apparition
from ui.encounter_scene import dress, interlude
from ui.sanctuary import Sanctuary, cathedral, frame as filigree, gem, shine, action_icon
from ui.combat_sprites import CombatSprites

SIZE = (1060, 680)
STEP = 1 / 120
GOLD = (238, 195, 119)
INK = (11, 9, 14)
IVORY = (248, 231, 205)
DIM = (152, 133, 129)
RED = (255, 104, 100)
RULE_COLORS = {ContactRule.ALWAYS: RED, ContactRule.MOVING: (255, 227, 155),
               ContactRule.STILL: (222, 106, 230)}
RULE_MARKS = {ContactRule.ALWAYS: "!", ContactRule.MOVING: "II", ContactRule.STILL: ">>"}
ACTIONS = ("Attaquer", "Magie", "Objets", "Garde")
ROLL_PHASES = (Phase.PLAYER_ROLL, Phase.ENEMY_ROLL)


@dataclass(frozen=True)
class TurnEffect:
    icon: str
    name: str
    hint: str
    background: tuple[int, int, int]
    accent: tuple[int, int, int]


REVERSED = TurnEffect("⇄", "COMMANDES INVERSÉES", "Les deux axes sont inversés.",
                      (34, 16, 29), (255, 139, 192))
HASTE = TurnEffect("»", "SURVITESSE", "Tes déplacements sont 22 % plus rapides.",
                   (29, 26, 13), (248, 216, 107))
DIM_LIGHT = TurnEffect("◉", "PÉNOMBRE", "Les bords s’assombrissent, les dangers restent visibles.",
                       (20, 17, 35), (202, 180, 246))
MODIFIERS = (REVERSED, HASTE, DIM_LIGHT)


def project(x: float, y: float) -> tuple[float, float]:
    depth = y / (5 - y)
    return 371 + (x - 1.5) * (112 + 38 * depth), 252 + 162 * depth


def polygon(surface: pg.Surface, points, color, width: int = 0) -> None:
    pg.draw.polygon(surface, color, [project(x, y) for x, y in points], width)


def tile(x: int, y: int) -> list[tuple[int, int]]:
    return [(x,y), (x+1,y), (x+1,y+1), (x,y+1)]


class GraphicalDuel:
    """Fixed-step battle controller and SDL renderer. Rules remain in CryptDuel."""

    def __init__(self, duel: CryptDuel, encounter: Encounter | None) -> None:
        self.duel = duel
        self.practice = encounter is None
        self.encounter = encounter or Encounter("Le geôlier des chaînes")
        self.staged = encounter is not None and duel.enemy_kind != FALLEN_ANGEL
        self.cue_time = 0.
        self.cue_length = (3.4 if duel.rank == "boss" else 1.8 if duel.rank == "elite" else 1.1) if self.staged else 0.
        self.phase_shown = False
        self.elapsed = 0.0
        self.age = 0.0
        self.mode = "actions"
        self.selected = 0
        self.direction = (0, -1)
        self.dash_until = 0.0
        self.notice = ""
        self.item_task = None
        self.portrait = None
        self.portrait_task = None
        self.modifier = None
        self.initial_inventory = list(duel.inventory)
        self.canvas = pg.Surface(SIZE)
        self.glow = pg.Surface(SIZE, pg.SRCALPHA)
        self.title = pg.font.SysFont(("Cascadia Mono", "Consolas", "monospace"), 30, bold=True)
        self.font = pg.font.SysFont(("Cascadia Mono", "Consolas", "monospace"), 18)
        self.small = pg.font.SysFont(("Cascadia Mono", "Consolas", "monospace"), 14)
        self.die_font = pg.font.SysFont("georgia", 54, bold=True)
        self.cards = [pg.Rect(30 + i * 172, 593, 161, 52) for i in range(4)]
        self.leave = pg.Rect(878, 625, 154, 30)
        self.scene = Sanctuary()
        self.display_font = pg.font.SysFont(("Georgia", "Cambria", "serif"), 22, bold=True)
        self.heading = pg.font.SysFont(("Georgia", "Cambria", "serif"), 26, bold=True)
        self.floor = self.make_floor()
        self.effect_floors = {effect: self.make_floor(effect) for effect in MODIFIERS}
        self.scanlines = pg.Surface(SIZE, pg.SRCALPHA)
        for y in range(0, SIZE[1], 4):
            pg.draw.line(self.scanlines, (0, 0, 0, 19), (0, y), (SIZE[0], y))
        self.shadow = pg.Surface((705, 451), pg.SRCALPHA)
        self.attack_paths = ()
        self.sprites = CombatSprites()
        self.impact_damage = 0
        self.last_hp = duel.enemy_hp
        self.hit_at = -1.
        self.damage = 0

    def make_floor(self, effect: TurnEffect | None = None) -> pg.Surface:
        frame = pg.Surface(SIZE)
        frame.fill(INK)
        background = effect.background if effect else (6, 6, 8)
        border = effect.accent if effect else (126, 91, 56)
        pg.draw.rect(frame, background, (20, 92, 705, 451))
        cathedral(frame, self.duel.enemy_kind == FALLEN_ANGEL)
        if self.staged:
            dress(frame, self.encounter.profile.theme, self.duel.awakened)
        filigree(frame, (20,92,705,451), border)
        filigree(frame, (20,16,705,66))
        filigree(frame, (20,585,705,73))
        for y in range(3):
            for x in range(3):
                tone = (x+y)%2 * 7
                fill = tuple(min(255, v+tone+5) for v in background)
                polygon(frame, tile(x,y), fill)
                polygon(frame, tile(x,y), border, 1)
                inset = [(x+.04,y+.05),(x+.96,y+.05),(x+.96,y+.95),(x+.04,y+.95)]
                polygon(frame, inset, (64,48,45), 1)
                for u,v in ((0,0),(1,0),(1,1),(0,1)):
                    a,b = 1-2*u,1-2*v
                    polygon(frame, [(x+u+.06*a,y+v+.08*b),(x+u+.16*a,y+v+.08*b),
                                    (x+u+.06*a,y+v+.2*b)], (129,93,59))
                cx, cy = x+.5, y+.5
                points = [(cx,cy-.29),(cx+.07,cy-.08),(cx+.28,cy),(cx+.07,cy+.08),
                          (cx,cy+.29),(cx-.07,cy+.08),(cx-.28,cy),(cx-.07,cy-.08)]
                polygon(frame, points, (93, 65, 50), 1)
        polygon(frame, [(0,0),(3,0),(3,3),(0,3)], border, 2)
        return frame

    def phase_changed(self) -> None:
        self.elapsed = 0.0
        self.dash_until = 0.0
        duel = self.duel
        if duel.awakened and not self.phase_shown:
            self.phase_shown = True
            self.cue_time, self.cue_length = 0., 2.8
            self.floor = self.make_floor()
            self.effect_floors = {effect: self.make_floor(effect) for effect in MODIFIERS}
        if duel.enemy_hp < self.last_hp:
            self.hit_at = self.age
            self.damage = self.last_hp - duel.enemy_hp
        self.last_hp = duel.enemy_hp
        if duel.phase is Phase.ENEMY_ROLL:
            has_effect = duel.turn % 3 == 2 or duel.enemy_roll == 20
            self.modifier = MODIFIERS[(duel.turn + duel.turn // 3 + duel.pattern_offset) % len(MODIFIERS)] if has_effect else None
            if self.modifier:
                duel.record("effect", f"Effet annoncé : {self.modifier.name.lower()}.")
        elif duel.phase is Phase.DODGE:
            self.direction = (0, 1) if self.modifier is REVERSED else (0, -1)
            paths = []
            for shot in duel.projectiles:
                if shot.kind not in ("spiral", "crossfire", "boomerang", "mirrors", "pinball"):
                    continue
                points = shot.path or [shot.point(shot.launch + shot.duration * i / 30) for i in range(31)]
                paths.append((shot.rule, tuple(project(x, y) for x, y in points
                                              if 0 <= x <= 3 and 0 <= y <= 3)))
            self.attack_paths = tuple(paths)
        elif duel.phase in (Phase.PLAYER, Phase.VICTORY, Phase.DEFEAT):
            self.modifier = None

    def choose(self, index: int) -> None:
        if self.duel.phase is not Phase.PLAYER or self.item_task:
            return
        self.selected = index
        action = tuple(Action)[index]
        if action is Action.ITEM:
            self.mode = "items"
            self.selected = 0
        elif self.duel.choose(action):
            self.phase_changed()

    def use_item(self, index: int) -> None:
        if self.item_task or not 0 <= index < len(self.duel.inventory):
            return
        self.duel.item_index = index
        self.notice = "Le maître du jeu évalue ton objet…"
        self.item_task = asyncio.create_task(assess_combat_item(
            self.duel.inventory[index], self.encounter.name, self.duel.hp, self.duel.max_hp
        ))

    def receive_item(self) -> None:
        task = self.item_task
        if task is None or not task.done():
            return
        self.item_task = None
        try:
            result = task.result()
        except (OSError, ValueError):
            result = {}
        if (type(result.get("damage")) is not int or type(result.get("healing")) is not int
                or type(result.get("consume")) is not bool):
            self.notice = "Objet non évalué. Ton tour est conservé."
            return
        self.notice = ""
        self.mode = "actions"
        self.selected = 0
        self.duel.item_impact = ItemImpact.from_payload(result)
        if self.duel.choose(Action.ITEM):
            self.phase_changed()

    def inventory_rows(self):
        start = min(max(0, self.selected - 3), max(0, len(self.duel.inventory) - 7))
        return [(index, pg.Rect(182, 183 + row * 42, 368, 38))
                for row, index in enumerate(range(start, min(start + 7, len(self.duel.inventory))))]

    def handle(self, event, hit) -> bool:
        if event.type == pg.QUIT:
            return False
        if self.cue_time < self.cue_length:
            if event.type == pg.KEYDOWN:
                if event.key == pg.K_ESCAPE:
                    return False
                if event.key in (pg.K_RETURN,pg.K_KP_ENTER,pg.K_SPACE):
                    self.cue_time = self.cue_length
            return True
        if event.type == pg.KEYDOWN:
            key = event.key
            if key == pg.K_ESCAPE:
                if self.mode == "items" and self.item_task is None:
                    self.mode, self.selected, self.notice = "actions", 2, ""
                else:
                    return False
            if key == pg.K_r and self.practice and self.duel.phase in (Phase.VICTORY, Phase.DEFEAT):
                self.duel = CryptDuel(inventory=list(self.initial_inventory))
                self.mode, self.selected = "actions", 0
                self.phase_changed()
            elif self.duel.phase is Phase.DODGE and key == pg.K_SPACE and self.duel.dash_available:
                self.duel.dash_available = False
                self.dash_until = self.elapsed + .15
            elif self.duel.phase is Phase.PLAYER and self.item_task is None:
                if self.mode == "items":
                    if key in (pg.K_UP, pg.K_DOWN) and self.duel.inventory:
                        self.selected = (self.selected + (1 if key == pg.K_DOWN else -1)) % len(self.duel.inventory)
                    elif key in (pg.K_RETURN, pg.K_KP_ENTER):
                        self.use_item(self.selected)
                elif pg.K_1 <= key <= pg.K_4:
                    self.choose(key - pg.K_1)
                elif key in (pg.K_TAB, pg.K_LEFT, pg.K_RIGHT):
                    self.selected = (self.selected + (-1 if key == pg.K_LEFT else 1)) % 4
                elif key in (pg.K_RETURN, pg.K_KP_ENTER):
                    self.choose(self.selected)
        if event.type == pg.MOUSEBUTTONDOWN and event.button == 1:
            if self.leave.collidepoint(hit):
                return False
            if self.mode == "items":
                for index, rect in self.inventory_rows():
                    if rect.collidepoint(hit):
                        self.use_item(index)
                        break
            else:
                for index, rect in enumerate(self.cards):
                    if rect.collidepoint(hit):
                        self.choose(index)
                        break
        return True

    def step(self, dx: int, dy: int) -> None:
        self.age += STEP
        if self.cue_time < self.cue_length:
            self.cue_time += STEP
            return
        self.elapsed += STEP
        duel = self.duel
        phase = duel.phase
        if phase is Phase.PLAYER_ROLL and self.elapsed >= 1.55:
            duel.begin_cast()
        elif phase is Phase.CAST and self.elapsed >= .42:
            duel.resolve_action()
        elif phase is Phase.ENEMY_ROLL and self.elapsed >= 1.55:
            duel.begin_wave()
        elif phase is Phase.DODGE:
            if self.modifier is REVERSED:
                dx, dy = -dx, -dy
            if dx or dy:
                self.direction = (dx, dy)
            dash = self.elapsed < self.dash_until
            vector = self.direction if dash else (dx, dy)
            speed = 5.67 if self.modifier is HASTE else 4.65
            duel.move_vector(*vector, (11 if dash else speed) * STEP)
            duration = duel.incoming[0].delay
            duel.advance_projectiles(self.elapsed / duration, protected=dash)
            if self.elapsed >= duration:
                before = duel.hp
                duel.impact()
                self.impact_damage = before - duel.hp
        elif phase is Phase.IMPACT and self.elapsed >= .4:
            duel.finish_enemy_turn()
        if duel.phase is not phase or (phase is Phase.IMPACT and self.elapsed >= .4):
            self.phase_changed()

    def text(self, message, x, y, color=IVORY, font=None, *, center=False):
        font = font or self.font
        rendered = font.render(str(message), True, color)
        if center and x in (371,530) and rendered.get_width() > 667:
            rendered = pg.transform.smoothscale(rendered, (667, rendered.get_height()))
        self.canvas.blit(rendered, rendered.get_rect(midtop=(x, y)) if center else (x, y))

    def bar(self, label, value, maximum, x, color):
        self.text(label,x,28,color,self.font)
        self.text(f"{value}/{maximum}",x+151,30,IVORY,self.small,center=True)
        pg.draw.rect(self.canvas,(74,54,50),(x-2,54,198,13),1)
        pg.draw.rect(self.canvas,(43,30,39),(x,56,194,9))
        filled = round(194 * max(0, min(value, maximum)) / max(1, maximum))
        if filled:
            pg.draw.rect(self.canvas,color,(x,56,filled,9))
            pg.draw.line(self.canvas,IVORY,(x,56),(x+filled-1,56))
        for i in range(1,10):
            pg.draw.line(self.canvas,INK,(x+i*19.4,57),(x+i*19.4,64))
        gem(self.canvas,x+194,60,5,color)

    def hazard(self, attack: GroundAttack, progress: float, armed=False):
        active = armed or attack.active_at(progress)
        if not armed and progress > attack.ends:
            return
        x,y,r = attack.x, attack.y, attack.radius
        edge = RULE_COLORS[attack.rule] if active else (215, 136, 73)
        if attack.kind == "scythe":
            reach, angle, spread = attack.sector(progress)
            steps = [angle - spread + 2 * spread * i / 12 for i in range(13)]
            arc = [(x + cos(a) * distance, y + sin(a) * distance)
                   for distance, angles in ((reach+r, steps), (max(0, reach-r), reversed(steps)))
                   for a in angles]
            shape = [(max(0, min(3, px)), max(0, min(3, py))) for px, py in arc]
            color = RED if active else (158, 109, 94)
            polygon(self.glow, shape, (*color, 165 if active else 36))
            polygon(self.glow, shape, (*color, 225), 2)
            return
        if attack.kind == "beam":
            shape = ([(max(0,x-r),0),(min(3,x+r),0),(min(3,x+r),3),(max(0,x-r),3)]
                     if attack.vertical else [(0,max(0,y-r)),(3,max(0,y-r)),(3,min(3,y+r)),(0,min(3,y+r))])
        elif attack.kind == "trap":
            shape = [(x-r,y-r),(x+r,y-r),(x+r,y+r),(x-r,y+r)]
        else:
            shape = [(max(0,min(3,x + cos(i*pi/12)*r)),max(0,min(3,y+sin(i*pi/12)*r))) for i in range(24)]
        polygon(self.glow, shape, (*edge, 155 if active else 38))
        polygon(self.glow, shape, (*edge, 245), 2)
        if active and attack.kind == "beam":
            axis = [project(x,0),project(x,3)] if attack.vertical else [project(0,y),project(3,y)]
            pg.draw.line(self.glow, (255, 233, 177, 235), *axis, 6)
            for endpoint in axis:
                self.sprites.draw(self.glow, "ring", endpoint, (54, 54), self.age, loop=True)
            for i in range(9):
                t = (self.age * (1.1 + (i % 3) * .16) + i / 9) % 1
                px = axis[0][0] + (axis[1][0] - axis[0][0]) * t
                py = axis[0][1] + (axis[1][1] - axis[0][1]) * t
                drift = sin(self.age * 22 + i) * 11
                pg.draw.circle(self.glow, (255, 192, 106, 175), (px + drift, py - drift * .55), 2)
        elif active:
            px,py=project(x,y)
            if attack.kind == "trap":
                if not self.sprites.draw(self.glow, "embers", (px, py+8), (96, 80),
                                         self.age, anchored=True, loop=True):
                    for off in (-13, 0, 13):
                        pg.draw.polygon(self.glow, IVORY, [(px+off-5,py+5),(px+off,py-15),(px+off+5,py+5)])
            else:
                size = max(77, round(r * 255))
                name = "impact" if attack.kind == "meteor" else "fire_column" if r > .29 else "flame"
                playhead = (progress - attack.starts) / (attack.ends - attack.starts)
                if not self.sprites.draw(self.glow, name, (px, py+8), (size, size*1.35),
                                         playhead, anchored=name != "impact"):
                    pg.draw.polygon(self.glow, (255,118,60,220),
                                    [(px-18,py),(px-11,py-26),(px,py-49),(px+10,py-23),(px+18,py)])
                for i in range(4):
                    t = (self.age * 1.7 + i / 4 + x) % 1
                    spark = (px + sin(i*4+t*7)*(8+14*t), py-7-t*size*.65)
                    pg.draw.circle(self.glow, (255,179,84,round(200*(1-t))), spark, 2)

    def wall(self, corners) -> None:
        base=[project(*point) for point in corners]
        top=[(x,y-28) for x,y in base]
        pg.draw.polygon(self.canvas,(105,77,64),[base[2],base[3],top[3],top[2]])
        pg.draw.polygon(self.canvas,(65,47,51),[base[1],base[2],top[2],top[1]])
        pg.draw.polygon(self.canvas,(139,105,73),top)
        pg.draw.polygon(self.canvas,GOLD,top,2)

    def draw_dice(self) -> None:
        allied = self.duel.phase is Phase.PLAYER_ROLL
        settled = self.elapsed >= .52
        face = (self.duel.player_roll if allied else self.duel.enemy_roll) if settled else (int(self.elapsed*41)*7)%20+1
        spin = max(0,1-self.elapsed/.52)
        angle = pi/6 + spin*spin*10
        radius = 85 + sin(spin*pi)*14
        accent = GOLD if allied else RED
        def vertices(r,a,count):
            return [(371+r*cos(a+i*2*pi/count),314+r*sin(a+i*2*pi/count)) for i in range(count)]
        outer = vertices(radius,angle,6)
        inner = vertices(radius*.69,angle+pi/3,3)
        pg.draw.circle(self.canvas,INK,(371,314),105)
        for i,(x,y) in enumerate(vertices(99,self.age*.3,40)):
            gem(self.canvas,x,y,3 if i%5==0 else 1,accent)
        pg.draw.polygon(self.canvas,(66,42,37),outer)
        for i in range(3):
            tri = [inner[i],outer[2*i+1],outer[(2*i+2)%6],inner[(i+1)%3]]
            pg.draw.polygon(self.canvas,(104,59,39) if allied else (99,35,47),tri)
            pg.draw.lines(self.canvas,accent,True,tri,2)
            pg.draw.line(self.canvas,accent,inner[i],outer[i*2],2)
        pg.draw.polygon(self.canvas,INK,inner)
        pg.draw.polygon(self.canvas,accent,outer,2)
        pg.draw.polygon(self.canvas,GOLD,inner,2)
        if settled:
            shine(self.canvas,self.scene.flares[int(allied)],371,314)
            for x,y in vertices(87+min(1,self.elapsed-.52)*49,0,12):
                gem(self.canvas,x,y,max(1,int(5*(1.55-self.elapsed))),accent)
        pg.draw.circle(self.canvas,(31,19,24),(371,314),41)
        pg.draw.circle(self.canvas,accent,(371,314),41,1)
        number = self.die_font.render(str(face),True,IVORY)
        self.canvas.blit(number,number.get_rect(center=(371,314)))
        pg.draw.rect(self.canvas,INK,(275,422,192,32))
        self.text("Ton D20" if allied else "D20 adverse",371,425,accent,self.font,center=True)

    def draw_angel(self) -> None:
        final = self.duel.angel_finale_started
        if not self.duel.enemy_hp:
            return
        center = 371
        y = 181 + 3*sin(self.age*2)
        glow = (255,156,79) if final else GOLD
        # The outer flight feathers fold more slowly than the shoulder.
        for side in (-1,1):
            def point(u,v):
                return center + side*u,y+v
            for row in range(3):
                for i in range(10):
                    f = i/9
                    reach = (242+42*final-108*f)*(1-row*.23)
                    tip = -67+142*f+row*11+sin(self.age*2-f)*9
                    root = point(14,32+f*35)
                    edge = point(reach*.62,tip*.62+6)
                    feather = [root,point(72-row*12,tip*.55+3),edge,
                               point(reach,tip),point(reach*.72,tip*.78+21),
                               point(reach*.42,tip*.44+35)]
                    pg.draw.polygon(self.canvas,(48-row*11,32-row*6,40-row*6),feather)
                    pg.draw.aalines(self.canvas,glow if not i else (147,95,64),False,feather[1:4])
                    pg.draw.aaline(self.canvas,(100,64,54),root,point(reach*.92,tip+6))
        shine(self.canvas,self.scene.flares[int(not final)],center,y)
        for i in range(24):
            a = i*pi/12+self.age*(.35 if final else .08)
            pg.draw.line(self.canvas,glow,(center+36*cos(a),y+36*sin(a)),
                         (center+(42+i%3*3)*cos(a),y+(42+i%3*3)*sin(a)))
        for r in (32,36):
            pg.draw.circle(self.canvas,glow,(center,y),r,1)
        for side in (-1,1):
            for shape,c in (
                ([(0,-26),(15,-13),(22,18),(50,26),(77,86),(0,91)],(13,10,19)),
                ([(0,13),(24,24),(54,17),(31,39),(0,64)],(74,44,43)),
                ([(0,24),(49,13),(25,40),(0,71)],(25,17,28)),
                ([(0,-12),(10,-7),(8,7),(0,18)],(5,3,7))):
                path = [point(u,v) for u,v in shape]
                pg.draw.polygon(self.canvas,c,path)
                pg.draw.aalines(self.canvas,glow,False,path)
            for i in range(3):
                pg.draw.line(self.canvas,glow,point(6+i*4,-10),point(5+i*7,-31+i*4),2)
                pg.draw.line(self.canvas,GOLD,point(2,38+i*8),point(30,26+i*7))
            pg.draw.line(self.canvas,IVORY,point(2,1),point(8,-2),2)
        gem(self.canvas,center,y+34,8,glow)
        gem(self.canvas,center,y+34,4,IVORY)
        for spark in range(25 if final else 14):
            drift = (self.age * (.44 if final else .25) + spark / 25) % 1
            x = center + sin(spark * 21.3 + drift * 2.7) * (75 + spark * 9)
            y = 410 - drift * 275
            shade = tuple(round(v * (.25 + drift * .55)) for v in glow)
            pg.draw.circle(self.canvas, shade, (x, y), 2 if final else 1)

    def draw(self, mouse):
        self.canvas.blit(self.effect_floors.get(self.modifier, self.floor),(0,0))
        duel = self.duel
        self.bar("VIE",duel.hp,duel.max_hp,30,RED)
        self.bar("MANA",duel.mana,duel.max_mana,262,(128,168,250))
        self.bar("ENNEMI",duel.enemy_hp,duel.max_enemy_hp,495,GOLD)
        self.scene.animate(self.canvas,self.age,self.sprites)
        if self.duel.enemy_kind == FALLEN_ANGEL:
            self.draw_angel()
            self.glow.fill((0,0,0,0))
            polygon(self.glow, [(0,0),(3,0),(3,3),(0,3)], (16,10,19,205))
            for row in range(3):
                for col in range(3):
                    polygon(self.glow, tile(col,row), (*GOLD,97), 1)
            polygon(self.glow, [(0,0),(3,0),(3,3),(0,3)], (*GOLD,220), 2)
            self.canvas.blit(self.glow,(0,0))
        elif self.portrait is not None:
            self.portrait.draw(self)
        name = self.encounter.name
        width = min(660,self.heading.size(name)[0]+48)
        banner = pg.Rect(371-width//2,501 if self.staged else 99,width,35)
        pg.draw.rect(self.canvas,INK,banner)
        pg.draw.line(self.canvas,(150,107,63),banner.bottomleft,banner.bottomright)
        for edge in (banner.left,banner.right):
            gem(self.canvas,edge,banner.bottom,4,GOLD)
        self.text(name,371,banner.y+1,GOLD,self.heading,center=True)
        hit = (self.age-self.hit_at)/.6
        if 0 <= hit < 1:
            self.sprites.draw(self.canvas,"impact",(371,196),(136,120),hit)
            self.text(f"-{self.damage}",435,177-hit*38,IVORY,self.heading,center=True)
        if self.modifier is DIM_LIGHT and duel.phase in (Phase.DODGE, Phase.IMPACT):
            px, py = project(*duel.point)
            self.shadow.fill((5, 3, 14, 108))
            for radius, opacity in ((143, 82), (124, 54), (106, 24), (88, 0)):
                pg.draw.circle(self.shadow, (5, 3, 14, opacity), (px-20, py-92), radius)
            self.canvas.blit(self.shadow, (20, 92))
        self.glow.fill((0,0,0,0))
        for effect in [*duel.incoming, *(effect for _,effect in duel.effects)]:
            if effect.blocks:
                continue
            for x,y in effect.cells:
                polygon(self.glow,tile(x,y),(*RED,145 if duel.phase is Phase.IMPACT else 37))
                polygon(self.glow,tile(x,y),RED,2)
        for attack in duel.traps:
            self.hazard(attack,duel.wave_progress,armed=True)
        for attack in duel.ground_attacks:
            if duel.phase is not Phase.IMPACT or attack.kind != "trap":
                self.hazard(attack,duel.wave_progress)
        if duel.phase is Phase.DODGE:
            intensity = 170 if duel.wave_progress < .36 else 89
            for rule, path in self.attack_paths:
                if len(path) > 1:
                    color = (*RULE_COLORS[rule], intensity)
                    pg.draw.lines(self.glow, color, False, path, 2)
                    for i in range(4, len(path), 6):
                        pg.draw.circle(self.glow, color, path[i], 2)
            for shot in duel.projectiles:
                color = RULE_COLORS[shot.rule]
                if shot.kind in ("lance", "lance_locked") and duel.wave_progress < shot.launch:
                    points = [project(x, y) for i in range(25)
                              for x, y in (shot.point(shot.launch+shot.duration*i/24),)
                              if 0 <= x <= 3 and 0 <= y <= 3]
                    if len(points) > 1:
                        pg.draw.lines(self.glow, (*color, 237 if shot.kind == "lance_locked" else 115),
                                      False, points, 3 if shot.kind == "lance_locked" else 1)
                elif shot.kind == "mirrors":
                    mx, my = project(*shot.path[1])
                    pg.draw.line(self.glow, (*color, 225), (mx, my-19), (mx, my+15), 5)
        self.canvas.blit(self.glow,(0,0))
        if duel.phase is Phase.IMPACT:
            progress = self.elapsed / .4
            for effect in duel.incoming:
                if effect.kind not in ("lightning", "spikes", "chain", "zone"):
                    continue
                clip = {"lightning": "lightning", "spikes": "embers",
                        "chain": "slash", "zone": "impact"}[effect.kind]
                for col, row in effect.cells:
                    px, py = project(col+.5, row+.5)
                    size = (134, 200) if clip == "lightning" else (110, 93)
                    self.sprites.draw(self.canvas, clip, (px, py+6), size, progress,
                                      anchored=clip in ("lightning", "embers"))
        for _,effect in duel.effects:
            if effect.blocks:
                for x,y in effect.cells:
                    self.wall(tile(x,y))
        for wall in duel.barriers:
            self.wall([(wall.left,wall.top),(wall.right,wall.top),(wall.right,wall.bottom),(wall.left,wall.bottom)])
        for shot in duel.projectiles:
            t=duel.wave_progress
            if not shot.launch <= t <= shot.launch+shot.duration:
                continue
            sx,sy=shot.point(t)
            if not (0 <= sx <= 3 and 0 <= sy <= 3):
                continue
            px,py=project(sx,sy)
            color = RULE_COLORS[shot.rule]
            tx, ty = shot.point(max(shot.launch,t-.065))
            tail = project(max(0, min(3, tx)), max(0, min(3, ty)))
            pg.draw.line(self.canvas,color,tail,(px,py),3)
            if shot.kind in ("arrows", "crossfire", "lance", "lance_locked"):
                ax, ay = shot.point(min(shot.launch+shot.duration,t+.024))
                ahead = project(max(0, min(3, ax)), max(0, min(3, ay)))
                angle = degrees(atan2(tail[1]-ahead[1], ahead[0]-tail[0]))
                shown = self.sprites.draw(self.canvas, "firebolt", (px, py), (80, 46),
                                          self.age, angle=angle, loop=True)
            else:
                shown = self.sprites.draw(self.canvas, "slash" if shot.kind == "blades" else "orb",
                                          (px, py), (53, 53), self.age, loop=True)
            if not shown:
                radius=4 if shot.kind=="arrows" else 7
                pg.draw.circle(self.canvas,color,(px,py),radius+2,1)
                pg.draw.circle(self.canvas,IVORY,(px,py),radius)
            if shot.rule is not ContactRule.ALWAYS:
                pg.draw.circle(self.canvas, color, (px,py), 14, 2)
                self.text(RULE_MARKS[shot.rule], px, py-30, color, self.small, center=True)
            for i in range(3):
                trail_t = max(shot.launch, t - .035 * (i + 1))
                tx, ty = shot.point(trail_t)
                if 0 <= tx <= 3 and 0 <= ty <= 3:
                    fx, fy = project(tx, ty)
                    spread = sin(self.age * 24 + i * 7) * (3 + i * 2)
                    pg.draw.circle(self.canvas, (227-i*36, 132-i*25, 62),
                                   (fx+spread,fy-spread), max(1, 3-i))
        x,y=project(*duel.point)
        pg.draw.ellipse(self.canvas,(4,3,7),(x-16,y-4,32,12))
        rim=RED if duel.projectile_hits or duel.ground_damage else GOLD
        if duel.phase is Phase.DODGE and self.elapsed<self.dash_until:
            rim=IVORY
        shine(self.canvas,self.scene.soul,x,y-5)
        points=[(x,y-16),(x+12,y-5),(x,y+5),(x-12,y-5)]
        pg.draw.polygon(self.canvas,(76,48,29),points)
        pg.draw.polygon(self.canvas,rim,points,2)
        gem(self.canvas,x,y-5,5,IVORY)
        if duel.phase is Phase.DODGE and self.elapsed < self.dash_until:
            self.sprites.draw(self.canvas,"ring",(x,y-5),(62,62),self.age,loop=True)
        if duel.phase is Phase.IMPACT and self.impact_damage:
            self.sprites.draw(self.canvas, "impact", (x, y-7), (88, 88), self.elapsed/.4)
            self.text(f"-{self.impact_damage}",x,y-40-self.elapsed*58,RED,self.display_font,center=True)
        if duel.phase in ROLL_PHASES:
            self.draw_dice()
        if duel.phase is Phase.CAST:
            t=min(1,self.elapsed/.42)
            if duel.action is Action.RAY:
                pg.draw.line(self.canvas,IVORY,(x,y-9),(x+(371-x)*t,y-9+(190-y)*t),5)
            elif duel.action is Action.STRIKE:
                if not self.sprites.draw(self.canvas, "slash", (371, 200), (181, 133), t, angle=-35):
                    pg.draw.line(self.canvas,IVORY,(324,231),(324+100*t,231-71*t),7)
            else:
                pg.draw.circle(self.canvas,GOLD,(x,y-6),round(15+t*42),2)
        message = self.notice or duel.message
        if not self.notice and duel.phase is Phase.PLAYER and duel.turn == 1 and not duel.history:
            message = "À toi de jouer."
        self.text(message,371,550,GOLD,center=True)
        if duel.phase is Phase.DODGE:
            pg.draw.rect(self.canvas,(55,38,44),(40,578,662,4))
            pg.draw.rect(self.canvas,GOLD,(40,578,round(662*(1-duel.wave_progress)),4))
            for x, rule, caption in (
                (173, ContactRule.ALWAYS, "Contact"),
                (371, ContactRule.MOVING, "Reste immobile"),
                (566, ContactRule.STILL, "Reste en mouvement"),
            ):
                self.text(f"{RULE_MARKS[rule]}  {caption}", x, 599, RULE_COLORS[rule], self.small, center=True)
            self.text("Flèches / ZQSD   ·   Espace : ruée",371,631,DIM,self.small,center=True)
        if duel.phase is Phase.PLAYER and self.mode == "actions":
            hover = next((i for i,r in enumerate(self.cards) if r.collidepoint(mouse)),self.selected)
            for i,(rect,label) in enumerate(zip(self.cards,ACTIONS)):
                active = i == hover
                c = GOLD if active else (122,94,71)
                pg.draw.rect(self.canvas,(54,35,26) if active else (21,17,23),rect)
                filigree(self.canvas,rect,c)
                action_icon(self.canvas,i,rect.left+24,rect.centery,GOLD if active else DIM)
                self.text(label,rect.centerx+11,rect.y+11,IVORY,self.display_font,center=True)
                self.text(i+1,rect.right-14,rect.y+31,c,self.small,center=True)
        if self.mode == "items":
            panel=pg.Rect(160,131,410,365)
            pg.draw.rect(self.canvas,INK,panel,border_radius=7)
            pg.draw.rect(self.canvas,GOLD,panel,2,border_radius=7)
            self.text("Besace",365,142,GOLD,self.title,center=True)
            if not duel.inventory:
                self.text("Ton sac est vide.",365,220,DIM,center=True)
            for index,rect in self.inventory_rows():
                active=index==self.selected or rect.collidepoint(mouse)
                pg.draw.rect(self.canvas,(59,42,33) if active else (29,23,28),rect,border_radius=4)
                self.text(duel.inventory[index][:35],rect.x+10,rect.y+6)
        if duel.phase in (Phase.VICTORY,Phase.DEFEAT):
            won = duel.phase is Phase.VICTORY
            c = GOLD if won else RED
            pg.draw.rect(self.canvas,INK,(155,272,432,82))
            filigree(self.canvas,(155,272,432,82),c)
            self.text("V I C T O I R E" if won else "D É F A I T E",371,295,c,self.heading,center=True)
            self.text("R : rejouer" if self.practice else "Échap : reprendre le récit",371,613,IVORY,center=True)
        self.journal(mouse)
        self.canvas.blit(self.scanlines, (0, 0))
        if self.modifier:
            self.draw_modifier()
        if self.cue_time < self.cue_length:
            interlude(self)
        self.cursor(mouse)
        return self.canvas

    def draw_modifier(self) -> None:
        effect = self.modifier
        if effect is None:
            return
        badge = pg.Rect(33, 145, 245, 50)
        pg.draw.rect(self.canvas, effect.background, badge)
        pg.draw.rect(self.canvas, effect.accent, badge, 1)
        self.text(effect.icon, 45, 152, effect.accent, self.title)
        self.text(effect.name, 83, 152, effect.accent, self.small)
        announced = self.duel.phase is Phase.ENEMY_ROLL
        self.text("À LA PROCHAINE RIPOSTE" if announced else "EFFET ACTIF", 83, 172, IVORY, self.small)
        if announced:
            box = pg.Rect(60, 464, 622, 40)
            pg.draw.rect(self.canvas, effect.background, box)
            pg.draw.rect(self.canvas, effect.accent, box, 1)
            self.text(effect.hint, box.centerx, 474, IVORY, self.small, center=True)

    def journal(self, mouse):
        panel = pg.Rect(743,16,296,584)
        pg.draw.rect(self.canvas,(19,15,22),panel)
        filigree(self.canvas,panel)
        self.text("Chronique",891,32,GOLD,self.heading,center=True)
        d = self.duel
        self.text(f"TOUR  {d.turn:02}",891,70,IVORY,self.small,center=True)
        for x,tag,value,c in ((821,"TOI",d.player_roll,GOLD),(961,"ENNEMI",d.enemy_roll,RED)):
            gem(self.canvas,x,119,27,c,1)
            gem(self.canvas,x,119,23,(96,66,51),1)
            rolling = d.phase is (Phase.PLAYER_ROLL if tag == "TOI" else Phase.ENEMY_ROLL)
            face = "..." if rolling and self.elapsed < .52 else value or "–"
            self.text(face,x,104,c,self.display_font,center=True)
            self.text(tag,x,150,c,self.small,center=True)
        pg.draw.line(self.canvas,(99,70,54),(764,179),(1018,179))
        gem(self.canvas,891,179,5,GOLD)
        entries = []
        height = 0
        lines_by_enemy = {
            "fallen_angel": ("« Je gardais le ciel, autrefois. »", "« Tu saignes comme les autres. »",
                             "« Que tombe le firmament. »"),
            "warden": ("« Une chaîne porte ton nom. »", "« Tu as du cran. »", "« Les fers vont céder… »"),
            "revenant": ("Un râle fend le silence.", "Les os grincent.", "La brume se déchire."),
            "cultist": ("« Le cercle est fermé. »", "« Entends-tu le chœur ? »", "« Prenez mon sang ! »"),
        }
        quotes = lines_by_enemy.get(d.enemy_kind)
        if self.staged and d.enemy_hp:
            profile = self.encounter.profile
            caption = (profile.shift if d.awakened else profile.intro) or THEMES[profile.theme][3 if d.awakened else 2]
            lines = [""]
            for word in caption.split():
                if self.small.size(lines[-1]+word)[0] > 253:
                    lines.append("")
                lines[-1] += word+" "
            for i,line in enumerate(lines[:3]):
                self.text(line[:31],891,196+i*18,GOLD,self.small,center=True)
            height = 13+18*min(3,len(lines))
        elif quotes and d.enemy_hp:
            index = 2 if d.angel_finale_started or d.enemy_hp*3<=d.max_enemy_hp else int(d.enemy_hp*3<=2*d.max_enemy_hp)
            self.text(quotes[index],891,196,GOLD,self.small,center=True)
            height = 35
        y = 194+height
        for turn,kind,message in reversed(d.history[-15:]):
            lines = []
            line = ""
            for word in message.split():
                if self.small.size(line+word)[0]>223 and line:
                    lines.append(line)
                    line = ""
                line += word+" "
            lines.append(line)
            height += 18*len(lines)+10
            if height>350:
                break
            entries.append((turn,kind,lines))
        self.canvas.set_clip((753,190,275,359))
        for turn,kind,lines in reversed(entries):
            c = RED if kind=="hurt" else GOLD if kind=="roll" else IVORY
            self.text(f"{turn:02}",761,y,DIM,self.small)
            for line in lines:
                self.text(line,789,y,c,self.small)
                y += 18
            y += 10
        self.canvas.set_clip(None)
        if not entries and not quotes and not self.staged:
            self.text("Premier échange",891,242,DIM,self.small,center=True)
        if d.phase in (Phase.DODGE,Phase.IMPACT):
            state = "Ruée prête" if d.dash_available else "Ruée utilisée"
            status = f"Vague {d.wave}/{d.wave_count}   ·   {state}"
        else:
            status = "Bouclier  "+str(d.shield) if d.shield else "I N F I N I T A L E"
        if self.staged and d.phase is Phase.PLAYER:
            status = RANKS[d.rank][0] + (" · Phase II" if d.awakened else " · Phase I" if d.rank=="boss" else "") + (" · Garde "+str(d.shield) if d.shield else "")
        self.text(status,891,559,GOLD,self.small,center=True)
        filigree(self.canvas,self.leave,GOLD if self.leave.collidepoint(mouse) else DIM)
        self.text("Quitter · Échap",self.leave.centerx,self.leave.y+5,IVORY,self.small,center=True)

    def cursor(self, mouse):
        x,y=mouse
        if 0<=x<SIZE[0] and 0<=y<SIZE[1]:
            points=[(x,y),(x+14,y+6),(x+7,y+8),(x+4,y+15)]
            pg.draw.polygon(self.canvas,(34,23,25),points)
            pg.draw.polygon(self.canvas,GOLD,points,2)


def viewport(window_size):
    scale=min(window_size[0]/SIZE[0], window_size[1]/SIZE[1])
    width,height=(max(1, round(length*scale)) for length in SIZE)
    return pg.Rect((window_size[0]-width)//2,(window_size[1]-height)//2,width,height)


def logical_point(point, rect):
    return ((point[0]-rect.x)*SIZE[0]/rect.w,(point[1]-rect.y)*SIZE[1]/rect.h)


def movement(keys):
    return (int(keys[pg.K_RIGHT] or keys[pg.K_d])-int(keys[pg.K_LEFT] or keys[pg.K_q] or keys[pg.K_a]),
            int(keys[pg.K_DOWN] or keys[pg.K_s])-int(keys[pg.K_UP] or keys[pg.K_z] or keys[pg.K_w]))


async def run_graphical_duel(duel: CryptDuel, encounter: Encounter | None = None) -> CryptDuel:
    pg.display.init()
    pg.font.init()
    game = None
    music_playing = False
    try:
        try:
            display = pg.display.set_mode((0, 0), pg.FULLSCREEN)
        except pg.error:
            display = pg.display.set_mode(SIZE, pg.RESIZABLE)
        pg.display.set_caption("Infinitale · Arène")
        pg.mouse.set_visible(False)
        game=GraphicalDuel(duel,encounter)
        music = "000_Final.mp3" if duel.enemy_kind == FALLEN_ANGEL else TRACKS.get(game.encounter.profile.music)
        if music:
            track = Path(__file__).resolve().parent.parent / "assets" / "combat" / music
            try:
                if not pg.mixer.get_init():
                    pg.mixer.init()
                pg.mixer.music.load(track)
                pg.mixer.music.play(loops=-1, fade_ms=650)
                music_playing = True
            except (OSError, pg.error):
                duel.record("effect","Musique indisponible.")
        if game.staged and encounter.description:
            assets=Path(__file__).resolve().parent.parent/"assets"/"combat"
            if getattr(sys,"frozen",False):
                assets=Path(os.getenv("LOCALAPPDATA") or Path.home())/"Infinitale"/"combat"
            game.portrait_task=asyncio.create_task(load_combat_sprite(assets/"generated",encounter))
        previous=perf_counter()
        accumulator=0.0
        while True:
            start=perf_counter()
            rect=viewport(display.get_size())
            for event in pg.event.get():
                pointer=logical_point(getattr(event,"pos",pg.mouse.get_pos()),rect)
                if not game.handle(event,pointer):
                    return game.duel
            game.receive_item()
            task=game.portrait_task
            if task is not None and task.done():
                game.portrait_task=None
                try:
                    game.portrait = Apparition(task.result(),encounter,game.age)
                except Exception:
                    duel.record("effect","Portrait indisponible.")
            dx,dy=movement(pg.key.get_pressed()) if pg.key.get_focused() else (0,0)
            accumulator+=min(.1,start-previous)
            previous=start
            while accumulator>=STEP:
                game.step(dx,dy)
                accumulator-=STEP
            mouse=logical_point(pg.mouse.get_pos(),rect) if pg.mouse.get_focused() else (-1,-1)
            rendered=game.draw(mouse)
            display.fill((0,0,0))
            display.blit(pg.transform.smoothscale(rendered,rect.size) if rect.size!=SIZE else rendered,rect.topleft)
            pg.display.flip()
            await asyncio.sleep(max(0,1/60-(perf_counter()-start)))
    finally:
        if music_playing:
            pg.mixer.music.stop()
            pg.mixer.music.unload()
        if game is not None:
            for task in (game.item_task,game.portrait_task):
                if task is not None:
                    task.cancel()
            await asyncio.gather(*(task for task in (game.item_task,game.portrait_task)
                                   if task is not None),return_exceptions=True)
        if pg.display.get_init():
            pg.mouse.set_visible(True)
            pg.display.quit()
        pg.font.quit()
