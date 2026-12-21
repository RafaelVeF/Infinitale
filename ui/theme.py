from math import sin
from random import Random

from rich.text import Text
from textual.widgets import Button, Static


GOLD = "#d9b677"
EMBER = "#f3ca84"


class RunicButton(Button):
    """Show an in-game pointer for mouse hover and keyboard focus."""

    def render(self):
        label = super().render()
        active = not self.disabled and (self.mouse_hover or self.has_focus)
        left = "[bold #ffce80]❯[/] " if active else "  "
        right = " [#806037]❮[/]" if active else "  "
        return label.from_markup(left) + label + label.from_markup(right)


class Pillar(Static):
    """Engraved column with a brazier and drifting embers."""

    def __init__(self, *, mirror: bool) -> None:
        super().__init__(classes="home-pillar")
        self.mirror = mirror
        self.frame = 0
        rng = Random(31 if mirror else 17)
        self.sparks = [(rng.randrange(11), rng.randrange(24), rng.randrange(3)) for _ in range(10)]

    def on_mount(self) -> None:
        self.repaint_pillar()
        self.set_interval(.18, self.advance)

    def advance(self) -> None:
        if not self.screen.is_current or not self.display:
            return
        self.frame += 1
        self.repaint_pillar()

    def on_resize(self) -> None:
        self.repaint_pillar()

    def repaint_pillar(self) -> None:
        width = self.size.width
        if width < 11:
            return
        shaft = max(3, min(12, self.size.height - 11))
        head = [
            ("", "#000000"), ("", "#000000"), ("", "#000000"),
            ("╲     ╱", "#6f4720"), (" ╲╱╲╱ ", EMBER),
            ("╭─────╮", GOLD), ("╰┬───┬╯", "#855f34"),
            ("╔╧═══╧╗", GOLD), ("╟┬─◇─┬╢", "#a78451"),
        ]
        foot = [("╟┴───┴╢", "#a78451"), ("╚╤═══╤╝", GOLD), ("╘═════╛", "#755938")]
        lines = head + [("║│   │║", "#8f754d")] * shaft + foot
        art = Text(justify="center", no_wrap=True)
        for y, (line, color) in enumerate(lines):
            if y:
                art.append("\n")
            start = (width - len(line)) // 2
            strip = Text(" " * start) + Text(line, color) + Text(" " * (width - start - len(line)))
            for x, seed, speed in self.sparks:
                height = (seed - self.frame // (speed + 1)) % len(lines)
                offset = round(2 * sin(self.frame * .18 + seed))
                pos = (width // 2 + x - 5 + offset) if not self.mirror else (width // 2 - x + 5 - offset)
                if height == y and 0 <= pos < width and strip.plain[pos] == " ":
                    symbol = "·" if speed else "✦"
                    strip = strip[:pos] + Text(symbol, "#b47f44" if speed else "#eac07c") + strip[pos + 1:]
            art.append_text(strip)
        self.update(art, layout=False)
