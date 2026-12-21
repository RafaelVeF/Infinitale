import asyncio
from datetime import datetime
from time import monotonic
from pathlib import Path
import random

import numpy as np
from rich.markup import escape
from rich.text import Text
from rich_pixels import Pixels
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button as BaseButton, Input, RichLog, Static

from ai import image_generator, llm_client
from core import memory
from core.chronicle import snapshot
from core.encounters import practice_payload, RANKS
from core.combat import ANGEL_NAME, FALLEN_ANGEL, CryptDuel, Encounter, Phase
from core.engine import (
    PlayerState,
    apply_turn_effects,
    relation_status,
    to_gothic,
)
from data.intro_frames import INTRO_FRAMES
from ui.exploration import Landscape, scene_rows, Crest, NAVIGATION, narrative, restore_story, vitals
from ui.arena import ArenaScreen
from ui.chronicle import CharacterModal
from ui.combat_screen import GraphicalCombatScreen
from ui.inventory import InventoryModal
from ui.world_map import MapModal
from ui.theme import Pillar, RunicButton as Button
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

GLOW_CYCLE = ["#d1a96c", "#e7c68b", "#f7e1ae", "#e7c68b"]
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
        with VerticalScroll(id="menu-dialog"):
            yield Static("◆   P A U S E   ◆",classes="modal-header")
            for title,slug in (("Continuer","continue"),("Sauvegarder","save"),
                               ("Configuration IA","ai"),("Écran titre","to_main")):
                yield Button(title,id="btn_"+slug,classes="menu-button")

    def action_dismiss_menu(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: BaseButton.Pressed) -> None:
        if event.button.id == "btn_continue":
            self.dismiss(None)
        elif event.button.id == "btn_save":
            self.dismiss("save")
        elif event.button.id == "btn_ai":
            self.app.push_screen(AISettingsScreen())
        elif event.button.id == "btn_to_main":
            self.dismiss("main_menu")


class MagicModal(ModalScreen):
    """Grimoire des sorts connus ; cliquer un sort pré-remplit son incantation."""

    BINDINGS = [Binding("escape", "close_modal", "Fermer")]

    def __init__(self, player: PlayerState) -> None:
        super().__init__()
        self.player = player

    def compose(self) -> ComposeResult:
        with Container(id="modal-panel"):
            yield Static(f"✧   GRIMOIRE   ✧\n[#91bff8]Mana  {self.player.mana}/{self.player.max_mana}[/]    ·    Choisis un sort à préparer",
                         classes="modal-header")
            with VerticalScroll(id="modal-scroll"):
                if not self.player.spells:
                    yield Static("[dim]Aucun sort inscrit dans votre grimoire.[/dim]", classes="modal-empty")
                else:
                    for idx, spell in enumerate(self.player.spells):
                        yield Button(Text("✧  "+spell), id=f"cast_spell_{idx}", classes="item-button")
            yield Button("Fermer", id="btn_close_magic", classes="menu-button")

    def action_close_modal(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: BaseButton.Pressed) -> None:
        btn_id = event.button.id or ""
        if btn_id == "btn_close_magic":
            self.dismiss(None)
        elif btn_id.startswith("cast_spell_"):
            idx = int(btn_id.replace("cast_spell_", ""))
            if 0 <= idx < len(self.player.spells):
                self.dismiss(self.player.spells[idx])


class RelationsModal(ModalScreen):
    """Graphe des relations avec les PNJ et créatures rencontrés."""

    BINDINGS = [Binding("escape", "close_modal", "Fermer")]

    def __init__(self, player: PlayerState) -> None:
        super().__init__()
        self.player = player

    def compose(self) -> ComposeResult:
        with Container(id="modal-panel"):
            yield Static("◇   RELATIONS   ◇", classes="modal-header")
            with VerticalScroll(id="modal-scroll"):
                if not self.player.relations:
                    yield Static("Tes rencontres marquantes apparaîtront ici.", classes="modal-empty")
                from core.world import key
                for name, info in sorted(self.player.relations.items(),
                                         key=lambda pair: pair[1].get("score",0),reverse=True):
                    score = int(info.get("score",0))
                    label,color = relation_status(score)
                    npc = self.player.world.npcs.get(key(name),{})
                    card = Text(name,style="bold #f6db9d")
                    card.append(f"   {label}  {score:+d}\n",style=color)
                    pos = max(0,min(20,round((score+100)/10)))
                    for i in range(21):
                        card.append("◆" if i==pos else "│" if i==10 else "─",
                                    style=color if i==pos else "#896744")
                    if npc.get("location"):
                        card.append("\n⌖  "+npc["location"],style="#cfad78")
                    if info.get("note"):
                        card.append("\n"+info["note"],style="#ede1ce")
                    yield Static(card,classes="rel-card")
            yield Button("Fermer", id="btn_close_rel", classes="menu-button")

    def action_close_modal(self) -> None:
        self.app.pop_screen()

    def on_button_pressed(self, event: BaseButton.Pressed) -> None:
        if event.button.id == "btn_close_rel":
            self.app.pop_screen()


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

    def on_button_pressed(self, event: BaseButton.Pressed) -> None:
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

    def on_button_pressed(self, event: BaseButton.Pressed) -> None:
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
                from ui.prologue import title_frame
                for tick in range(66):
                    image_widget.update(title_frame(TITLE_ART, px_w, tick/65))
                    await asyncio.sleep(.055)
                image_widget.update("")
                continue

            # 2. Chargement / animation de l'image + fondu d'entrée
            image_file = step.get("image")
            ambiance = step.get("ambiance", "dust")
            camera = step.get("camera", "static")

            if image_file and (image_file != last_image_file or camera != "static"):
                path = get_assets_path(image_file)
                first_arr, anim_frames = await asyncio.to_thread(
                    precompute_cinematic_frames, path, px_w, px_h, ambiance, camera, 42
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
                text_widget.update(Text(displayed,style="#efdab4") + Text("▏",style="#b38b51"))
                await asyncio.sleep(TEXT_SPEED + (.11 if char in ".?!…" else .04 if char == "," else 0))
            text_widget.update(Text(displayed,style="#efdab4"))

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
        self._scene_frames: list = []
        self._transition_frames: list = []
        self._current_arr: np.ndarray | None = None
        self._frame_idx = 0
        self._waiting = False
        self._pulse = 0
        self._scene_path = None
        self._shown_location = None
        self._resize_timer = None
        self._typing_until = 0.0
        self._story_limit = 16

    def compose(self) -> ComposeResult:
        with Horizontal(id="game-main"):
            with VerticalScroll(id="left-menu"):
                yield Crest(id="side-brand")
                for i,(icon,label,key) in enumerate(NAVIGATION):
                    if i==5:
                        yield Static("───  ◆  ───",id="rail-rule")
                    button = Button(f"{icon}  {label}",id="btn_"+key,classes="side-btn")
                    button.tooltip = label
                    yield button
            with Vertical(id="center-pane"):
                yield Static(id="compact-vitals")
                with Container(id="scene-frame"):
                    yield Landscape(id="scene-image")
                with VerticalScroll(id="story-scroll"):
                    yield BaseButton("↑  Lire les passages précédents",id="older-story")
                    yield Static("", id="story-view")
                    yield Static("", id="live-story")
                yield Static("", id="dialogue-banner")
                yield Input(placeholder="Décris ton action…", id="terminal-input")
            with Vertical(id="right-pane"):
                yield Static(id="hud-card")
                with Vertical(id="local-leads"):
                    for i in range(3):
                        yield BaseButton("",id=f"lead-{i}",classes="lead-btn")
                yield RichLog(id="terminal-history", markup=False, wrap=True,
                              min_width=1, max_lines=250, auto_scroll=True)

    def _refresh_hud(self) -> None:
        self.query_one("#hud-card",Static).update(vitals(self.player))
        self.query_one("#compact-vitals",Static).update(vitals(self.player,True))
        self.query_one("#scene-frame").border_title = Text(" ◆  "+self.player.location+"  ◆ ")
        leads = self.player.world.place(self.player.location).get("leads",[])[:3]
        self.query_one("#local-leads").display = bool(leads)
        for i,button in enumerate(self.query(".lead-btn")):
            button.display = i<len(leads)
            if button.display:
                button.label = Text("› "+leads[i],overflow="ellipsis")
                button.tooltip = Text(leads[i])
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
                "[bold #99d6cf]Dialogue  ·  [/]"
                f"[bold #f6e5c4]{escape(npc)}[/]{status_suffix}"
            )
            banner.add_class("visible")
            inp.add_class("in-dialogue")
            story_scroll.add_class("in-dialogue")
            inp.placeholder = f"Parler à {npc}…"
        else:
            banner.update("")
            banner.remove_class("visible")
            inp.remove_class("in-dialogue")
            story_scroll.remove_class("in-dialogue")
            inp.placeholder = "Décris ton action…"

    def _viewport_pixel_size(self) -> tuple[int, int]:
        """Calcule la résolution pixel art (largeur, hauteur) adaptée au viewport central."""
        area = self.query_one("#scene-image", Static).content_size
        px_w = area.width or int(self.app.console.width*.52)
        px_h = 2*area.height if area.height else int(self.app.console.height*.85)
        px_w = max(16,min(180,px_w))
        px_h = max(8,min(96,px_h))
        return px_w, px_h

    def _tick_scene(self) -> None:
        """Affiche la frame suivante de l'animation de scène (~10 FPS, zéro calcul)."""
        if not self.is_current:
            return
        if self._waiting:
            self._pulse += 1
            if self._pulse%3==0:
                dots = ("·  ","·· ","···"," ··","  ·","   ")[self._pulse//3%6]
                self.query_one("#terminal-input").border_title = f" Le récit se tisse {dots} "
        if monotonic() < self._typing_until:
            return
        img_widget = self.query_one(Landscape)
        if self._transition_frames:
            img_widget.show(self._transition_frames.pop(0))
        elif self._scene_frames:
            img_widget.show(self._scene_frames[self._frame_idx % len(self._scene_frames)])
            self._frame_idx = (self._frame_idx + 1) % len(self._scene_frames)

    def on_key(self,event):
        if self.is_current:
            self._typing_until = monotonic()+.65

    def on_input_changed(self,event: Input.Changed):
        if event.input.id == "terminal-input":
            self._typing_until = monotonic()+.65

    @work(exclusive=True, group="scene_art")
    async def refresh_scene_async(self, force_regenerate: bool = False, cached_only: bool = False) -> None:
        """Génère/charge l'image de scène et précalcule sa boucle animée en arrière-plan."""
        ambiance = normalize_ambiance(self.player.ambiance, self.player.scene_tag)
        location = self.player.location
        self.player.ensure_scene_prompt()
        scene_key = (self.player.scene_tag, self.player.image_prompt, ambiance)
        self.player.remember_scene()
        cached = None if force_regenerate else image_generator.find_cached_scene(
            location, self.player.world.place(location)["scene"]
        )
        local_only = bool(self.player.dialogue_with) and not force_regenerate and not cached
        if local_only:
            self._scene_refresh_pending = True
            if self._current_arr is not None and location == self._shown_location:
                return
            img_path = get_scene_fallback_path(self.player.scene_tag)
            source = "local"
        elif cached or cached_only:
            self._scene_refresh_pending = False
            img_path = cached or get_scene_fallback_path(self.player.scene_tag)
            source = "cache" if cached else "local"
        else:
            self._scene_refresh_pending = False
            self.query_one("#scene-frame").border_subtitle = " Le lieu se dessine… "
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
        if self._current_arr is None and self.player.location == location:
            self.query_one(Landscape).show(scene_rows(new_arr))
        new_frames = await asyncio.to_thread(precompute_scene_frames, new_arr, ambiance, 24, scene_rows)

        trans = []
        if self._current_arr is not None:
            trans = await asyncio.to_thread(build_transition_frames, self._current_arr, new_arr, 6, scene_rows)

        current = (self.player.scene_tag, self.player.image_prompt,
                   normalize_ambiance(self.player.ambiance, self.player.scene_tag))
        if self.player.location != location or current != scene_key:
            return
        if Path(img_path).name.startswith("scene_"):
            self.player.remember_scene(Path(img_path).name)
        self._transition_frames = trans
        self._current_arr = new_arr
        self._scene_frames = new_frames
        self._frame_idx = 0
        self._scene_path = img_path
        self._shown_location = location
        self.query_one("#scene-frame").border_subtitle = " Illustration locale " if source.startswith("fallback") else ""
        self._refresh_hud()
        if self._viewport_pixel_size() != (px_w,px_h):
            self._fit_scene()

    def on_resize(self) -> None:
        self.set_class(self.size.width < 101 or self.size.height < 26, "tight")
        narrow = self.size.width < 73
        self.set_class(narrow, "narrow")
        for button,(icon,label,_) in zip(self.query(".side-btn"),NAVIGATION):
            button.label = icon if narrow else f"{icon}  {label}"
        self.set_class(self.size.height < 34, "short")
        if self._resize_timer:
            self._resize_timer.stop()
        self._resize_timer = self.set_timer(.25,self._fit_scene)

    @work(exclusive=True,group="scene_resize")
    async def _fit_scene(self):
        path = self._scene_path
        if not path or self._current_arr is None:
            return
        w,h = self._viewport_pixel_size()
        if self._current_arr.shape[:2]==(h,w):
            return
        ambiance = normalize_ambiance(self.player.ambiance,self.player.scene_tag)
        arr = await asyncio.to_thread(load_pixel_array,path,w,h,True)
        frames = await asyncio.to_thread(precompute_scene_frames,arr,ambiance,24,scene_rows)
        if path == self._scene_path and (w,h)==self._viewport_pixel_size():
            self._transition_frames = []
            self._scene_frames,self._current_arr,self._frame_idx = frames,arr,0

    def on_mount(self) -> None:
        self.query_one("#hud-card").border_title = " Voyageur "
        self.query_one("#terminal-history").border_title = " Journal "
        self.query_one("#local-leads").border_title = " Pistes "
        self.query_one("#story-scroll").border_title = " Récit "
        self.query_one("#terminal-input").border_title = " À toi de jouer "
        self.query_one("#btn_regen_art").tooltip = "Générer une nouvelle illustration du lieu"
        log = self.query_one("#terminal-history", RichLog)
        for entry in self.player.history[-8:]:
            log.write(Text(entry,style="#bda989"))
        self._refresh_hud()
        self.set_interval(0.14, self._tick_scene)
        self.refresh_scene_async(force_regenerate=False)
        self.query_one("#terminal-input").focus()

        saved_story = self.save_data.get("story_content", "")
        saved_ctx = self.save_data.get("llm_context", [])
        if saved_story and saved_ctx:
            llm_client.restore_context(saved_ctx)
            self.story_content = restore_story(saved_story)
            self._paint_story()
            self.query_one("#story-scroll", VerticalScroll).scroll_end(animate=False)
            log.write(Text("◆ Partie restaurée",style="#edc27a"))
        else:
            llm_client.reset_context()
            self.trigger_ai_action(
                "Le joueur se réveille dans une cave humide. "
                "Il fait noir, il sent l'humidité des pierres. "
                "Une bougie et un briquet de silex sont à portée de main. Décris la scène d'ouverture.", opening=True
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
        field = self.query_one("#terminal-input", Input)
        field.focus()
        self._refresh_hud()
        if item_name and not field.disabled:
            field.post_message(Input.Submitted(field, f"J'utilise {item_name}."))

    def _on_spell_selected(self, spell_name: str | None) -> None:
        self._prefill_input(f"Je lance le sort {spell_name} " if spell_name else None)

    def _on_map_selected(self, loc_name: str | None) -> None:
        field = self.query_one("#terminal-input", Input)
        field.focus()
        if not loc_name or field.disabled:
            return
        route = self.player.fast_travel(loc_name)
        if not route:
            return
        line = f"Tu suis le chemin connu jusqu’à {route[-1]}."
        self.story_content = f"{self.story_content}\n\n{escape(line)}"
        self._paint_story()
        self.query_one("#story-scroll", VerticalScroll).scroll_end(animate=False)
        self.query_one("#terminal-history", RichLog).write(Text(" → ".join(route), style="#e7c68b"))
        self._refresh_hud()
        self._refresh_dialogue_ui()
        self.refresh_scene_async()

    def _paint_story(self, older=False):
        # Keep the whole save, but lay out just the latest exchanges on each turn.
        self._story_limit = self._story_limit+24 if older else 16
        parts = self.story_content.rsplit("\n\n",self._story_limit)
        more = len(parts)>self._story_limit
        self.query_one("#older-story").display = more
        self.query_one("#story-view",Static).update("\n\n".join(parts[-self._story_limit:]))

    def on_button_pressed(self, event: BaseButton.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "older-story":
            scroll = self.query_one("#story-scroll",VerticalScroll)
            previous = scroll.max_scroll_y
            self._paint_story(older=True)
            self.call_after_refresh(lambda: scroll.scroll_to(y=max(0,scroll.max_scroll_y-previous-4),animate=False))
            return
        if btn_id and btn_id.startswith("lead-"):
            field = self.query_one("#terminal-input", Input)
            if not field.disabled:
                leads = self.player.world.place(self.player.location).get("leads",[])
                i = int(btn_id[-1])
                if i < len(leads):
                    self._prefill_input("J’examine cette piste : "+leads[i])
            return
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

    def _open_combat(self, duel: CryptDuel, encounter: Encounter | None = None, *, practice: bool = False) -> None:
        def finish(result: CryptDuel | None) -> None:
            if result is None:
                self.app.push_screen(ArenaScreen(encounter, duel), complete)
            else:
                complete(result)

        def complete(result: CryptDuel | None) -> None:
            if encounter is not None and not practice:
                self._finish_encounter(encounter, result)
            else:
                self.query_one("#terminal-input", Input).focus()

        self.app.push_screen(GraphicalCombatScreen(duel, encounter), finish)

    def _finish_encounter(self, encounter: Encounter, duel: CryptDuel | None) -> None:
        if duel is None:
            return
        self.player.dialogue_with = None
        self.player.chronicle.battle(self.player,encounter,duel,duel.phase is Phase.VICTORY)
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
        if duel.rank != "normal":
            result += f" ({RANKS[duel.rank][0]}, {duel.turn} tour(s)" + (", phase II" if duel.awakened else "") + ")"
        self.player.world.remember(f"Combat contre {encounter.name}", result, self.player.location)
        if duel.phase is Phase.VICTORY:
            self.player.world.apply(self.player.location, {"npcs": [
                {"name": encounter.name, "location": self.player.location, "status": "Vaincu en combat"}
            ]})
        self.player.history.append(f"[Tour {self.player.turn}] Combat : {result}")
        self.player.history = self.player.history[-60:]
        self.story_content = f"{self.story_content}\n\n[bold #edc27a]◆  {escape(result)}[/]"
        self.query_one("#terminal-history",RichLog).write(Text(result,style="#edc27a"))
        self._paint_story()
        self.query_one("#story-scroll", VerticalScroll).scroll_end(animate=False)
        self._refresh_hud()
        self._refresh_dialogue_ui()
        if self._scene_refresh_pending:
            self.refresh_scene_async()
        self.query_one("#terminal-input", Input).disabled = True
        self.trigger_ai_action(result, aftermath=True, won=duel.phase is Phase.VICTORY)

    @work(exclusive=True, group="llm_turn")
    async def trigger_ai_action(self, prompt_text: str, *, aftermath=False, won=False, opening=False) -> None:
        scroll = self.query_one("#story-scroll", VerticalScroll)
        log = self.query_one("#terminal-history", RichLog)
        inp = self.query_one("#terminal-input", Input)

        inp.disabled = True
        base_content = self.story_content
        current_response = ""
        node = None
        encounter = None
        recent_combat = next((entry for entry in reversed(self.player.history)
                              if "] Combat : " in entry), "")
        summary = self.player.state_context_for_llm()
        if recent_combat:
            summary += f"\n{recent_combat}"

        self._waiting = True
        inp.border_title = " Le récit se tisse… "
        live = self.query_one("#live-story",Static)
        next_paint = 0.0
        scroll.scroll_end(animate=False)

        try:
            async for event_type, payload in llm_client.generate_turn_stream(
                prompt_text,
                state_summary=summary, aftermath=aftermath,
            ):
                if event_type == "state":
                    if aftermath:
                        if self.player.is_dead:
                            continue
                        allowed = {"relations_delta", "world", "scene_tag", "ambiance", "image_prompt"}
                        if won:
                            allowed.update(("add_items", "add_spells", "gold_delta"))
                        payload = {k:v for k,v in payload.items() if k in allowed}
                        if "gold_delta" in payload and (not isinstance(payload["gold_delta"],int) or payload["gold_delta"]<0):
                            del payload["gold_delta"]
                    else:
                        encounter = Encounter.from_payload(payload.get("encounter"), payload.get("location") or self.player.location)
                    if encounter is not None:
                        payload = dict(payload, hp_delta=0, mana_delta=0, game_over=False)
                    before = snapshot(self.player)
                    events, scene_changed = apply_turn_effects(self.player, payload, advance_turn=not aftermath)
                    node = self.player.chronicle.record_turn(self.player,before,prompt_text,events,payload,aftermath,opening)
                    self._refresh_hud()
                    self._scene_refresh_pending |= scene_changed
                    if (self._scene_refresh_pending and encounter is None
                            and (not self.player.dialogue_with or self._shown_location != self.player.location)):
                        self.refresh_scene_async(force_regenerate=False)
                    for ev in events:
                        color = "#d9536f" if ("MORT" in ev or ev.startswith("-")) else "#c4a862"
                        if ev.startswith(("Relation", "Rencontre", "Identité", "Dialogue", "+ Sort")):
                            color = "#a5c4ff"
                        log.write(Text("◆ "+ev,style=color))
                elif event_type == "token":
                    if not current_response and payload.lstrip().startswith(("[Erreur","Réponse du MJ illisible")):
                        self.app.notify(escape(payload.strip()),title="Récit interrompu",severity="error")
                        self._paint_story()
                        return
                    if self._waiting:
                        self._waiting = False
                        inp.border_title = " Le récit se dévoile… "
                    current_response += payload
                    if monotonic() >= next_paint:
                        next_paint = monotonic()+.06
                        live.update("\n"+narrative(current_response)+"[#e3b764]▏[/]")
                        scroll.scroll_end(animate=False)
                        await asyncio.sleep(0)

            if node is not None:
                node["details"] = (node["details"]+"\n\n"+current_response).strip()
            final_rendered = narrative(current_response)
            self.story_content = f"{base_content}\n\n{final_rendered}".strip()

            if self.player.is_dead:
                self.story_content += (
                    "\n\n[bold #d9536f]── VOUS AVEZ SUCCOMBÉ À VOS BLESSURES ──[/bold #d9536f]\n"
                    "[dim]Ouvrez le menu (Échap) pour retourner à l'écran titre.[/dim]"
                )

            self._paint_story()
            scroll.scroll_end(animate=False)
        finally:
            live.update("")
            self._waiting = False
            inp.border_title = " À toi de jouer "
            inp.disabled = False
            inp.focus()

        if encounter is not None and not self.player.is_dead and self.is_current:
            duel = CryptDuel.for_encounter(encounter, hp=self.player.hp, max_hp=self.player.max_hp, mana=self.player.mana,
                             max_mana=self.player.max_mana,
                             inventory=list(self.player.inventory), message=f"{encounter.name} s'avance.")
            self._open_combat(duel, encounter)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        cmd = event.value.strip()
        if not cmd:
            return

        event.input.value = ""
        low = cmd.lower()

        if low == "combat" or low.startswith("combat "):
            if low in ("combat", "combat aide", "combat ?"):
                self.app.notify("combat [normal|élite|boss] [arène] [musique] description\n"
                                "Arènes : citadelle, crypte, forge, sanctuaire, abime\n"
                                "Musiques : epic, despair, adrenaline, resurrection, phonky\n"
                                "Exemple : combat boss forge Dragon de cendre", timeout=12)
                return
            encounter = Encounter.from_payload(practice_payload(cmd[7:]))
            duel = CryptDuel.for_encounter(encounter, hp=self.player.hp, max_hp=self.player.max_hp,
                                            mana=self.player.mana, max_mana=self.player.max_mana,
                                            inventory=list(self.player.inventory))
            self._open_combat(duel, encounter, practice=True)
            return
        if low in ("boss", "ange", "ange déchu"):
            encounter = Encounter(ANGEL_NAME, FALLEN_ANGEL)
            self._open_combat(CryptDuel.for_encounter(encounter, inventory=list(self.player.inventory)),
                              encounter, practice=True)
            return
        if low in ("arene", "arène"):
            self._open_combat(CryptDuel(inventory=list(self.player.inventory)))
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
        if low in ("stats", "perso", "chronique", "constellation", "arbre", "livre", "tome"):
            self.app.push_screen(CharacterModal(self.player,stats=low=="stats"))
            return
        if low in ("regen", "regenerer", "image"):
            self.refresh_scene_async(force_regenerate=True)
            return

        log = self.query_one("#terminal-history", RichLog)

        if self.player.is_dead:
            self.app.notify("Ouvre le menu pour recommencer.")
            return

        log.write(Text("› "+cmd,style="#c9ae82"))
        scroll = self.query_one("#story-scroll", VerticalScroll)
        line = f"« {cmd} »" if self.player.dialogue_with else cmd
        self.story_content += f"\n\n[bold #edc27a]›  {escape(line)}[/]"
        self._paint_story()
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

    def on_button_pressed(self, event: BaseButton.Pressed) -> None:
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
        with Horizontal(id="home-stage"):
            yield Pillar(mirror=False)
            with VerticalScroll(id="home-menu"):
                yield Static(id="home-seal")
                yield Static(id="animated-title", markup=False)
                yield Static("━━━ ◇ ━━━", id="home-crest", markup=False)
                yield Static(id="menu-ai-badge", markup=False)
                yield Button("Nouvelle partie", id="btn_new", classes="menu-button")
                yield Button("Charger une partie", id="btn_load", classes="menu-button")
                yield Button("Configuration IA", id="btn_ai_cfg", classes="menu-button")
                yield Button("Quitter", id="btn_quit", classes="menu-button")
            yield Pillar(mirror=True)

    def on_mount(self) -> None:
        self.on_resize()
        self._pulse_title()
        self.on_screen_resume()
        self.query_one("#btn_new").focus()
        self.set_interval(.45, self._pulse_title)

    def on_resize(self) -> None:
        if self.is_mounted:
            self.set_class(self.size.width < 76, "home-narrow")
            self.set_class(self.size.height < 31, "home-short")
            large = self.size.width >= 64 and self.size.height >= 31
            self.set_class(large, "home-large-title")
            title = TITLE_ART.strip("\n") if large else to_gothic("Infinitale")
            self.query_one("#animated-title", Static).update(Text(title, justify="center", no_wrap=True))

    def _pulse_title(self) -> None:
        if not self.is_current:
            return
        self._glow_idx = (self._glow_idx + 1) % len(GLOW_CYCLE)
        self.query_one("#animated-title", Static).styles.color = GLOW_CYCLE[self._glow_idx]
        seal = Text("  ◇  \n╶─◆─╴\n  ╵  ", style=GLOW_CYCLE[self._glow_idx], justify="center")
        self.query_one("#home-seal", Static).update(seal, layout=False)

    def on_screen_resume(self) -> None:
        cfg = llm_client.get_llm_config()
        self.query_one("#menu-ai-badge", Static).update(
            Text(f"{cfg['effective_provider'].upper()} · {cfg['model']}")
        )

    def on_button_pressed(self, event: BaseButton.Pressed) -> None:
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