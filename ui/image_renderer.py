"""
ui/image_renderer.py
Pipeline : Image -> Pixelisation -> Tramage ordonné Bayer 4x4 -> Double palette Dark Fantasy
(indigo/bleu lunaire pour les ombres, ambre chaud pour les flammes) -> Pixels Rich/Textual.
"""

import os
import numpy as np
from PIL import Image
from rich_pixels import Pixels

# ── Rampe froide (16 niveaux) : Noir abyssal -> Indigo -> Bleu lunaire -> Blanc glacial
COLD_RAMP = np.array([
    [2,   3,   8  ],
    [6,   8,   18 ],
    [11,  14,  30 ],
    [17,  21,  44 ],
    [24,  28,  60 ],
    [33,  37,  78 ],
    [43,  48,  98 ],
    [54,  62,  120],
    [67,  79,  144],
    [82,  99,  168],
    [100, 122, 192],
    [122, 148, 212],
    [148, 174, 228],
    [176, 198, 240],
    [206, 220, 248],
    [232, 240, 252],
], dtype=np.uint8)

# ── Rampe chaude (8 niveaux) : Braise sombre -> Ambre -> Flamme pâle
WARM_RAMP = np.array([
    [42,  16,  8  ],
    [76,  28,  10 ],
    [118, 46,  14 ],
    [162, 74,  20 ],
    [204, 112, 32 ],
    [234, 156, 58 ],
    [248, 200, 108],
    [255, 234, 176],
], dtype=np.uint8)

# Matrice de tramage ordonné Bayer 4x4 normalisée dans [-0.5, +0.5]
_BAYER_4X4 = (
    np.array([
        [0,  8,  2,  10],
        [12, 4,  14, 6 ],
        [3,  11, 1,  9 ],
        [15, 7,  13, 5 ],
    ], dtype=np.float32) / 16.0
    - 0.5
)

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


def get_assets_path(filename: str) -> str:
    """Retourne le chemin absolu vers assets/img/<filename>."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "assets", "img", filename)


def get_generated_cache_dir() -> str:
    """Retourne (et crée si absent) le dossier de cache des illustrations IA."""
    cache_dir = get_assets_path("generated")
    os.makedirs(cache_dir, exist_ok=True)
    return cache_dir


def get_scene_fallback_path(scene_tag: str) -> str:
    """Retourne le chemin d'un asset local de secours selon le scene_tag."""
    filename = SCENE_IMAGE_MAP.get(scene_tag.lower().strip(), "intro_cave.png")
    return get_assets_path(filename)


def _tiled_bayer(height: int, width: int) -> np.ndarray:
    """Répète la matrice Bayer 4x4 aux dimensions (height, width)."""
    reps_y = (height + 3) // 4
    reps_x = (width + 3) // 4
    return np.tile(_BAYER_4X4, (reps_y, reps_x))[:height, :width]


def pixelize_image(
    img: Image.Image,
    width: int = 88,
    height: int = 36,
    preserve_warm: bool = True,
) -> np.ndarray:
    """
    Redimensionne une image PIL, corrige l'exposition (anti-écrasement des noirs),
    applique un tramage Bayer 4x4 et projette sur la double palette Dark Fantasy.
    """
    width = max(16, width)
    height = max(8, height)

    src = img.convert("RGB")
    src_w, src_h = src.size
    target_ratio = width / float(height)
    src_ratio = src_w / max(1.0, float(src_h))

    if src_ratio > target_ratio:
        new_w = max(1, int(src_h * target_ratio))
        left = (src_w - new_w) // 2
        src = src.crop((left, 0, left + new_w, src_h))
    elif src_ratio < target_ratio:
        new_h = max(1, int(src_w / target_ratio))
        top = (src_h - new_h) // 2
        src = src.crop((0, top, src_w, top + new_h))

    small = src.resize((width, height), Image.LANCZOS)
    arr = np.asarray(small, dtype=np.float32)

    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0

    # Auto-exposition douce : relève les scènes trop sombres sans dénaturer les claires
    p_low = float(np.percentile(lum, 5))
    p_high = float(np.percentile(lum, 98))
    if p_high - p_low > 0.05:
        lum = np.clip((lum - p_low) / (p_high - p_low), 0.0, 1.0)
    lum = np.power(lum, 0.72)

    bayer = _tiled_bayer(height, width)

    cold_idx = np.clip(
        np.floor((lum + bayer * 0.06) * (len(COLD_RAMP) - 1) + 0.5),
        0,
        len(COLD_RAMP) - 1,
    ).astype(np.int32)
    out = COLD_RAMP[cold_idx].copy()

    if preserve_warm:
        warm_mask = (r > b + 28.0) & (r > 70.0) & (lum > 0.22)
        if np.any(warm_mask):
            warm_lum = np.clip((lum - 0.12) / 0.88, 0.0, 1.0)
            warm_idx = np.clip(
                np.floor((warm_lum + bayer * 0.08) * (len(WARM_RAMP) - 1) + 0.5),
                0,
                len(WARM_RAMP) - 1,
            ).astype(np.int32)
            out[warm_mask] = WARM_RAMP[warm_idx[warm_mask]]

    return out


def load_pixel_array(
    path: str,
    width: int = 88,
    height: int = 36,
    preserve_warm: bool = True,
) -> np.ndarray:
    """Charge une image depuis le disque et retourne son tableau pixelisé RGB."""
    if not os.path.exists(path):
        placeholder = np.zeros((max(8, height), max(16, width), 3), dtype=np.uint8)
        placeholder[:, :] = COLD_RAMP[1]
        return placeholder

    with Image.open(path) as img:
        return pixelize_image(img, width=width, height=height, preserve_warm=preserve_warm)


def array_to_pixels(arr: np.ndarray) -> Pixels:
    """Convertit un tableau RGB uint8 (H, W, 3) en renderable rich_pixels.Pixels."""
    return Pixels.from_image(Image.fromarray(arr.astype(np.uint8), mode="RGB"))


def load_image(path: str, width: int = TARGET_WIDTH, max_height: int | None = None) -> Pixels:
    """Compatibilité IntroScreen : charge et rend une image statique en Pixels."""
    width = max(16, width)
    if not os.path.exists(path):
        placeholder = np.full((max(8, width // 4), width, 3), COLD_RAMP[1], dtype=np.uint8)
        return array_to_pixels(placeholder)

    with Image.open(path) as img:
        aspect = img.height / max(1, img.width)
        target_h = max(8, int(width * aspect))
        if max_height is not None:
            # rich-pixels affiche 2 pixels verticaux par ligne de terminal (half-blocks)
            max_px_h = max(8, max_height * 2)
            target_h = min(target_h, max_px_h)
        arr = pixelize_image(img, width=width, height=target_h)
    return array_to_pixels(arr)


def load_scene_image(scene_tag: str, width: int = 88, max_height: int = 18) -> Pixels:
    """Rendu statique rapide d'un asset de secours."""
    path = get_scene_fallback_path(scene_tag)
    return load_image(path, width=width, max_height=max_height)