from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, OptionList, Static
from textual.widgets.option_list import Option
import asyncio

from ai.image_generator import find_cached_scene
from core.engine import PlayerState
from core.world import key
from ui.image_renderer import get_scene_fallback_path, load_image
from ui.theme import RunicButton


class MapModal(ModalScreen[str | None]):
    DEFAULT_CSS = """
    MapModal { align: center middle; background: #07060b 85%; }
    MapModal #map-panel {
        width: 94; max-width: 100%; height: 32; max-height: 100%;
        border: double #8e6e45; background: #090807; padding: 0 1;
    }
    MapModal #map-title { text-align: center; color: #e7c68b; }
    MapModal #map-body { height: 1fr; }
    MapModal #map-places {
        width: 2fr; height: 100%; border: round #705431; background: #100d0b;
    }
    MapModal #map-detail { width: 3fr; height: 100%; border: round #705431; padding: 0 1; }
    MapModal #map-preview { content-align: center middle; height: auto; }
    MapModal #map-info { height: auto; color: #e8d5b6; }
    MapModal #map-actions { height: 3; align-horizontal: center; }
    MapModal #map-actions Button {
        width: 1fr; min-width: 0; background: #201810; border: round #705431; color: #e7c68b;
    }
    MapModal #map-body.narrow { layout: vertical; }
    MapModal #map-body.narrow #map-places { width: 100%; height: 1fr; min-height: 3; }
    MapModal #map-body.narrow #map-detail { width: 100%; height: 2fr; min-height: 3; }
    """
    BINDINGS = [
        Binding("escape", "close", "Fermer", show=False, priority=True),
        Binding("v", "travel", "Voyager", show=False),
    ]

    def __init__(self, player: PlayerState) -> None:
        super().__init__()
        self.player = player
        self.places = list(dict.fromkeys([*player.visited_locations, player.location]))
        self.selected = self.places.index(player.location)

    def compose(self) -> ComposeResult:
        with Vertical(id="map-panel"):
            yield Static(f"⌖   ATLAS    ·    {len(self.places)} lieux", id="map-title", markup=False)
            with Horizontal(id="map-body"):
                yield OptionList(*[Option(Text(("◆ " if key(name) == key(self.player.location) else "◇ ") + name))
                                   for name in self.places], id="map-places")
                with VerticalScroll(id="map-detail"):
                    yield Static(id="map-info")
                    yield Static(id="map-preview")
            with Horizontal(id="map-actions"):
                yield RunicButton("Voyager · V", id="map-travel")
                yield RunicButton("Fermer", id="map-close")

    def on_mount(self) -> None:
        self.query_one("#map-places").border_title = " Destinations "
        self.query_one("#map-detail").border_title = " Itinéraire "
        options = self.query_one(OptionList)
        options.highlighted = self.selected
        options.focus()
        self.on_resize()

    def on_resize(self) -> None:
        if self.is_mounted:
            self.query_one("#map-body").set_class(self.size.width < 66, "narrow")
            self.call_after_refresh(self.show_place)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.selected = event.option_index
        self.query_one("#map-detail").scroll_home(animate=False)
        self.show_place()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.selected = event.option_index
        self.action_travel()

    def route(self) -> list[str]:
        if self.player.is_dead or self.player.dialogue_with:
            return []
        return self.player.world.route(self.player.location, self.places[self.selected])

    def show_place(self) -> None:
        name = self.places[self.selected]
        place = self.player.world.place(name)
        route = self.route()
        info = Text(name, style="bold #e7c68b")
        info.append("\n" + (place["description"] or "Lieu déjà exploré."),style="#efe0c8")
        if route:
            info.append(f"\n\n{len(route)-1} passage(s)",style="#bda37c")
            info.append("\n" + " → ".join(route), style="#e7c68b")
        elif key(name) == key(self.player.location):
            info.append("\nTu es ici.", style="#d2b279")
        elif self.player.dialogue_with:
            info.append("\nTermine le dialogue pour voyager.")
        else:
            info.append("\nAucun chemin praticable connu.")
        if place["paths"]:
            blocked = {key(target) for target in place.get("blocked_paths", [])}
            info.append("\nPassages : " + ", ".join(
                target + (" (bloqué)" if key(target) in blocked else "") for target in place["paths"]
            ))
        if place["leads"]:
            info.append("\n\nPistes",style="bold #edc27a")
            for lead in place["leads"]:
                info.append("\n› "+lead,style="#e6d6ba")
        self.query_one("#map-info", Static).update(info)
        self.query_one("#map-travel", Button).disabled = not route
        self.load_preview(name, place.get("scene", {}))

    @work(exclusive=True, group="map-preview", exit_on_error=False)
    async def load_preview(self, name: str, scene: dict) -> None:
        widget = self.query_one("#map-preview", Static)
        if name != getattr(self, "_preview_place", None):
            widget.update("")
        self._preview_place = name
        width = max(8, min(48, widget.size.width or 24))
        image = find_cached_scene(name, scene)
        if image is None:
            if not scene.get("tag") or scene["tag"] == "unknown":
                widget.update(Text("Aucune illustration locale pour ce lieu.", style="dim"))
                return
            image = get_scene_fallback_path(scene["tag"])
        try:
            preview = await asyncio.to_thread(load_image, image, width, 8)
        except (OSError, ValueError):
            return
        if self.places[self.selected] == name:
            widget.update(preview)

    def action_travel(self) -> None:
        if self.route():
            self.dismiss(self.places[self.selected])

    def action_close(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "map-travel":
            self.action_travel()
        elif event.button.id == "map-close":
            self.action_close()
