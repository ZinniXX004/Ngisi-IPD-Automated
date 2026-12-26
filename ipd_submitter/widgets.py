"""Interactive Tkinter widgets for the questionnaire list: score picker, scroll area, and item rows."""

from __future__ import annotations

import sys
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from ipd_submitter.runner import ITEM_FAILED, ITEM_FILLED, ITEM_OPEN, ITEM_SENDING, ITEM_SENT, ItemChoice, ItemEvent


THEME_BG = "#0c1222"
THEME_SURFACE = "#131c31"
THEME_SURFACE_ALT = "#0f172a"
THEME_ROW = "#182440"
THEME_BORDER = "#5a749f"
THEME_LINE = "#2a3a5c"
THEME_FG = "#e2e8f0"
THEME_MUTED = "#94a3b8"
THEME_CYAN = "#38bdf8"
THEME_GREEN = "#34d399"
THEME_AMBER = "#fbbf24"
THEME_RED = "#f87171"
THEME_INK = "#04101f"

RATING_LABELS: tuple[tuple[int, str], ...] = (
    (1, "Sangat Tidak Setuju"),
    (2, "Tidak Setuju"),
    (3, "Setuju"),
    (4, "Sangat Setuju"),
)
RATING_COLORS: dict[int, str] = {1: THEME_RED, 2: THEME_AMBER, 3: THEME_CYAN, 4: THEME_GREEN}

ITEM_NEW = "new"
STATUS_LOOK: dict[str, tuple[str, str]] = {
    ITEM_OPEN: ("Belum diisi", THEME_AMBER),
    ITEM_NEW: ("Baru muncul", THEME_CYAN),
    ITEM_FILLED: ("Sudah terisi", THEME_MUTED),
    ITEM_SENDING: ("Mengirim...", THEME_CYAN),
    ITEM_SENT: ("Terkirim", THEME_GREEN),
    ITEM_FAILED: ("Gagal", THEME_RED),
}
EDITABLE_STATUSES = frozenset({ITEM_OPEN, ITEM_NEW, ITEM_FAILED})


def make_pixel_check_images(master: tk.Misc, scale: float) -> dict[str, tk.PhotoImage]:
    """Draw 8-bit checkbox images so the indicator stays readable at every display scale."""
    glyph = (
        "..........",
        ".......x..",
        "......xx..",
        ".x...xx...",
        ".xx.xx....",
        "..xxx.....",
        "...x......",
        "..........",
    )
    unit = max(1, round(1.4 * scale))
    size = 12 * unit
    images: dict[str, tk.PhotoImage] = {}
    for name, border, fill, mark in (
        ("off", THEME_BORDER, THEME_SURFACE_ALT, None),
        ("on", THEME_GREEN, THEME_GREEN, THEME_INK),
        ("off_focus", "#f8fafc", THEME_SURFACE_ALT, None),
        ("on_focus", "#f8fafc", THEME_GREEN, THEME_INK),
        ("off_disabled", THEME_LINE, THEME_SURFACE, None),
        ("on_disabled", THEME_LINE, THEME_LINE, THEME_MUTED),
    ):
        image = tk.PhotoImage(master=master, width=size, height=size)
        image.put(border, to=(0, 0, size, size))
        image.put(fill, to=(unit, unit, size - unit, size - unit))
        if mark:
            for row, line in enumerate(glyph):
                for col, char in enumerate(line):
                    if char == "x":
                        x, y = (col + 1) * unit, (row + 2) * unit
                        image.put(mark, to=(x, y, x + unit, y + unit))
        images[name] = image
    return images


class ScorePicker(tk.Canvas):
    """Four clickable pixel blocks for the 1-4 score, usable with the mouse or the keyboard."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        variable: tk.IntVar,
        scale: float,
        background: str = THEME_ROW,
        command: Callable[[], None] | None = None,
    ) -> None:
        self._block_w, self._block_h, self._gap = (round(26 * scale), round(18 * scale), round(4 * scale))
        width = 4 * self._block_w + 3 * self._gap + 2
        super().__init__(
            master,
            width=width,
            height=self._block_h + round(18 * scale),
            background=background,
            highlightthickness=max(1, round(scale)),
            highlightbackground=background,
            highlightcolor=THEME_FG,
            borderwidth=0,
            takefocus=True,
            cursor="hand2",
        )
        self._variable = variable
        self._command = command
        self._enabled = True
        self._hover: int | None = None
        self._trace = variable.trace_add("write", lambda *_a: self._draw())
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", lambda _e: self._set_hover(None))
        self.bind("<Left>", lambda _e: self._choose(self._variable.get() - 1))
        self.bind("<Right>", lambda _e: self._choose(self._variable.get() + 1))
        for value, _label in RATING_LABELS:
            self.bind(f"<Key-{value}>", lambda _e, v=value: self._choose(v))
        self.bind("<Destroy>", lambda _e: self._variable.trace_remove("write", self._trace))
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self._hover = None
        self.configure(takefocus=enabled, cursor="hand2" if enabled else "")
        self._draw()

    def _value_at(self, x: int) -> int:
        return max(1, min(4, x // (self._block_w + self._gap) + 1))

    def _on_click(self, event: tk.Event[tk.Misc]) -> None:
        if self._enabled:
            self.focus_set()
            self._choose(self._value_at(event.x))

    def _on_motion(self, event: tk.Event[tk.Misc]) -> None:
        self._set_hover(self._value_at(event.x))

    def _set_hover(self, value: int | None) -> None:
        if self._enabled and value != self._hover:
            self._hover = value
            self._draw()

    def _choose(self, value: int) -> None:
        if self._enabled and 1 <= value <= 4 and value != self._variable.get():
            self._variable.set(value)
            if self._command is not None:
                self._command()

    def _draw(self) -> None:
        self.delete("all")
        value = self._variable.get()
        shown = self._hover or value
        offset = int(self.cget("highlightthickness"))
        color = RATING_COLORS[shown] if self._enabled else THEME_BORDER
        for number, _label in RATING_LABELS:
            x0 = offset + (number - 1) * (self._block_w + self._gap)
            filled = number <= shown
            self.create_rectangle(
                x0,
                offset,
                x0 + self._block_w - 1,
                offset + self._block_h,
                fill=color if filled else THEME_SURFACE_ALT,
                outline=color if filled else THEME_BORDER,
            )
            self.create_text(
                x0 + self._block_w // 2,
                offset + self._block_h // 2,
                text=str(number),
                fill=THEME_INK if filled else THEME_MUTED,
                font=("Consolas", 9, "bold"),
            )
        self.create_text(
            offset,
            offset + self._block_h + 2,
            text=dict(RATING_LABELS)[shown],
            fill=THEME_FG if self._enabled else THEME_MUTED,
            font=("Segoe UI", 8),
            anchor=tk.NW,
        )


class ScrollArea(ttk.Frame):
    """Vertically scrolling frame that follows the mouse wheel and keyboard focus."""

    def __init__(self, master: tk.Misc, *, background: str = THEME_SURFACE) -> None:
        super().__init__(master, style="Card.TFrame")
        self._canvas = tk.Canvas(self, background=background, highlightthickness=0, borderwidth=0, height=60)
        bar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=bar.set)
        bar.pack(side=tk.RIGHT, fill=tk.Y)
        self.bar_width = bar.winfo_reqwidth()
        self._canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.body = tk.Frame(self._canvas, background=background)
        self._window = self._canvas.create_window(0, 0, window=self.body, anchor=tk.NW)
        self.body.bind("<Configure>", self._on_body_resize)
        self._canvas.bind("<Configure>", self._on_canvas_resize)
        self.bind("<Enter>", self._bind_wheel)
        self.bind("<Leave>", self._unbind_wheel)

    def _on_body_resize(self, _event: tk.Event[tk.Misc]) -> None:
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas_resize(self, event: tk.Event[tk.Misc]) -> None:
        self._canvas.itemconfigure(self._window, width=event.width)

    def _bind_wheel(self, _event: tk.Event[tk.Misc]) -> None:
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(sequence, self._on_wheel)

    def _unbind_wheel(self, _event: tk.Event[tk.Misc]) -> None:
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.unbind_all(sequence)

    def _on_wheel(self, event: tk.Event[tk.Misc]) -> None:
        if self.body.winfo_height() <= self._canvas.winfo_height():
            return
        if event.num in (4, 5):
            steps = -1 if event.num == 4 else 1
        elif sys.platform == "darwin":
            steps = -event.delta
        else:
            steps = -int(event.delta / 120) or (-1 if event.delta > 0 else 1)
        self._canvas.yview_scroll(steps * 2, "units")

    def scroll_to_top(self) -> None:
        self._canvas.yview_moveto(0)

    def see(self, widget: tk.Misc) -> None:
        """Scroll just enough to show a widget that lives inside body."""
        total = self.body.winfo_height()
        view = self._canvas.winfo_height()
        if total <= view:
            return
        top = widget.winfo_rooty() - self.body.winfo_rooty()
        bottom = top + widget.winfo_height()
        current = self._canvas.canvasy(0)
        if top < current:
            self._canvas.yview_moveto(top / total)
        elif bottom > current + view:
            self._canvas.yview_moveto((bottom - view) / total)


def configure_item_columns(frame: tk.Misc, scale: float) -> None:
    """Give the header and every row the same columns: checkbox, name, score, comment, status."""
    frame.columnconfigure(0, minsize=round(26 * scale))
    frame.columnconfigure(1, weight=5, uniform="text")
    frame.columnconfigure(2, minsize=round(138 * scale))
    frame.columnconfigure(3, weight=3, uniform="text")
    frame.columnconfigure(4, minsize=round(94 * scale))


class ItemHeader(tk.Frame):
    """Column titles that stay in place above the scrolling rows."""

    def __init__(self, master: tk.Misc, *, scale: float, scrollbar_width: int) -> None:
        super().__init__(master, background=THEME_SURFACE, padx=round(8 * scale))
        configure_item_columns(self, scale)
        self.columnconfigure(5, minsize=scrollbar_width)
        for column, text, side in (
            (1, "Nama", tk.W),
            (2, "Nilai", tk.W),
            (3, "Komentar (opsional)", tk.W),
            (4, "Status", tk.E),
        ):
            tk.Label(
                self, text=text, background=THEME_SURFACE, foreground=THEME_MUTED, font=("Segoe UI", 8), padx=0
            ).grid(row=0, column=column, sticky=side)


class ItemRow(tk.Frame):
    """One course or lecturer questionnaire with its own checkbox, score, comment, and status."""

    def __init__(
        self,
        master: tk.Misc,
        event: ItemEvent,
        *,
        choice: ItemChoice,
        scale: float,
        on_change: Callable[[], None],
        on_focus: Callable[[tk.Misc], None],
    ) -> None:
        super().__init__(master, background=THEME_ROW, padx=round(8 * scale), pady=round(6 * scale))
        self.key = event.key
        self.kind = event.kind
        self.course = event.course
        self.name = event.name
        self.status = ITEM_OPEN
        self.message = ""
        self._questions = event.questions
        self._on_change = on_change
        self._locked = False

        self.send_var = tk.BooleanVar(self, value=choice.send)
        self.rating_var = tk.IntVar(self, value=choice.rating)
        self.comment_var = tk.StringVar(self, value=choice.comment)

        indent = round(18 * scale) if event.kind == "dosen" else 0
        gap = round(10 * scale)
        configure_item_columns(self, scale)

        self.check = ttk.Checkbutton(self, variable=self.send_var, style="Row.TCheckbutton", command=on_change)
        self.check.grid(row=0, column=0, rowspan=2, sticky=tk.W)

        self.name_label = tk.Label(
            self,
            text=self.name,
            background=THEME_ROW,
            foreground=THEME_FG,
            font=("Segoe UI", 9, "bold" if event.kind == "mk" else "normal"),
            anchor=tk.W,
            justify=tk.LEFT,
        )
        self.name_label.grid(row=0, column=1, sticky=tk.EW, padx=(indent, gap))
        self.meta_label = tk.Label(
            self, background=THEME_ROW, foreground=THEME_MUTED, font=("Segoe UI", 8), anchor=tk.W, justify=tk.LEFT
        )
        self.meta_label.grid(row=1, column=1, sticky=tk.EW, padx=(indent, gap))
        self.name_label.bind("<Configure>", self._wrap_text)

        self.picker = ScorePicker(self, variable=self.rating_var, scale=scale, command=on_change)
        self.picker.grid(row=0, column=2, rowspan=2, sticky=tk.W)

        self.comment_entry = ttk.Entry(self, textvariable=self.comment_var, width=8, font=("Segoe UI", 9))
        self.comment_entry.grid(row=0, column=3, rowspan=2, sticky=tk.EW)

        self.status_label = tk.Label(self, background=THEME_ROW, font=("Segoe UI", 8, "bold"), anchor=tk.E)
        self.status_label.grid(row=0, column=4, rowspan=2, sticky=tk.E, padx=(gap, 0))

        for widget in (self.name_label, self.meta_label):
            widget.bind("<Button-1>", self._toggle)
        for widget in (self.check, self.picker, self.comment_entry):
            widget.bind("<FocusIn>", lambda _e: on_focus(self), add="+")

        self.apply_event(event)

    def _wrap_text(self, event: tk.Event[tk.Misc]) -> None:
        for label in (self.name_label, self.meta_label):
            if int(label.cget("wraplength")) != event.width:
                label.configure(wraplength=event.width)

    def _toggle(self, _event: tk.Event[tk.Misc]) -> None:
        if self.is_editable:
            self.send_var.set(not self.send_var.get())
            self._on_change()

    @property
    def is_editable(self) -> bool:
        return self.status in EDITABLE_STATUSES and not self._locked

    @property
    def is_pending(self) -> bool:
        """True while SIAKAD has no confirmed answer for this item."""
        return self.status in EDITABLE_STATUSES

    def choice(self) -> ItemChoice:
        return ItemChoice(
            rating=self.rating_var.get(),
            comment=self.comment_var.get().strip(),
            send=self.is_pending and self.send_var.get(),
        )

    def apply_event(self, event: ItemEvent) -> None:
        self._questions = event.questions or self._questions
        self.set_status(event.status, event.message)

    def set_status(self, status: str, message: str = "") -> None:
        self.status = status
        self.message = message
        text, color = STATUS_LOOK[status]
        self.status_label.configure(text=text, foreground=color)
        kind = "Mata kuliah" if self.kind == "mk" else "Dosen"
        parts = [kind, self.course.code if self.kind == "mk" else self.course.name]
        if self._questions:
            parts.append(f"{self._questions} pertanyaan")
        self.meta_label.configure(
            text=message or " | ".join(parts), foreground=THEME_RED if status == ITEM_FAILED else THEME_MUTED
        )
        self._refresh_enabled()

    def set_locked(self, locked: bool) -> None:
        """Freeze editing while a run is using the current answers."""
        self._locked = locked
        self._refresh_enabled()

    def _refresh_enabled(self) -> None:
        state = "!disabled" if self.is_editable else "disabled"
        self.check.state([state])
        self.comment_entry.state([state])
        self.picker.set_enabled(self.is_editable)
        self.name_label.configure(foreground=THEME_MUTED if self.status == ITEM_FILLED else THEME_FG)
        if self.status == ITEM_FILLED:
            # The app cannot read answers saved earlier, so it shows none instead of a misleading score.
            self.send_var.set(False)
            self.picker.grid_remove()
            self.comment_entry.grid_remove()
