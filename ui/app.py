import asyncio
from datetime import datetime
import random

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Input, RichLog, Static

from ai import llm_client
from core import memory
from core.engine import (
    PlayerState,
    apply_turn_effects,
    relation_gauge,
    relation_status,
    stylize_dropcap,
    to_gothic,
)
from data.intro_frames import INTRO_FRAMES
from ui.image_renderer import get_assets_path, load_image, load_scene_image

FRAME_DURATION = 3.0
TEXT_SPEED = 0.03

TITLE_ART = r"""
  ___        __  _         _  _         _       
 |_ _|_ __  / _|(_) _ __  (_)| |_  __ _ | |  ___ 
  | | | '_ \| |_ | || '_ \ | || __|/ _` || | / _ \
  | | | | | |  _|| || | | || || |_| (_| || ||  __/
 |___||_| |_||_| |_||_| |_||_| \__|\__,_||_| \___|
"""

GLOW_CYCLE = ["#dce6f9", "#a5c4ff", "#7aa2f7", "#8da4d6", "#a5c4ff"]
FOG_GLYPHS = [" ", " ", " ", " ", "░", "▒", "·", ".", " "]


# ─────────────────────────────────────────────────────────────────────────────
# WIDGET D'AMBIANCE : Brume nocturne & poussière froide
# ─────────────────────────────────────────────────────────────────────────────


class AmbientFogBar(Static):
    """Bandeau atmosphérique sombre (brume nocturne dérivante, sans emoji)."""

    def __init__(self, **kwargs) -> None:
        super().__init__("", **kwargs)
        self._tick = 0
        self._seed_strip = [random.choice(FOG_GLYPHS) for _ in range(160)]

    def on_mount(self) -> None:
        self.set_interval(0.4, self._tick_fog)
        self._tick_fog()

    def _tick_fog(self) -> None:
        self._tick += 1
        width = max(40, self.size.width or 100)
        offset = self._tick % len(self._seed_strip)
        chars = []
        for i in range(width):
            ch = self._seed_strip[(i + offset) % len(self._seed_strip)]
            if ch == "·" and (i + self._tick) % 4 == 0:
                chars.append("[#88a8e8]·[/#88a8e8]")
            elif ch == ".":
                chars.append("[#2a3554].[/#2a3554]")
            elif ch in ("░", "▒"):
                chars.append(f"[#0e1222]{ch}[/#0e1222]")
            else:
                chars.append(" ")
        self.update("".join(chars))


# ─────────────────────────────────────────────────────────────────────────────
# MODALES : Menu en jeu, Inventaire, Relations PNJ, Chronique
# ─────────────────────────────────────────────────────────────────────────────


class InGameMenu(ModalScreen):
    """Menu pause en jeu : Retour au Menu ramène à l'écran titre."""

    BINDINGS = [Binding("escape", "dismiss_menu", "Fermer")]

    def compose(self) -> ComposeResult:
        with Container(id="menu-dialog"):
            yield Static(f"[bold #a5c4ff]── {to_gothic('Menu')} ──[/bold #a5c4ff]\n", classes="title-text")
            yield Button(to_gothic("Continuer"), id="btn_continue", classes="menu-button")
            yield Button(to_gothic("Sauvegarder"), id="btn_save", classes="menu-button")
            yield Button(to_gothic("Configuration IA"), id="btn_ai", classes="menu-button")
            yield Button(to_gothic("Retour au Menu"), id="btn_to_main", classes="menu-button")

    def action_dismiss_menu(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_continue":
            self.dismiss(None)
        elif event.button.id == "btn_save":
            self.dismiss("save")
        elif event.button.id == "btn_ai":
            self.app.push_screen(AISettingsScreen())
        elif event.button.id == "btn_to_main":
            self.dismiss("main_menu")


class InventoryModal(ModalScreen):
    """Affiche la besace du joueur ; cliquer sur un objet pré-remplit une action."""

    BINDINGS = [Binding("escape", "close_modal", "Fermer")]

    def __init__(self, player: PlayerState) -> None:
        super().__init__()
        self.player = player

    def compose(self) -> ComposeResult:
        with Container(id="modal-panel"):
            yield Static(
                f"[bold #a5c4ff]── {to_gothic('Besace de ' + self.player.name)} ──[/bold #a5c4ff]\n"
                f"[dim]Or : [bold #c4a862]{self.player.gold} po[/bold #c4a862] — Cliquez un objet pour l'utiliser[/dim]",
                classes="modal-header",
            )
            with VerticalScroll(id="modal-scroll"):
                if not self.player.inventory:
                    yield Static("[dim]Votre besace est vide.[/dim]", classes="modal-empty")
                else:
                    for idx, item in enumerate(self.player.inventory):
                        yield Button(f"- {item}", id=f"use_item_{idx}", classes="item-button")
            yield Button(to_gothic("Fermer"), id="btn_close_inv", classes="menu-button")

    def action_close_modal(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        if btn_id == "btn_close_inv":
            self.dismiss(None)
        elif btn_id.startswith("use_item_"):
            idx = int(btn_id.replace("use_item_", ""))
            if 0 <= idx < len(self.player.inventory):
                self.dismiss(self.player.inventory[idx])


class RelationsModal(ModalScreen):
    """Graphe des relations avec les PNJ et créatures rencontrés."""

    BINDINGS = [Binding("escape", "close_modal", "Fermer")]

    def __init__(self, player: PlayerState) -> None:
        super().__init__()
        self.player = player

    def compose(self) -> ComposeResult:
        with Container(id="modal-panel"):
            yield Static(
                f"[bold #a5c4ff]── {to_gothic('Relations')} ──[/bold #a5c4ff]\n"
                "[dim]Alliances, méfiances et rancunes enregistrées.[/dim]",
                classes="modal-header",
            )
            with VerticalScroll(id="modal-scroll"):
                if not self.player.relations:
                    yield Static(
                        "[dim]Aucune rencontre notable enregistrée.[/dim]",
                        classes="modal-empty",
                    )
                else:
                    sorted_rels = sorted(
                        self.player.relations.items(),
                        key=lambda kv: kv[1].get("score", 0),
                        reverse=True,
                    )
                    for npc, info in sorted_rels:
                        score = int(info.get("score", 0))
                        note = info.get("note", "")
                        label, color = relation_status(score)
                        gauge = relation_gauge(score, width=14)
                        note_line = f"\n[dim]  | {note}[/dim]" if note else ""
                        yield Static(
                            f"[bold #dce6f9]{npc}[/bold #dce6f9]  "
                            f"[{color}][b]{label}[/b] ({score:+d})[/{color}]\n"
                            f"  {gauge}{note_line}",
                            classes="rel-card",
                        )
            yield Button(to_gothic("Fermer"), id="btn_close_rel", classes="menu-button")

    def action_close_modal(self) -> None:
        self.app.pop_screen()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_close_rel":
            self.app.pop_screen()


class CharacterModal(ModalScreen):
    """Fiche personnage détaillée et chronique des événements."""

    BINDINGS = [Binding("escape", "close_modal", "Fermer")]

    def __init__(self, player: PlayerState) -> None:
        super().__init__()
        self.player = player

    def compose(self) -> ComposeResult:
        history_lines = "\n".join(f"- {entry}" for entry in reversed(self.player.history))
        with Container(id="modal-panel"):
            yield Static(
                f"[bold #a5c4ff]── {to_gothic('Chronique de ' + self.player.name)} ──[/bold #a5c4ff]",
                classes="modal-header",
            )
            yield Static(
                f"PV : {self.player.hp_bar(16)} [b]{self.player.hp}/{self.player.max_hp}[/b]\n"
                f"Or : [bold #c4a862]{self.player.gold} po[/bold #c4a862]   |   "
                f"Tour : [b]{self.player.turn}[/b]   |   "
                f"Lieu : [bold #88a8e8]{self.player.location}[/bold #88a8e8]",
                id="char-summary",
            )
            yield Static("[dim]Derniers événements :[/dim]", classes="field-label")
            with VerticalScroll(id="modal-scroll"):
                yield Static(history_lines or "[dim]Aucun événement.[/dim]", id="history-list")
            yield Button(to_gothic("Fermer"), id="btn_close_char", classes="menu-button")

    def action_close_modal(self) -> None:
        self.app.pop_screen()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_close_char":
            self.app.pop_screen()


# ─────────────────────────────────────────────────────────────────────────────
# ECRAN MULTI-SLOTS DE SAUVEGARDE
# ─────────────────────────────────────────────────────────────────────────────


class SaveSlotsScreen(Screen):
    """Affiche tous les slots de sauvegarde (charger ou supprimer)."""

    BINDINGS = [Binding("escape", "go_back", "Retour")]

    def compose(self) -> ComposeResult:
        yield AmbientFogBar(id="ambient-fog")
        with Vertical(id="slots-container"):
            yield Static(f"[bold #a5c4ff]── {to_gothic('Slots de Sauvegarde')} ──[/bold #a5c4ff]", classes="title-text")
            with VerticalScroll(id="slots-scroll"):
                yield Static("", id="slots-placeholder")
            with Horizontal(classes="preset-row"):
                yield Button(to_gothic("Nouvelle Partie"), id="btn_slot_new", classes="menu-button")
                yield Button(to_gothic("Retour"), id="btn_slot_back", classes="menu-button")

    def on_mount(self) -> None:
        self._populate_slots()

    def _populate_slots(self) -> None:
        scroll = self.query_one("#slots-scroll", VerticalScroll)
        scroll.remove_children()
        saves = memory.list_saves()

        if not saves:
            scroll.mount(Static("[dim]Aucune sauvegarde disponible.[/dim]", classes="modal-empty"))
            return

        for save in saves:
            sid = str(save.get("id", ""))
            ps = save.get("player_state") or {}
            hero = ps.get("name") or save.get("name", "Héros")
            hp = ps.get("hp", 20)
            max_hp = ps.get("max_hp", 20)
            turn = ps.get("turn", 1)
            loc = ps.get("location", "Inconnu")
            ts = int(save.get("updated_at", 0))
            date_str = datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M") if ts else "-"

            card = Horizontal(
                Static(
                    f"[bold #dce6f9]{hero}[/bold #dce6f9]  [dim]({date_str})[/dim]\n"
                    f"PV [b]{hp}/{max_hp}[/b]  |  Tour [b]{turn}[/b]  |  "
                    f"[#88a8e8]{loc}[/#88a8e8]",
                    classes="save-info",
                ),
                Button(to_gothic("Charger"), id=f"load_slot_{sid}", classes="slot-btn-load"),
                Button("Suppr.", id=f"del_slot_{sid}", classes="slot-btn-del"),
                classes="save-card",
            )
            scroll.mount(card)

    def action_go_back(self) -> None:
        self.app.pop_screen()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        if btn_id == "btn_slot_back":
            self.app.pop_screen()
        elif btn_id == "btn_slot_new":
            self.app.push_screen(NameInputScreen())
        elif btn_id.startswith("load_slot_"):
            sid = btn_id.replace("load_slot_", "")
            data = memory.load_save(sid)
            if data:
                if data.get("story_content"):
                    self.app.switch_screen(GameScreen(save_data=data))
                else:
                    self.app.switch_screen(IntroScreen(save_data=data))
        elif btn_id.startswith("del_slot_"):
            sid = btn_id.replace("del_slot_", "")
            if memory.delete_save(sid):
                self.app.notify(f"Sauvegarde {sid} supprimée.", title="Slots")
                self._populate_slots()


# ─────────────────────────────────────────────────────────────────────────────
# ECRAN CONFIGURATION IA
# ─────────────────────────────────────────────────────────────────────────────


class AISettingsScreen(Screen):
    """Permet de basculer entre Ollama local et une API distante gratuite."""

    BINDINGS = [Binding("escape", "go_back", "Retour")]

    def compose(self) -> ComposeResult:
        cfg = llm_client.get_llm_config()
        yield AmbientFogBar(id="ambient-fog")
        with Vertical(id="settings-container"):
            yield Static(f"[bold #a5c4ff]── {to_gothic('Configuration IA')} ──[/bold #a5c4ff]", classes="title-text")
            yield Static(
                f"Mode actif : [b]{cfg['effective_provider'].upper()}[/b]  |  Modèle : [b]{cfg['model']}[/b]",
                id="ai-status-line",
            )
            with Horizontal(classes="preset-row"):
                yield Button("Groq (Gratuit)", id="preset_groq", classes="preset-button")
                yield Button("OpenRouter", id="preset_or", classes="preset-button")
                yield Button("Gemini OpenAI", id="preset_gemini", classes="preset-button")
                yield Button("Ollama Local", id="preset_ollama", classes="preset-button")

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
                yield Button(to_gothic("Enregistrer"), id="btn_save_ai", classes="menu-button")
                yield Button(to_gothic("Retour"), id="btn_back_ai", classes="menu-button")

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
# ECRAN DE JEU : Noir abyssal, lettrines gothiques et phases de dialogue
# ─────────────────────────────────────────────────────────────────────────────


class GameScreen(Screen):
    """Écran de jeu principal : Chronique à gauche, Visuel + Fiche + Journal à droite."""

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
        self._last_scene_tag = ""

    def compose(self) -> ComposeResult:
        yield AmbientFogBar(id="ambient-fog")
        with Horizontal(id="game-main"):
            with Vertical(id="left-pane"):
                with VerticalScroll(id="story-scroll"):
                    yield Static("", id="story-view")
                with Horizontal(id="quick-actions"):
                    yield Button(to_gothic("Sac"), id="btn_quick_inv", classes="quick-btn")
                    yield Button(to_gothic("Relations"), id="btn_quick_rel", classes="quick-btn")
                    yield Button(to_gothic("Chronique"), id="btn_quick_char", classes="quick-btn")
                    yield Button(to_gothic("Sauver"), id="btn_quick_save", classes="quick-btn")
                    yield Button(to_gothic("Menu"), id="btn_quick_menu", classes="quick-btn")
                yield Static("", id="dialogue-banner")
                yield Input(
                    placeholder="> Décrivez votre action... ('sac', 'rel', 'save', 'menu')",
                    id="terminal-input",
                )

            with Vertical(id="right-pane"):
                with Container(id="scene-frame"):
                    yield Static("", id="scene-image")
                yield Static(self.player.format_hud_card(), id="hud-card")
                yield RichLog(id="terminal-history", markup=True, auto_scroll=True)

    def _refresh_hud(self) -> None:
        self.query_one("#hud-card", Static).update(self.player.format_hud_card())
        self._refresh_dialogue_ui()

    def _refresh_dialogue_ui(self) -> None:
        """Met à jour le bandeau et les couleurs si le joueur est en phase de dialogue."""
        banner = self.query_one("#dialogue-banner", Static)
        inp = self.query_one("#terminal-input", Input)
        story_scroll = self.query_one("#story-scroll", VerticalScroll)

        if self.player.dialogue_with:
            npc = self.player.dialogue_with
            rel_info = next(
                (v for k, v in self.player.relations.items() if k.lower() == npc.lower()),
                None,
            )
            status_suffix = ""
            if rel_info is not None:
                lbl, col = relation_status(int(rel_info.get("score", 0)))
                status_suffix = f"  [{col}]({lbl})[/{col}]"

            banner.update(
                f"[bold #a5c4ff]{to_gothic('Dialogue')}[/bold #a5c4ff]  —  "
                f"[bold #dce6f9]{npc}[/bold #dce6f9]{status_suffix}"
            )
            banner.add_class("visible")
            inp.add_class("in-dialogue")
            story_scroll.add_class("in-dialogue")
            inp.placeholder = f"> Parler à {npc}..."
        else:
            banner.update("")
            banner.remove_class("visible")
            inp.remove_class("in-dialogue")
            story_scroll.remove_class("in-dialogue")
            inp.placeholder = "> Décrivez votre action... ('sac', 'rel', 'save', 'menu')"

    def _refresh_scene_image(self, force: bool = False) -> None:
        tag = self.player.scene_tag or "cave"
        if not force and tag == self._last_scene_tag:
            return
        self._last_scene_tag = tag
        img_width = max(28, int(self.app.console.width * 0.30))
        pixels = load_scene_image(tag, width=img_width, max_height=16)
        self.query_one("#scene-image", Static).update(pixels)

    def on_mount(self) -> None:
        cfg = llm_client.get_llm_config()
        log = self.query_one("#terminal-history", RichLog)
        log.write(f"[dim]IA : {cfg['effective_provider'].upper()} ({cfg['model']})[/dim]")
        self._refresh_hud()
        self._refresh_scene_image(force=True)
        self.query_one("#terminal-input").focus()

        saved_story = self.save_data.get("story_content", "")
        saved_ctx = self.save_data.get("llm_context", [])
        if saved_story and saved_ctx:
            llm_client.restore_context(saved_ctx)
            self.story_content = saved_story
            self.query_one("#story-view", Static).update(self.story_content)
            self.query_one("#story-scroll", VerticalScroll).scroll_end(animate=False)
            log.write("[#88a8e8]Partie restaurée.[/#88a8e8]")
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

    def _on_menu_closed(self, action: str | None) -> None:
        if action == "save":
            self.save_progress()
        elif action == "main_menu":
            self.app.switch_screen(MainMenuScreen())

    def action_open_menu(self) -> None:
        self.app.push_screen(InGameMenu(), self._on_menu_closed)

    def _on_inventory_item_selected(self, item_name: str | None) -> None:
        inp = self.query_one("#terminal-input", Input)
        if item_name:
            inp.value = f"J'utilise {item_name} "
            inp.cursor_position = len(inp.value)
        inp.focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "btn_quick_inv":
            self.app.push_screen(InventoryModal(self.player), self._on_inventory_item_selected)
        elif btn_id == "btn_quick_rel":
            self.app.push_screen(RelationsModal(self.player))
        elif btn_id == "btn_quick_char":
            self.app.push_screen(CharacterModal(self.player))
        elif btn_id == "btn_quick_save":
            self.save_progress()
        elif btn_id == "btn_quick_menu":
            self.action_open_menu()

    @work(exclusive=True)
    async def trigger_ai_action(self, prompt_text: str) -> None:
        story = self.query_one("#story-view", Static)
        scroll = self.query_one("#story-scroll", VerticalScroll)
        log = self.query_one("#terminal-history", RichLog)
        inp = self.query_one("#terminal-input", Input)

        inp.disabled = True
        base_content = self.story_content
        current_response = ""

        story.update(f"{base_content}\n\n[#88a8e8]_[/#88a8e8]")
        scroll.scroll_end(animate=False)

        try:
            async for event_type, payload in llm_client.generate_turn_stream(
                prompt_text,
                state_summary=self.player.state_context_for_llm(),
            ):
                if event_type == "state":
                    events = apply_turn_effects(self.player, payload)
                    self._refresh_hud()
                    self._refresh_scene_image()
                    for ev in events:
                        color = "#d9536f" if ("MORT" in ev or ev.startswith("-")) else "#c4a862"
                        if ev.startswith(("Relation", "Rencontre", "Identité", "Dialogue")):
                            color = "#a5c4ff"
                        log.write(f"[bold {color}]:: {ev}[/bold {color}]")
                elif event_type == "token":
                    current_response += payload
                    rendered = stylize_dropcap(current_response)
                    story.update(f"{base_content}\n\n{rendered}[#88a8e8]_[/#88a8e8]")
                    scroll.scroll_end(animate=False)

            final_rendered = stylize_dropcap(current_response)
            self.story_content = f"{base_content}\n\n{final_rendered}".strip()

            if self.player.is_dead:
                self.story_content += (
                    "\n\n[bold #d9536f]── VOUS AVEZ SUCCOMBÉ À VOS BLESSURES ──[/bold #d9536f]\n"
                    "[dim]Ouvrez le menu (Échap) pour retourner à l'écran titre.[/dim]"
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

        if low in ("inv", "inventaire", "sac"):
            self.app.push_screen(InventoryModal(self.player), self._on_inventory_item_selected)
            return

        if low in ("rel", "relations", "pnj"):
            self.app.push_screen(RelationsModal(self.player))
            return

        if low in ("stats", "perso", "chronique"):
            self.app.push_screen(CharacterModal(self.player))
            return

        log = self.query_one("#terminal-history", RichLog)

        if self.player.is_dead:
            log.write("[bold #d9536f]> Vous êtes mort. Ouvrez le menu pour recommencer.[/bold #d9536f]")
            return

        log.write(f"[bold #88a8e8]>[/bold #88a8e8] {cmd}")

        story = self.query_one("#story-view", Static)
        scroll = self.query_one("#story-scroll", VerticalScroll)
        prefix = f'"{cmd}"' if self.player.dialogue_with else f"── {cmd} ──"
        color = "#a5c4ff" if self.player.dialogue_with else "#5a6b94"
        self.story_content = f"{self.story_content}\n\n[{color}]{prefix}[/{color}]"
        story.update(self.story_content)
        scroll.scroll_end(animate=False)

        self.trigger_ai_action(cmd)


# ─────────────────────────────────────────────────────────────────────────────
# ECRAN SAISIE NOM
# ─────────────────────────────────────────────────────────────────────────────


class NameInputScreen(Screen):
    """Saisie du nom du héros avant de lancer l'intro."""

    def compose(self) -> ComposeResult:
        yield AmbientFogBar(id="ambient-fog")
        with Vertical(id="main-menu-container"):
            yield Static(to_gothic("Nom de votre heros"), classes="title-text")
            yield Input(placeholder="Ex: Arthur...", id="name-input")
            yield Button(to_gothic("Annuler"), id="btn_cancel", classes="menu-button")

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
    """Le menu principal noir abyssal avec titre luminescent et boutons gothiques."""

    BINDINGS = [
        Binding("up", "focus_previous", "Haut"),
        Binding("down", "focus_next", "Bas"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._glow_idx = 0

    def compose(self) -> ComposeResult:
        cfg = llm_client.get_llm_config()
        yield AmbientFogBar(id="ambient-fog")
        with Vertical(id="main-menu-container"):
            yield Static(TITLE_ART, id="animated-title", classes="title-text")
            yield Static(
                f"[dim]Moteur IA : {cfg['effective_provider'].upper()} ({cfg['model']})[/dim]",
                id="menu-ai-badge",
            )
            yield Button(to_gothic("Nouvelle Partie"), id="btn_new", classes="menu-button")
            yield Button(to_gothic("Charger une Partie"), id="btn_load", classes="menu-button")
            yield Button(to_gothic("Configuration IA"), id="btn_ai_cfg", classes="menu-button")
            yield Button(to_gothic("Quitter"), id="btn_quit", classes="menu-button")

    def on_mount(self) -> None:
        self.query_one("#btn_new").focus()
        self.set_interval(0.55, self._pulse_title)

    def _pulse_title(self) -> None:
        self._glow_idx = (self._glow_idx + 1) % len(GLOW_CYCLE)
        color = GLOW_CYCLE[self._glow_idx]
        self.query_one("#animated-title", Static).update(f"[bold {color}]{TITLE_ART}[/bold {color}]")

    def on_screen_resume(self) -> None:
        cfg = llm_client.get_llm_config()
        self.query_one("#menu-ai-badge", Static).update(
            f"[dim]Moteur IA : {cfg['effective_provider'].upper()} ({cfg['model']})[/dim]"
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_new":
            self.app.push_screen(NameInputScreen())
        elif event.button.id == "btn_load":
            self.app.push_screen(SaveSlotsScreen())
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