"""Pixel portraits, character lighting and combat reactions."""
from math import sin, cos, tau
from random import Random

import numpy as np
import pygame as pg

from core.combat import Phase
from ui.sanctuary import shine, light

TINT = {"forge": (255,91,36), "abime": (191,103,248), "crypte": (101,173,255),
        "sanctuaire": (82,219,179), "citadelle": (245,190,103)}


class Apparition:
    def __init__(self, image, encounter, age):
        self.born = age
        self.accent = TINT[encounter.profile.theme]
        self.floating = encounter.kind != "warden"
        w,h = image.size
        width,height = {"normal":(212,177),"elite":(294,221),"boss":(405,242)}[encounter.profile.rank]
        scale = min(width/w,height/h)
        size = round(w*scale),round(h*scale)
        source = pg.image.frombytes(image.tobytes(),image.size,"RGBA").convert_alpha()
        self.body = pg.transform.scale(source,size)
        self.hot = self.body.copy()
        rgb = pg.surfarray.pixels3d(self.hot)
        value = rgb[:,:,0].astype(float)/255
        rgb[:] = np.clip(rgb*.55 + value[:,:,None]*np.array((188,48,31)),0,255)
        del rgb
        self.flash = self.body.copy()
        self.flash.fill((255,235,184,0),special_flags=pg.BLEND_RGBA_ADD)
        self.halo = []
        for color in (self.accent,(255,59,24)):
            aura = pg.Surface((330,330),pg.SRCALPHA)
            for radius in range(165,0,-1):
                pg.draw.circle(aura,(*color,int(185*(1-radius/165)**2)),(165,165),radius)
            self.halo.append(aura)
        self.mist = pg.transform.smoothscale(light(40,(39,28,21)),(265,43))
        self.layer = pg.Surface((540,308),pg.SRCALPHA)
        rng = Random(197)
        self.shards = []
        for i in range(1200):
            x,y = rng.randrange(w),rng.randrange(h)
            color = source.get_at((x,y))
            if color.a and color.r>30:
                self.shards.append((x*scale,y*scale,color,rng.uniform(-105,105),rng.uniform(30,178)))
            if len(self.shards)==420:
                break
        self.cracks = self.body.copy()
        self.cracks.fill((0,0,0,0))
        for i in range(11):
            x = rng.randrange(size[0])
            for y in range(0,size[1],6):
                nx = x+rng.randrange(-6,7)
                pg.draw.line(self.cracks,(255,153,77),(x,y),(nx,y+6))
                x = nx
        self.cracks.blit(self.flash,(0,0),special_flags=pg.BLEND_RGBA_MULT)

    def draw(self, game):
        d,t = game.duel,game.age
        hit = t-game.hit_at
        dead = d.phase is Phase.VICTORY
        if dead and hit>1.65:
            return
        charge = d.phase is Phase.ENEMY_ROLL and game.cue_time>=game.cue_length
        accent = (255,84,38) if d.awakened else self.accent
        alpha = min(1,(t-self.born)*1.6)
        recoil = max(0,1-hit/.32)
        pulse = sin(t*2.35)
        body = self.hot if d.awakened else self.body
        rect = body.get_rect(midtop=(270+recoil*9*sin(hit*68),10+pulse*(6 if self.floating else 2)-recoil*8))
        s = self.layer
        s.fill((0,0,0,0))
        target = game.canvas
        target.set_clip((26,98,693,439))
        halo = self.halo[int(d.awakened)]
        # Keep the halo above the playable surface.
        target.set_clip((26,98,693,154))
        glow = round(alpha*(.72+.12*pulse+.15*charge)*max(0,1-hit if dead else 1)*255)
        halo.set_alpha(glow)
        target.blit(halo,(206,21))
        target.set_clip((26,98,693,439))
        body.set_alpha(round(255*max(0,1-hit*1.7)) if dead else 255)
        s.blit(body,rect)
        if d.awakened and not dead:
            self.cracks.set_alpha(int(138+90*pulse))
            s.blit(self.cracks,rect)
        if recoil:
            self.flash.set_alpha(int(186*recoil**2))
            s.blit(self.flash,rect)
        if dead or hit<.38:
            for x,y,c,vx,vy in self.shards[:420 if dead else 46]:
                f = hit/(1.65 if dead else .38)
                px = rect.left+x+vx*f
                py = rect.top+y-vy*f+(0 if dead else 92*f*f)
                pg.draw.rect(s,(*c[:3],int(255*(1-f))),(px,py,3,3))
        if not dead:
            for i in range(46 if charge else 21):
                f = (i*.618+t*(.87 if charge else .28))%1
                angle = i*2.4+t
                r = (1-f)*166 if charge else 94+sin(i)*43
                x = 270+cos(angle)*r
                y = 93+sin(angle)*r*.58 if charge else 187-f*172
                pg.draw.circle(s,(*accent,int(245*sin(f*tau/2))),(x,y),1+i%2)
        # Match the back edge and slopes of the projected board.
        pg.draw.polygon(s,(0,0,0,0),[(102,154),(438,154),(492,308),(48,308)])
        s.set_alpha(int(255*alpha))
        target.blit(s,(101,98))
        for i in (-1,1):
            shine(target,self.mist,371+i*(97+22*sin(t)),245)
        target.set_clip(None)
