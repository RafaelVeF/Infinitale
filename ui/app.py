import asyncio
from datetime import datetime
import random

import numpy as np
from rich.markup import escape
from rich_pixels import Pixels
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Input, RichLog, Static

from ai import image_generator, llm_client
from core import memory
from core.combat import ENEMIES, CryptDuel, Encounter, Phase
from core.engine import (
    PlayerState,
    apply_turn_effects,
    relation_gauge,
    relation_status,
    stylize_dropcap,
    to_gothic,
)
from data.intro_frames import INTRO_FRAMES
from ui.arena import ArenaScreen
from ui.image_renderer import get_assets_path, get_scene_fallback_path, load_image, load_pixel_array
from ui.scene_animator import (
    build_fade_frames,
    build_transition_frames,
    normalize_ambiance,
    precompute_cinematic_frames,
    precompute_scene_frames,
)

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
# WIDGET D'AMBIANCE : Brume nocturne dérivante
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
# MODALES : Menu, Inventaire, Relations, Magie, Carte, Chronique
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
    """Besace du joueur ; cliquer un objet pré-remplit une action."""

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


class MagicModal(ModalScreen):
    """Grimoire des sorts connus ; cliquer un sort pré-remplit son incantation."""

    BINDINGS = [Binding("escape", "close_modal", "Fermer")]

    def __init__(self, player: PlayerState) -> None:
        super().__init__()
        self.player = player

    def compose(self) -> ComposeResult:
        with Container(id="modal-panel"):
            yield Static(
                f"[bold #a5c4ff]── {to_gothic('Grimoire')} ──[/bold #a5c4ff]\n"
                f"[dim]Mana : [bold #6b93e0]{self.player.mana}/{self.player.max_mana}[/bold #6b93e0] "
                "— Cliquez un sort pour le lancer[/dim]",
                classes="modal-header",
            )
            with VerticalScroll(id="modal-scroll"):
                if not self.player.spells:
                    yield Static("[dim]Aucun sort inscrit dans votre grimoire.[/dim]", classes="modal-empty")
                else:
                    for idx, spell in enumerate(self.player.spells):
                        yield Button(f"- {spell}", id=f"cast_spell_{idx}", classes="item-button")
            yield Button(to_gothic("Fermer"), id="btn_close_magic", classes="menu-button")

    def action_close_modal(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        if btn_id == "btn_close_magic":
            self.dismiss(None)
        elif btn_id.startswith("cast_spell_"):
            idx = int(btn_id.replace("cast_spell_", ""))
            if 0 <= idx < len(self.player.spells):
                self.dismiss(self.player.spells[idx])


class MapModal(ModalScreen):
    """Carte des lieux explorés ; cliquer un lieu pré-remplit le déplacement."""

    BINDINGS = [Binding("escape", "close_modal", "Fermer")]

    def __init__(self, player: PlayerState) -> None:
        super().__init__()
        self.player = player

    def compose(self) -> ComposeResult:
        with Container(id="modal-panel"):
            yield Static(
                f"[bold #a5c4ff]── {to_gothic('Carte des Lieux')} ──[/bold #a5c4ff]\n"
                f"[dim]Position actuelle : [bold #dce6f9]{self.player.location}[/bold #dce6f9][/dim]",
                classes="modal-header",
            )
            with VerticalScroll(id="modal-scroll"):
                for idx, loc in enumerate(self.player.visited_locations):
                    marker = " (actuel)" if loc.lower() == self.player.location.lower() else ""
                    yield Button(f"- {loc}{marker}", id=f"goto_loc_{idx}", classes="item-button")
            yield Button(to_gothic("Fermer"), id="btn_close_map", classes="menu-button")

    def action_close_modal(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id or ""
        if btn_id == "btn_close_map":
            self.dismiss(None)
        elif btn_id.startswith("goto_loc_"):
            idx = int(btn_id.replace("goto_loc_", ""))
            if 0 <= idx < len(self.player.visited_locations):
                self.dismiss(self.player.visited_locations[idx])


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
                f"PV : {self.player.hp_bar(14)} [b]{self.player.hp}/{self.player.max_hp}[/b]   |   "
                f"Mana : {self.player.mana_bar(10)} [b]{self.player.mana}/{self.player.max_mana}[/b]\n"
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
    """Introduction cinématique avec titre dégradé, fondus, effets météo et nommage intégré."""

    BINDINGS = [Binding("escape", "skip_intro", "Passer")]

    def __init__(self, save_data: dict | None = None) -> None:
        super().__init__()
        self.save_data = save_data
        self.hero_name = (save_data or {}).get("name", "")
        self._frames: list[Pixels] = []
        self._frame_idx = 0
        self._name_event = asyncio.Event()
        self._waiting_name = False

    def compose(self) -> ComposeResult:
        with Vertical(id="intro-container"):
            yield Static("", id="intro-image")
            yield Static("", id="intro-text")
            yield Input(
                placeholder="> Écris ton nom...",
                id="intro-name-input",
            )
            yield Static("[dim][ Échap pour passer ][/dim]", id="intro-hint")

    def on_mount(self) -> None:
        self.query_one("#intro-name-input", Input).display = False
        self.set_interval(0.10, self._tick_intro)
        self.play_intro()

    def _tick_intro(self) -> None:
        if self._frames:
            img_widget = self.query_one("#intro-image", Static)
            img_widget.update(self._frames[self._frame_idx % len(self._frames)])
            self._frame_idx = (self._frame_idx + 1) % len(self._frames)

    def _finish_to_game(self) -> None:
        if not self.save_data:
            name = self.hero_name.strip() or "Errant"
            _, self.save_data = memory.create_new_save(name)
        self.app.switch_screen(GameScreen(save_data=self.save_data))

    def action_skip_intro(self) -> None:
        if self._waiting_name:
            return
        self._finish_to_game()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "intro-name-input" and self._waiting_name:
            entered = event.value.strip()
            if not entered:
                return
            self.hero_name = entered
            _, self.save_data = memory.create_new_save(self.hero_name)
            self._waiting_name = False
            event.input.display = False
            self._name_event.set()

    @work(exclusive=True)
    async def play_intro(self) -> None:
        text_widget = self.query_one("#intro-text", Static)
        image_widget = self.query_one("#intro-image", Static)
        name_input = self.query_one("#intro-name-input", Input)

        px_w = max(56, min(110, int(self.app.console.width * 0.72)))
        px_h = max(20, min(38, int(self.app.console.height * 0.85)))
        last_image_file = None
        last_arr = None

        for step in INTRO_FRAMES:
            # 1. Révélation du titre en dégradé
            if step.get("type") == "title":
                self._frames = []
                text_widget.update("")
                gradient = ["#080b14", "#1b2440", "#465d96", "#88a8e8", "#dce6f9", "#88a8e8", "#1b2440", "#000000"]
                for col in gradient:
                    image_widget.update(f"\n\n[bold {col}]{TITLE_ART}[/bold {col}]")
                    await asyncio.sleep(0.32 if col != "#dce6f9" else 1.2)
                image_widget.update("")
                continue

            # 2. Chargement / animation de l'image + fondu d'entrée
            image_file = step.get("image")
            ambiance = step.get("ambiance", "dust")
            camera = step.get("camera", "static")

            if image_file and (image_file != last_image_file or camera != "static"):
                path = get_assets_path(image_file)
                first_arr, anim_frames = await asyncio.to_thread(
                    precompute_cinematic_frames, path, px_w, px_h, ambiance, camera, 24
                )
                last_image_file = image_file
                last_arr = first_arr

                if step.get("fade_in"):
                    self._frames = []
                    for f in await asyncio.to_thread(build_fade_frames, first_arr, True, 7):
                        image_widget.update(f)
                        await asyncio.sleep(0.08)

                self._frames = anim_frames
                self._frame_idx = 0

            # 3. Effet machine à écrire sur le texte
            raw_text = step.get("text", "").format(name=self.hero_name or "Errant")
            displayed = ""
            for char in raw_text:
                displayed += char
                text_widget.update(displayed)
                await asyncio.sleep(TEXT_SPEED)

            # 4. Pause interactive pour demander le nom du héros
            if step.get("ask_name") and not self.hero_name:
                self._waiting_name = True
                self._name_event.clear()
                name_input.display = True
                name_input.value = ""
                name_input.focus()
                await self._name_event.wait()
            else:
                remaining = float(step.get("duration", 3.0)) - (len(raw_text) * TEXT_SPEED)
                if remaining > 0:
                    await asyncio.sleep(remaining)

            # 5. Fondu au noir en fin de plan si demandé
            if step.get("fade_out") and last_arr is not None:
                self._frames = []
                text_widget.update("")
                for f in await asyncio.to_thread(build_fade_frames, last_arr, False, 7):
                    image_widget.update(f)
                    await asyncio.sleep(0.08)
                image_widget.update("")

        self._finish_to_game()


# ─────────────────────────────────────────────────────────────────────────────
# ECRAN DE JEU V2 : Layout 3 colonnes + Viewport animé 10 FPS + Génération IA
# ─────────────────────────────────────────────────────────────────────────────


class GameScreen(Screen):
    """
    Écran de jeu V2 en 3 colonnes :
    - Gauche : Menu vertical (Sac, Relations, Magie, Carte, Chronique, Régénérer, Sauver, Menu)
    - Centre : Grand viewport pixel art animé + Narration scrollable + Saisie
    - Droite : Fiche personnage + Journal système
    """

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

        # État du moteur d'animation de scène
        self._scene_refresh_pending = False
        self._scene_frames: list[Pixels] = []
        self._transition_frames: list[Pixels] = []
        self._current_arr: np.ndarray | None = None
        self._frame_idx = 0
        self._art_status = "chargement..."

    def compose(self) -> ComposeResult:
        yield AmbientFogBar(id="ambient-fog")
        with Horizontal(id="game-main"):
            # ── Colonne 1 (Gauche) : Menu intuitif vertical ──────────
            with Vertical(id="left-menu"):
                yield Static(f"[bold #a5c4ff]{to_gothic('Infinitale')}[/bold #a5c4ff]", id="side-brand")
                yield Button(to_gothic("Inventaire"), id="btn_quick_inv", classes="side-btn")
                yield Button(to_gothic("Relations"), id="btn_quick_rel", classes="side-btn")
                yield Button(to_gothic("Magie"), id="btn_quick_magic", classes="side-btn")
                yield Button(to_gothic("Carte"), id="btn_quick_map", classes="side-btn")
                yield Button(to_gothic("Chronique"), id="btn_quick_char", classes="side-btn")
                yield Button(to_gothic("Regenerer"), id="btn_regen_art", classes="side-btn")
                yield Button(to_gothic("Sauver"), id="btn_quick_save", classes="side-btn")
                yield Button(to_gothic("Menu"), id="btn_quick_menu", classes="side-btn")

            # ── Colonne 2 (Centre) : Grand Viewport + Narration + Saisie
            with Vertical(id="center-pane"):
                with Container(id="scene-frame"):
                    yield Static("", id="scene-image")
                with VerticalScroll(id="story-scroll"):
                    yield Static("", id="story-view")
                yield Static("", id="dialogue-banner")
                yield Input(
                    placeholder="> Décrivez votre action... ('sac', 'magie', 'carte', 'arène', 'regen', 'menu')",
                    id="terminal-input",
                )

            # ── Colonne 3 (Droite) : Fiche Perso + Historique ────────
            with Vertical(id="right-pane"):
                yield Static(self.player.format_hud_card(), id="hud-card")
                yield RichLog(id="terminal-history", markup=True, auto_scroll=True)

    def _refresh_hud(self) -> None:
        self.query_one("#hud-card", Static).update(
            self.player.format_hud_card(art_status=self._art_status)
        )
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
            inp.placeholder = "> Décrivez votre action... ('sac', 'magie', 'carte', 'arène', 'regen', 'menu')"

    def _viewport_pixel_size(self) -> tuple[int, int]:
        """Calcule la résolution pixel art (largeur, hauteur) adaptée au viewport central."""
        console_w = max(80, self.app.console.width)
        console_h = max(24, self.app.console.height)
        px_w = max(48, min(116, int(console_w * 0.52)))
        # rich-pixels utilise 2 pixels verticaux par ligne de terminal
        px_h = max(18, min(42, int(console_h * 0.85)))
        return px_w, px_h

    def _tick_scene(self) -> None:
        """Affiche la frame suivante de l'animation de scène (~10 FPS, zéro calcul)."""
        img_widget = self.query_one("#scene-image", Static)
        if self._transition_frames:
            img_widget.update(self._transition_frames.pop(0))
            return
        if self._scene_frames:
            img_widget.update(self._scene_frames[self._frame_idx % len(self._scene_frames)])
            self._frame_idx = (self._frame_idx + 1) % len(self._scene_frames)

    @work(exclusive=True, group="scene_art")
    async def refresh_scene_async(self, force_regenerate: bool = False) -> None:
        """Génère/charge l'image de scène et précalcule sa boucle animée en arrière-plan."""
        ambiance = normalize_ambiance(self.player.ambiance, self.player.scene_tag)
        local_only = bool(self.player.dialogue_with) and not force_regenerate
        if local_only:
            self._scene_refresh_pending = True
            if self._current_arr is not None:
                return
            img_path = get_scene_fallback_path(self.player.scene_tag)
            source = "local"
        else:
            self._scene_refresh_pending = False
            self._art_status = f"{ambiance} (génération...)"
            self._refresh_hud()
            img_path, source = await image_generator.fetch_scene_image(
                prompt=self.player.image_prompt,
                scene_tag=self.player.scene_tag,
                location=self.player.location,
                ambiance=ambiance,
                force_regenerate=force_regenerate,
            )

        px_w, px_h = self._viewport_pixel_size()
        new_arr = await asyncio.to_thread(load_pixel_array, img_path, px_w, px_h, True)
        new_frames = await asyncio.to_thread(precompute_scene_frames, new_arr, ambiance, 24)

        if self._current_arr is not None:
            trans = await asyncio.to_thread(build_transition_frames, self._current_arr, new_arr, 6)
            self._transition_frames = trans

        self._current_arr = new_arr
        self._scene_frames = new_frames
        self._frame_idx = 0
        self._art_status = f"{ambiance} [{source}]"
        self._refresh_hud()

    def on_mount(self) -> None:
        cfg = llm_client.get_llm_config()
        log = self.query_one("#terminal-history", RichLog)
        log.write(f"[dim]IA : {cfg['effective_provider'].upper()} ({cfg['model']})[/dim]")
        self._refresh_hud()
        self.set_interval(0.10, self._tick_scene)
        self.refresh_scene_async(force_regenerate=False)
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

    def _prefill_input(self, text: str | None) -> None:
        inp = self.query_one("#terminal-input", Input)
        if text:
            inp.value = text
            inp.cursor_position = len(inp.value)
        inp.focus()

    def _on_inventory_selected(self, item_name: str | None) -> None:
        self._prefill_input(f"J'utilise {item_name} " if item_name else None)

    def _on_spell_selected(self, spell_name: str | None) -> None:
        self._prefill_input(f"Je lance le sort {spell_name} " if spell_name else None)

    def _on_map_selected(self, loc_name: str | None) -> None:
        if loc_name and loc_name.lower() != self.player.location.lower():
            self._prefill_input(f"Je retourne vers {loc_name}")
        else:
            self.query_one("#terminal-input", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "btn_quick_inv":
            self.app.push_screen(InventoryModal(self.player), self._on_inventory_selected)
        elif btn_id == "btn_quick_rel":
            self.app.push_screen(RelationsModal(self.player))
        elif btn_id == "btn_quick_magic":
            self.app.push_screen(MagicModal(self.player), self._on_spell_selected)
        elif btn_id == "btn_quick_map":
            self.app.push_screen(MapModal(self.player), self._on_map_selected)
        elif btn_id == "btn_quick_char":
            self.app.push_screen(CharacterModal(self.player))
        elif btn_id == "btn_regen_art":
            self.refresh_scene_async(force_regenerate=True)
        elif btn_id == "btn_quick_save":
            self.save_progress()
        elif btn_id == "btn_quick_menu":
            self.action_open_menu()

    def _finish_encounter(self, encounter: Encounter, duel: CryptDuel | None) -> None:
        if duel is None:
            return
        self.player.inventory[:] = duel.inventory
        self.player.hp = duel.hp
        self.player.mana = duel.mana
        self.player.is_dead = duel.hp <= 0
        if duel.phase is Phase.VICTORY:
            result = f"Tu as vaincu {encounter.name}."
        elif self.player.is_dead:
            result = f"Tu as succombé face à {encounter.name}."
        else:
            result = f"Tu as quitté le combat face à {encounter.name}."
        self.player.history.append(f"[Tour {self.player.turn}] Combat : {result}")
        self.player.history = self.player.history[-60:]
        self.story_content = f"{self.story_content}\n\n{escape(result)}"
        self.query_one("#story-view", Static).update(self.story_content)
        self.query_one("#story-scroll", VerticalScroll).scroll_end(animate=False)
        self._refresh_hud()
        self._refresh_dialogue_ui()
        self.query_one("#terminal-input", Input).focus()

    @work(exclusive=True, group="llm_turn")
    async def trigger_ai_action(self, prompt_text: str) -> None:
        story = self.query_one("#story-view", Static)
        scroll = self.query_one("#story-scroll", VerticalScroll)
        log = self.query_one("#terminal-history", RichLog)
        inp = self.query_one("#terminal-input", Input)

        inp.disabled = True
        base_content = self.story_content
        current_response = ""
        encounter = None
        recent_combat = next((entry for entry in reversed(self.player.history)
                              if "] Combat : " in entry), "")
        summary = self.player.state_context_for_llm()
        if recent_combat:
            summary += f"\n{recent_combat}"

        story.update(f"{base_content}\n\n[#88a8e8]_[/#88a8e8]")
        scroll.scroll_end(animate=False)

        try:
            async for event_type, payload in llm_client.generate_turn_stream(
                prompt_text,
                state_summary=summary,
            ):
                if event_type == "state":
                    encounter = Encounter.from_payload(payload.get("encounter"))
                    if encounter is not None:
                        payload = dict(payload, hp_delta=0, mana_delta=0, game_over=False)
                    events, scene_changed = apply_turn_effects(self.player, payload)
                    self._refresh_hud()
                    self._scene_refresh_pending |= scene_changed
                    if self._scene_refresh_pending and not self.player.dialogue_with and encounter is None:
                        self.refresh_scene_async(force_regenerate=False)
                    for ev in events:
                        color = "#d9536f" if ("MORT" in ev or ev.startswith("-")) else "#c4a862"
                        if ev.startswith(("Relation", "Rencontre", "Identité", "Dialogue", "+ Sort")):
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

        if encounter is not None and not self.player.is_dead and self.is_current:
            duel = CryptDuel(hp=self.player.hp, max_hp=self.player.max_hp, mana=self.player.mana,
                             max_mana=self.player.max_mana, pattern_offset=ENEMIES.index(encounter.kind),
                             inventory=list(self.player.inventory), message=f"{encounter.name} s'avance.")
            self.app.push_screen(
                ArenaScreen(encounter, duel),
                lambda result: self._finish_encounter(encounter, result),
            )

    def on_input_submitted(self, event: Input.Submitted) -> None:
        cmd = event.value.strip()
        if not cmd:
            return

        event.input.value = ""
        low = cmd.lower()

        if low in ("arene", "arène"):
            self.app.push_screen(ArenaScreen(duel=CryptDuel(inventory=list(self.player.inventory))))
            return
        if low in ("exit", "menu"):
            self.action_open_menu()
            return
        if low in ("save", "sauvegarder"):
            self.save_progress()
            return
        if low in ("inv", "inventaire", "sac"):
            self.app.push_screen(InventoryModal(self.player), self._on_inventory_selected)
            return
        if low in ("rel", "relations", "pnj"):
            self.app.push_screen(RelationsModal(self.player))
            return
        if low in ("magie", "sorts", "grimoire"):
            self.app.push_screen(MagicModal(self.player), self._on_spell_selected)
            return
        if low in ("carte", "map"):
            self.app.push_screen(MapModal(self.player), self._on_map_selected)
            return
        if low in ("stats", "perso", "chronique"):
            self.app.push_screen(CharacterModal(self.player))
            return
        if low in ("regen", "regenerer", "image"):
            self.refresh_scene_async(force_regenerate=True)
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
            self.app.switch_screen(IntroScreen())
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