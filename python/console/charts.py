"""TensorBoard-style console cards (pure Pygame, read-only).

ADR-046: line cards + ``draw_heatmap_card`` (time x direction probability).
ADR-048: ``draw_compass_card`` replaces the heatmap with a 3x3 direction
compass showing the current move probability per direction.

No new dependency, no game/TCP access. All drawing is into a caller-owned
surface; the module is a pure function of ``(surface, rect, samples)``.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

# ADR-046 frozen palette (matches the reference TensorBoard card style).
CARD_BG = (31, 36, 48)
CARD_BORDER = (48, 56, 74)
GRID = (58, 66, 82)
TICK_TEXT = (222, 230, 240)
DANGER = (230, 120, 92)     # #e6785c
UNCERTAINTY = (120, 208, 224)  # #78d0e0
VALUE = (232, 188, 108)     # #e8bc6c
MOVE_HEAT = (120, 208, 224)

# ADR-048: 3x3 compass. Index 0 = stop; 1..8 = DIR8 (y positive up, ADR-039).
# Grid rows top->bottom, cols left->right; None = no cell (centre is stop).
COMPASS_CELLS: tuple[tuple[int, str] | None, ...] = (
    (8, "↖"), (1, "↑"), (2, "↗"),
    (7, "←"), (0, "停"), (3, "→"),
    (6, "↙"), (5, "↓"), (4, "↘"),
)
COMPASS_LABELS = {
    0: "停", 1: "上", 2: "右上", 3: "右", 4: "右下",
    5: "下", 6: "左下", 7: "左", 8: "左上",
}

LEFT_INSET = 46
RIGHT_INSET = 8
TOP_INSET = 46           # ADR-047: clear gap below card title (was 28)
BOTTOM_INSET = 22        # ADR-047: keep -60s/now ticks inside card (was 14)
X_TICK_LEFT = 34         # ADR-047: shift -60s right of the 0.0 y-tick
MAX_POINTS = 320  # downsample long series; 60s @ 15Hz = 900 raw samples


def _font(size: int) -> Any:
    from .ui import get_font
    return get_font(size)


def _blend(bg: tuple[int, int, int], fg: tuple[int, int, int],
           alpha: float) -> tuple[int, int, int]:
    a = max(0.0, min(1.0, alpha))
    return tuple(int(b * (1 - a) + f * a) for b, f in zip(bg, fg))


def _card(surface: Any, rect: Sequence[int], title: str, value: str,
          colour: tuple[int, int, int], font: Any) -> tuple[int, int, int, int]:
    import pygame
    x, y, w, h = (int(v) for v in rect)
    pygame.draw.rect(surface, CARD_BG, pygame.Rect(x, y, w, h), border_radius=8)
    pygame.draw.rect(surface, CARD_BORDER, pygame.Rect(x, y, w, h),
                     width=1, border_radius=8)
    surface.blit(font.render(title, True, colour), (x + 8, y + 4))
    if value:
        value_surface = font.render(value, True, colour)
        surface.blit(value_surface, (x + w - 8 - value_surface.get_width(), y + 4))
    return (x + LEFT_INSET, y + TOP_INSET,
            w - LEFT_INSET - RIGHT_INSET, h - TOP_INSET - BOTTOM_INSET)


def _downsample(values: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    if len(values) <= MAX_POINTS:
        return list(values)
    step = math.ceil(len(values) / MAX_POINTS)
    return [values[i] for i in range(0, len(values), step)] + [values[-1]]


def _tick_tag(surface: Any, font: Any, text: str, cx: int, cy: int,
              colour: tuple[int, int, int], centre_x: bool = True) -> None:
    import pygame
    label = font.render(text, True, TICK_TEXT)
    lw, lh = label.get_size()
    bx = cx - lw // 2 if centre_x else cx - lw
    by = cy - lh // 2
    pygame.draw.rect(surface, _blend(CARD_BG, colour, 0.55),
                     pygame.Rect(bx - 3, by - 1, lw + 6, lh + 2), border_radius=4)
    surface.blit(label, (bx, by))


def draw_line_card(
    surface: Any,
    rect: Sequence[int],
    title: str,
    value: str,
    samples: Iterable[tuple[float, float]],
    colour: tuple[int, int, int],
    y_min: float | None = None,
    y_max: float | None = None,
    unit: str = "",
    font: Any = None,
) -> None:
    """One TensorBoard-style filled line card."""
    import pygame

    font = font or _font(13)
    px, py, pw, ph = _card(surface, rect, title, value, colour, font)
    if pw <= 4 or ph <= 4:
        return

    points = _downsample([(float(t), float(v)) for t, v in samples])
    if y_min is None or y_max is None:
        values = [v for _, v in points]
        lo = min(values) if values else 0.0
        hi = max(values) if values else 1.0
        span = hi - lo if hi > lo else max(1.0, abs(hi))
        y_min = lo - span * 0.1 if y_min is None else y_min
        y_max = hi + span * 0.1 if y_max is None else y_max
    if y_max <= y_min:
        y_max = y_min + 1.0

    for row in range(3):
        gy = py + int(ph * row / 2)
        pygame.draw.line(surface, GRID, (px, gy), (px + pw, gy), 1)
        tick = y_max - (y_max - y_min) * row / 2
        _tick_tag(surface, font, f"{tick:.1f}{unit}", px - 4, gy, colour,
                  centre_x=False)
    for col in range(4):
        gx = px + int(pw * col / 3)
        pygame.draw.line(surface, GRID, (gx, py), (gx, py + ph), 1)
    _tick_tag(surface, font, "-60s", px + X_TICK_LEFT, py + ph + 8, colour)
    _tick_tag(surface, font, "now", px + pw - 12, py + ph + 8, colour)

    if not points:
        return

    t_min = points[0][0]
    t_max = points[-1][0]
    t_span = max(t_max - t_min, 1e-6)
    coords = [
        (px + int((t - t_min) / t_span * pw),
         py + int(ph - (v - y_min) / (y_max - y_min) * ph))
        for t, v in points
    ]

    overlay = pygame.Surface((pw, ph), pygame.SRCALPHA)
    rel = [(cx - px, cy - py) for cx, cy in coords]
    if len(rel) >= 3:
        pygame.draw.polygon(overlay, (*colour, 42),
                            rel + [(pw, ph), (0, ph)])
    surface.blit(overlay, (px, py))
    if len(coords) >= 2:
        pygame.draw.lines(surface, colour, False, coords, 2)
    else:
        pygame.draw.circle(surface, colour, coords[0], 3)


def draw_heatmap_card(
    surface: Any,
    rect: Sequence[int],
    title: str,
    samples: Iterable[tuple[float, Sequence[float]]],
    colour: tuple[int, int, int] = MOVE_HEAT,
    font: Any = None,
) -> None:
    """One time x 9-direction probability heatmap card."""
    import pygame

    font = font or _font(13)
    px, py, pw, ph = _card(surface, rect, title, "", colour, font)
    if pw <= 4 or ph <= 4:
        return

    rows = 9
    data = [list(probs) for _, probs in samples]
    if not data:
        return
    cols = min(len(data), max(1, pw // 4))
    if len(data) > cols:
        stride = math.ceil(len(data) / cols)
        data = data[::stride][:cols]
        cols = len(data)

    cell_w = max(2, pw // cols)
    cell_h = max(2, ph // rows)
    for col, probs in enumerate(data):
        cx = px + col * cell_w
        for row in range(rows):
            p = 0.0
            if row < len(probs):
                try:
                    p = float(probs[row])
                except (TypeError, ValueError):
                    p = 0.0
                if not math.isfinite(p):
                    p = 0.0
            p = max(0.0, min(1.0, p))
            pygame.draw.rect(surface, _blend(CARD_BG, colour, 0.06 + 0.94 * p),
                             pygame.Rect(cx, py + row * cell_h,
                                         max(1, cell_w - 1), max(1, cell_h - 1)))
    _tick_tag(surface, font, "-60s", px + X_TICK_LEFT, py + ph + 8, colour)
    _tick_tag(surface, font, "now", px + pw - 12, py + ph + 8, colour)


def draw_compass_card(
    surface: Any,
    rect: Sequence[int],
    title: str,
    probs: Sequence[float] | None,
    colour: tuple[int, int, int] = MOVE_HEAT,
    font: Any = None,
) -> None:
    """ADR-048: 3x3 direction compass of the *current* move distribution.

    Each cell shows an arrow + probability; background brightness = probability
    and the argmax cell gets a bright border. ``probs`` is ``move_probs[0..8]``
    (0=stop, 1..8=Dir8). Missing/nonfinite values render as ``--`` and never
    raise. Pure draw: no game/TCP access, no data mutation.
    """
    import pygame

    font = font or _font(14)
    x, y, w, h = (int(v) for v in rect)
    pygame.draw.rect(surface, CARD_BG, pygame.Rect(x, y, w, h), border_radius=8)
    pygame.draw.rect(surface, CARD_BORDER, pygame.Rect(x, y, w, h),
                     width=1, border_radius=8)
    surface.blit(font.render(title, True, colour), (x + 8, y + 4))

    values: list[float] = []
    ok = probs is not None and len(probs) == 9
    if ok:
        for raw in probs:
            try:
                v = float(raw)
            except (TypeError, ValueError):
                ok = False
                break
            if not math.isfinite(v):
                ok = False
                break
            values.append(max(0.0, min(1.0, v)))
    if not ok:
        values = [0.0] * 9

    argmax = max(range(9), key=lambda i: values[i]) if ok and any(values) else None

    # Right of title: current dominant direction (e.g. "-> right 97%").
    if argmax is not None:
        arrow = next((a for i, a in COMPASS_CELLS if i == argmax), "")
        head = f"{arrow} {COMPASS_LABELS.get(argmax, '?')} {values[argmax]*100:.0f}%"
    else:
        head = "--"
    head_surface = font.render(head, True, (230, 238, 246))
    surface.blit(head_surface, (x + w - 8 - head_surface.get_width(), y + 4))

    # Square-ish 3x3 grid centred in the card body.
    grid_top = y + 38
    grid_bottom = y + h - 10
    avail_h = max(30, grid_bottom - grid_top)
    avail_w = max(30, w - 2 * LEFT_INSET)
    cell = max(18, min(avail_w // 3, avail_h // 3))
    grid_w = grid_h = cell * 3
    gx = x + (w - grid_w) // 2
    gy = grid_top + (avail_h - grid_h) // 2
    small = _font(max(11, cell // 3))

    for slot, info in enumerate(COMPASS_CELLS):
        row, col = divmod(slot, 3)
        cx = gx + col * cell
        cy = gy + row * cell
        idx = info[0] if info else 0
        arrow = info[1] if info else "·"
        p = values[idx] if ok else 0.0
        pygame.draw.rect(surface, _blend(CARD_BG, colour, 0.08 + 0.72 * p),
                         pygame.Rect(cx, cy, cell - 2, cell - 2), border_radius=4)
        if idx == argmax:
            pygame.draw.rect(surface, colour,
                             pygame.Rect(cx, cy, cell - 2, cell - 2),
                             width=2, border_radius=4)
        text = f"{arrow} {p*100:.0f}%" if ok else "--"
        glyph = font.render(text, True,
                            (238, 244, 250) if ok else (150, 160, 175))
        if glyph.get_width() > cell - 4 or glyph.get_height() > cell - 4:
            glyph = small.render(text, True,
                                 (238, 244, 250) if ok else (150, 160, 175))
        surface.blit(
            glyph,
            (cx + (cell - 2 - glyph.get_width()) // 2,
             cy + (cell - 2 - glyph.get_height()) // 2),
        )
