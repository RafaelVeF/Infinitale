"""Illuminated title for the opening sequence."""
from math import sin, pi
from rich.text import Text


def title_frame(art, width, t):
    rows = art.strip("\n").splitlines()
    w = min(90,width)
    if w < max(map(len,rows)):
        rows = ["I N F I N I T A L E"]
    h = len(rows)+6
    canvas = [[(" ",0.) for _ in range(w)] for _ in range(h)]
    fade = min(1,t*7,(1-t)*6)
    for i in range(56):
        x = int((i*37.7+3*sin(i+t*6))%w)
        y = int((i*7.9-t*(7+i%6))%h)
        canvas[y][x] = ("✦" if i%7==0 else "·",.34+.3*sin(i+t*9))
    for j,row in enumerate(rows):
        for i,c in enumerate(row.center(w)):
            d = abs(i-w/2)/(w/2)
            v = min(1,max(0,(t-.09)*5-d*1.7))
            if c != " " and v:
                canvas[j+3][i] = (c,v*(.77+.53*max(0,1-abs(t*2.7-.81-i/w)*7)))
    extent = int((w*.37)*min(1,t*2.6))
    for y in (1,h-2):
        for dx in range(-extent,extent+1):
            canvas[y][w//2+dx] = ("◆" if dx==0 else "✧" if abs(dx)==extent else "─",.85 if dx==0 else .44)
    result = Text(no_wrap=True)
    for j,row in enumerate(canvas):
        if j:
            result.append("\n")
        for char,v in row:
            if char==" ":
                result.append(" ")
            else:
                level = max(0,round(fade*v*15)/15)
                color = "".join(f"{min(255,int(c*level)):02x}" for c in (255,209,135))
                result.append(char,style="bold #"+color)
    return result
