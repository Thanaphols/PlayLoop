"""Light theme tokens and widget factories.

Every colour and font used by the UI lives here. Widgets must never hardcode a
hex value — the old UI scattered ~40 dark hex literals across _create_ui, which
made changing the theme impossible.
"""
import customtkinter as ctk

APPEARANCE = "Light"

COLORS = {
    "bg": "#f4f6fa",           # window background
    "surface": "#ffffff",      # cards / panels
    "surface_alt": "#eef1f6",  # sidebar, subtle fills
    "border": "#dde3ec",
    "shadow": "#d8dfe9",       # backing strip that fakes card elevation
    "text": "#1b2430",
    "muted": "#6b7684",
    "accent": "#2f6fed",
    "accent_hover": "#2559c9",
    "success": "#16a34a",
    "success_hover": "#12833c",
    "danger": "#dc2626",
    "danger_hover": "#b3201f",
    "warn": "#f59e0b",
    "on_accent": "#ffffff",
}

# Status dot colours by bot phase
STATUS = {
    "idle": COLORS["muted"],
    "farm": COLORS["success"],
    "ping": COLORS["warn"],
    "lobby": COLORS["warn"],
    "reconnect": COLORS["accent"],
    "map": "#7c3aed",
    "record": COLORS["danger"],
}


def apply():
    ctk.set_appearance_mode(APPEARANCE)
    ctk.set_default_color_theme("blue")


# ---- fonts ----
def title_font():
    return ctk.CTkFont(size=20, weight="bold")


def heading_font():
    return ctk.CTkFont(size=14, weight="bold")


def label_font():
    return ctk.CTkFont(size=12)


def small_font():
    return ctk.CTkFont(size=11)


def mono_font(size=11):
    return ctk.CTkFont(family="Consolas", size=size)


# ---- containers ----
def card(parent, **kw):
    """A white panel with a hairline border."""
    return ctk.CTkFrame(
        parent,
        fg_color=COLORS["surface"],
        border_color=COLORS["border"],
        border_width=1,
        corner_radius=8,
        **kw,
    )


def plain(parent, **kw):
    """Transparent grouping frame — no visual chrome."""
    return ctk.CTkFrame(parent, fg_color="transparent", **kw)


def shadowed(parent, row=0, column=0, offset=2, **grid_kw):
    """A card lifted off the page with a drop shadow, returned ready to fill.

    Tk has no shadow support, so this grids a plain tk.Frame into the same cell
    nudged down-right, then the card on top of it — the strip peeking out reads
    as a shadow. The backing frame is a bare tk.Frame (no canvas), so it costs
    far less to paint than another CTk widget.
    """
    import tkinter as tk

    pad_x = grid_kw.pop("padx", 0)
    pad_y = grid_kw.pop("pady", 0)

    def pad(value, extra_before, extra_after):
        lo, hi = value if isinstance(value, (tuple, list)) else (value, value)
        return (lo + extra_before, hi + extra_after)

    # sticky="nsew" regardless of what the card asked for: the backing frame has
    # no children, so with the card's own sticky (usually "ew") it collapses to a
    # 1px sliver and the "shadow" shows up as a stray line down one edge.
    shade_kw = dict(grid_kw, sticky="nsew")
    shade = tk.Frame(parent, bg=COLORS["shadow"], highlightthickness=0, bd=0)
    shade.grid(row=row, column=column, padx=pad(pad_x, offset, 0),
               pady=pad(pad_y, offset, 0), **shade_kw)

    card_widget = card(parent)
    card_widget.grid(row=row, column=column, padx=pad(pad_x, 0, offset),
                     pady=pad(pad_y, 0, offset), **grid_kw)
    return card_widget


# ---- text ----
def title(parent, text, **kw):
    return ctk.CTkLabel(parent, text=text, font=title_font(), text_color=COLORS["text"], **kw)


def heading(parent, text, **kw):
    return ctk.CTkLabel(parent, text=text, font=heading_font(), text_color=COLORS["text"], **kw)


def label(parent, text, **kw):
    return ctk.CTkLabel(parent, text=text, font=label_font(), text_color=COLORS["text"], **kw)


def muted(parent, text, **kw):
    return ctk.CTkLabel(parent, text=text, font=small_font(), text_color=COLORS["muted"], **kw)


# ---- buttons ----
def _btn(parent, text, command, fill, hover, height=34, **kw):
    return ctk.CTkButton(
        parent, text=text, command=command, height=height,
        fg_color=fill, hover_color=hover, text_color=COLORS["on_accent"],
        font=label_font(), corner_radius=6, **kw,
    )


def primary_btn(parent, text, command, **kw):
    return _btn(parent, text, command, COLORS["accent"], COLORS["accent_hover"], **kw)


def success_btn(parent, text, command, **kw):
    return _btn(parent, text, command, COLORS["success"], COLORS["success_hover"], **kw)


def danger_btn(parent, text, command, **kw):
    return _btn(parent, text, command, COLORS["danger"], COLORS["danger_hover"], **kw)


def outline_btn(parent, text, command, height=30, **kw):
    """Accent-outlined button — visible without competing with a filled one."""
    return ctk.CTkButton(
        parent, text=text, command=command, height=height,
        fg_color=COLORS["surface"], hover_color=COLORS["surface_alt"],
        text_color=COLORS["accent"], border_color=COLORS["accent"], border_width=1,
        font=label_font(), corner_radius=6, **kw,
    )


def ghost_btn(parent, text, command, height=30, **kw):
    """Low-emphasis button: light fill, dark text, visible border."""
    return ctk.CTkButton(
        parent, text=text, command=command, height=height,
        fg_color=COLORS["surface_alt"], hover_color=COLORS["border"],
        text_color=COLORS["text"], border_color=COLORS["border"], border_width=1,
        font=small_font(), corner_radius=6, **kw,
    )


# ---- inputs ----
def slider(parent, **kw):
    return ctk.CTkSlider(
        parent, height=16, button_color=COLORS["accent"],
        button_hover_color=COLORS["accent_hover"], progress_color=COLORS["accent"],
        fg_color=COLORS["border"], **kw,
    )


def entry(parent, **kw):
    return ctk.CTkEntry(
        parent, height=32, fg_color=COLORS["surface"], border_color=COLORS["border"],
        text_color=COLORS["text"], font=label_font(), corner_radius=6, **kw,
    )


def progress(parent, color, **kw):
    return ctk.CTkProgressBar(
        parent, height=10, progress_color=color, fg_color=COLORS["surface_alt"],
        corner_radius=5, **kw,
    )
