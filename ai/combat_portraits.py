import asyncio
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import tempfile

from PIL import Image, ImageOps

from ai.image_generator import _generate_cloudflare_sync, _generate_pollinations_sync
from core.combat import Encounter


CACHE_VERSION = "portrait-original-v2"


def _write_atomic(path: Path, content: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        file.write(content)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _load_or_generate(cache: Path, encounter: Encounter) -> Image.Image:
    key = sha256(f"{CACHE_VERSION}|{encounter.kind}|{encounter.description.casefold()}".encode()).hexdigest()[:24]
    png = cache / f"{key}.png"
    if png.is_file():
        try:
            with Image.open(png) as image:
                return image.convert("RGBA")
        except OSError:
            pass
    prompt = (
        f"{encounter.description}. Single isolated dark fantasy enemy, centered head and shoulders, "
        "bright frontal key light and silver rim light, face and clothing visibly detailed, black background, no letters, "
        "no text, no border, no UI. Retro role-playing game portrait."
    )
    account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if account and token:
        try:
            raw = _generate_cloudflare_sync(prompt, account, token)
        except Exception:
            raw = _generate_pollinations_sync(prompt)
    else:
        raw = _generate_pollinations_sync(prompt)
    with Image.open(BytesIO(raw)) as generated:
        portrait = ImageOps.exif_transpose(generated).convert("RGBA")
    cache.mkdir(parents=True, exist_ok=True)
    output = BytesIO()
    portrait.save(output, format="PNG")
    _write_atomic(png, output.getvalue())
    return portrait


async def load_enemy_portrait(cache: Path, encounter: Encounter) -> Image.Image:
    return await asyncio.to_thread(_load_or_generate, cache, encounter)
