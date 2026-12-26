"""Animated shifting-gradient and 8-bit pixel hacker Canvas widgets for Tkinter."""

from __future__ import annotations

import math
import tkinter as tk
from typing import Callable


GRADIENT_STOPS: tuple[tuple[int, int, int], ...] = (
    (10, 16, 36),
    (24, 18, 66),
    (11, 48, 66),
    (40, 16, 68),
    (10, 44, 38),
    (14, 24, 54),
)

NEON_STOPS: tuple[tuple[int, int, int], ...] = (
    (34, 211, 238),
    (52, 211, 153),
    (168, 85, 247),
    (56, 189, 248),
)

# 22x16 sprite: H/h hoodie, S face, V visor, M monitor, G CRT, c code, y cursor, K/L desk.
HACKER_SPRITE: tuple[str, ...] = (
    "......................",
    "....HHHHHH............",
    "...HhhhhhhH...........",
    "..HhhSSSShhH..........",
    "..HhSVVVVShH..MMMMMMMM",
    "..HhSSSSSShH..MGGGGGGM",
    "...HHHHHHHH...MGcccGGM",
    "..HhhHHHHhhH..MGccGGGM",
    ".HhhHHHHHHhhH.MGccccyM",
    ".HhhHHHHHHhhH.MGcGGGGM",
    "..HHhhhhhhHH..MGGGGGGM",
    "....HHHHHH....MMMMMMMM",
    "......KK........MMMM..",
    ".KKKKKKKKKKKKKKKKKKKK.",
    ".KLLLLLLLLLLLLLLLLLLK.",
    "......................",
)

SPRITE_COLORS: dict[str, str] = {
    "H": "#1e293b",
    "h": "#334155",
    "S": "#0f172a",
    "V": "#22d3ee",
    "M": "#475569",
    "G": "#052e16",
    "c": "#22c55e",
    "y": "#86efac",
    "K": "#1e1b4b",
    "L": "#38bdf8",
}


def _sample_palette(stops: tuple[tuple[int, int, int], ...], phase: float, position: float) -> str:
    count = len(stops)
    scaled = ((phase + position) % 1.0) * count
    idx0 = int(scaled) % count
    idx1 = (idx0 + 1) % count
    blend = 0.5 - 0.5 * math.cos((scaled - math.floor(scaled)) * math.pi)
    r0, g0, b0 = stops[idx0]
    r1, g1, b1 = stops[idx1]
    return f"#{round(r0 + (r1 - r0) * blend):02x}{round(g0 + (g1 - g0) * blend):02x}{round(b0 + (b1 - b0) * blend):02x}"


def sample_gradient_hex(phase: float, position: float) -> str:
    return _sample_palette(GRADIENT_STOPS, phase, position)


def sample_neon_hex(phase: float, position: float) -> str:
    return _sample_palette(NEON_STOPS, phase, position)


class _AnimatedCanvas(tk.Canvas):
    """Shared animation timer lifecycle with pause/resume and safe teardown."""

    TICK_MS = 60

    def __init__(
        self,
        master: tk.Misc,
        *,
        height: int,
        min_width: int,
        background: str,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        super().__init__(master, height=height, highlightthickness=0, bd=0, background=background)
        self._height = height
        self._width = 820
        self._min_width = min_width
        self._on_error = on_error
        self._phase = 0.0
        self._enabled = True
        self._paused = False
        self._after_id: str | None = None

        self.bind("<Configure>", self._on_resize)
        self.bind("<Destroy>", self._on_destroy)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if enabled and not self._paused and self._after_id is None:
            self._schedule_tick()

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        if not paused and self._enabled and self._after_id is None:
            self._schedule_tick()

    def _on_resize(self, event: tk.Event[tk.Misc]) -> None:
        new_w = max(self._min_width, int(event.width))
        if abs(new_w - self._width) >= 12:
            self._width = new_w
            self._rebuild_scene(self._width, self._height)

    def _on_destroy(self, _event: tk.Event[tk.Misc]) -> None:
        self._enabled = False
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _schedule_tick(self) -> None:
        if not self._enabled or self._paused:
            self._after_id = None
            return
        try:
            self._after_id = self.after(self.TICK_MS, self._run_tick)
        except tk.TclError:
            self._after_id = None

    def _run_tick(self) -> None:
        self._after_id = None
        if not self._enabled or self._paused:
            return
        try:
            self._step_frame()
        except tk.TclError:
            # Widget closed mid-tick; stop quietly without stderr noise.
            self._enabled = False
            return
        except Exception as exc:
            # Disable graphics loop instead of crashing the host app.
            self._enabled = False
            if self._on_error is not None:
                self._on_error(exc)
            return
        self._schedule_tick()

    def _rebuild_scene(self, width: int, height: int) -> None:
        raise NotImplementedError

    def _step_frame(self) -> None:
        raise NotImplementedError


class PixelHackerBanner(_AnimatedCanvas):
    """Animated 8-bit pixel hacker banner with shifting gradient, skyline, and binary rain."""

    BAND_COUNT = 22
    RAIN_COLUMNS = 14
    TICK_MS = 60

    def __init__(
        self,
        master: tk.Misc,
        *,
        title: str,
        subtitle: str,
        height: int = 112,
        scale: float = 1.0,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        super().__init__(master, height=height, min_width=480, background="#0a1024", on_error=on_error)
        self._title = title
        self._scale = scale
        self._subtitle = subtitle
        self._tick = 0
        self._band_ids: list[int] = []
        self._rain_items: list[tuple[int, float, float]] = []
        self._window_ids: list[tuple[int, int]] = []
        self._cursor_id: int | None = None
        self._code_bar_ids: list[int] = []

        self._rebuild_scene(self._width, self._height)
        self._schedule_tick()

    def _rebuild_scene(self, width: int, height: int) -> None:
        self.delete("all")
        self._band_ids.clear()
        self._rain_items.clear()
        self._window_ids.clear()
        self._code_bar_ids.clear()
        self._cursor_id = None

        scale = self._scale
        band_w = width / self.BAND_COUNT
        for i in range(self.BAND_COUNT):
            x0, x1 = int(i * band_w), int((i + 1) * band_w) + 1
            color = sample_gradient_hex(self._phase, i / self.BAND_COUNT)
            self._band_ids.append(self.create_rectangle(x0, 0, x1, height, fill=color, outline=""))

        for y in range(2, height, 4):
            self.create_line(0, y, width, y, fill="#060a14", stipple="gray25")

        buildings = (
            (0.02, 34, 40), (0.08, 28, 54), (0.14, 38, 34), (0.22, 30, 48),
            (0.31, 42, 30), (0.42, 34, 44), (0.51, 28, 56), (0.58, 40, 36),
            (0.67, 32, 50), (0.76, 36, 42), (0.86, 42, 34), (0.93, 36, 46),
        )
        for idx, (x_ratio, bw, bh) in enumerate(buildings):
            bw, bh = round(bw * scale), round(bh * scale)
            bx, by = int(width * x_ratio), height - bh
            self.create_rectangle(bx, by, bx + bw, height, fill="#090f1f", outline="#16223d")
            for wy in range(by + 6, height - 8, 9):
                for wx in range(bx + 5, bx + bw - 6, 8):
                    win_id = self.create_rectangle(wx, wy, wx + 4, wy + 4, fill="#13203a", outline="")
                    self._window_ids.append((win_id, (idx * 7 + wx + wy) % 19))

        glyphs = ("0", "1", "01", "10", "0x", "1")
        for i in range(self.RAIN_COLUMNS):
            rx = int(((i + 0.5) / self.RAIN_COLUMNS) * width)
            ry = float((i * 29) % height)
            speed = 2.0 + (i % 3) * 0.9
            text_id = self.create_text(
                rx,
                ry,
                text=glyphs[i % len(glyphs)],
                fill="#10b981" if i % 2 == 0 else "#22d3ee",
                font=("Consolas", 8, "bold"),
            )
            self._rain_items.append((text_id, ry, speed))

        px = max(1, (height - round(12 * scale)) // len(HACKER_SPRITE))
        sprite_w = len(HACKER_SPRITE[0]) * px
        sprite_h = len(HACKER_SPRITE) * px
        ox = width - sprite_w - round(22 * scale)
        oy = (height - sprite_h) // 2

        self.create_rectangle(
            ox - 8,
            oy - 4,
            ox + sprite_w + 8,
            oy + sprite_h + 4,
            fill="#091022",
            outline="#5a749f",
            width=2,
        )
        for row_idx, row in enumerate(HACKER_SPRITE):
            for col_idx, ch in enumerate(row):
                color = SPRITE_COLORS.get(ch)
                if not color:
                    continue
                x0, y0 = ox + col_idx * px, oy + row_idx * px
                rect_id = self.create_rectangle(x0, y0, x0 + px, y0 + px, fill=color, outline="")
                if ch == "y":
                    self._cursor_id = rect_id
                elif ch == "c":
                    self._code_bar_ids.append(rect_id)

        plaque_x0, plaque_y0 = round(12 * scale), round(10 * scale)
        plaque_x1 = min(max(round(430 * scale), int(width * 0.65)), ox - round(20 * scale))
        plaque_y1 = height - plaque_y0
        self.create_rectangle(
            plaque_x0,
            plaque_y0,
            plaque_x1,
            plaque_y1,
            fill="#0b1224",
            outline="#22d3ee",
            width=2,
        )
        for cx, cy in (
            (plaque_x0, plaque_y0),
            (plaque_x1 - 5, plaque_y0),
            (plaque_x0, plaque_y1 - 5),
            (plaque_x1 - 5, plaque_y1 - 5),
        ):
            self.create_rectangle(cx, cy, cx + 5, cy + 5, fill="#34d399", outline="")

        self.create_text(
            plaque_x0 + round(16 * scale),
            round(height * 0.38),
            text=self._title,
            fill="#f8fafc",
            font=("Segoe UI", 14, "bold"),
            anchor=tk.W,
        )
        self.create_text(
            plaque_x0 + round(16 * scale),
            round(height * 0.67),
            text=self._subtitle,
            fill="#cbd5e1",
            font=("Segoe UI", 9),
            anchor=tk.W,
        )

    def _step_frame(self) -> None:
        self._phase = (self._phase + 0.008) % 1.0
        self._tick += 1

        for idx, band_id in enumerate(self._band_ids):
            self.itemconfigure(band_id, fill=sample_gradient_hex(self._phase, idx / self.BAND_COUNT))

        updated_rain: list[tuple[int, float, float]] = []
        for item_id, y, speed in self._rain_items:
            ny = -8.0 if (y + speed) > self._height + 8 else (y + speed)
            coords = self.coords(item_id)
            if len(coords) >= 2:
                self.coords(item_id, coords[0], ny)
            updated_rain.append((item_id, ny, speed))
        self._rain_items = updated_rain

        if self._tick % 6 == 0 and self._cursor_id is not None:
            cursor_on = (self._tick // 6) % 2 == 0
            self.itemconfigure(self._cursor_id, fill="#86efac" if cursor_on else "#052e16")

        if self._tick % 10 == 0:
            step = self._tick // 10
            for idx, bar_id in enumerate(self._code_bar_ids):
                self.itemconfigure(bar_id, fill="#22c55e" if (idx + step) % 5 != 0 else "#15803d")
            for win_id, offset in self._window_ids:
                lit = (step + offset) % 7 == 0
                win_color = ("#38bdf8" if offset % 2 == 0 else "#f59e0b") if lit else "#13203a"
                self.itemconfigure(win_id, fill=win_color)


class GradientAccentStrip(_AnimatedCanvas):
    """Slim animated neon gradient divider bar synced with the banner palette."""

    SEGMENTS = 24
    TICK_MS = 75

    def __init__(self, master: tk.Misc, *, height: int = 4) -> None:
        super().__init__(master, height=height, min_width=300, background="#0b1224")
        self._seg_ids: list[int] = []
        self._rebuild_scene(self._width, self._height)
        self._schedule_tick()

    def _rebuild_scene(self, width: int, height: int) -> None:
        self.delete("all")
        self._seg_ids.clear()
        seg_w = width / self.SEGMENTS
        for i in range(self.SEGMENTS):
            x0, x1 = int(i * seg_w), int((i + 1) * seg_w) + 1
            color = sample_neon_hex(self._phase, i / self.SEGMENTS)
            self._seg_ids.append(self.create_rectangle(x0, 0, x1, height, fill=color, outline=""))

    def _step_frame(self) -> None:
        self._phase = (self._phase + 0.015) % 1.0
        for i, seg_id in enumerate(self._seg_ids):
            self.itemconfigure(seg_id, fill=sample_neon_hex(self._phase, i / self.SEGMENTS))
