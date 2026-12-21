from textual import work
from textual.app import ComposeResult
from textual.screen import ModalScreen
from textual.widgets import Static

from core.combat import CryptDuel, Encounter


class GraphicalCombatScreen(ModalScreen[CryptDuel | None]):
    DEFAULT_CSS = """
    GraphicalCombatScreen { align: center middle; background: #000000 86%; }
    GraphicalCombatScreen Static {
        width: 52; max-width: 100%; padding: 1 2; border: double #8e6e45;
        background: #100d0b; color: #e7c68b; text-align: center;
    }
    """

    def __init__(self, duel: CryptDuel, encounter: Encounter | None) -> None:
        super().__init__()
        self.duel = duel
        self.encounter = encounter

    def compose(self) -> ComposeResult:
        yield Static("Le duel se déroule dans la fenêtre Infinitale · Arène.")

    def on_mount(self) -> None:
        self.launch()

    @work(exclusive=True, group="graphical-combat")
    async def launch(self) -> None:
        try:
            from ui.graphical_combat import pg, run_graphical_duel
        except ImportError:
            self.app.notify("Pygame-ce indisponible. Ouverture de l’arène terminal.", severity="warning")
            self.dismiss(None)
            return
        try:
            duel = await run_graphical_duel(self.duel, self.encounter)
        except pg.error:
            self.app.notify("Impossible d’ouvrir la fenêtre SDL. Ouverture de l’arène terminal.", severity="warning")
            self.dismiss(None)
            return
        self.dismiss(duel)
