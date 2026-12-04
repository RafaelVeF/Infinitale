"""
ui/image_renderer.py
Pipeline : image → pixelisation → dégradé vert 12 niveaux (phosphore) → pixels Rich/Textual.
"""

import os
from PIL import Image
from rich_pixels import Pixels

# ── Palette "terminal phosphore vert" 12 niveaux ─────────────────────────────
# Du plus sombre (nuit noire) au plus lumineux (vert vif plein écran)
GREEN_PALETTE = [
    (0,   0,   0  ),   #  0  – noir absolu
    (0,   8,   0  ),   #  1  – vert imperceptible (ombres profondes)
    (0,   20,  0  ),   #  2  – vert très sombre (cave, nuit)
    (0,   38,  0  ),   #  3  – vert sombre (murs de pierre)
    (0,   60,  0  ),   #  4  – vert foncé
    (0,   90,  0  ),   #  5  – vert mi-sombre
    (0,   120, 0  ),   #  6  – vert moyen (feuillages lointains)
    (0,   155, 0  ),   #  7  – vert clair-moyen
    (0,   185, 0  ),   #  8  – vert clair (surfaces éclairées)
    (0,   215, 0  ),   #  9  – vert lumineux (reflets, bord)
    (0,   240, 0  ),   # 10  – vert très lumineux
    (0,   255, 0  ),   # 11  – vert vif (source de lumière, contours)
]

TARGET_WIDTH = 160  # doublé pour plus de détails

def _luminance_to_green(lum: int) -> tuple:
    """Mappe une luminance (0-255) vers un niveau de la palette verte."""
    idx = int(lum / 256 * len(GREEN_PALETTE))
    return GREEN_PALETTE[min(idx, len(GREEN_PALETTE) - 1)]

def _apply_green_gradient(img: Image.Image) -> Image.Image:
    """Convertit une image RGB en image vert-phosphore 12 niveaux."""
    gray   = img.convert("L")
    result = Image.new("RGB", gray.size)
    px_in  = gray.load()
    px_out = result.load()
    for y in range(gray.height):
        for x in range(gray.width):
            px_out[x, y] = _luminance_to_green(px_in[x, y])
    return result


def load_image(path: str, width: int = TARGET_WIDTH) -> Pixels:
    """
    Charge une image, applique pixelisation + dégradé vert phosphore 12 niveaux,
    retourne un objet Pixels affichable dans Textual.

    Args:
        path  : chemin vers l'image source
        width : largeur cible en colonnes de terminal
    """
    if not os.path.exists(path):
        placeholder = Image.new("RGB", (width, width // 4), (0, 0, 0))
        return Pixels.from_image(placeholder)

    img = Image.open(path).convert("RGBA")

    # Proportion corrigée : cellules terminal ≈ 2× plus hautes que larges
    aspect   = img.height / img.width
    target_h = max(1, int(width * aspect / 2))

    # Redimensionnement propre — sans pixelisation artificielle.
    # Les images pixel art fournies resteront nettes.
    resized = img.resize((width, target_h), Image.LANCZOS)

    # Dégradé vert 12 niveaux
    green = _apply_green_gradient(resized.convert("RGB"))
    return Pixels.from_image(green)


def get_assets_path(filename: str) -> str:
    """Retourne le chemin absolu vers assets/img/<filename>."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", "img", filename)
