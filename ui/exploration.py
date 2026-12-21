"""Presentation of the exploration screen, shared by live and restored stories."""
import re
from unicodedata import normalize

from rich.markup import escape
from rich.text import Text
from textual.widgets import Static

GOLD = "#edc27a"
IVORY = "#f4e3c9"
MUTED = "#a58b69"
AQUA = "#99d6cf"

NAVIGATION = (
    ("◈", "Sac", "quick_inv"), ("◇", "Relations", "quick_rel"),
    ("✧", "Magie", "quick_magic"), ("⌖", "Atlas", "quick_map"),
    ("≡", "Chronique", "quick_char"), ("↻", "Illustrer", "regen_art"),
    ("↓", "Sauver", "quick_save"), ("☰", "Menu", "quick_menu"),
)


def narrative(raw: str) -> str:
    """Only add trusted markup. Partial quotes can arrive over several tokens."""
    parts = re.split(r'(«[^»]*»|"[^"]*"|^— .+$)',raw,flags=re.M)
    return "".join(f"[{AQUA}]{escape(part)}[/]" if i%2 else escape(part)
                   for i,part in enumerate(parts))


def restore_story(saved: str) -> str:
    # Old saves put the first letter in a separate padded Fraktur block.
    return re.sub(r"\[bold #a5c4ff on #0d152a\] (.) \[/bold #a5c4ff on #0d152a\] ",
                  lambda m: normalize("NFKC",m[1]),saved)


def vitals(player, compact=False):
    text = Text(no_wrap=True,overflow="ellipsis")
    if not compact:
        text.append(player.name,style=f"bold {IVORY}")
        text.append(f"  ·  T{player.turn:02}\n\n",style=MUTED)
    for label,value,maximum,color in (("Vie",player.hp,player.max_hp,"#ff7867"),
                                      ("Mana",player.mana,player.max_mana,"#89bfff")):
        text.append(f"{label} ",style=f"bold {color}")
        text.append(f"{value}/{maximum}",style=IVORY)
        if compact:
            text.append("   ")
        else:
            amount = round(18*max(0,min(maximum,value))/max(1,maximum))
            text.append("\n"+"━"*amount,style=color)
            text.append("━"*(18-amount)+"\n",style="#493d40")
    text.append(f"◆ {player.gold} or",style=GOLD)
    text.append(f"  ·  T{player.turn}" if compact else f"  ·  Sac {len(player.inventory)}",style=MUTED)
    return text


class Crest(Static):
    """Small illuminated compass above the navigation rail."""
    def on_mount(self):
        self.tick = 0
        self.advance()
        self.set_interval(.24,self.advance)

    def advance(self):
        if not self.screen.is_current or not self.display:
            return
        shades = ("#bd8547","#e8b66d","#ffe3a2","#fff1d2","#ffe3a2","#e8b66d")
        c = shades[self.tick%len(shades)]
        self.tick += 1
        self.update(f"[#846038]╱  [{c}]✦[/]  ╲\n──◇──\n╲  ◆  ╱[/]\n\n[bold #f2cf89]INFINITALE[/]")

# Exploration renders fixed-size rows directly. Rich markup is reserved for text.
from functools import lru_cache
from rich.color import Color
from rich.segment import Segment
from rich.style import Style
from textual.strip import Strip


@lru_cache(maxsize=16384)
def _cell(top, bottom):
    def color(value):
        return Color.from_rgb(value >> 16, (value >> 8) & 255, value & 255)
    return Segment("▄", Style(color=color(bottom), bgcolor=color(top)))


def scene_rows(arr):
    # Quantise only the least significant bits, so nearby frames reuse cells.
    rgb = arr.astype("uint32") & 252
    packed = (rgb[:,:,0]<<16) | (rgb[:,:,1]<<8) | rgb[:,:,2]
    width = packed.shape[1]
    return tuple(Strip([_cell(a,b) for a,b in zip(top,bottom)],width)
                 for top,bottom in zip(packed[::2].tolist(),packed[1::2].tolist()))


class Landscape(Static):
    rows = ()

    def show(self, rows):
        if self.rows is not rows:
            self.rows = rows
            self.refresh(layout=False)

    def render_line(self, y):
        width = self.size.width
        if y >= len(self.rows):
            return Strip.blank(width,self.visual_style.rich_style)
        row = self.rows[y]
        return row if row.cell_length == width else row.crop_extend(0,width,self.visual_style.rich_style)
