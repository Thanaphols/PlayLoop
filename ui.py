"""All widget construction for PlayLoop.

Layout rules (the previous UI broke repeatedly by ignoring these):
  * NO CTkScrollableFrame and NO CTkTabview. Both draw on a canvas whose child
    widgets fail to repaint while scrolling on Windows, leaving blank blocks and
    duplicated labels. Pages are plain CTkFrames stacked in one container and
    swapped with tkraise().
  * No hex literals here — colours come from theme.py.
  * One builder per page, so adding a widget can't shift another page's rows.

build_ui(app) attaches widgets onto the App instance using the attribute names
main.py's logic already expects (btn_rec_a, bars, crop_btns, hotkey_btns, ...).
"""
import time
import tkinter as tk

import customtkinter as ctk
import numpy as np
from PIL import Image, ImageTk

import theme as T

PAGES = ("Macros", "Templates", "Settings", "Hotkeys")

# Fixed control widths. Buttons used to be sticky="ew" and stretched across the
# whole window, which made a compact layout impossible.
BTN_W = 170
SMALL_BTN_W = 92
SLIDER_W = 190
COMPACT_BTN = 42   # icon-only buttons in the compact strip

TEMPLATE_SPECS = (
    ("disconnect", "Disconnect Screen", "Crop Disconnect Dialog", T.COLORS["danger"]),
    ("lobby", "Lobby Loading Screen", "Crop Lobby Target", T.COLORS["warn"]),
    ("hud", "Map HUD Ready", "Crop HUD Ready Target", T.COLORS["success"]),
)

HOTKEY_TITLES = {
    "stop": "Stop (abort all)",
    "start_bot": "Start PlayLoop",
    "test_a": "Test Play A",
    "test_b": "Test Play B",
    "record_a": "Record A",
    "record_b": "Record B",
}


# ---------------------------------------------------------------- entry point
def build_ui(app):
    """Builds the whole UI once.

    Everything lives inside `app.shell`, which is place()d at a FIXED pixel size
    and never unmapped. Collapsing to the compact strip only shrinks the window
    so the shell is clipped — the widgets keep their layout, so expanding again
    costs nothing. grid_remove()/grid() used to unmap ~90 widgets per toggle and
    every CustomTkinter widget redrew its canvas, which is the flicker.
    """
    app.configure(fg_color=T.COLORS["bg"])

    # Plain tk.Frame, not CTkFrame: CustomTkinter refuses place(width=/height=),
    # and the shell must be pinned to an exact pixel size.
    app.shell = tk.Frame(app, bg=T.COLORS["bg"], highlightthickness=0, bd=0)
    app.shell.grid_columnconfigure(0, weight=1)
    app.shell.grid_rowconfigure(1, weight=1)

    app.header = _build_header(app, app.shell)
    app.body = T.plain(app.shell)
    app.body.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
    app.body.grid_columnconfigure(0, weight=1)
    app.body.grid_rowconfigure(0, weight=1)

    app.page_container = T.plain(app.body)
    app.page_container.grid(row=0, column=0, sticky="nsew")
    app.page_container.grid_columnconfigure(0, weight=1)
    app.page_container.grid_rowconfigure(0, weight=1)

    app.pages = {}
    for name, builder in (
        ("Macros", _build_page_macros),
        ("Templates", _build_page_templates),
        ("Settings", _build_page_settings),
        ("Hotkeys", _build_page_hotkeys),
    ):
        page = T.plain(app.page_container)
        # "new" not "nsew": pages hug the top instead of stretching their cards
        # to fill leftover height. All four stay mapped and are swapped with
        # tkraise() so switching never re-lays anything out.
        page.grid(row=0, column=0, sticky="new")
        page.grid_columnconfigure(0, weight=1)
        builder(app, page)
        app.pages[name] = page

    _build_console_window(app)
    app.compact_bar = _build_compact_bar(app)   # placed on demand, over the shell


# ------------------------------------------------------------------- sections
def _build_header(app, parent):
    header = T.shadowed(parent, row=0, column=0, sticky="ew", padx=12, pady=(12, 6))
    header.grid_columnconfigure(1, weight=1)

    T.title(header, "PlayLoop").grid(row=0, column=0, sticky="w", padx=(16, 12), pady=12)

    # Navigation lives here as a "..." button — a sidebar ate horizontal space
    # and every page had to stay narrow.
    nav = T.plain(header)
    nav.grid(row=0, column=1, sticky="w")
    app.btn_menu = T.ghost_btn(nav, "⋯", app.open_page_menu, width=38, height=32)
    app.btn_menu.pack(side="left")
    app.page_label = T.heading(nav, "Macros")
    app.page_label.pack(side="left", padx=10)

    status_box = T.plain(header)
    status_box.grid(row=0, column=2, sticky="e", padx=(0, 8))
    app.status_dot = ctk.CTkLabel(status_box, text="●", font=ctk.CTkFont(size=16),
                                  text_color=T.STATUS["idle"], width=16)
    app.status_dot.pack(side="left", padx=(0, 6))
    app.status_label = ctk.CTkLabel(status_box, text="Ready (Idle)", font=T.heading_font(),
                                    text_color=T.COLORS["muted"])
    app.status_label.pack(side="left")

    app.btn_minimise = T.outline_btn(header, "⧉  Minimise", app.toggle_compact, width=118, height=32)
    app.btn_minimise.grid(row=0, column=3, sticky="e", padx=(8, 14))
    return header


def place_beside(win, parent, w=None, h=None, gap=8):
    """Puts a popup next to the main window instead of wherever Tk drops it.

    Behaves like a context menu: sits off the right edge of `parent`, and flips
    to its left when the right side would run past the screen. Pass w/h for a
    window that has not been mapped yet — winfo_width() is 1 until it is.
    """
    win.update_idletasks()
    w = w or max(win.winfo_width(), win.winfo_reqwidth())
    h = h or max(win.winfo_height(), win.winfo_reqheight())
    px, py = parent.winfo_rootx(), parent.winfo_rooty()
    # ponytail: primary-screen bounds, not the monitor the app is actually on —
    # Tk exposes no per-monitor work area. Swap in a win32 call if multi-monitor
    # placement ever matters.
    screen_w = parent.winfo_screenwidth()
    screen_h = parent.winfo_screenheight()

    x = px + parent.winfo_width() + gap
    if x + w > screen_w:
        x = px - w - gap                     # no room right: flip to the left
    x = max(0, min(x, screen_w - w))         # neither side fits: clamp on screen
    y = max(0, min(py, screen_h - h))
    win.geometry(f"{w}x{h}+{x}+{y}")


def show_page_loader(app):
    """Covers the page area while a page swap repaints.

    Swapping pages unmaps ~90 CustomTkinter widgets and maps ~90 others, and the
    user watches the new page paint in row by row. An opaque overlay hides that,
    so the switch reads as a deliberate load instead of a stutter.
    """
    loader = getattr(app, "page_loader", None)
    if loader is None:
        loader = tk.Frame(app.body, bg=T.COLORS["bg"], highlightthickness=0, bd=0)
        T.muted(loader, "Loading…").place(relx=0.5, rely=0.4, anchor="center")
        app.page_loader = loader
    loader.place(x=0, y=0, relwidth=1, relheight=1)
    loader.lift()


def hide_page_loader(app):
    loader = getattr(app, "page_loader", None)
    if loader is not None:
        loader.place_forget()


def popup_page_menu(app):
    """Native tk popup for page selection — no canvas, nothing to repaint wrong."""
    menu = tk.Menu(
        app, tearoff=0, borderwidth=0, relief="flat",
        bg=T.COLORS["surface"], fg=T.COLORS["text"],
        activebackground=T.COLORS["accent"], activeforeground=T.COLORS["on_accent"],
        font=("Segoe UI", 10),
    )
    for name in PAGES:
        mark = "✓  " if name == app.current_page else "     "
        menu.add_command(label=f"{mark}{name}", command=lambda n=name: app.show_page(n))
    menu.add_separator()
    menu.add_command(label="     Console…", command=app.show_console)
    btn = app.btn_menu
    try:
        menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height() + 2)
    finally:
        menu.grab_release()


def _build_console_window(app):
    """Console lives in its own window, opened from the ... menu. Keeping it in
    the main window forced every page to be tall and stretched the cards."""
    win = ctk.CTkToplevel(app)
    win.title("PlayLoop — Console")
    win.geometry("760x380")
    win.minsize(420, 220)
    win.configure(fg_color=T.COLORS["bg"])
    win.grid_columnconfigure(0, weight=1)
    win.grid_rowconfigure(1, weight=1)
    win.protocol("WM_DELETE_WINDOW", win.withdraw)  # hide, never destroy
    win.withdraw()

    head = T.plain(win)
    head.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 0))
    T.muted(head, "Live output").pack(side="left")
    T.ghost_btn(head, "Clear", app.clear_logs, width=64, height=26).pack(side="right")

    app.console_box = ctk.CTkTextbox(
        win, font=T.mono_font(), state="disabled",
        fg_color=T.COLORS["surface"], text_color=T.COLORS["text"],
        border_color=T.COLORS["border"], border_width=1, corner_radius=6,
    )
    app.console_box.grid(row=1, column=0, sticky="nsew", padx=10, pady=10)
    app.console_win = win
    return win


def _build_compact_bar(app):
    """TinyTask-style strip — the default view. Small fixed-size controls: a
    status dot, play, stop, loop settings, expand. Buttons must NOT stretch, or
    the strip has to be far wider than the icons need."""
    bar = tk.Frame(app, bg=T.COLORS["bg"], highlightthickness=0, bd=0)  # opaque: covers the shell

    app.compact_dot = ctk.CTkLabel(bar, text="●", font=ctk.CTkFont(size=13),
                                   text_color=T.STATUS["idle"], width=12)
    app.compact_dot.pack(side="left", padx=(7, 3), pady=7)

    app.compact_play = T.success_btn(bar, "▶", app.start_bot, width=COMPACT_BTN, height=32)
    app.compact_play.pack(side="left", padx=2, pady=7)
    app.compact_stop = T.danger_btn(bar, "⏹", app.stop_all, width=COMPACT_BTN, height=32)
    app.compact_stop.pack(side="left", padx=2, pady=7)
    # outline, not ghost: next to the filled play/stop buttons a ghost button on a
    # light strip is nearly invisible.
    app.compact_menu = T.outline_btn(bar, "⋯", app.open_loop_settings,
                                     width=COMPACT_BTN, height=32)
    app.compact_menu.pack(side="left", padx=2, pady=7)
    T.outline_btn(bar, "⛶", app.toggle_compact, width=COMPACT_BTN, height=32).pack(
        side="left", padx=(2, 7), pady=7)
    return bar


def open_loop_settings(app):
    """Small popup for the loop options, reachable without expanding the app.
    Binds the same variables as the Playback card, so both stay in sync."""
    if getattr(app, "loop_win", None) and app.loop_win.winfo_exists():
        app.loop_win.deiconify()
        app.loop_win.lift()
        app.loop_win.focus_force()
        return

    win = ctk.CTkToplevel(app)
    win.title("Loop settings")
    win.geometry("320x235")
    win.resizable(False, False)
    win.attributes("-topmost", True)     # the compact strip is topmost too
    win.configure(fg_color=T.COLORS["bg"])
    place_beside(win, app, 320, 235)
    app.loop_win = win

    card = T.card(win)
    card.pack(fill="both", expand=True, padx=10, pady=10)
    card.grid_columnconfigure(1, weight=1)

    T.label(card, "Loop count").grid(row=0, column=0, sticky="w", padx=12, pady=(14, 2))
    _loop_count_entry(app, card, width=100).grid(row=0, column=1, sticky="e", padx=12, pady=(14, 2))
    _infinite_checkbox(app, card).grid(row=1, column=1, sticky="e", padx=12, pady=(0, 8))

    lbl_speed = T.label(card, f"Speed: {app.playback_speed_var.get():.1f}x")
    lbl_speed.grid(row=2, column=0, sticky="w", padx=12, pady=6)
    T.slider(card, from_=0.5, to=2.0, width=130, variable=app.playback_speed_var,
             command=lambda v: (app.on_speed_change(v),
                                lbl_speed.configure(text=f"Speed: {float(v):.1f}x"))
             ).grid(row=2, column=1, sticky="e", padx=12, pady=6)

    lbl_delay = T.label(card, f"Delay: {app.loop_delay_var.get():.1f}s")
    lbl_delay.grid(row=3, column=0, sticky="w", padx=12, pady=(6, 14))
    T.slider(card, from_=0.0, to=10.0, width=130, variable=app.loop_delay_var,
             command=lambda v: (app.on_delay_change(v),
                                lbl_delay.configure(text=f"Delay: {float(v):.1f}s"))
             ).grid(row=3, column=1, sticky="e", padx=12, pady=(6, 14))

    app.on_infinite_toggle()   # the new field must start in the right state


# ---------------------------------------------------------------------- pages
def _loop_count_entry(app, parent, width=90):
    """Number-of-loops field. Registered on the app so the Infinite checkbox can
    grey out every copy of it (the Playback card and the compact popup)."""
    box = ctk.CTkComboBox(
        parent, values=["1", "2", "3", "5", "10"], variable=app.loop_count_var,
        width=width, height=28, font=T.label_font(), fg_color=T.COLORS["surface"],
        border_color=T.COLORS["border"], button_color=T.COLORS["accent"],
        button_hover_color=T.COLORS["accent_hover"], text_color=T.COLORS["text"],
        text_color_disabled=T.COLORS["muted"],   # default sits too close to the field
    )
    app.loop_count_widgets.append(box)
    return box


def _infinite_checkbox(app, parent):
    return ctk.CTkCheckBox(
        parent, text="Infinite", variable=app.infinite_var, command=app.on_infinite_toggle,
        font=T.label_font(), text_color=T.COLORS["text"], checkbox_width=20, checkbox_height=20,
        fg_color=T.COLORS["accent"], hover_color=T.COLORS["accent_hover"],
        border_color=T.COLORS["border"], corner_radius=4,
    )


def _macro_card(app, parent, row, tag, title_text, subtitle):
    card = T.shadowed(parent, row=row, column=0, sticky="ew", pady=(0, 8))
    card.grid_columnconfigure(2, weight=1)  # spacer column absorbs slack

    T.heading(card, title_text).grid(row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(10, 0))
    T.muted(card, subtitle).grid(row=1, column=0, columnspan=3, sticky="w", padx=12)

    lbl = T.muted(card, "File: (not loaded)")
    lbl.grid(row=2, column=0, columnspan=3, sticky="w", padx=12, pady=(4, 8))

    rec = T.danger_btn(card, f"⏺  Record {tag}", lambda: app.start_recording(tag), width=BTN_W)
    rec.grid(row=3, column=0, sticky="w", padx=(12, 6), pady=(0, 12))
    play = T.success_btn(card, f"▶  Test Play {tag}", lambda: app.test_play(tag), width=BTN_W)
    play.grid(row=3, column=1, sticky="w", pady=(0, 12))
    return card, lbl, rec, play


def _build_page_macros(app, page):
    page.grid_columnconfigure(0, weight=1)

    _, app.macro_a_lbl, app.btn_rec_a, app.btn_play_a = _macro_card(
        app, page, 0, "A", "Farm Macro A", "Loops continuously while the bot runs")

    _, app.macro_b_lbl, app.btn_rec_b, app.btn_play_b = _macro_card(
        app, page, 1, "B", "Reconnect Macro B", "Runs once after a reconnect, to rejoin the map")

    # Playback settings
    play_card = T.shadowed(page, row=2, column=0, sticky="ew", pady=(0, 8))
    play_card.grid_columnconfigure(2, weight=1)

    T.heading(play_card, "Playback").grid(row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(10, 6))

    T.label(play_card, "Loop count").grid(row=1, column=0, sticky="w", padx=12, pady=3)
    loop_row = T.plain(play_card)
    loop_row.grid(row=1, column=1, sticky="w", pady=3)
    app.combo_loops = _loop_count_entry(app, loop_row)
    app.combo_loops.pack(side="left")
    app.chk_infinite = _infinite_checkbox(app, loop_row)
    app.chk_infinite.pack(side="left", padx=(10, 0))

    app.lbl_speed_val = T.label(play_card, f"Playback speed: {app.playback_speed_var.get():.1f}x")
    app.lbl_speed_val.grid(row=2, column=0, sticky="w", padx=12, pady=3)
    app.slider_speed = T.slider(play_card, from_=0.5, to=2.0, width=SLIDER_W,
                                variable=app.playback_speed_var, command=app.on_speed_change)
    app.slider_speed.grid(row=2, column=1, sticky="w", pady=3)

    app.lbl_delay_val = T.label(play_card, f"Delay between loops: {app.loop_delay_var.get():.1f}s")
    app.lbl_delay_val.grid(row=3, column=0, sticky="w", padx=12, pady=3)
    app.slider_delay = T.slider(play_card, from_=0.0, to=10.0, width=SLIDER_W,
                                variable=app.loop_delay_var, command=app.on_delay_change)
    app.slider_delay.grid(row=3, column=1, sticky="w", pady=3)

    app.btn_gear = T.ghost_btn(play_card, "⚙  Import / Export Macros", app.open_settings_popup,
                               width=BTN_W * 2 + 6)
    app.btn_gear.grid(row=4, column=0, columnspan=2, sticky="w", padx=12, pady=(6, 12))

    # Run controls
    run = T.plain(page)
    run.grid(row=3, column=0, sticky="ew")
    run.grid_columnconfigure(2, weight=1)
    app.btn_start_bot = T.primary_btn(run, "▶  START (PLAYLOOP)", app.start_bot, height=40, width=BTN_W)
    app.btn_start_bot.grid(row=0, column=0, sticky="w", padx=(0, 6))
    app.btn_stop_bot = T.danger_btn(run, "⏹  STOP", app.stop_all, height=40, width=BTN_W)
    app.btn_stop_bot.grid(row=0, column=1, sticky="w")


def _build_page_templates(app, page):
    page.grid_columnconfigure(0, weight=1)
    app.bars = {}
    app.bar_pcts = {}
    app.crop_btns = {}

    for i, (key, title_text, crop_text, color) in enumerate(TEMPLATE_SPECS):
        card = T.shadowed(page, row=i, column=0, sticky="ew", pady=(0, 8))
        card.grid_columnconfigure(4, weight=1)  # spacer column absorbs slack

        T.heading(card, f"{i + 1}. {title_text}").grid(row=0, column=0, columnspan=5, sticky="w",
                                                       padx=12, pady=(10, 4))
        bar = T.progress(card, color, width=260)
        bar.grid(row=1, column=0, columnspan=3, sticky="w", padx=(12, 8), pady=(0, 8))
        bar.set(0.0)
        pct = T.muted(card, "0%", width=36, anchor="w")
        pct.grid(row=1, column=3, sticky="w", pady=(0, 8))

        crop = T.ghost_btn(card, crop_text, lambda k=key: app.open_snipper(k), width=BTN_W)
        crop.grid(row=2, column=0, sticky="w", padx=(12, 6), pady=(0, 12))
        T.ghost_btn(card, "Import", lambda k=key: app.import_template(k), width=SMALL_BTN_W).grid(
            row=2, column=1, sticky="w", padx=(0, 6), pady=(0, 12))
        T.ghost_btn(card, "Save", lambda k=key: app.export_template(k), width=SMALL_BTN_W).grid(
            row=2, column=2, sticky="w", padx=(0, 6), pady=(0, 12))
        T.ghost_btn(card, "Clear", lambda k=key: app.clear_crop(k), width=SMALL_BTN_W).grid(
            row=2, column=3, sticky="w", pady=(0, 12))

        app.bars[key] = bar
        app.bar_pcts[key] = pct
        app.crop_btns[key] = crop

    thresh = T.shadowed(page, row=len(TEMPLATE_SPECS), column=0, sticky="ew")
    thresh.grid_columnconfigure(3, weight=1)
    T.label(thresh, "Match threshold").grid(row=0, column=0, sticky="w", padx=12, pady=10)
    app.slider_thresh = T.slider(thresh, from_=0.5, to=1.0, width=SLIDER_W,
                                 variable=app.threshold_var, command=app.on_thresh_change)
    app.slider_thresh.grid(row=0, column=1, sticky="w", pady=10)
    app.lbl_thresh_val = T.label(thresh, f"{app.threshold_var.get():.2f}", width=40, anchor="w")
    app.lbl_thresh_val.grid(row=0, column=2, sticky="w", padx=10, pady=10)


def _build_page_settings(app, page):
    page.grid_columnconfigure(0, weight=1)

    timing = T.shadowed(page, row=0, column=0, sticky="ew", pady=(0, 8))
    timing.grid_columnconfigure(2, weight=1)
    T.heading(timing, "Timing").grid(row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(10, 6))

    app.lbl_timeout_val = T.label(timing, f"Recovery timeout: {app.timeout_var.get()}s")
    app.lbl_timeout_val.grid(row=1, column=0, sticky="w", padx=12, pady=4)
    app.slider_timeout = T.slider(timing, from_=30, to=600, width=SLIDER_W,
                                  variable=app.timeout_var, command=app.on_timeout_change)
    app.slider_timeout.grid(row=1, column=1, sticky="w", pady=4)

    app.lbl_ping_val = T.label(timing, f"Ping check delay: {app.ping_delay_var.get()}s")
    app.lbl_ping_val.grid(row=2, column=0, sticky="w", padx=12, pady=(4, 12))
    app.slider_ping = T.slider(timing, from_=2, to=30, width=SLIDER_W,
                               variable=app.ping_delay_var, command=app.on_ping_change)
    app.slider_ping.grid(row=2, column=1, sticky="w", pady=(4, 12))

    diag = T.shadowed(page, row=1, column=0, sticky="ew")
    diag.grid_columnconfigure(2, weight=1)
    T.heading(diag, "Diagnostics").grid(row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(10, 6))
    app.btn_test_ping = T.ghost_btn(diag, "Check Ping", app.run_diag_ping, width=SMALL_BTN_W + 30)
    app.btn_test_ping.grid(row=1, column=0, sticky="w", padx=(12, 6), pady=(0, 12))
    app.btn_test_match = T.ghost_btn(diag, "Force Scan", app.run_diag_scan, width=SMALL_BTN_W + 30)
    app.btn_test_match.grid(row=1, column=1, sticky="w", pady=(0, 12))

    reset = T.shadowed(page, row=2, column=0, sticky="ew", pady=(8, 0))
    reset.grid_columnconfigure(1, weight=1)
    T.muted(reset, "Restore thresholds, timings, playback and hotkeys").grid(
        row=0, column=0, columnspan=2, sticky="w", padx=12, pady=(10, 4))
    app.btn_reset = T.ghost_btn(reset, "Reset to defaults", app.reset_settings, width=BTN_W)
    app.btn_reset.grid(row=1, column=0, sticky="w", padx=12, pady=(0, 12))


def _build_page_hotkeys(app, page):
    page.grid_columnconfigure(0, weight=1)
    card = T.shadowed(page, row=0, column=0, sticky="ew")
    card.grid_columnconfigure(0, weight=1)

    card.grid_columnconfigure(3, weight=1)
    T.heading(card, "Hotkeys").grid(row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(10, 2))
    T.muted(card, "Click a key to rebind it, Clear to leave it unbound").grid(
        row=1, column=0, columnspan=4, sticky="w", padx=12)

    app.hotkey_btns = {}
    for i, action in enumerate(app.hotkey_actions):
        pady = (6, 3) if i == 0 else (3, 3)
        T.label(card, HOTKEY_TITLES[action], width=150, anchor="w").grid(
            row=2 + i, column=0, sticky="w", padx=12, pady=pady)
        btn = T.ghost_btn(card, app._pretty_key(app.hotkeys[action]),
                          lambda a=action: app.rebind_hotkey(a), width=110)
        btn.grid(row=2 + i, column=1, sticky="w", pady=pady)
        app.hotkey_btns[action] = btn
        T.ghost_btn(card, "Clear", lambda a=action: app.clear_hotkey(a), width=58).grid(
            row=2 + i, column=2, sticky="w", padx=(6, 12), pady=pady)

    T.ghost_btn(card, "Reset to defaults", app.reset_hotkeys, width=BTN_W).grid(
        row=2 + len(app.hotkey_actions), column=0, columnspan=2, sticky="w",
        padx=12, pady=(8, 12))


# ------------------------------------------------------------ helper overlays
class FloatingRecorderStatus:
    """Borderless topmost overlay showing recording state, elapsed time, events."""
    def __init__(self, parent, tag, recorder_instance):
        self.parent = parent
        self.tag = tag
        self.recorder = recorder_instance
        self.is_active = True

        self.win = ctk.CTkToplevel(parent)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.95)

        screen_w = parent.winfo_screenwidth()
        w, h = 300, 52
        self.win.geometry(f"{w}x{h}+{screen_w - w - 20}+20")

        frame = ctk.CTkFrame(self.win, fg_color=T.COLORS["surface"], border_width=2,
                             border_color=T.COLORS["danger"], corner_radius=8)
        frame.pack(fill="both", expand=True)

        self.dot_label = ctk.CTkLabel(frame, text="●", text_color=T.COLORS["danger"],
                                      font=ctk.CTkFont(size=18, weight="bold"))
        self.dot_label.pack(side="left", padx=(14, 6))
        self.text_label = ctk.CTkLabel(frame, text=f"REC {tag}: 00:00 | 0 ev",
                                       text_color=T.COLORS["text"], font=T.mono_font(12))
        self.text_label.pack(side="left")
        ctk.CTkLabel(frame, text="stop hotkey to finish", text_color=T.COLORS["muted"],
                     font=T.small_font()).pack(side="right", padx=(0, 14))

        self.blink_state = True
        self.start_time = time.time()
        self.update_loop()

    def update_loop(self):
        if not self.is_active:
            return
        mins, secs = divmod(int(time.time() - self.start_time), 60)
        self.text_label.configure(
            text=f"REC {self.tag}: {mins:02d}:{secs:02d} | {len(self.recorder.events)} ev")
        self.blink_state = not self.blink_state
        self.dot_label.configure(
            text_color=T.COLORS["danger"] if self.blink_state else T.COLORS["border"])
        self.win.after(300, self.update_loop)

    def close(self):
        self.is_active = False
        try:
            self.win.destroy()
        except Exception:
            pass


class SnippingTool:
    """Click-and-drag crop of a screen region.

    The callback is invoked exactly once with the cropped image, or None if the
    user cancelled — the caller relies on that to restore the hidden main window.
    """
    def __init__(self, parent, target_key, callback):
        self.parent = parent
        self.target_key = target_key
        self.callback = callback
        self.finished = False

        import mss
        with mss.mss() as sct:
            monitor = sct.monitors[1]
            sct_img = sct.grab(monitor)
            self.screenshot = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
            screen_np = np.array(self.screenshot)

        self.top = ctk.CTkToplevel(parent)
        self.top.attributes("-fullscreen", True)
        self.top.attributes("-topmost", True)
        self.top.config(cursor="cross")

        self.canvas = ctk.CTkCanvas(self.top, cursor="cross", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        self.dimmed_image = Image.fromarray((screen_np * 0.55).astype(np.uint8))
        self.tk_image = ImageTk.PhotoImage(self.dimmed_image, master=self.top)
        self.canvas.create_image(0, 0, anchor="nw", image=self.tk_image)

        self.start_x = None
        self.start_y = None
        self.rect_id = None

        self.canvas.bind("<ButtonPress-1>", self.on_button_press)
        self.canvas.bind("<B1-Motion>", self.on_move_press)
        self.canvas.bind("<ButtonRelease-1>", self.on_button_release)
        self.top.bind("<Escape>", lambda e: self._finish(None))
        self.top.protocol("WM_DELETE_WINDOW", lambda: self._finish(None))

    def _finish(self, image):
        if self.finished:
            return
        self.finished = True
        try:
            self.top.destroy()
        except Exception:
            pass
        self.callback(self.target_key, image)

    def on_button_press(self, event):
        self.start_x, self.start_y = event.x, event.y
        self.rect_id = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline=T.COLORS["accent"], width=2)

    def on_move_press(self, event):
        if self.start_x is None:
            return
        self.canvas.coords(self.rect_id, self.start_x, self.start_y, event.x, event.y)

    def on_button_release(self, event):
        if self.start_x is None:
            self._finish(None)
            return
        x1, x2 = sorted((self.start_x, event.x))
        y1, y2 = sorted((self.start_y, event.y))
        image = self.screenshot.crop((x1, y1, x2, y2)) if (x2 - x1 > 10 and y2 - y1 > 10) else None
        self._finish(image)
