"""P2 console Pygame layout: 512x512 dot map + episode panel + status/log.

ADR-047: window is 1600x900 (was 1280x720); the P3 card area is a vertical
stack of four wide cards on the right. Map (512x512), status rows and log
strip keep their P2 semantics; only the window/card geometry changed.

Read-only: this module never sends anything and never touches the game. If the
Chinese font is missing, all labels switch to English (per 5.1: not just a font
substitution).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .map_view import COL_BG, COL_GRID, draw_map

WIDTH, HEIGHT = 1600, 900          # ADR-047: enlarged from 1280x720
MAP_RECT = (20, 60, 512, 512)      # P2 frozen: unchanged
DATA_LEFT = 548                    # ADR-047 middle column: all numbers
DATA_WIDTH = 336
CHARTS_LEFT = 896                  # ADR-047 right column: 2x2 cards
CHARTS_WIDTH = WIDTH - CHARTS_LEFT - 20  # 684
LOG_TOP = 846                      # ADR-047: log strip at window bottom
CHART_TOP = 60                     # first chart row top
CHART_GAP = 10                     # gap between the 2x2 cards
CTRL_RECT = (20, 600, 512, 190)    # ADR-049: P4 controls below map, above log strip
FONT_PATH = Path("C:/Windows/Fonts/msyh.ttc")

ZH = {
    "title": "ETG RL 控制台（只读）",
    "episode": "局数", "steps": "步数", "reward": "奖励", "survival": "存活(秒)",
    "hp": "生命", "damage": "受伤", "deaths": "死亡",
    "enemies": "敌人", "bullets": "子弹", "seq_gap": "序列缺口",
    "packets": "包/秒", "status": "状态", "log": "日志",
    "wall": "灰=墙", "enemy": "红=敌", "bullet": "黄=弹", "player": "青=我",
    "empty": "等待遥测…",
    "p3": "P3 策略指标", "danger": "危险度", "uncertainty": "不确定度",
    "value": "V(s)", "move": "移动分布", "roll": "翻滚分布", "probe": "探针",
}
EN = {
    "title": "ETG RL Console (read-only)",
    "episode": "Episode", "steps": "Steps", "reward": "Reward", "survival": "Survival(s)",
    "hp": "HP", "damage": "Damage", "deaths": "Deaths",
    "enemies": "Enemies", "bullets": "Bullets", "seq_gap": "Seq gap",
    "packets": "Packets/s", "status": "Status", "log": "Log",
    "wall": "grey=wall", "enemy": "red=enemy", "bullet": "yellow=bullet", "player": "cyan=you",
    "empty": "waiting for telemetry...",
    "p3": "P3 policy", "danger": "Danger", "uncertainty": "Uncertainty",
    "value": "V(s)", "move": "move probs", "roll": "roll probs", "probe": "probe",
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


def _bar(surface: Any, x: int, y: int, width: int, height: int,
         fraction: float, colour: tuple[int, int, int]) -> None:
    import pygame
    value = max(0.0, min(1.0, float(fraction)))
    pygame.draw.rect(surface, (45, 50, 60), pygame.Rect(x, y, width, height))
    pygame.draw.rect(surface, colour, pygame.Rect(x, y, int(width * value), height))


def _probs(surface: Any, font: Any, label: str, values: list[float],
           x: int, y: int, width: int, colour: tuple[int, int, int]) -> None:
    import pygame
    _text(surface, font, label, x, y, (150, 160, 175))
    start = x + 78
    slot = max(4, (width - 78) // max(1, len(values)))
    for index, value in enumerate(values):
        height = int(14 * max(0.0, min(1.0, value)))
        pygame.draw.rect(surface, colour,
                         pygame.Rect(start + index * slot, y + 12 - height,
                                     max(2, slot - 2), height))


def draw_controls(screen: Any, snap: dict[str, Any], font: Any, small: Any) -> None:
    """ADR-049: P4 control strip in the empty left column below the map."""
    import pygame

    x, y, w, h = CTRL_RECT
    pygame.draw.rect(screen, (18, 22, 28), pygame.Rect(x, y, w, h))
    pygame.draw.rect(screen, COL_GRID, pygame.Rect(x, y, w, h), 1)
    _text(screen, font, "P4 控制 / Controls", x + 10, y + 8, (120, 210, 210))
    ctrl = snap.get("controls") or {}
    lines = [
        f"↑↓ 模型: {ctrl.get('model', '--')}",
        f"活动: {snap.get('activity', 'idle')}",
        f"训练: {ctrl.get('train_status', 'idle')}",
        f"回放: {ctrl.get('replay_label', '--')} {ctrl.get('replay_progress', '')}",
        "Enter 启停  S 停止  R 回放",
        "Space 暂停  ←→ 跳 5s  Esc 退出",
    ]
    for index, line in enumerate(lines):
        _text(screen, small, line[:70], x + 10, y + 34 + index * 22,
              (195, 205, 215))
    fraction = ctrl.get("replay_progress_frac")
    if isinstance(fraction, (int, float)):
        bar_w = w - 20
        pygame.draw.rect(screen, (40, 50, 60), pygame.Rect(x + 10, y + h - 16, bar_w, 8))
        pygame.draw.rect(
            screen, (110, 220, 130),
            pygame.Rect(x + 10, y + h - 16,
                        int(bar_w * max(0.0, min(1.0, float(fraction)))), 8),
        )


def draw(screen: Any, state: Any, font: Any = None) -> None:
    """Render one full 1600x900 frame from a ConsoleState snapshot (ADR-047)."""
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
    draw_controls(screen, snap, font, small)  # ADR-049

    # ADR-047 middle column: all numeric data (episode metrics + policy now).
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
        _text(screen, font, f"{name}:", DATA_LEFT, y, (150, 160, 175))
        _text(screen, font, value, DATA_LEFT + DATA_WIDTH - 90, y,
              (230, 235, 242))
        y += 30

    policy = snap["policy"]
    norm = math.log(9) + math.log(2)
    policy_rows = [
        (lang["danger"], f"{snap['danger']:.1f}"),
        (lang["uncertainty"],
         f"{policy['entropy'] / norm:.3f}" if policy["valid"] else "--"),
        (lang["value"], f"{policy['value']:.2f}" if policy["valid"] else "--"),
        (lang["move"], "9-dir" if policy["valid"] else "--"),
    ]
    _text(screen, small, lang["p3"], DATA_LEFT, y + 6, (120, 210, 210))
    y += 30
    for name, value in policy_rows:
        _text(screen, font, f"{name}:", DATA_LEFT, y, (150, 160, 175))
        _text(screen, font, value, DATA_LEFT + DATA_WIDTH - 90, y,
              (230, 235, 242))
        y += 30

    # Column separators (ADR-047 three-column reference layout).
    pygame.draw.line(screen, COL_GRID, (DATA_LEFT - 12, 44),
                     (DATA_LEFT - 12, LOG_TOP - 12), 1)
    pygame.draw.line(screen, COL_GRID, (CHARTS_LEFT - 12, 44),
                     (CHARTS_LEFT - 12, LOG_TOP - 12), 1)

    # ADR-047 right column: 2x2 large TensorBoard-style cards.
    from .charts import (DANGER, MOVE_HEAT, UNCERTAINTY, VALUE,
                         draw_compass_card, draw_line_card)
    card_w = (CHARTS_WIDTH - CHART_GAP) // 2
    card_h = (LOG_TOP - 20 - CHART_TOP - CHART_GAP) // 2
    card_x = [CHARTS_LEFT, CHARTS_LEFT + card_w + CHART_GAP]
    card_y = [CHART_TOP, CHART_TOP + card_h + CHART_GAP]

    history = getattr(state, "history", {})
    danger_series = list(history.get("danger", ()))
    entropy_series = list(history.get("entropy", ()))
    value_series = list(history.get("value", ()))
    entropy_norm = [(t, v / norm) for t, v in entropy_series]
    uncertainty_now = f"{policy['entropy'] / norm:.3f}" if policy["valid"] else "--"
    value_now = f"{policy['value']:.2f}" if policy["valid"] else "--"

    card_font = get_font(16)
    draw_line_card(screen, (card_x[0], card_y[0], card_w, card_h),
                   lang["danger"], f"{snap['danger']:.1f}", danger_series,
                   DANGER, y_min=0.0, y_max=100.0, font=card_font)
    draw_line_card(screen, (card_x[1], card_y[0], card_w, card_h),
                   lang["uncertainty"], uncertainty_now, entropy_norm,
                   UNCERTAINTY, y_min=0.0, y_max=1.0, font=card_font)
    draw_line_card(screen, (card_x[0], card_y[1], card_w, card_h),
                   lang["value"], value_now, value_series, VALUE,
                   font=card_font)
    # ADR-048: 3x3 compass of the current move distribution (not time series).
    move_now = list(policy["move_probs"]) if policy["valid"] else None
    draw_compass_card(screen, (card_x[1], card_y[1], card_w, card_h),
                      lang["move"], move_now, MOVE_HEAT, font=card_font)

    # Bottom log strip (last lines from the state machine).
    pygame.draw.line(screen, COL_GRID, (20, LOG_TOP - 10), (WIDTH - 20, LOG_TOP - 10), 1)
    _text(screen, small, lang["log"] + ":", 20, LOG_TOP, (150, 160, 175))
    log_lines = list(state.logs)[-3:]
    for i, line in enumerate(log_lines):
        _text(screen, small, line[:150], 70, LOG_TOP + i * 20, (195, 205, 215))
