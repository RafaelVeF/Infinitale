"""
ui/scene_animator.py
Moteur d'animations procédurales en boucle parfaite (numpy) pour les scènes pixel art.
Effets supportés : fire, fog, rain, storm, embers, dust, stars, none.
"""

import numpy as np
from rich_pixels import Pixels

from ui.image_renderer import array_to_pixels

from PIL import Image
from ui.image_renderer import pixelize_image

VALID_AMBIANCES = ("fire", "fog", "rain", "storm", "embers", "dust", "stars", "none")

DEFAULT_AMBIANCE_BY_TAG: dict[str, str] = {
    "cave": "fire",
    "chest": "dust",
    "door": "dust",
    "castle": "fog",
    "forest": "fog",
    "stars": "stars",
    "tavern": "fire",
    "combat": "embers",
    "figure": "fog",
}


def normalize_ambiance(raw: str | None, scene_tag: str = "cave") -> str:
    """Valide une ambiance par liste blanche, sinon choisit celle par défaut du scene_tag."""
    if isinstance(raw, str):
        val = raw.strip().lower()
        if val in VALID_AMBIANCES:
            return val
    return DEFAULT_AMBIANCE_BY_TAG.get(scene_tag.lower().strip(), "dust")


def _apply_fire(base: np.ndarray, t: float, warm_mask: np.ndarray) -> np.ndarray:
    """Vacillement de flamme / bougie + léger halo chaud sur les zones lumineuses."""
    frame = base.astype(np.float32)
    flicker = (
        0.09 * np.sin(2.0 * np.pi * t)
        + 0.06 * np.sin(4.0 * np.pi * t + 1.3)
        + 0.04 * np.cos(6.0 * np.pi * t + 0.4)
    )
    if np.any(warm_mask):
        frame[warm_mask, 0] = np.clip(frame[warm_mask, 0] * (1.0 + flicker * 1.4), 0, 255)
        frame[warm_mask, 1] = np.clip(frame[warm_mask, 1] * (1.0 + flicker * 1.1), 0, 255)
        frame[warm_mask, 2] = np.clip(frame[warm_mask, 2] * (1.0 + flicker * 0.5), 0, 255)
    # Respiration subtile sur l'ensemble de la scène
    frame *= 1.0 + flicker * 0.25
    return np.clip(frame, 0, 255).astype(np.uint8)


def _apply_fog(base: np.ndarray, t: float, xx: np.ndarray, yy: np.ndarray) -> np.ndarray:
    """Deux nappes de brume nocturne périodiques dérivant à des vitesses différentes."""
    frame = base.astype(np.float32)
    # Harmoniques strictement périodiques sur t in [0, 1) -> boucle sans coupure
    layer1 = 0.5 + 0.5 * np.sin(2.0 * np.pi * (xx * 2.0 + t) + np.cos(2.0 * np.pi * yy * 1.5))
    layer2 = 0.5 + 0.5 * np.cos(2.0 * np.pi * (xx * 3.0 - 2.0 * t) + np.sin(2.0 * np.pi * yy * 2.0))
    # La brume est plus dense dans la moitié inférieure
    vertical_weight = np.clip((yy - 0.25) / 0.75, 0.0, 1.0)
    fog_alpha = (0.55 * layer1 + 0.45 * layer2) * vertical_weight * 0.28

    fog_color = np.array([116.0, 102.0, 92.0], dtype=np.float32)
    frame = frame * (1.0 - fog_alpha[:, :, None]) + fog_color * fog_alpha[:, :, None]
    return np.clip(frame, 0, 255).astype(np.uint8)


def _apply_rain(
    base: np.ndarray,
    frame_idx: int,
    num_frames: int,
    drops: np.ndarray,
    with_lightning: bool = False,
) -> np.ndarray:
    """Pluie inclinée en boucle + éclaboussures au sol (+ éclair occasionnel si storm)."""
    h, w, _ = base.shape
    frame = base.astype(np.float32)

    # Éclair bref sur 2 frames en mode orage
    if with_lightning and frame_idx in (num_frames // 2, num_frames // 2 + 1):
        boost = 1.45 if frame_idx == num_frames // 2 else 1.22
        frame = np.clip(frame * boost + 24.0, 0, 255)

    step_y = h / float(num_frames)
    for x0, y0, length, speed in drops:
        cy = int((y0 + frame_idx * step_y * speed) % h)
        cx = int((x0 - frame_idx * speed * 0.5) % w)
        for seg in range(int(length)):
            py = (cy - seg) % h
            px = (cx + seg // 2) % w
            alpha = 0.55 if seg == 0 else 0.30
            frame[py, px] = frame[py, px] * (1.0 - alpha) + np.array([150.0, 182.0, 232.0]) * alpha
        # Petite éclaboussure tout en bas
        if cy >= h - 2:
            frame[h - 1, cx] = np.clip(frame[h - 1, cx] + 60.0, 0, 255)

    return np.clip(frame, 0, 255).astype(np.uint8)


def _apply_particles(
    base: np.ndarray,
    t: float,
    particles: np.ndarray,
    color: tuple[float, float, float],
    rise: bool = True,
) -> np.ndarray:
    """Particules dérivantes en boucle sinusoïdale (braises montantes ou poussière/lucioles)."""
    h, w, _ = base.shape
    frame = base.astype(np.float32)
    col = np.array(color, dtype=np.float32)

    for x0, y0, amp, phase, speed in particles:
        direction = -1.0 if rise else 1.0
        py = int((y0 + direction * t * h * speed) % h)
        px = int((x0 + amp * np.sin(2.0 * np.pi * t + phase)) % w)
        glow = 0.55 + 0.45 * np.sin(2.0 * np.pi * t * 2.0 + phase)
        frame[py, px] = frame[py, px] * (1.0 - glow) + col * glow

    return np.clip(frame, 0, 255).astype(np.uint8)


def _apply_stars(base: np.ndarray, t: float, stars: np.ndarray) -> np.ndarray:
    """Scintillement discret de pixels dans la moitié supérieure de l'image."""
    frame = base.astype(np.float32)
    for px, py, phase in stars:
        twinkle = 0.5 + 0.5 * np.sin(2.0 * np.pi * t + phase)
        if twinkle > 0.65:
            intensity = (twinkle - 0.65) / 0.35
            star_col = np.array([210.0, 228.0, 255.0], dtype=np.float32)
            frame[int(py), int(px)] = (
                frame[int(py), int(px)] * (1.0 - intensity * 0.8) + star_col * (intensity * 0.8)
            )
    return np.clip(frame, 0, 255).astype(np.uint8)


def precompute_scene_frames(
    base_arr: np.ndarray,
    ambiance: str = "dust",
    num_frames: int = 24,
    render=array_to_pixels,
) -> list:
    """
    Précalcule une boucle complète de `num_frames` objets Pixels pour un affichage
    zéro-latence dans Textual.
    """
    if ambiance == "none" or num_frames <= 1:
        return [render(base_arr)]

    h, w, _ = base_arr.shape
    rng = np.random.default_rng(seed=(h * 131 + w * 17 + len(ambiance)))

    # Pré-calculs selon l'effet
    r = base_arr[:, :, 0].astype(np.float32)
    b = base_arr[:, :, 2].astype(np.float32)
    lum = (0.299 * r + 0.587 * base_arr[:, :, 1] + 0.114 * b) / 255.0

    # Pour fire : on cible les zones chaudes, ou à défaut les pixels les plus lumineux
    warm_mask = (r > b + 78.0) & (lum > 0.52)
    if not np.any(warm_mask):
        threshold = float(np.percentile(lum, 88))
        warm_mask = lum >= max(0.35, threshold)

    xx, yy = np.meshgrid(np.linspace(0.0, 1.0, w), np.linspace(0.0, 1.0, h))

    drops = np.column_stack([
        rng.integers(0, w, size=max(14, w // 4)),
        rng.integers(0, h, size=max(14, w // 4)),
        rng.integers(2, 4, size=max(14, w // 4)),
        rng.choice([1, 2], size=max(14, w // 4)),
    ])

    n_part = max(10, w // 7)
    particles = np.column_stack([
        rng.uniform(0, w, size=n_part),
        rng.uniform(0, h, size=n_part),
        rng.uniform(1.5, 4.5, size=n_part),
        rng.uniform(0, 2.0 * np.pi, size=n_part),
        rng.choice([1.0, 2.0], size=n_part),
    ])

    # Étoiles placées uniquement sur les pixels sombres de la moitié supérieure
    dark_sky = np.argwhere(lum[: max(2, h // 2), :] < 0.25)
    if len(dark_sky) > 0:
        count = min(18, len(dark_sky))
        chosen = dark_sky[rng.choice(len(dark_sky), size=count, replace=False)]
        stars = np.column_stack([
            chosen[:, 1],
            chosen[:, 0],
            rng.uniform(0, 2.0 * np.pi, size=count),
        ])
    else:
        stars = np.empty((0, 3))

    frames: list = []
    for idx in range(num_frames):
        t = idx / float(num_frames)
        if ambiance == "fire":
            arr = _apply_fire(base_arr, t, warm_mask)
        elif ambiance == "fog":
            arr = _apply_fog(base_arr, t, xx, yy)
        elif ambiance == "rain":
            arr = _apply_rain(base_arr, idx, num_frames, drops, with_lightning=False)
        elif ambiance == "storm":
            arr = _apply_rain(base_arr, idx, num_frames, drops, with_lightning=True)
        elif ambiance == "embers":
            arr = _apply_particles(base_arr, t, particles, color=(248.0, 152.0, 48.0), rise=True)
        elif ambiance == "dust":
            arr = _apply_particles(base_arr, t, particles, color=(216.0, 184.0, 125.0), rise=False)
        elif ambiance == "stars":
            arr = _apply_stars(base_arr, t, stars)
        else:
            arr = base_arr
        frames.append(render(arr))

    return frames


def build_transition_frames(
    old_arr: np.ndarray,
    new_arr: np.ndarray,
    steps: int = 6,
    render=array_to_pixels,
) -> list:
    """Crossfade with a smooth start and end, preserving the original palettes."""
    if old_arr.shape != new_arr.shape:
        return [render(new_arr)]
    frames = []
    for step in range(1,steps+1):
        t = step/(steps+1)
        weight = t*t*(3-2*t)
        frames.append(render((1-weight)*old_arr + weight*new_arr))
    return frames


def build_fade_frames(arr: np.ndarray, fade_in: bool = True, steps: int = 8) -> list[Pixels]:
    """Génère un fondu progressif depuis le noir (fade_in=True) ou vers le noir."""
    frames: list[Pixels] = []
    base = arr.astype(np.float32)
    for i in range(steps):
        factor = (i + 1) / float(steps) if fade_in else (steps - i - 1) / float(steps)
        frames.append(array_to_pixels(np.clip(base * factor, 0, 255).astype(np.uint8)))
    return frames


def precompute_cinematic_frames(
    img_path: str,
    width: int,
    height: int,
    ambiance: str = "dust",
    camera: str = "static",
    num_frames: int = 24,
) -> tuple[np.ndarray, list[Pixels]]:
    """
    Précalcule une séquence cinématique avec travelling caméra (zoom_in / zoom_out / static)
    et effet procédural (storm, fog, fire, stars, dust).
    Retourne (première frame numpy, liste des Pixels animés).
    """
    with Image.open(img_path) as raw_img:
        src = raw_img.convert("RGB")
        sw, sh = src.size

        if camera not in ("zoom_in", "zoom_out"):
            base_arr = pixelize_image(src, width=width, height=height)
            return base_arr, precompute_scene_frames(base_arr, ambiance=ambiance, num_frames=num_frames)

        # Génère une séquence de recadrages progressifs (zoom 1.0 -> 1.18 ou inverse)
        zoom_arrs: list[np.ndarray] = []
        for idx in range(num_frames):
            t = idx / max(1.0, float(num_frames - 1))
            # A slow breathing motion keeps long shots seamless during name entry.
            t = (1-np.cos(2*np.pi*idx/num_frames))*.5
            zoom = (1.0 + .11*t) if camera == "zoom_in" else (1.11 - .11*t)
            cw = max(16, int(sw / zoom))
            ch = max(16, int(sh / zoom))
            left = (sw - cw) // 2
            top = (sh - ch) // 2
            cropped = src.crop((left, top, left + cw, top + ch))
            zoom_arrs.append(pixelize_image(cropped, width=width, height=height))

    # Applique l'ambiance légère sur chaque frame du travelling
    frames: list[Pixels] = []
    h, w, _ = zoom_arrs[0].shape
    rng = np.random.default_rng(seed=42)
    xx, yy = np.meshgrid(np.linspace(0.0, 1.0, w), np.linspace(0.0, 1.0, h))
    drops = np.column_stack([
        rng.integers(0, w, size=max(14, w // 4)),
        rng.integers(0, h, size=max(14, w // 4)),
        rng.integers(2, 4, size=max(14, w // 4)),
        rng.choice([1, 2], size=max(14, w // 4)),
    ])

    sparks = np.column_stack([rng.uniform(0,w,26),rng.uniform(0,h,26),
                              rng.uniform(1,5,26),rng.uniform(0,6.28,26),np.ones(26)])
    stars = np.column_stack([rng.integers(0,w,44),rng.integers(0,max(1,h//2),44),
                             rng.uniform(0,6.28,44)])
    vignette = np.clip(1.09-.98*((xx-.5)**2+(yy-.49)**2),.53,1)[:,:,None]
    for idx, arr in enumerate(zoom_arrs):
        t = idx / float(num_frames)
        if ambiance == "storm":
            out = _apply_rain(arr, idx, num_frames, drops, with_lightning=True)
        elif ambiance == "rain":
            out = _apply_rain(arr, idx, num_frames, drops, with_lightning=False)
        elif ambiance == "fog":
            out = _apply_fog(arr, t, xx, yy)
        elif ambiance == "fire":
            r, b = arr[:, :, 0].astype(np.float32), arr[:, :, 2].astype(np.float32)
            warm = (r > b + 78.0) & (r > 160.0)
            out = _apply_fire(arr, t, warm)
        else:
            out = arr
        if ambiance == "stars":
            out = _apply_stars(out,t,stars)
            if .26 < t < .55:
                u = (t-.26)/.29
                for j in range(10):
                    x,y = int(w*(.76-.38*u)+j),int(h*(.07+.28*u)-j*.32)
                    if 0<=x<w and 0<=y<h:
                        out[y,x] = np.maximum(out[y,x],np.array([255,220,155])*(1-j/10))
        elif ambiance in ("dust","fire","fog"):
            out = _apply_particles(out,t,sparks,(255,172,78) if ambiance=="fire" else (225,199,147))
        out = np.clip(out*vignette,0,255).astype(np.uint8)
        frames.append(array_to_pixels(out))

    return zoom_arrs[0], frames