import asyncio
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Input, RichLog, Static

from ai import llm_client
from core import memory
from core.engine import PlayerState, apply_turn_effects
from data.intro_frames import INTRO_FRAMES
from ui.image_renderer import get_assets_path, load_image

FRAME_DURATION = 3.0
TEXT_SPEED = 0.03

TITLE_ART = r"""
  ___        __  _         _  _         _       
 |_ _|_ __  / _|(_) _ __  (_)| |_  __ _ | |  ___ 
  | | | '_ \| |_ | || '_ \ | || __|/ _` || | / _ \
  | | | | | |  _|| || | | || || |_| (_| || ||  __/
 |___||_| |_||_| |_||_| |_||_| \__|\__,_||_| \___|
"""

# ─────────────────────────────────────────────────────────────────────────────
# MODAL : Menu en jeu
# ─────────────────────────────────────────────────────────────────────────────


class InGameMenu(ModalScreen):
    """Le menu qui apparait sur Tab, Escape ou commande 'exit'."""

    def compose(self) -> ComposeResult:
        with Container(id="menu-dialog"):
            yield Static("[b]== MENU ==[/b]\n", classes="title-text")
            yield Button("Continuer", id="btn_continue", classes="menu-button")
            yield Button("Sauvegarder", id="btn_save", classes="menu-button")
            yield Button("Configuration IA", id="btn_ai", classes="menu-button")
            yield Button("Quitter", id="btn_quit", classes="menu-button")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_continue":
            self.app.pop_screen()
        elif event.button.id == "btn_save":
            if isinstance(self.app.screen_stack[-2], GameScreen):
                self.app.screen_stack[-2].save_progress()
            self.app.pop_screen()
        elif event.button.id == "btn_ai":
            self.app.push_screen(AISettingsScreen())
        elif event.button.id == "btn_quit":
            self.app.exit()


# ─────────────────────────────────────────────────────────────────────────────
# ECRAN CONFIGURATION IA
# ─────────────────────────────────────────────────────────────────────────────


class AISettingsScreen(Screen):
    """Permet de basculer entre Ollama local et une API distante gratuite."""

    BINDINGS = [Binding("escape", "go_back", "Retour")]

    def compose(self) -> ComposeResult:
        cfg = llm_client.get_llm_config()
        with Vertical(id="settings-container"):
            yield Static("[b]== CONFIGURATION MOTEUR IA ==[/b]", classes="title-text")
            yield Static(
                f"Mode actif : [b]{cfg['effective_provider'].upper()}[/b]  |  Modèle : [b]{cfg['model']}[/b]",
                id="ai-status-line",
            )
            with Horizontal(classes="preset-row"):
                yield Button("Preset: Groq (Gratuit)", id="preset_groq", classes="preset-button")
                yield Button("Preset: OpenRouter (Gratuit)", id="preset_or", classes="preset-button")
                yield Button("Preset: Gemini OpenAI", id="preset_gemini", classes="preset-button")
                yield Button("Preset: Ollama Local", id="preset_ollama", classes="preset-button")

            yield Static("URL de base API (laisser vide pour Ollama local) :", classes="field-label")
            yield Input(
                value="" if cfg["effective_provider"] == "ollama" else cfg["api_base"],
                placeholder="[https://api.groq.com/openai/v1](https://api.groq.com/openai/v1)",
                id="input_api_base",
            )

            yield Static("Clé API (lue depuis .env API_KEY ou saisie ici) :", classes="field-label")
            yield Input(
                value=cfg["api_key"],
                placeholder="gsk_... / sk-or-... / AIza...",
                password=True,
                id="input_api_key",
            )

            yield Static("Nom du modèle :", classes="field-label")
            yield Input(
                value=cfg["model"],
                placeholder="openai/gpt-oss-120b ou llama3",
                id="input_model",
            )

            with Horizontal(classes="preset-row"):
                yield Button("Enregistrer", id="btn_save_ai", classes="menu-button")
                yield Button("Retour", id="btn_back_ai", classes="menu-button")

    def action_go_back(self) -> None:
        self.app.pop_screen()

    def _apply_preset(self, provider: str, base: str, model: str) -> None:
        self.query_one("#input_api_base", Input).value = base
        self.query_one("#input_model", Input).value = model
        self.query_one("#ai-status-line", Static).update(
            f"Preset sélectionné : [b]{provider.upper()}[/b] ({model})"
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "preset_groq":
            self._apply_preset("remote", "[https://api.groq.com/openai/v1](https://api.groq.com/openai/v1)", "openai/gpt-oss-120b")
        elif btn_id == "preset_or":
            self._apply_preset("remote", "[https://openrouter.ai/api/v1](https://openrouter.ai/api/v1)", "meta-llama/llama-3.3-70b-instruct:free")
        elif btn_id == "preset_gemini":
            self._apply_preset(
                "remote",
                "[https://generativelanguage.googleapis.com/v1beta/openai](https://generativelanguage.googleapis.com/v1beta/openai)",
                "gemini-2.5-flash",
            )
        elif btn_id == "preset_ollama":
            self._apply_preset("ollama", "", "llama3")
        elif btn_id == "btn_save_ai":
            api_base = self.query_one("#input_api_base", Input).value.strip()
            api_key = self.query_one("#input_api_key", Input).value.strip()
            model = self.query_one("#input_model", Input).value.strip()
            provider = "remote" if (api_base or api_key) else "ollama"

            updated = llm_client.configure_llm(
                provider=provider,
                api_key=api_key,
                api_base=api_base or llm_client.DEFAULT_REMOTE_BASE,
                model=model,
            )
            memory.save_ai_settings({
                "provider": updated["provider"],
                "api_key": updated["api_key"],
                "api_base": updated["api_base"],
                "model": updated["model"],
            })
            self.app.notify(
                f"Moteur IA : {updated['effective_provider'].upper()} ({updated['model']})",
                title="Configuration enregistrée",
            )
            self.app.pop_screen()
        elif btn_id == "btn_back_ai":
            self.app.pop_screen()


# ─────────────────────────────────────────────────────────────────────────────
# ECRAN D'INTRO : Séquence des 20 frames animées
# ─────────────────────────────────────────────────────────────────────────────


class IntroScreen(Screen):
    """Joue la séquence d'introduction animée, puis lance GameScreen."""

    BINDINGS = [Binding("enter", "skip_intro", "Passer")]

    def __init__(self, save_data: dict | None = None) -> None:
        super().__init__()
        self.save_data = save_data

    def compose(self) -> ComposeResult:
        with Vertical(id="intro-container"):
            yield Static("", id="intro-text")
            yield Static("", id="intro-image")
            yield Static("[dim][ Entrée pour passer ][/dim]", id="intro-hint")

    def on_mount(self) -> None:
        self.play_intro()

    def action_skip_intro(self) -> None:
        self.app.switch_screen(GameScreen(save_data=self.save_data))

    @work(exclusive=True)
    async def play_intro(self) -> None:
        text_widget = self.query_one("#intro-text", Static)
        image_widget = self.query_one("#intro-image", Static)
        img_width = max(40, self.app.console.width - 12)

        for frame in INTRO_FRAMES:
            full_text = frame["text"]
            image_file = frame.get("image")

            if image_file:
                pixels = load_image(get_assets_path(image_file), width=img_width)
                image_widget.update(pixels)
            else:
                image_widget.update("")

            displayed = ""
            for char in full_text:
                displayed += char
                text_widget.update(displayed)
                await asyncio.sleep(TEXT_SPEED)

            remaining = FRAME_DURATION - (len(full_text) * TEXT_SPEED)
            if remaining > 0:
                await asyncio.sleep(remaining)

        self.app.switch_screen(GameScreen(save_data=self.save_data))


# ─────────────────────────────────────────────────────────────────────────────
# ECRAN DE JEU : HUD permanent + Narration scrollable + Terminal
# ─────────────────────────────────────────────────────────────────────────────


class GameScreen(Screen):
    """L'écran principal du jeu avec moteur d'état temps réel."""

    BINDINGS = [
        Binding("tab", "open_menu", "Menu"),
        Binding("escape", "open_menu", "Menu"),
    ]

    def __init__(self, save_data: dict | None = None) -> None:
        super().__init__()
        self.save_data = save_data or {}
        raw_player = self.save_data.get("player_state")
        if isinstance(raw_player, dict):
            self.player = PlayerState.from_dict(raw_player)
        else:
            self.player = PlayerState(name=self.save_data.get("name", "Héros"))
        self.story_content = ""

    def compose(self) -> ComposeResult:
        with Vertical(id="game-container"):
            yield Static(self.player.format_hud(), id="hud-bar")
            with VerticalScroll(id="story-scroll"):
                yield Static("", id="story-view")
            with Vertical(id="terminal-view"):
                yield RichLog(id="terminal-history", markup=True, auto_scroll=True)
                yield Input(
                    placeholder="> Votre action... ('inv', 'save', 'menu')",
                    id="terminal-input",
                )

    def _refresh_hud(self) -> None:
        self.query_one("#hud-bar", Static).update(self.player.format_hud())

    def on_mount(self) -> None:
        cfg = llm_client.get_llm_config()
        log = self.query_one("#terminal-history", RichLog)
        log.write(
            f"[dim]> Héros : {self.player.name} | IA : {cfg['effective_provider'].upper()} ({cfg['model']})[/dim]"
        )
        self._refresh_hud()
        self.query_one("#terminal-input").focus()

        saved_story = self.save_data.get("story_content", "")
        saved_ctx = self.save_data.get("llm_context", [])
        if saved_story and saved_ctx:
            llm_client.restore_context(saved_ctx)
            self.story_content = saved_story
            self.query_one("#story-view", Static).update(self.story_content)
            self.query_one("#story-scroll", VerticalScroll).scroll_end(animate=False)
            log.write("[dim]> Partie restaurée. Entrez votre prochaine action.[/dim]")
        else:
            llm_client.reset_context()
            self.trigger_ai_action(
                "Le joueur se réveille dans une cave humide. "
                "Il fait noir, il sent l'humidité des pierres. "
                "Une bougie et un briquet de silex sont à portée de main. Décris la scène d'ouverture."
            )

    def save_progress(self) -> None:
        """Sauvegarde l'état du joueur, la narration et le contexte IA sur disque."""
        save_id = self.save_data.get("id")
        if not save_id:
            save_id, self.save_data = memory.create_new_save(self.player.name)
        memory.update_save(
            save_id=save_id,
            story_content=self.story_content,
            llm_context=llm_client.get_context(),
            player_state=self.player,
        )
        self.app.notify(f"Partie sauvegardée (slot {save_id}).", title="Sauvegarde")

    def action_open_menu(self) -> None:
        self.app.push_screen(InGameMenu())

    @work(exclusive=True)
    async def trigger_ai_action(self, prompt_text: str) -> None:
        story = self.query_one("#story-view", Static)
        scroll = self.query_one("#story-scroll", VerticalScroll)
        log = self.query_one("#terminal-history", RichLog)
        inp = self.query_one("#terminal-input", Input)

        inp.disabled = True
        base_content = self.story_content
        current_response = ""

        story.update(f"{base_content}\n\n◄")
        scroll.scroll_end(animate=False)

        try:
            async for event_type, payload in llm_client.generate_turn_stream(
                prompt_text,
                state_summary=self.player.state_context_for_llm(),
            ):
                if event_type == "state":
                    events = apply_turn_effects(self.player, payload)
                    self._refresh_hud()
                    for ev in events:
                        style = "bold red" if "MORT" in ev or ev.startswith("-") else "bold yellow"
                        log.write(f"[{style}]  ⚡ {ev}[/{style}]")
                elif event_type == "token":
                    current_response += payload
                    story.update(f"{base_content}\n\n{current_response}◄")
                    scroll.scroll_end(animate=False)

            self.story_content = f"{base_content}\n\n{current_response}".strip()

            if self.player.is_dead:
                self.story_content += (
                    "\n\n[bold red]══ VOUS AVEZ SUCCOMBÉ À VOS BLESSURES ══[/bold red]\n"
                    "[dim]Tapez 'menu' ou appuyez sur Échap pour quitter ou charger une partie.[/dim]"
                )

            story.update(self.story_content)
            scroll.scroll_end(animate=False)
        finally:
            inp.disabled = False
            inp.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        cmd = event.value.strip()
        if not cmd:
            return

        event.input.value = ""
        low = cmd.lower()

        if low in ("exit", "menu"):
            self.action_open_menu()
            return

        if low in ("save", "sauvegarder"):
            self.save_progress()
            return

        log = self.query_one("#terminal-history", RichLog)

        if low in ("inv", "inventaire", "stats"):
            inv_str = ", ".join(self.player.inventory) if self.player.inventory else "Vide"
            log.write(
                f"[bold cyan]> {self.player.name}[/bold cyan] : "
                f"PV {self.player.hp}/{self.player.max_hp} | Or {self.player.gold} | "
                f"Lieu : {self.player.location} | Sac : [{inv_str}]"
            )
            return

        if self.player.is_dead:
            log.write("[bold red]> Vous êtes mort. Tapez 'menu' pour recommencer.[/bold red]")
            return

        log.write(f"[bold green]>[/bold green] {cmd}")

        story = self.query_one("#story-view", Static)
        scroll = self.query_one("#story-scroll", VerticalScroll)
        self.story_content = f"{self.story_content}\n\n[dim]── {cmd} ──[/dim]"
        story.update(self.story_content)
        scroll.scroll_end(animate=False)

        self.trigger_ai_action(cmd)


# ─────────────────────────────────────────────────────────────────────────────
# ECRAN SAISIE NOM
# ─────────────────────────────────────────────────────────────────────────────


class NameInputScreen(Screen):
    """Saisie du nom du héros avant de lancer l'intro."""

    def compose(self) -> ComposeResult:
        with Vertical(id="main-menu-container"):
            yield Static("Entrez le nom de votre héros :", classes="title-text")
            yield Input(placeholder="Ex: Arthur...", id="name-input")
            yield Button("Annuler", id="btn_cancel", classes="menu-button")

    def on_mount(self) -> None:
        self.query_one("#name-input").focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        name = event.value.strip()
        if name:
            _, save_data = memory.create_new_save(name)
            self.app.switch_screen(IntroScreen(save_data=save_data))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_cancel":
            self.app.pop_screen()


# ─────────────────────────────────────────────────────────────────────────────
# MENU PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────


class MainMenuScreen(Screen):
    """Le menu principal avec navigation au clavier."""

    BINDINGS = [
        Binding("up", "focus_previous", "Haut"),
        Binding("down", "focus_next", "Bas"),
    ]

    def compose(self) -> ComposeResult:
        cfg = llm_client.get_llm_config()
        with Vertical(id="main-menu-container"):
            yield Static(TITLE_ART, classes="title-text")
            yield Static(
                f"[dim]Moteur IA : {cfg['effective_provider'].upper()} ({cfg['model']})[/dim]",
                id="menu-ai-badge",
            )
            yield Button("Nouvelle Partie", id="btn_new", classes="menu-button")
            yield Button("Charger une Partie", id="btn_load", classes="menu-button")
            yield Button("Configuration IA (API / Local)", id="btn_ai_cfg", classes="menu-button")
            yield Button("Quitter", id="btn_quit", classes="menu-button")

    def on_mount(self) -> None:
        self.query_one("#btn_new").focus()

    def on_screen_resume(self) -> None:
        cfg = llm_client.get_llm_config()
        self.query_one("#menu-ai-badge", Static).update(
            f"[dim]Moteur IA : {cfg['effective_provider'].upper()} ({cfg['model']})[/dim]"
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_new":
            self.app.push_screen(NameInputScreen())
        elif event.button.id == "btn_load":
            saves = memory.list_saves()
            if saves:
                latest = saves[0]
                if latest.get("story_content"):
                    self.app.switch_screen(GameScreen(save_data=latest))
                else:
                    self.app.switch_screen(IntroScreen(save_data=latest))
            else:
                self.app.notify("Aucune sauvegarde trouvée.", title="Erreur")
        elif event.button.id == "btn_ai_cfg":
            self.app.push_screen(AISettingsScreen())
        elif event.button.id == "btn_quit":
            self.app.exit()


# ─────────────────────────────────────────────────────────────────────────────
# APPLICATION PRINCIPALE
# ─────────────────────────────────────────────────────────────────────────────


class InfinitaleApp(App):
    """Application principale Textual."""

    CSS_PATH = "styles.tcss"

    def on_mount(self) -> None:
        self.push_screen(MainMenuScreen())