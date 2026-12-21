"""Arena scenery and non-blocking encounter interludes."""
from math import sin, cos, pi
from random import Random

import pygame as pg

from core.encounters import THEMES, RANKS
from ui.sanctuary import frame, gem


def dress(surface, theme, awakened):
    rng = Random(421)
    surface.set_clip((26,98,693,439))
    hue = THEMES[theme][1]
    surface.fill(hue, special_flags=pg.BLEND_RGB_ADD)
    if awakened:
        surface.fill((48,6,9),special_flags=pg.BLEND_RGB_ADD)
    # Different skylines behind the creature, baked once per floor.
    if theme != "citadelle":
        for y in range(98,255):
            f = (y-98)/157
            sky = tuple(int(7+(channel+19)*(.35+f)) for channel in hue)
            pg.draw.line(surface,sky,(102,y),(640,y))
        for i in range(92):
            x,y = rng.randrange(104,638),rng.randrange(100,246)
            pg.draw.circle(surface,(143,116,94),(x,y),1)
    if theme == "crypte":
        pg.draw.circle(surface,(174,184,199),(213,159),44)
        pg.draw.circle(surface,(28,33,57),(229,148),40)
        for i in range(38):
            x = 102+i*14
            y = rng.randrange(195,238)
            pg.draw.rect(surface,(13,14,26),(x,y,15,255-y))
            pg.draw.polygon(surface,(13,14,26),[(x,y),(x+7,y-rng.randrange(9,53)),(x+14,y)])
    elif theme == "forge":
        for i in range(30):
            x = 102+i*18
            h = rng.randrange(8,67)
            pg.draw.polygon(surface,(28,12,16),[(x,98),(x+9,98+h),(x+18,98)])
            pg.draw.line(surface,(246,106,38),(x+10,98+h),(x+17,99))
        for x in (132,190,550,608):
            for w,c in ((11,(129,40,9)),(5,(240,80,13)),(1,(253,186,63))):
                pg.draw.line(surface,c,(x,112),(x,254),w)
    elif theme == "abime":
        for r in range(70,278,23):
            pg.draw.ellipse(surface,(117,54,149),(371-r,187-r//3,2*r,2*r//3),1)
            for i in range(9):
                a = i*2*pi/9+r
                gem(surface,371+r*cos(a),187+r*sin(a)/3,3,(211,152,229))
    elif theme == "sanctuaire":
        for i in range(36):
            x = rng.randrange(105,636)
            pg.draw.line(surface,(8,27,25),(x,98),(x+9,254),rng.randrange(2,7))
            for j in range(5):
                pg.draw.circle(surface,(11,39+j*4,32),(x+rng.randrange(-17,18),101+j*5),rng.randrange(6,23))
    if awakened:
        for i in range(12):
            x = 115+i*46
            for y in range(99,rng.randrange(139,230),10):
                dx = rng.randrange(-8,9)
                pg.draw.line(surface,(247,106,58),(x,y),(x+dx,y+10),1)
                x += dx
    for side in (-1,1):
        for i in range(10):
            x = 371+side*(185+i*16)
            y = rng.randrange(260,380)
            dark = (16,12,22)
            if theme == "crypte":
                pg.draw.rect(surface,dark,(x-7,y,14,146))
                pg.draw.circle(surface,dark,(x,y),7)
                pg.draw.line(surface,(111,105,131),(x,y),(x,y+19),2)
                pg.draw.line(surface,(111,105,131),(x-4,y+6),(x+4,y+6),2)
            elif theme == "forge":
                pg.draw.polygon(surface,dark,[(x-24,510),(x,y),(x+20,510)])
                pg.draw.lines(surface,(233,94,28),False,[(x,y),(x-6,y+44),(x+3,y+69),(x,490)])
            elif theme == "sanctuaire":
                for j in range(4):
                    top = y-110+j*27
                    pg.draw.polygon(surface,(10,32+j*4,32),[(x,top),(x-33,top+86),(x+33,top+86)])
            elif theme == "abime":
                for j in range(7):
                    gem(surface,x,rng.randrange(112,510),rng.randrange(2,8),(183,112,215),1)
            elif i in (2,7):
                pg.draw.polygon(surface,(87,22,32),[(x-15,100),(x+15,100),(x+15,204),(x,226),(x-15,204)])
                gem(surface,x,181,12,(233,177,87),2)
    surface.set_clip(None)


def interlude(game):
    s = game.canvas
    profile = game.encounter.profile
    boss = profile.rank == "boss"
    shift = game.duel.awakened
    t = game.cue_time
    left = game.cue_length-t
    if left < .35:
        game.reveal = s.copy()
        game.reveal.set_alpha(round(255*max(0,1-left/.35)))
    accent = (255,82,73) if boss else (245,201,125)
    shade = game.glow
    shade.fill((0,0,0,int(min(1,left*3)*(245 if boss and t<.9 else 175))))
    if t<.15:
        shade.fill((247,206,149,int(218*(1-t/.15))))
    s.blit(shade,(0,0))
    shade.fill((0,0,0,0))
    opening = min(1,t/.6)
    landing = min(1,left/.42)
    cy = 235 if boss else 170
    border = round(44*opening*landing)
    for y0 in (0,680-border):
        pg.draw.rect(shade,(4,2,7,250),(0,y0,1060,border))
    for i in range(90 if boss else 42):
        f = (i*.618+t*(.23+.03*(i%5)))%1
        x = (i*331.7+sin(t*2+i)*28)%1060
        y = 658-f*638
        intensity = int(235*sin(pi*f)*landing)
        pg.draw.line(shade,(*accent,intensity),(x,y),(x+1,y+2+i%4),1+i%2)
    for i in range(3):
        radius = int((58+22*i)*(1-(1-opening)**3)+3*sin(3*t+i))
        if radius>2:
            for j in range(4):
                a = t*(.32 if i%2 else -.45)+j*pi/2
                pg.draw.arc(shade,(*accent,int(145*landing)),(530-radius,cy-radius,2*radius,2*radius),
                            a,a+1.23,1+i%2)
    if not boss:
        for i in range(8):
            a = i*pi/4+t*.6
            gem(shade,530+46*cos(a),cy+46*sin(a),3,(*accent,210))
        gem(shade,530,cy,int(26*opening),(*accent,240),2)
        gem(shade,530,cy,int(10*opening),(*accent,240))
    shade.set_alpha(255)
    s.blit(shade,(0,0))
    if boss:
        for sign in (-1,1):
            for i in range(-23,24):
                x = 530+i*25+sign*int(650*max(0,1-t/.65)**2+660*max(0,1-left/.5)**2)
                y = 247+sign*i*7
                rect = pg.Rect(x-18,y-8,36,16)
                pg.draw.ellipse(s,(45,17,28),rect,6)
                pg.draw.ellipse(s,accent,rect,2)
        pg.draw.circle(s,(26,9,16),(530,235),80)
        pg.draw.circle(s,accent,(530,235),78,2)
        for i in range(32):
            a = i*pi/16+t*.45
            gem(s,530+89*sin(a),235+89*sin(a+pi/2),3,accent)
        pg.draw.circle(s,accent,(530,222),46)
        pg.draw.rect(s,accent,(501,240,58,43),border_radius=7)
        for side in (-1,1):
            pg.draw.circle(s,(19,8,11),(530+side*20,228),13)
            pg.draw.circle(s,(255,191,107),(530+side*20,228),3)
        pg.draw.polygon(s,(19,8,11),[(530,239),(524,251),(536,251)])
        for x in range(511,551,9):
            pg.draw.line(s,(19,8,11),(x,267),(x,283),3)
    y = (344 if boss else 282)+round(55*(1-opening)**3)
    panel = pg.Rect(153,y,754,149)
    pg.draw.rect(s,(14,9,16),panel)
    frame(s,panel,accent)
    rank = RANKS[profile.rank][0]
    label = "PHASE II" if shift else rank.upper()
    game.text(f"{label}   ·   {profile.theme.upper()}   ·   {game.duel.enemy_hp} PV",
              530,y+18,accent,game.font,center=True)
    game.text(game.encounter.name,530,y+49,(251,228,190),game.heading,center=True)
    line = profile.shift if shift else profile.intro
    phrase = line or THEMES[profile.theme][3 if shift else 2]
    reveal = min(1,max(0,(t-.15)/min(.8,game.cue_length*.4)))
    game.text(phrase[:round(len(phrase)*reveal)],530,y+99,
              (242,205,158),game.font,center=True)
    game.text("Entrée pour passer",530,y+169,(233,203,161),game.small,center=True)
    if left < .35:
        # Dissolve into the live arena while the turn clock is still paused.
        s.blit(game.reveal,(0,0),special_flags=0)
