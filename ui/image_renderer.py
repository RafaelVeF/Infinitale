"""Continuous amber tone mapping for the terminal's half-block renderer."""

import os
import numpy as np
from PIL import Image
from rich_pixels import Pixels

# Continuous shadow, copper, gold and ivory tones. Leave some local colour
# in the midtones so foliage and water remain distinguishable.
_STOPS = np.array([0,.12,.32,.52,.73,.9,1])
_COLORS = np.array([(1,1,3),(18,15,20),(59,45,41),(125,83,49),
                    (205,149,76),(246,211,145),(255,249,230)])
_GOLD = np.stack([np.interp(np.linspace(0,1,256),_STOPS,c)
                  for c in _COLORS.T],axis=1).astype(np.float32)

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


def pixelize_image(
    img: Image.Image,
    width: int = 88,
    height: int = 36,
    preserve_warm: bool = True,
) -> np.ndarray:
    """Fit the viewport and grade continuous tones without ordered dithering."""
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

    gold = _GOLD[np.rint(lum*255).astype(np.uint8)]
    chroma = arr - (.299*r + .587*g + .114*b)[:,:,None]
    strength = .28 + .24*np.clip((r-b)/125,0,1) if preserve_warm else .28
    out = gold + chroma * (strength*4*lum*(1-lum))[:,:,None]
    return np.clip(out,0,255).astype(np.uint8)


def load_pixel_array(
    path: str,
    width: int = 88,
    height: int = 36,
    preserve_warm: bool = True,
) -> np.ndarray:
    """Charge une image depuis le disque et retourne son tableau pixelisé RGB."""
    if not os.path.exists(path):
        placeholder = np.zeros((max(8, height), max(16, width), 3), dtype=np.uint8)
        placeholder[:, :] = _GOLD[12]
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
        placeholder = np.full((max(8, width // 4), width, 3), _GOLD[12], dtype=np.uint8)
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