"""P2 console Pygame layout: 512x512 dot map + episode panel + status/log.

Read-only: this module never sends anything and never touches the game. If the
Chinese font is missing, all labels switch to English (per 5.1: not just a font
substitution).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .map_view import COL_BG, COL_GRID, draw_map

WIDTH, HEIGHT = 1280, 720
MAP_RECT = (20, 60, 512, 512)
PANEL_LEFT = 556
PANEL_WIDTH = WIDTH - PANEL_LEFT - 20
LOG_TOP = 596
FONT_PATH = Path("C:/Windows/Fonts/msyh.ttc")

ZH = {
    "title": "ETG RL 控制台（只读）",
    "episode": "局数", "steps": "步数", "reward": "奖励", "survival": "存活(秒)",
    "hp": "生命", "damage": "受伤", "deaths": "死亡",
    "enemies": "敌人", "bullets": "子弹", "seq_gap": "序列缺口",
    "packets": "包/秒", "status": "状态", "log": "日志",
    "wall": "灰=墙", "enemy": "红=敌", "bullet": "黄=弹", "player": "青=我",
    "empty": "等待遥测…",
}
EN = {
    "title": "ETG RL Console (read-only)",
    "episode": "Episode", "steps": "Steps", "reward": "Reward", "survival": "Survival(s)",
    "hp": "HP", "damage": "Damage", "deaths": "Deaths",
    "enemies": "Enemies", "bullets": "Bullets", "seq_gap": "Seq gap",
    "packets": "Packets/s", "status": "Status", "log": "Log",
    "wall": "grey=wall", "enemy": "red=enemy", "bullet": "yellow=bullet", "player": "cyan=you",
    "empty": "waiting for telemetry...",
}


def labels() -> dict[str, str]:
    return ZH if FONT_PATH.exists() else EN


def get_font(size: int) -> Any:
    """Return a Pygame font; labels() decides language, this only renders it."""
    import pygame
    if FONT_PATH.exists():
        try:
            return pygame.font.Font(str(FONT_PATH), size)
        except OSError:
            pass
    return pygame.font.SysFont("consolas,dejavusans,arial", size)


def set_dpi_awareness() -> None:
    """Best-effort Windows DPI awareness so 125%/150% scaling is not blurry."""
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v2
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    except (ImportError, AttributeError, OSError):
        pass


def _text(surface: Any, font: Any, text: str, x: int, y: int,
          colour: tuple[int, int, int] = (225, 230, 238)) -> None:
    surface.blit(font.render(text, True, colour), (x, y))


def draw(screen: Any, state: Any, font: Any = None) -> None:
    """Render one full 1280x720 frame from a ConsoleState snapshot."""
    import pygame

    lang = labels()
    font = font or get_font(18)
    small = get_font(14)
    big = get_font(24)
    screen.fill((12, 14, 18))

    snap = state.snapshot()
    _text(screen, big, lang["title"], 20, 16, (120, 210, 210))
    status_line = f"{lang['status']}: {snap['status']}"
    if snap["age"] is not None:
        status_line += f" {snap['age']:.2f}s"
    _text(screen, font, status_line, WIDTH - 300, 20,
          (110, 220, 130) if snap["status"] == "live" else (220, 160, 90))

    payload = state.last_payload
    if payload is not None:
        draw_map(screen, MAP_RECT, payload, state.trail)
        pygame.draw.rect(screen, COL_GRID,
                         pygame.Rect(MAP_RECT[0] - 1, MAP_RECT[1] - 1,
                                     MAP_RECT[2] + 2, MAP_RECT[3] + 2), 1)
    else:
        screen.fill(COL_BG, pygame.Rect(*MAP_RECT))
        _text(screen, font, lang["empty"], MAP_RECT[0] + 24, MAP_RECT[1] + 24, (120, 130, 140))

    legend = "  ".join(f"{lang[k]}" for k in ("wall", "enemy", "bullet", "player"))
    _text(screen, small, legend, MAP_RECT[0], 578, (140, 150, 165))

    # Right panel: per-episode metrics (only what the payload provides).
    rows = [
        (lang["episode"], str(snap["episode"])),
        (lang["steps"], str(snap["steps"])),
        (lang["reward"], f"{snap['reward']:.2f}"),
        (lang["survival"], f"{snap['survival']:.1f}"),
        (lang["hp"], f"{snap['hp']:.1f} / {snap['max_hp']:.1f}"),
        (lang["damage"], f"{snap['damage']:.2f}"),
        (lang["deaths"], str(snap["deaths"])),
        (lang["enemies"], str(snap["enemies"])),
        (lang["bullets"], str(snap["bullets"])),
        (lang["seq_gap"], str(snap["seq_gap"])),
        (lang["packets"], str(snap["packets_per_s"])),
    ]
    y = 62
    for name, value in rows:
        _text(screen, font, f"{name}:", PANEL_LEFT, y, (150, 160, 175))
        _text(screen, font, value, PANEL_LEFT + PANEL_WIDTH // 2, y, (230, 235, 242))
        y += 30

    # Bottom log strip (last lines from the state machine).
    pygame.draw.line(screen, COL_GRID, (20, LOG_TOP - 10), (WIDTH - 20, LOG_TOP - 10), 1)
    _text(screen, small, lang["log"] + ":", 20, LOG_TOP, (150, 160, 175))
    log_lines = list(state.logs)[-3:]
    for i, line in enumerate(log_lines):
        _text(screen, small, line[:150], 70, LOG_TOP + i * 20, (195, 205, 215))
