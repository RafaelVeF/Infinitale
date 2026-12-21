from functools import lru_cache
from pathlib import Path

import pygame as pg


FRAME = 64
# Rows in retro-effects.png, extracted from Retro Impact Effect Pack 5 A.
CLIP_ROWS = (
    "fire_column", "flame", "lightning", "firebolt", "orb", "slash", "impact", "embers", "ring",
)


class CombatSprites:
    def __init__(self) -> None:
        self.clips: dict[str, tuple[pg.Surface, ...]] = {}
        self.scaled = lru_cache(maxsize=384)(self.scale_frame)
        path = Path(__file__).resolve().parent.parent / "assets" / "combat" / "retro-effects.png"
        try:
            atlas = pg.image.load(path).convert_alpha()
        except (OSError, pg.error):
            return
        if atlas.get_size() != (9 * FRAME, len(CLIP_ROWS) * FRAME):
            return
        for row, name in enumerate(CLIP_ROWS):
            frames = [
                atlas.subsurface((column * FRAME, row * FRAME, FRAME, FRAME))
                for column in range(9)
            ]
            while frames and not frames[-1].get_bounding_rect().width:
                frames.pop()
            if frames:
                self.clips[name] = tuple(frames)

    def scale_frame(self, name: str, index: int, width: int, height: int, angle: int) -> pg.Surface:
        sprite = pg.transform.scale(self.clips[name][index], (width, height))
        return pg.transform.rotate(sprite, angle) if angle else sprite

    def draw(self, target: pg.Surface, name: str, point, size, progress: float, *,
             angle: float = 0, anchored: bool = False, loop: bool = False) -> bool:
        frames = self.clips.get(name)
        if not frames:
            return False
        length = len(frames)
        if loop and length > 2:
            start = length // 3
            # Reuse mature frames in both directions while a hazard remains active.
            span = length - start - 1
            tick = int(max(0, progress) * 13) % (2 * span)
            index = start + min(tick, 2 * span - tick)
        else:
            index = min(length - 1, max(0, int(progress * length)))
        width, height = (max(4, round(value / 4) * 4) for value in size)
        rotation = (round(angle / 10) * 10) % 360
        sprite = self.scaled(name, index, width, height, rotation)
        rect = sprite.get_rect(midbottom=point) if anchored else sprite.get_rect(center=point)
        target.blit(sprite, rect)
        return True
