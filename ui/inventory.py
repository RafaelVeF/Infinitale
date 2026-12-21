from collections import Counter

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, OptionList, Static
from textual.widgets.option_list import Option

from core.engine import PlayerState
from core.world import key
from ui.theme import RunicButton


class InventoryModal(ModalScreen[str | None]):
    DEFAULT_CSS = """
    InventoryModal {
        align: center middle;
        background: #07060b 85%;
    }
    InventoryModal #bag-panel {
        width: 84;
        max-width: 100%;
        height: 24;
        max-height: 100%;
        padding: 1;
        border: double #a17d47;
        background: #100e15;
    }
    InventoryModal #bag-title {
        text-align: center;
        color: #f0d7a4;
        text-style: bold;
    }
    InventoryModal #bag-content {
        height: 1fr;
    }
    InventoryModal #bag-items {
        width: 1fr;
        height: 100%;
        border: round #695234;
        background: #09080d;
    }
    InventoryModal OptionList > .option-list--option-highlighted {
        color: #ffdfa3;
        background: #342511;
        text-style: bold;
    }
    InventoryModal OptionList > .option-list--option-hover {
        color: #ffdfa3;
        background: #2a2015;
    }
    InventoryModal #bag-detail {
        width: 1fr;
        height: 100%;
        overflow-y: auto;
        padding: 0 1;
        border: round #695234;
        color: #e6d9c0;
    }
    InventoryModal #bag-content.narrow {
        layout: vertical;
    }
    InventoryModal #bag-content.narrow #bag-items {
        width: 100%;
        height: 1fr;
    }
    InventoryModal #bag-content.narrow #bag-detail {
        width: 100%;
        height: 3;
        border: none;
    }
    InventoryModal #bag-actions {
        height: 3;
        align-horizontal: center;
    }
    InventoryModal Button {
        width: 1fr;
        min-width: 0;
        color: #dfc390;
        background: #211b20;
        border: tall #56422c;
    }
    InventoryModal Button:hover, InventoryModal Button:focus {
        color: #fff0c8;
        background: #403015;
        text-style: bold;
    }
    InventoryModal #bag-status {
        height: 1;
        text-align: center;
        color: #cbb087;
    }
    """

    BINDINGS = [
        Binding("escape", "close", "Fermer", show=False, priority=True),
        Binding("delete", "drop_item", "Jeter une unité", show=False),
    ]

    def __init__(self, player: PlayerState) -> None:
        super().__init__()
        self.player = player
        self.rows: list[tuple[str, int]] = []
        self.marked = None

    def compose(self) -> ComposeResult:
        with Vertical(id="bag-panel"):
            yield Static("◈   BESACE   ◈", id="bag-title", markup=False)
            with Horizontal(id="bag-content"):
                yield OptionList(id="bag-items")
                yield Static(id="bag-detail")
            with Horizontal(id="bag-actions"):
                yield RunicButton("Utiliser", id="bag-use")
                yield RunicButton("Jeter ×1", id="bag-drop")
                yield RunicButton("Fermer", id="bag-close")
            yield Static(id="bag-status")

    def on_mount(self) -> None:
        self.query_one("#bag-items").border_title = " Objets "
        self.query_one("#bag-detail").border_title = " Détails "
        self.on_resize()
        self.rebuild()
        self.query_one(OptionList).focus()

    def on_resize(self) -> None:
        if self.is_mounted:
            self.query_one("#bag-content").set_class(self.size.width < 62, "narrow")

    def rebuild(self, index: int = 0) -> None:
        counts = Counter(key(item) for item in self.player.inventory)
        labels = {}
        for item in self.player.inventory:
            labels.setdefault(key(item), item)
        self.rows = [(labels[name], count) for name, count in counts.items()]
        self.query_one("#bag-title",Static).update(Text(
            f"◈   BESACE    ·    {len(self.player.inventory)} objets    ·    {self.player.gold} or"))
        self.query_one("#bag-status",Static).update("Entrée · Utiliser     Suppr · Jeter     Échap · Fermer")
        options = self.query_one(OptionList)
        self.marked = None
        options.clear_options()
        options.add_options(Option(self.row_text(i, False)) for i in range(len(self.rows)))
        options.highlighted = min(index, len(self.rows) - 1) if self.rows else None
        self.show_details(options.highlighted)
        for selector in ("#bag-use", "#bag-drop"):
            self.query_one(selector, Button).disabled = not self.rows

    def row_text(self, index: int, selected: bool) -> Text:
        item, count = self.rows[index]
        pointer = "❯" if selected else "·"
        return Text.assemble((f"{pointer} ", "bold #ffcb71"), item, (f"  ×{count}", "#d6ac72"))

    def show_details(self, index: int | None) -> None:
        details = self.query_one("#bag-detail", Static)
        if index is None or not 0 <= index < len(self.rows):
            details.update(Text(f"Besace vide · {self.player.gold} or"))
            return
        item, count = self.rows[index]
        description = self.player.item_details.get(key(item)) or "Description inconnue."
        detail = Text("\n◆  "+item, style="bold #f6db9d")
        detail.append(f"  ×{count}\n", style="#e5b97b")
        detail.append("\n"+description,style="#eee2cb")
        detail.append("\n\n⌖  "+self.player.location,style="#c2a371")
        details.update(detail)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        options = event.option_list
        index = event.option_index
        if index != options.highlighted or not 0 <= index < len(self.rows):
            return
        if self.marked is not None and self.marked != index and self.marked < len(self.rows):
            options.replace_option_prompt_at_index(self.marked, self.row_text(self.marked, False))
        options.replace_option_prompt_at_index(index, self.row_text(index, True))
        self.marked = index
        self.show_details(index)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.use(event.option_index)

    def use(self, index: int | None) -> None:
        if index is not None and 0 <= index < len(self.rows):
            self.dismiss(self.rows[index][0])

    def action_drop_item(self) -> None:
        options = self.query_one(OptionList)
        index = options.highlighted
        if index is None or not 0 <= index < len(self.rows):
            return
        item = self.rows[index][0]
        if self.player.drop_item(item):
            self.rebuild(index)
            self.query_one("#bag-status", Static).update(Text(f"Au sol · {item} ×1"))
            options.focus()

    def action_close(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "bag-use":
            self.use(self.query_one(OptionList).highlighted)
        elif event.button.id == "bag-drop":
            self.action_drop_item()
        elif event.button.id == "bag-close":
            self.action_close()
