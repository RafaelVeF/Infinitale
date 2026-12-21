"""Travel journal with chapters, linked pages and a statistical appendix."""
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static, Button, OptionList
from textual.widgets.option_list import Option
from bisect import bisect_right

from rich.style import Style

STATS = (
    ("Voyage", (("actions","Décisions"),("journeys","Passages parcourus"),("fast","Voyages rapides"),
                ("talk","Tours de dialogue"),("favor","Relations améliorées"),("distrust","Relations dégradées"))),
    ("Ressources", (("lost","PV perdus"),("healed","PV récupérés"),("mana","Mana dépensé"),
                   ("restored","Mana restauré"),("earned","Or gagné"),("spent","Or dépensé"),
                   ("acquired","Objets reçus"),("removed","Objets sortis du sac"),("dropped","Objets posés"),
                   ("learned","Sorts appris"))),
    ("Duels", (("fights","Affrontements"),("wins","Ennemis vaincus"),("elites","Élites vaincues"),
              ("bosses","Boss vaincus"),("flawless","Victoires sans blessure"),("fled","Fuites"),
              ("defeats","Défaites"),("dealt","Dégâts infligés"),("blocked","Dégâts absorbés"),
              ("waves","Vagues terminées"),("dodged","Esquives parfaites"))),
    ("Gestes et destin", (("strike","Coups portés"),("ray","Rayons lancés"),("guard","Gardes"),
                         ("item","Objets utilisés"),("consumed","Objets consommés"),
                         ("crits","20 naturels"),("fumbles","1 naturels"),("enemy20","20 adverses"))),
)
COLORS = {"Voyage":"#9bccac","Dialogue":"#8bcfda","Combat":"#ff9078","Boss":"#ff635b",
          "Suite":"#c299ed","Sac":"#ebbf7a","Archive":"#ae9a84"}
GOLD = "#ffda8b"


def numeral(n):
    if n > 3999:
        return str(n)
    out = ""
    for value,mark in ((1000,"M"),(900,"CM"),(500,"D"),(400,"CD"),(100,"C"),(90,"XC"),
                       (50,"L"),(40,"XL"),(10,"X"),(9,"IX"),(5,"V"),(4,"IV"),(1,"I")):
        count,n = divmod(n,value)
        out += mark*count
    return out


def chapters(nodes):
    starts = []
    for i,node in enumerate(nodes):
        if not i or node["place"] != nodes[i-1]["place"] or i-starts[-1]>=12:
            starts.append(i)
    return starts


class CharacterModal(ModalScreen):
    BINDINGS = [
        Binding("escape","dismiss","Fermer",priority=True),
        Binding("left","move(-1)","Avant",priority=True),Binding("right","move(1)","Après",priority=True),
        Binding("home","move(-9999999)","Début",priority=True),Binding("end","move(9999999)","Fin",priority=True),
        Binding("s","toggle_stats","Statistiques",priority=True),
        Binding("l","follow","Lien",priority=True),
    ]

    def __init__(self,player,stats=False):
        super().__init__()
        self.player = player
        self.nodes = player.chronicle.nodes or [dict(turn=player.turn,kind="Début",title="L’éveil",
            place=player.location,details="Ton premier choix tracera le chemin.",links={})]
        self.starts = chapters(self.nodes)
        self.index = len(self.nodes)-1
        self.stats = stats
        self.targets = []
        self.back = []

    def compose(self) -> ComposeResult:
        with Vertical(id="life-panel"):
            yield Static(id="life-title",classes="modal-header")
            with Horizontal(id="life-body"):
                entries = []
                for number,start in enumerate(self.starts,1):
                    node = self.nodes[start]
                    title = node["place"] or "Fragments anciens"
                    line = Text(f"{numeral(number)}  ·  Tour {node['turn']}\n",style="#c19355")
                    line.append(title+"\n",style="bold #f2ddb6")
                    entries.append(Option(line))
                yield OptionList(*entries,id="contents")
                with VerticalScroll(id="life-scroll"):
                    yield Static(id="life-detail")
            with Horizontal(id="life-controls"):
                for label,ident in (("‹ Page","prev"),("Page ›","next"),("Liens","links"),("Retour","back"),
                                    ("Stats","stats"),("Fermer","close")):
                    yield Button(label,id="life-"+ident)

    def on_mount(self):
        self.query_one("#contents").border_title = " Sommaire "
        self.call_after_refresh(self.paint)
        self.query_one("#life-scroll").focus()
        self.select(self.index)

    def on_option_list_option_selected(self,event):
        self.select(self.starts[event.option_index])
        self.query_one("#life-scroll").focus()

    def select(self,index):
        self.index = max(0,min(len(self.nodes)-1,index))
        self.paint()
        self.query_one("#life-scroll").scroll_home(animate=False)

    def paint(self):
        if not self.is_mounted:
            return
        contents = self.query_one(OptionList)
        contents.display = not self.stats
        chapter = bisect_right(self.starts,self.index)-1
        contents.highlighted = chapter
        if not self.stats:
            contents.scroll_to_highlight()
        node = self.nodes[self.index]
        self.targets = list(dict.fromkeys(node["links"].values()))
        self.query_one("#life-title",Static).update(Text(
            "◆   BILAN DU VOYAGE   ◆" if self.stats else
            f"❧   Le livre de {self.player.name}   ❧"))
        for name in ("prev","next","links","back"):
            self.query_one("#life-"+name).display = not self.stats
        self.query_one("#life-prev").disabled = self.index==0
        self.query_one("#life-next").disabled = self.index==len(self.nodes)-1
        self.query_one("#life-links").disabled = not self.targets
        self.query_one("#life-back").disabled = not self.back
        self.query_one("#life-stats",Button).label = "Livre" if self.stats else "Stats"
        panel = self.query_one("#life-scroll")
        if self.stats:
            panel.border_title = " Statistiques "
            panel.border_subtitle = ""
            p = self.player
            body = Text(f"{p.name}   ·   Tour {p.turn}   ·   {p.location}\n",style=GOLD)
            body.append(f"{p.hp}/{p.max_hp} PV   ·   {p.mana}/{p.max_mana} mana   ·   {p.gold} or\n")
            body.append(f"{len(p.visited_locations)} lieux connus   ·   {len(p.relations)} relations\n")
            if p.chronicle.partial:
                body.append("Ancienne sauvegarde · compteurs partiels depuis la mise à jour.\n",style="#ed9e79")
            for title,rows in STATS:
                body.append("\n◆  "+title+"\n",style="bold "+GOLD)
                for ident,label in rows:
                    body.append(f"  {label:<25}",style="#d2c1a8")
                    body.append(f" {p.chronicle.totals[ident]}\n",style="#fff1d2")
        else:
            panel.border_title = f" Chapitre {numeral(chapter+1)} "
            panel.border_subtitle = f" Page {self.index+1} sur {len(self.nodes)} "
            body = Text(node["place"] or "Fragments anciens",style="bold #ffdf9d")
            body.append(f"\nTour {node['turn']}   ·   {node['kind']}\n",style="#c09e73")
            body.append("─────  ◆  ─────\n\n",style="#936638")
            body.append(node["title"],style="bold "+COLORS.get(node["kind"],GOLD))
            if node["details"]:
                body.append("\n\n"+node["details"],style="#f2e4cd")
            if self.targets:
                body.append("\n\n──  Renvois  ──",style="#bd965a")
                for tag,n in node["links"].items():
                    body.append(f'\n↗  {tag}  ·  p. {n+1}',style=Style(color="#98cfc9",meta={"@click":f"screen.jump({n})"}))
        self.query_one("#life-detail",Static).update(body)

    def action_move(self,amount):
        if not self.stats:
            self.select(self.index+amount)

    def action_toggle_stats(self):
        self.stats = not self.stats
        self.select(self.index)

    def action_follow(self):
        if self.targets and not self.stats:
            self.action_jump(self.targets[0])

    def action_jump(self,index):
        self.back.append(self.index)
        self.select(index)

    def on_button_pressed(self,event):
        match event.button.id:
            case "life-prev": self.action_move(-1)
            case "life-next": self.action_move(1)
            case "life-links": self.action_follow()
            case "life-back" if self.back: self.select(self.back.pop())
            case "life-stats": self.action_toggle_stats()
            case "life-close": self.dismiss()
