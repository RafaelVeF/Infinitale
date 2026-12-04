"""
ui/image_renderer.py
Pipeline : image → redimensionnement → dégradé Dark Fantasy Core 12 niveaux → Pixels Rich/Textual.
"""

import os
from PIL import Image
from rich_pixels import Pixels

# ── Palette "Dark Fantasy Core" 12 niveaux ───────────────────────────────────
# Nuit abyssale → indigo profond → violet brumeux → bleu lunaire → argent spectral
DARK_FANTASY_PALETTE = [
    (6,   7,   16 ),   #  0 – noir abyssal
    (12,  14,  30 ),   #  1 – nuit profonde
    (20,  22,  48 ),   #  2 – ombre indigo
    (32,  30,  72 ),   #  3 – pierre nocturne
    (46,  42,  98 ),   #  4 – violet sombre
    (62,  58,  126),   #  5 – brume améthyste
    (78,  82,  156),   #  6 – bleu crépuscule
    (96,  112, 184),   #  7 – lueur lunaire
    (118, 146, 206),   #  8 – brume bleue
    (150, 178, 224),   #  9 – reflet argenté
    (188, 208, 238),   # 10 – éclat spectral
    (226, 234, 248),   # 11 – lumière froide
]

# Routage automatique des scene_tag renvoyés par le MJ vers les assets existants
SCENE_IMAGE_MAP: dict[str, str] = {
    "cave": "intro_cave.png",
    "door": "intro_door.png",
    "castle": "intro_castle.png",
    "figure": "intro_figure.png",
    "stars": "intro_stars.png",
    "forest": "intro_stars.png",
    "combat": "intro_figure.png",
    "chest": "intro_cave.png",
    "tavern": "intro_castle.png",
}

TARGET_WIDTH = 120


def _luminance_to_palette(lum: int) -> tuple[int, int, int]:
    """Mappe une luminance (0-255) vers un niveau de la palette Dark Fantasy."""
    idx = int(lum / 256 * len(DARK_FANTASY_PALETTE))
    return DARK_FANTASY_PALETTE[min(idx, len(DARK_FANTASY_PALETTE) - 1)]


def _apply_dark_fantasy_gradient(img: Image.Image) -> Image.Image:
    """Convertit une image RGB en rendu Dark Fantasy Core 12 niveaux."""
    gray = img.convert("L")
    result = Image.new("RGB", gray.size)
    px_in = gray.load()
    px_out = result.load()
    for y in range(gray.height):
        for x in range(gray.width):
            px_out[x, y] = _luminance_to_palette(px_in[x, y])
    return result


def load_image(path: str, width: int = TARGET_WIDTH, max_height: int | None = None) -> Pixels:
    """Charge une image, applique le dégradé Dark Fantasy et retourne un objet Pixels."""
    width = max(16, width)
    if not os.path.exists(path):
        placeholder = Image.new("RGB", (width, max(8, width // 4)), (12, 14, 30))
        return Pixels.from_image(placeholder)

    img = Image.open(path).convert("RGBA")
    aspect = img.height / max(1, img.width)
    target_h = max(2, int(width * aspect / 2))
    if max_height is not None and target_h > max_height:
        target_h = max(2, max_height)

    resized = img.resize((width, target_h), Image.LANCZOS)
    styled = _apply_dark_fantasy_gradient(resized.convert("RGB"))
    return Pixels.from_image(styled)


def get_assets_path(filename: str) -> str:
    """Retourne le chemin absolu vers assets/img/<filename>."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", "img", filename)


def load_scene_image(scene_tag: str, width: int = 44, max_height: int = 16) -> Pixels:
    """Route un scene_tag vers l'illustration correspondante et la rend en Dark Fantasy."""
    filename = SCENE_IMAGE_MAP.get(scene_tag.lower().strip(), "intro_cave.png")
    return load_image(get_assets_path(filename), width=width, max_height=max_height)