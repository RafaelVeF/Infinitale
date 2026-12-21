"""Decorative layers in screen space. No combat RNG or collision state."""
from math import cos, sin, tau
from random import Random

import pygame as pg

BRASS = (156, 110, 63)
LIGHT = (255, 215, 143)
IRON = (43, 35, 44)
DARK = (11, 9, 16)


def gem(s, x, y, r, color, width=0):
    pg.draw.polygon(s, color, [(x,y-r),(x+r,y),(x,y+r),(x-r,y)], width)


def frame(s, rect, color=BRASS):
    r = pg.Rect(rect)
    pg.draw.rect(s, color, r, 1)
    pg.draw.rect(s, (65,49,46), r.inflate(-8,-8), 1)
    for x, u in ((r.left,1),(r.right-1,-1)):
        for y, v in ((r.top,1),(r.bottom-1,-1)):
            pg.draw.lines(s,color,False,[(x,y+v*22),(x+u*5,y+v*13),
                                        (x+u*13,y+v*5),(x+u*22,y)])
            gem(s,x+u*4,y+v*4,3,LIGHT)


def light(radius, color):
    s = pg.Surface((2*radius,2*radius))
    for r in range(radius,0,-1):
        pg.draw.circle(s, tuple(round(c*(1-r/radius)**2) for c in color),
                       (radius,radius),r)
    return s


def shine(s, glow, x, y):
    s.blit(glow,glow.get_rect(center=(x,y)),special_flags=pg.BLEND_RGB_ADD)


def cathedral(s, boss):
    rng = Random(107)
    s.set_clip((26,98,693,439))
    sky = (104,55,49) if boss else (52,54,79)
    for y in range(98,538):
        k = max(0,1-abs(y-278)/205)
        pg.draw.line(s,tuple(5+int(c*k*k) for c in sky),(26,y),(719,y))
    shine(s,light(210,(89,53,21)),371,213)
    # Radial tracery and individual glass panes
    def polar(a,r):
        return 371+cos(a)*r, 204+sin(a)*r

    for r in (51,54,88,92,99,113):
        pg.draw.circle(s,(116,80,54),(371,204),r,1)
    for i in range(32):
        a = i*tau/32
        points = [polar(a,48),polar(a-.088,72),polar(a,90),polar(a+.088,72)]
        pg.draw.polygon(s, (114,64,43) if i%2 else (59,37,48), points)
        pg.draw.aalines(s,(167,113,68),True,points)
        pg.draw.line(s,BRASS,polar(a,93),polar(a,103+i%2*9))
    for layer in range(3):
        for x in range(26,720,13+layer*7):
            y = rng.randrange(184,282)+layer*57
            w = 6+layer*4
            c = [(40,34,49),(26,23,35),(15,14,24)][layer]
            pg.draw.rect(s,c,(x-w,y,2*w,540-y))
            pg.draw.polygon(s,c,[(x-w,y),(x,y-rng.randrange(9,65)),(x+w,y)])
            for j in range(5):
                if rng.random()<.54:
                    pg.draw.rect(s,(125,79,52),(x-2,y+j*11,2,5))
    for side in (-1,1):
        for distance in (149,226,317):
            x = 371+side*distance
            for w,c in ((17, DARK),(13,IRON),(10,(22,18,28)),(5,DARK)):
                pg.draw.rect(s,c,(x-w,98,w*2,435))
            for y in (119,163,265,388):
                for dy,w,c in ((0,20,IRON),(3,21,BRASS),(5,18,DARK),(9,17,(83,58,50))):
                    pg.draw.line(s,c,(x-w,y+dy),(x+w,y+dy),2)
            for u in (-1,1):
                pg.draw.line(s,(85,63,54),(x+u*12,98),(x+u*12,532))
                for w,c in ((11,DARK),(5,IRON),(1,BRASS)):
                    pg.draw.lines(s,c,False,[(x+u*12,187),(x+u*17,151),
                                              (x+u*28,124),(x+u*46,98)],w)
        for i in range(48):
            x = 371+side*(135+i*4)
            y = 93+int(94*sin(i*.053))
            pg.draw.ellipse(s,(13,10,17),(x-4,y-3,9,7),2)
            pg.draw.line(s,BRASS,(x-2,y-3),(x+1,y-3))
    # Suspended masonry under the playable plane
    for i in range(15):
        x = 118+i*34
        length = rng.randrange(13,40)
        pts = [(x,495),(x+33,495),(x+31,505),(x+17,495+length),(x+2,508)]
        pg.draw.polygon(s,(24,19,29),pts)
        pg.draw.lines(s,(98,68,49),False,pts[1:])
        gem(s,x+17,504,3,BRASS)
    pg.draw.line(s,BRASS,(120,499),(622,499),2)
    s.set_clip(None)


class Sanctuary:
    def __init__(self):
        self.fire = light(91,(155,61,13))
        self.soul = light(32,(108,66,21))
        self.mist = pg.transform.smoothscale(light(56,(18,15,23)),(330,59))
        self.flares = [light(70,c) for c in ((122,30,7),(131,90,35))]

    def animate(self,s,t,sprites):
        s.set_clip((26,98,693,439))
        for i in range(9):
            x = (i*267+t*(8+i))%1020-135
            shine(s,self.mist,x,279+i*28+7*sin(t+i))
        for i in range(58):
            x = 35+(i*243.57+sin(t*.6+i)*16)%672
            y = 520-(i*123+t*(6+i%13))%410
            if abs(x-371)>264 or y<244:
                pg.draw.circle(s,(165,122,82),(x,y),1+i%11//10)
        for x,y,w in ((171,248,11),(571,248,11),(79,394,22),(663,394,22)):
            def point(u,v):
                return x+round(w*u), y+round(w*v)
            for width,c in ((.73,DARK),(.62,BRASS),(.55,IRON),(.36,DARK),(.17,(72,49,40))):
                pg.draw.line(s,c,point(0,.35),point(0,4.7),round(2*w*width))
            for v,width in ((4.8,1.19),(4.5,1.04),(4.29,.87),(.98,.79),(.72,.93)):
                pg.draw.line(s,DARK,point(-width,v),point(width,v),8)
                pg.draw.line(s,BRASS,point(-width,v-.12),point(width,v-.12),2)
            gem(s,*point(0,1.65),w//3,LIGHT,1)
            shine(s,self.fire,x,y-w)
            sprites.draw(s,"flame",(x,y+int(.68*w)),(w*4,w*5),t+x*.17,anchored=True,loop=True)
            bowl = [point(-1.22,-.2),point(-.54,.6),point(.54,.6),point(1.22,-.2)]
            pg.draw.polygon(s,DARK,bowl)
            pg.draw.lines(s,BRASS,True,bowl,2)
            pg.draw.line(s,LIGHT,bowl[0],bowl[-1],2)
            for i in range(9):
                f = (t*.54+i*.19+x)%1
                pg.draw.circle(s,(252,164,76),point(.65*sin(i*7+f*5),-1-f*4),1)
        s.set_clip(None)


def action_icon(s,index,x,y,c):
    def line(*points):
        pg.draw.lines(s,c,False,[(x+a,y+b) for a,b in points],2)
    if index==0:
        line((-9,10),(9,-9),(4,-8),(-5,2))
        line((-9,-1),(1,9))
    elif index==1:
        gem(s,x,y,10,c,2)
        gem(s,x,y,4,c)
        line((-13,0),(13,0))
    elif index==2:
        line((-4,-10),(4,-10))
        line((-2,-9),(-2,-4),(-8,3),(-6,9),(6,9),(8,3),(2,-4),(2,-9))
        line((-6,3),(6,3))
    else:
        line((0,-10),(9,-6),(7,4),(0,11),(-7,4),(-9,-6),(0,-10))
        line((0,-7),(0,6))
