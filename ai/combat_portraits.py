import asyncio
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import tempfile
import re
from core.encounters import key as normalize

import numpy as np
from PIL import Image, ImageOps, ImageFilter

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


def _subject(encounter):
    name = re.sub(r"(?<=[a-zà-ÿ])(?=[A-ZÀ-Þ])", " ", encounter.name)
    text = normalize(name + " " + encounter.description)
    if re.search(r"\b(boule|balle|sphere|orbe)\b",text) and ("piqu" in text or "pic" in text):
        return "Only a floating spherical iron ball covered in long sharp conical spikes, riveted metal, inanimate object, no face, no character, no handle"
    if re.search(r"\btroll?\b",text) and any(x in text for x in ("chiotte","toilet","latrine")):
        return "A hulking green swamp troll emerging from a cracked porcelain toilet, mossy tusks, toilet seat collar and rusty plumbing club"
    if re.search(r"\b(poules?|poulets?|coqs?)\b",text) and any(x in text for x in ("souver","roi","reine","empereur")):
        return "A regal chicken monarch, proud feathered bird with golden crown, red comb, beak, clawed feet and tiny ermine cape, fully avian anatomy"
    designs = (
        (("archer", "archere", "ranger"), "Wild human huntress, windblown braids, green leaf cloak, tall curved wooden bow and feathered arrows" if "archere" in text or "huntress" in text else "Human ranger in a leaf cloak, longbow and quiver of feathered arrows"),
        (("excrement", "fumier", "crotte"), "Grotesque human sewer king with a filthy moustache, cracked chamber pot crown, dung-stained robes, buzzing flies and a golden plunger sceptre"),
        (("dragon", "wyvern"), "Huge true reptilian dragon, long crocodilian snout, luminous slit pupils, overlapping scales and broad leathery wings, beast anatomy"),
        (("chevalier", "knight"), "Human knight wearing a closed steel visor, flowing plume and engraved plate pauldrons"),
        (("necromanc", "liche"), "Gaunt undead sorcerer wearing a tattered hood and bone necklaces, skeletal hands"),
        (("bandit", "brigand"), "Scarred human outlaw wearing a cloth face mask and patched leather vest"),
        (("loup", "wolf"), "Snarling wild wolf with dense fur, pointed ears and a long muzzle"),
        (("squelette", "skeleton"), "Undead skeleton, bare cracked skull, empty sockets and rusty chainmail"),
    )
    for terms, design in designs:
        if any(term in text for term in terms):
            return design
    return None


def _read_cached(path):
    try:
        with Image.open(path) as image:
            return image.convert("RGBA")
    except OSError:
        return None


async def load_enemy_portrait(cache: Path, encounter: Encounter) -> Image.Image:
    known = _subject(encounter)
    subject = known or encounter.name
    identity = "|".join((encounter.kind, encounter.name.casefold(), encounter.description.casefold(),subject.casefold()))
    version = "bestiary-v3|" if known else "literal-v4|"
    digest = sha256((version+identity).encode()).hexdigest()
    seed = int(digest[:7],16)+1
    png = cache / f"{digest[:24]}.png"
    cached = await asyncio.to_thread(_read_cached,png)
    if cached is not None:
        return cached
    if not known:
        from ai.llm_client import describe_subject
        label = encounter.name
        if encounter.description.casefold() != label.casefold():
            label += " — " + encounter.description
        subject = await describe_subject(label) or label
    else:
        subject = f'{subject}. {encounter.description}'
    return await asyncio.to_thread(_generate_portrait,png,seed,subject)


def _generate_portrait(png,seed,subject):
    prompt = (
        f"{subject}. "
        "Single isolated game sprite, centered, filling the canvas, clean silhouette. Keep the actual species and anatomy. "
        "Medieval woodcut, ink planes, bronze rim light, pure black background extending to every edge. No scenery, doorway, frame, border, signature, seal or typography."
    )
    account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if account and token:
        try:
            raw = _generate_cloudflare_sync(prompt, account, token)
        except Exception:
            raw = _generate_pollinations_sync(prompt,seed=seed)
    else:
        raw = _generate_pollinations_sync(prompt,seed=seed)
    with Image.open(BytesIO(raw)) as generated:
        portrait = ImageOps.exif_transpose(generated).convert("RGBA")
    png.parent.mkdir(parents=True, exist_ok=True)
    output = BytesIO()
    portrait.save(output, format="PNG")
    _write_atomic(png, output.getvalue())
    return portrait





def _enclosure(ink: np.ndarray) -> np.ndarray:
    """Count rays hitting the silhouette in eight directions, including diagonals."""
    h, w = ink.shape
    votes = np.zeros((h,w),dtype=np.uint8)
    for axis in (0,1):
        votes += np.logical_or.accumulate(ink,axis=axis)
        votes += np.flip(np.logical_or.accumulate(np.flip(ink,axis),axis=axis),axis)
    for plane, score in ((ink,votes),(ink[::-1],votes[::-1])):
        for step in (1,-1):
            # A row inherits the preceding diagonal rays, without wrapping at the edge.
            rays = np.zeros(w+2,dtype=bool)
            prior = rays[:-2] if step==1 else rays[2:]
            for row, counts in zip(plane,score):
                rays[1:-1] = row | prior
                counts += rays[1:-1]
    return votes


def _fill_closed(barrier: Image.Image) -> Image.Image:
    """Flood the outside by horizontal runs, not individual pixels."""
    empty = np.pad(np.asarray(barrier)==0,1,constant_values=True)
    # Label each horizontal run once. Neighbouring rows connect wherever
    # their runs overlap, even if a contour doubles back on itself.
    starts = empty.copy()
    starts[:,1:] &= ~empty[:,:-1]
    labels = starts.cumsum(dtype=np.int32).reshape(empty.shape)
    labels[~empty] = 0
    links = empty[1:] & empty[:-1]
    links[:,1:] &= starts[1:,1:] | starts[:-1,1:]
    upper = labels[:-1][links]
    lower = labels[1:][links]
    neighbours = [[] for _ in range(int(labels.max())+1)]
    for a,b in zip(upper.tolist(),lower.tolist()):
        neighbours[a].append(b)
        neighbours[b].append(a)
    exterior = np.zeros(len(neighbours),dtype=bool)
    pending = [1]
    exterior[1] = True
    while pending:
        for label in neighbours[pending.pop()]:
            if not exterior[label]:
                exterior[label] = True
                pending.append(label)
    return Image.fromarray(np.where(exterior[labels[1:-1,1:-1]],0,255).astype("uint8"))


def _strip_print_edges(src: Image.Image) -> Image.Image:
    """Find bright paper rims framing a dark print, including irregular torn edges."""
    light = np.asarray(src.convert("L"))
    h,w = light.shape
    cuts = []
    for side in (light.T,light,light.T[::-1],light[::-1]):
        depth = max(3,len(side)//20)
        profile = (side[:depth] > 100).mean(axis=1)
        lines = np.flatnonzero(profile > .66)
        if not len(lines):
            cuts.append(0)
            continue
        # The paper must give way to a dark margin, not a light sky.
        end = int(lines[-1])+1
        if np.median(side[end:end+depth]) > 50:
            cuts.append(0)
            continue
        while end < depth and profile[end] > .01:
            end += 1
        cuts.append(end+2)
    if not any(cuts):
        return src
    left,top,right,bottom = cuts
    return src.crop((left,top,w-right,h-bottom))


def _discard_margin_marks(contrast: np.ndarray) -> None:
    """Remove isolated signatures only across a wide, empty gutter."""
    h,w = contrast.shape
    for side in (contrast,contrast[:,::-1]):
        density = (side > 20).mean(axis=0)
        empty = density < .004
        transitions = np.diff(np.r_[False,empty,False].astype(int))
        for start,end in zip(np.flatnonzero(transitions==1),np.flatnonzero(transitions==-1)):
            if start > w*.14 or end > w*.48 or end-start < w*.065:
                continue
            if density[:start].sum() < w*.01:
                side[:,:end] = 0


def _silhouette(src: Image.Image) -> Image.Image:
    alpha = src.getchannel("A")
    if alpha.getextrema()[0] < 255:
        return alpha

    # Estimate the backdrop from the perimeter, before shrinking thin outlines.
    rgb = np.asarray(src)[:,:,:3].astype(np.int16)
    edge = np.concatenate((rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]))
    base = np.median(edge,axis=0).astype(np.int16)
    noise = np.percentile(np.max(np.abs(edge-base),axis=1),55)
    contrast = np.max(np.abs(rgb-base),axis=2)
    _discard_margin_marks(contrast)
    ink = contrast > np.clip(noise+4,4,32)
    if not ink.any():
        return alpha

    # Require support in every direction before bridging small gaps.
    # This keeps open valleys between wings and horns transparent.
    contours = contrast > np.clip(noise*2+14,14,55)
    votes = _enclosure(contours)
    support = ink | (votes==8)
    mask = Image.fromarray(support.astype("uint8")*255)
    # Bridge narrow seams at a radius proportional to the source resolution.
    radius = max(1,min(5,round(min(src.size)/160)))
    kernel = 2*radius+1
    barrier = mask.filter(ImageFilter.MaxFilter(kernel)).filter(ImageFilter.MinFilter(kernel))
    return _fill_closed(barrier)


def engrave(original: Image.Image) -> Image.Image:
    src = original.convert("RGBA")
    src.thumbnail((1024,1024),Image.Resampling.LANCZOS)
    has_alpha = src.getchannel("A").getextrema()[0] < 255
    if not has_alpha:
        src = _strip_print_edges(src)
    mask = _silhouette(src)
    bounds = mask.getbbox()
    if bounds:
        src.putalpha(mask)
        src = src.crop(bounds)
    src.thumbnail((192,192),Image.Resampling.LANCZOS)
    a = src.getchannel("A")
    grey = ImageOps.autocontrast(src.convert("L"),cutoff=(1,1),mask=a)
    grey = grey.filter(ImageFilter.UnsharpMask(radius=1.3,percent=125,threshold=4))
    lum = np.asarray(grey,dtype=float)/255
    y,x = np.indices(lum.shape)
    # Ordered half tones and sparse diagonal hatching, stable across frames.
    grain = np.array([[0,8,2,10],[12,4,14,6],[3,11,1,9],[15,7,13,5]])
    level = np.clip(np.rint(lum**.79*15+(grain[y%4,x%4]-7.5)/18
                             - ((x+2*y)%7==0)*(lum<.55)*.76),0,15).astype(int)
    stops = np.array([(8,7,11),(33,27,36),(89,69,53),(164,122,70),(230,189,118),(255,240,204)])
    palette = np.stack([np.interp(np.arange(16),[0,3,6,9,12,15],c) for c in stops.T],axis=1)
    out = Image.fromarray(palette[level].astype("uint8"))
    out.putalpha(a if has_alpha else
                 a.point(lambda v: min(255,max(0,(v-35)*1.45))))
    return out


def _sprite(cache, original):
    stamp = sha256(str(original.size).encode()+original.tobytes()).hexdigest()[:24]
    path = cache / "sprites" / f"engraving-v3-{stamp}.png"
    if path.exists():
        try:
            with Image.open(path) as image:
                return image.convert("RGBA")
        except OSError:
            pass
    sprite = engrave(original)
    path.parent.mkdir(parents=True,exist_ok=True)
    data = BytesIO()
    sprite.save(data,format="PNG")
    _write_atomic(path,data.getvalue())
    return sprite


async def load_combat_sprite(cache, encounter):
    original = await load_enemy_portrait(cache,encounter)
    return await asyncio.to_thread(_sprite,cache,original)
