"""
ai/image_generator.py
Génération asynchrone d'illustrations Dark Fantasy avec cache disque local.
Chaîne de fournisseurs : Cache disque -> Cloudflare Workers AI (FLUX.1 schnell) -> Pollinations -> Repli local.
"""

import asyncio
import base64
import hashlib
import io
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image

from ui.image_renderer import get_generated_cache_dir, get_scene_fallback_path

STYLE_VERSION = "v4_dark_fantasy_silhouette"
STYLE_SUFFIX = (
    ", dark fantasy illustration, bold simple composition, "
    "clear central silhouette against a contrasting background, "
    "dramatic rim lighting, minimal clutter, no text, no watermark"
)
MIN_GENERATION_COOLDOWN = 5.0
_last_remote_call_ts = 0.0


def _cache_path_for(
    prompt: str,
    location: str = "",
    scene_tag: str = "",
    ambiance: str = "",
    seed: int = 0,
) -> str:
    """Clé de cache stricte : réutilise une image uniquement si le contexte complet correspond."""
    raw = (
        f"{STYLE_VERSION}|{location.strip().lower()}|{scene_tag.strip().lower()}|"
        f"{ambiance.strip().lower()}|{prompt.strip().lower()}|{seed}"
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return os.path.join(get_generated_cache_dir(), f"scene_{digest}.png")


def find_cached_scene(location: str, scene: dict) -> str | None:
    name = scene.get("image", "")
    if (name.startswith("scene_") and name.endswith(".png")
            and name == os.path.basename(name) and ":" not in name):
        path = os.path.join(get_generated_cache_dir(), name)
        if os.path.isfile(path):
            return path
    if not scene.get("prompt"):
        return None
    path = _cache_path_for(scene["prompt"], location, scene.get("tag", ""), scene.get("ambiance", ""))
    return path if os.path.isfile(path) else None


def _generate_cloudflare_sync(full_prompt: str, account_id: str, api_token: str) -> bytes:
    """Appelle Cloudflare Workers AI (@cf/black-forest-labs/flux-1-schnell)."""
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/{account_id}"
        "/ai/run/@cf/black-forest-labs/flux-1-schnell"
    )
    payload = json.dumps({
        "prompt": full_prompt,
        "num_steps": 4,
    }).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
            "User-Agent": "Infinitale/2.0",
        },
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=30) as resp:
        raw_bytes = resp.read()
        ctype = resp.headers.get("Content-Type", "")
        if "application/json" in ctype or raw_bytes[:1] == b"{":
            data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            b64_img = data.get("result", {}).get("image")
            if not b64_img:
                raise RuntimeError("Réponse Cloudflare sans image base64.")
            return base64.b64decode(b64_img)
        return raw_bytes


def _generate_pollinations_sync(full_prompt: str, seed: int = 0) -> bytes:
    """Appelle Pollinations (endpoint authentifié gen.pollinations.ai ou fallback public)."""
    encoded = urllib.parse.quote(full_prompt, safe="")
    pol_key = os.getenv("POLLINATIONS_API_KEY", "").strip()

    if pol_key:
        params = f"model=flux&width=512&height=288&nologo=true&seed={seed or 42}"
        url = f"https://gen.pollinations.ai/image/{encoded}?{params}"
        headers = {
            "Authorization": f"Bearer {pol_key}",
            "User-Agent": "Infinitale/2.0",
        }
    else:
        params = f"width=512&height=288&nologo=true&seed={seed or 42}"
        url = f"https://image.pollinations.ai/prompt/{encoded}?{params}"
        headers = {"User-Agent": "Infinitale/2.0"}

    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=35) as resp:
        return resp.read()


def _save_validated_png(img_bytes: bytes, dest_path: str, crop_bottom_ratio: float = 0.0) -> str:
    """Valide l'image, rogne optionnellement le bas (filigrane) et enregistre en PNG."""
    with Image.open(io.BytesIO(img_bytes)) as img:
        rgb = img.convert("RGB")
        if 0.0 < crop_bottom_ratio < 0.3:
            w, h = rgb.size
            rgb = rgb.crop((0, 0, w, int(h * (1.0 - crop_bottom_ratio))))
        rgb.save(dest_path, format="PNG")
    return dest_path


def _generate_or_load_sync(
    prompt: str,
    scene_tag: str,
    location: str = "",
    ambiance: str = "",
    force_regenerate: bool = False,
) -> tuple[str, str]:
    global _last_remote_call_ts

    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        return get_scene_fallback_path(scene_tag), "fallback (prompt vide)"

    seed = int(time.time()) % 100000 if force_regenerate else 0
    cache_path = _cache_path_for(clean_prompt, location, scene_tag, ambiance, seed=seed)

    if not force_regenerate and os.path.isfile(cache_path):
        return cache_path, "cache"

    now = time.time()
    if not force_regenerate and (now - _last_remote_call_ts) < MIN_GENERATION_COOLDOWN:
        return get_scene_fallback_path(scene_tag), "cooldown"

    _last_remote_call_ts = now
    full_prompt = f"{clean_prompt}{STYLE_SUFFIX}"
    last_err = "erreur inconnue"

    cf_account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    cf_token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if cf_account and cf_token:
        try:
            img_bytes = _generate_cloudflare_sync(full_prompt, cf_account, cf_token)
            return _save_validated_png(img_bytes, cache_path), "cloudflare"
        except Exception as exc:
            last_err = f"CF:{type(exc).__name__}"

    try:
        img_bytes = _generate_pollinations_sync(full_prompt, seed=seed)
        return _save_validated_png(img_bytes, cache_path, crop_bottom_ratio=0.10), "pollinations"
    except urllib.error.HTTPError as exc:
        last_err = f"HTTP {exc.code}"
    except Exception as exc:
        last_err = type(exc).__name__

    return get_scene_fallback_path(scene_tag), f"fallback ({last_err})"


async def fetch_scene_image(
    prompt: str,
    scene_tag: str = "cave",
    location: str = "",
    ambiance: str = "",
    force_regenerate: bool = False,
) -> tuple[str, str]:
    """Point d'entrée asynchrone non-bloquant pour l'UI Textual."""
    return await asyncio.to_thread(
        _generate_or_load_sync,
        prompt,
        scene_tag,
        location,
        ambiance,
        force_regenerate,
    )