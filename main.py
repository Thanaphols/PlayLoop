import os
import sys
import time
import json
import shutil
import threading
import tempfile
from tkinter import filedialog, messagebox
import customtkinter as ctk
import pyautogui
from pynput import keyboard

# Import our custom modules
import theme as T
import ui
from detector import TemplateDetector, get_resource_path
from recorder import MacroRecorder
from player import MacroPlayer
from utils import check_internet

T.apply()

# Single source of truth for every tunable value: the App builds its variables
# from these and "Reset to defaults" writes them back.
DEFAULT_SETTINGS = {
    "threshold": 0.8,
    "timeout": 300,        # seconds before a stuck recovery step retries
    "ping_delay": 5,
    "playback_speed": 1.0,
    "infinite": True,       # loop forever; when off, loop_count applies
    "loop_count": "1",
    "loop_delay": 0.0,
}

DEFAULT_HOTKEYS = {
    "stop": "Key.esc",
    "start_bot": "Key.f1",
    "test_a": "Key.f2",
    "test_b": "Key.f3",
    "record_a": "Key.f4",
    "record_b": "Key.f5",
}

PAGE_LOADER_HOLD_MS = 120   # how long the page loader stays up after the swap

class ThreadSafeConsoleRedirector:
    """Redirects stdout to a tkinter textbox. Writes are buffered and flushed on
    a timer instead of scheduling one tk callback per print — a burst of logs
    used to flood the event loop and make the whole UI stutter."""
    FLUSH_MS = 120

    def __init__(self, app, textbox):
        self.app = app
        self.textbox = textbox
        self.original_stdout = sys.stdout
        self.buffer = []
        self.lock = threading.Lock()
        self.app.after(self.FLUSH_MS, self._drain)

    def write(self, text):
        self.original_stdout.write(text)
        with self.lock:
            self.buffer.append(text)

    def _drain(self):
        with self.lock:
            chunk = "".join(self.buffer)
            self.buffer.clear()
        if chunk:
            try:
                self.textbox.configure(state="normal")
                self.textbox.insert("end", chunk)
                lines = int(self.textbox.index('end-1c').split('.')[0])
                if lines > 2000:
                    self.textbox.delete('1.0', '500.0')
                self.textbox.see("end")
                self.textbox.configure(state="disabled")
            except Exception:
                pass
        try:
            self.app.after(self.FLUSH_MS, self._drain)
        except Exception:
            pass

    def flush(self):
        self.original_stdout.flush()

class BotController:
    """Core state machine running the background loop for Roblox automation.

    Uses the App-level stop_event as the single abort source, so STOP / ESC
    interrupt every wait immediately without joining on the listener thread.
    """
    def __init__(self, app):
        self.app = app
        self.is_running = False
        self.state = "IDLE"  # IDLE, FARM, PING_CHECK, LOBBY_WAIT, RECONNECT, MAP_WAIT
        self.thread = None

    def start(self):
        if self.is_running:
            return
        self.app.stop_event.clear()
        self.is_running = True
        self.state = "FARM"
        self.thread = threading.Thread(target=self._run_loop)
        self.thread.daemon = True
        self.thread.start()
        print("[Bot] State machine controller started.")

    def stop(self):
        """Called from the main/worker thread only (never the hotkey callback)."""
        if not self.is_running:
            return
        print("[Bot] Stopping state machine...")
        self.is_running = False
        self.state = "IDLE"
        self.app.stop_event.set()
        self.app.player.stop()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=2.0)
        self.thread = None
        print("[Bot] State machine stopped.")

    def _stopping(self):
        return not self.is_running or self.app.stop_event.is_set()

    def _sleep(self, seconds):
        """Interruptible sleep. Returns True if the bot was told to stop."""
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            if self._stopping():
                return True
            time.sleep(0.1)
        return self._stopping()

    def _detect(self, key, screen=None):
        """Matches one template. Pass a frame from capture_gray() to check
        several templates against the same grab instead of re-capturing."""
        if screen is None:
            found, conf, loc, w, h = self.app.detector.detect(key)
        else:
            found, conf, loc, w, h = self.app.detector.match(key, screen)
        self.app.update_live_score(key, conf, found)
        return found, conf, loc, w, h

    def _run_loop(self):
        reconnect_start_time = None
        reconnect_macro_played = False

        while not self._stopping():
            try:
                speed = self.app.playback_speed_var.get()
                delay = self.app.loop_delay_var.get()

                if self.state == "FARM":
                    self.app.update_status_display("Farming (Macro A)", T.STATUS["farm"])

                    is_detected, confidence, loc, w, h = self._detect("disconnect")
                    if is_detected:
                        print(f"[Bot] Roblox disconnect dialog detected! (confidence {confidence:.2f}) Interrupting farm.")
                        self.app.player.stop()
                        self.state = "PING_CHECK"
                        continue

                    if not self.app.player.is_playing:
                        if delay > 0:
                            print(f"[Bot] Waiting loop delay of {delay} seconds...")
                            if self._sleep(delay):
                                break
                        macro_path = self.app.get_macro_path("A")
                        if macro_path and os.path.exists(macro_path):
                            print(f"[Bot] Playing Farm Macro A (Speed: {speed}x)...")
                            self.app.player.play(macro_path, speed_factor=speed)
                        else:
                            print("[Bot] Error: Macro A is missing. Stopping bot.")
                            self.app.after(0, self.app.stop_bot)
                            break

                    self._sleep(1.0)

                elif self.state == "PING_CHECK":
                    self.app.update_status_display("Checking connection", T.STATUS["ping"])
                    print("[Bot] Pinging 8.8.8.8 to verify internet connectivity...")

                    if not check_internet():
                        ping_delay = self.app.ping_delay_var.get()
                        print(f"[Bot] Internet offline. Re-checking in {ping_delay} seconds...")
                        self._sleep(ping_delay)
                    else:
                        print("[Bot] Connection active! Attempting to click Reconnect button...")
                        is_detected, confidence, loc, w, h = self._detect("disconnect")
                        if is_detected:
                            # Click the CENTER of the matched template. Crop the
                            # Reconnect button as the disconnect template so this
                            # lands on the button (its text is identical across
                            # both disconnect dialog variants).
                            click_x = loc[0] + w // 2
                            click_y = loc[1] + h // 2
                            print(f"[Bot] Found disconnect target, clicking center at ({click_x}, {click_y})")
                            pyautogui.click(click_x, click_y)
                        else:
                            # No dialog on screen: the game may already be back.
                            # Never blind-click — timeouts now retry through here,
                            # so a guessed click would repeat forever.
                            print("[Bot] No disconnect dialog on screen. Checking whether the map is up.")
                            self.state = "MAP_WAIT"
                            reconnect_start_time = time.time()
                            self._sleep(1.0)
                            continue

                        self.state = "LOBBY_WAIT"
                        reconnect_start_time = time.time()
                        self._sleep(2.0)

                elif self.state == "LOBBY_WAIT":
                    self.app.update_status_display("Waiting for lobby", T.STATUS["lobby"])

                    if not check_internet():
                        print("[Bot] Internet disconnected while waiting for lobby! Returning to Ping Check.")
                        self.state = "PING_CHECK"
                        continue

                    frame = self.app.detector.capture_gray()
                    if self._detect("disconnect", frame)[0]:
                        print("[Bot] Disconnect window reappeared during lobby loading! Returning to Ping Check.")
                        self.state = "PING_CHECK"
                        continue

                    is_detected, confidence, loc, w, h = self._detect("lobby", frame)
                    if is_detected:
                        print(f"[Bot] Lobby loaded! (confidence {confidence:.2f}) Moving to Reconnect (B).")
                        self.state = "RECONNECT"
                        reconnect_start_time = time.time()
                        reconnect_macro_played = False
                        continue

                    if time.time() - reconnect_start_time > self.app.timeout_var.get():
                        print("[Bot] Lobby loading timed out. Retrying the reconnect.")
                        self.state = "PING_CHECK"
                        reconnect_start_time = time.time()
                    else:
                        self._sleep(1.5)

                elif self.state == "RECONNECT":
                    self.app.update_status_display("Reconnecting (Macro B)", T.STATUS["reconnect"])

                    if not check_internet():
                        print("[Bot] Internet dropped during recovery! Returning to Ping Check.")
                        self.app.player.stop()
                        self.state = "PING_CHECK"
                        continue

                    if self._detect("disconnect")[0]:
                        print("[Bot] Disconnect window detected during Macro B! Returning to Ping Check.")
                        self.app.player.stop()
                        self.state = "PING_CHECK"
                        continue

                    if time.time() - reconnect_start_time > self.app.timeout_var.get():
                        print("[Bot] Reconnection timed out. Retrying the reconnect.")
                        self.app.player.stop()
                        self.state = "PING_CHECK"
                        reconnect_start_time = time.time()
                        reconnect_macro_played = False
                    else:
                        if not self.app.player.is_playing:
                            if not reconnect_macro_played:
                                macro_path = self.app.get_macro_path("B")
                                if macro_path and os.path.exists(macro_path):
                                    print(f"[Bot] Playing Reconnect Macro B (Speed: {speed}x)...")
                                    self.app.player.play(macro_path, speed_factor=speed)
                                else:
                                    print("[Bot] Macro B not set — skipping rejoin macro.")
                                reconnect_macro_played = True
                            else:
                                print("[Bot] Reconnect Macro B completed. Moving to Map Wait verification.")
                                self.state = "MAP_WAIT"
                                reconnect_start_time = time.time()
                                continue
                        self._sleep(1.0)

                elif self.state == "MAP_WAIT":
                    self.app.update_status_display("Waiting for map", T.STATUS["map"])

                    if not check_internet():
                        print("[Bot] Internet offline while waiting for map! Returning to Ping Check.")
                        self.state = "PING_CHECK"
                        continue

                    frame = self.app.detector.capture_gray()
                    if self._detect("disconnect", frame)[0]:
                        print("[Bot] Disconnect window detected while waiting for map! Returning to Ping Check.")
                        self.state = "PING_CHECK"
                        continue

                    is_detected, confidence, loc, w, h = self._detect("hud", frame)
                    if is_detected:
                        print(f"[Bot] Map loaded & HUD ready! (confidence {confidence:.2f}) Returning to Farm Mode.")
                        self.state = "FARM"
                        continue

                    if time.time() - reconnect_start_time > self.app.timeout_var.get():
                        print("[Bot] Map loading timed out. Retrying the reconnect.")
                        self.state = "PING_CHECK"
                        reconnect_start_time = time.time()
                    else:
                        self._sleep(1.5)

            except Exception as e:
                print(f"[Bot] Error inside state machine loop: {e}")
                self._sleep(2.0)

        self.app.player.stop()
        self.app.update_status_display("Bot stopped", T.STATUS["idle"])
        print("[Bot] State machine thread terminated.")


class DiagnosticsWorker:
    """Background thread that continuously scans templates for live UI scores."""
    def __init__(self, app):
        self.app = app
        self.is_running = False
        self.thread = None

    def start(self):
        if self.is_running:
            return
        self.is_running = True
        self.thread = threading.Thread(target=self._run_diagnostics)
        self.thread.daemon = True
        self.thread.start()

    def stop(self):
        self.is_running = False
        if self.thread:
            self.thread.join(timeout=1.0)
            self.thread = None

    def _idle(self):
        """The live scores only feed the Templates page bars. Scanning while they
        are not on screen burns ~350ms of CPU per second and visibly slows the
        expand animation."""
        app = self.app
        return (app.bot.is_running or app.snipper_active
                or app.compact_mode or app.current_page != "Templates")

    def _run_diagnostics(self):
        while self.is_running:
            if self._idle():
                time.sleep(0.3)
                continue

            try:
                # One screen grab per cycle, matched against all templates.
                # Grabbing per template was 3x the capture cost and starved the GUI.
                screen = self.app.detector.capture_gray()
                for key in ["disconnect", "lobby", "hud"]:
                    if not self.is_running or self._idle():
                        break
                    is_detected, confidence, loc, w, h = self.app.detector.match(key, screen)
                    self.app.update_live_score(key, confidence, is_detected)

                # 1s is plenty for a live monitor; template matching a 1080p
                # frame costs ~90ms per template and starves the GUI at 0.5s.
                time.sleep(1.0)
            except Exception:
                time.sleep(1.5)


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        
        self.title("PlayLoop - Roblox Farm & Reconnect Bot")
        # Fixed size: the window is auto-fitted to its content in _fit_window(),
        # and never resizing means the layout is computed exactly once.
        self.resizable(False, False)

        # Modules
        self.detector = TemplateDetector()
        self.recorder = MacroRecorder()
        self.player = MacroPlayer()
        self.bot = BotController(self)
        self.diag_worker = DiagnosticsWorker(self)
        
        # Floating widget and Snipper overlay states
        self.floating_status = None
        self.snipper_active = False
        self.settings_win = None
        self.rebinding = False
        self._bar_state = {}  # cached (pct, matched) per template to skip redundant redraws
        self.current_page = "Macros"
        self.compact_mode = False
        self._full_geometry = None
        self._full_size = (640, 560)
        self._ui_live = False   # True once the event loop owns the window

        # File path states
        # Macro slots hold a path to wherever the user's file actually lives —
        # files are never copied into the app folder, and a slot may be empty.
        # Unsaved recordings go to a temp file: playable now, not remembered.
        self.macro_paths = {"A": None, "B": None}
        self.macro_unsaved = {"A": False, "B": False}
        
        # Shared confidence score storage
        self.live_scores = {
            "disconnect": 0.0,
            "lobby": 0.0,
            "hud": 0.0
        }
        self.live_matches = {
            "disconnect": False,
            "lobby": False,
            "hud": False
        }
        
        # Tunable settings. Built from DEFAULT_SETTINGS so "Reset to defaults"
        # can never drift from the values the app actually starts with.
        self.threshold_var = ctk.DoubleVar(value=DEFAULT_SETTINGS["threshold"])
        self.timeout_var = ctk.IntVar(value=DEFAULT_SETTINGS["timeout"])
        self.ping_delay_var = ctk.IntVar(value=DEFAULT_SETTINGS["ping_delay"])
        self.playback_speed_var = ctk.DoubleVar(value=DEFAULT_SETTINGS["playback_speed"])
        self.infinite_var = ctk.BooleanVar(value=DEFAULT_SETTINGS["infinite"])
        self.loop_count_var = ctk.StringVar(value=DEFAULT_SETTINGS["loop_count"])
        self.loop_delay_var = ctk.DoubleVar(value=DEFAULT_SETTINGS["loop_delay"])
        # Every copy of the loop-count field (Playback card + compact popup), so
        # the Infinite checkbox can grey them all out together.
        self.loop_count_widgets = []

        # Master abort signal shared by bot, test playback and the player.
        self.stop_event = threading.Event()
        self.player.stop_event = self.stop_event

        # Configurable hotkeys (serialized keys, same format as recorder.py)
        self.config_path = os.path.abspath("config.json")
        self.hotkey_actions = list(DEFAULT_HOTKEYS)
        self.hotkeys = dict(DEFAULT_HOTKEYS)
        self._load_config()

        ui.build_ui(self)
        self.on_infinite_toggle()   # loop count starts greyed out when Infinite
        self.show_page("Macros")
        self._fit_window()
        # Open as the compact strip: once everything is configured, launching the
        # app should just mean pressing play. _ui_live stays False until the event
        # loop is running, because withdraw()/deiconify() here would collide with
        # CustomTkinter's delayed titlebar routine and leave the window stuck
        # withdrawn. Nothing is on screen yet anyway, so there is nothing to hide.
        self.enter_compact()
        self.after(0, self._mark_ui_live)

        # Start global key listener (drives hotkeys). Callback is exception-safe
        # so the listener never dies silently.
        self.global_listener = keyboard.Listener(on_press=self._on_global_key)
        self.global_listener.daemon = True
        self.global_listener.start()
        
        # Start background diagnostics scanner
        self.diag_worker.start()
        
        # Start GUI polling loop for progress bars
        self.poll_gui_diagnostics()
        
        # Redirect stdout
        self.sys_stdout_redirector = ThreadSafeConsoleRedirector(self, self.console_box)
        sys.stdout = self.sys_stdout_redirector
        
        print(f"[System] PlayLoopV0 Initialized. Stop hotkey: {self._pretty_key(self.hotkeys['stop'])} (configurable in Hotkeys panel).")
        self.update_macro_labels()

    def import_template(self, key):
        """Loads a template image from disk into the given detection slot."""
        path = filedialog.askopenfilename(
            title=f"Import {key} template image",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.bmp"), ("All files", "*.*")]
        )
        if not path:
            return
        dest = get_resource_path(self.detector.filenames.get(key, f"roblox_{key}.png"))
        try:
            shutil.copy(path, dest)
            self.detector.reload_template(key)
            print(f"[Template] Imported {key} template from: {path}")
        except Exception as e:
            print(f"[Template] Failed to import {key} template: {e}")
        self.update_macro_labels()

    def export_template(self, key):
        """Saves the current template image for a slot to a chosen location."""
        src = self.detector.get_template_path(key)
        if not src or not os.path.exists(src):
            print(f"[Template] No {key} template to save. Crop or import one first.")
            return
        dest = filedialog.asksaveasfilename(
            title=f"Save {key} template as",
            defaultextension=".png",
            initialfile=self.detector.filenames.get(key, f"roblox_{key}.png"),
            filetypes=[("PNG images", "*.png")]
        )
        if dest:
            try:
                shutil.copy(src, dest)
                print(f"[Template] Saved {key} template to: {dest}")
            except Exception as e:
                print(f"[Template] Failed to save {key} template: {e}")

    def update_status_display(self, text, color):
        """Updates status text thread-safely."""
        self.after(1, lambda: self._update_status_gui(text, color))

    def _update_status_gui(self, text, color):
        self.status_label.configure(text=text, text_color=color)
        self.status_dot.configure(text_color=color)
        self.compact_dot.configure(text_color=color)  # visible in compact view

    # ---- navigation ----
    def show_page(self, name):
        """Maps only the selected page. Keeping all four mapped meant every
        expand had to repaint ~270 CustomTkinter canvases instead of ~90.

        The swap is fronted by a loader overlay so the new page is never seen
        painting in. Deferred by one tick: the overlay has to reach the screen
        before the swap blocks the event loop.
        """
        self.current_page = name
        self.page_label.configure(text=name)
        if not self._ui_live:      # during __init__ there is nothing on screen to cover
            self._swap_page(name)
            return
        ui.show_page_loader(self)
        self.update_idletasks()
        self.after(1, lambda: self._swap_page(name))

    def _swap_page(self, name):
        for page_name, page in self.pages.items():
            page.grid() if page_name == name else page.grid_remove()
        if self._ui_live:
            self.update_idletasks()
            # ponytail: fixed hold, not a paint-done callback — Tk gives no
            # reliable "finished drawing" signal. Raise it if a page ever grows
            # heavy enough to still be painting when the overlay lifts.
            self.after(PAGE_LOADER_HOLD_MS, lambda: ui.hide_page_loader(self))

    def open_page_menu(self):
        ui.popup_page_menu(self)

    def open_loop_settings(self):
        ui.open_loop_settings(self)

    def show_console(self):
        """Console is a separate window — the ... menu opens it."""
        self.console_win.deiconify()
        # Size comes from the window itself, so a resize the user made survives
        # being repositioned on the next open.
        ui.place_beside(self.console_win, self)
        self.console_win.lift()
        self.console_win.focus_force()

    def _fit_window(self):
        """Pin the shell to its natural size and remember it.

        There is no scrolling by design, so the window must never be smaller than
        its content or rows get clipped and read as overlapping. The shell is
        place()d at this fixed size and stays laid out forever.
        """
        self.update_idletasks()
        w = max(560, self.shell.winfo_reqwidth())
        h = self.shell.winfo_reqheight()
        self._full_size = (w, h)
        self._full_geometry = "%dx%d" % (w, h)
        # Placed once, at exactly the size the content needs, and never moved or
        # resized again. Any re-place triggers a full relayout of every widget,
        # which is the stutter we are eliminating — so the expanded window is a
        # fixed size too (it already fits the content exactly).
        self.shell.place(x=0, y=0, width=w, height=h)

    def _mark_ui_live(self):
        """Called from the event loop once the window is up and CustomTkinter has
        finished its own startup fiddling — only then is withdraw() safe."""
        self._ui_live = True

    def _repaint_hidden(self, apply_changes):
        """Applies a resize while the window is transparent, lets it repaint, then
        reveals it — so the content appears complete instead of loading in.

        Growing the window exposes area Windows kept no pixels for, so Tk repaints
        widget by widget and the user watches it fill in. Alpha (not withdraw) is
        the right tool: a withdrawn window is unmapped and gets no expose events,
        so it would not repaint while hidden at all — we would pay the hide/show
        cost and still see the progressive paint afterwards.

        Skipped before the event loop runs: touching window state during __init__
        collides with CustomTkinter's delayed titlebar routine.
        """
        if not self._ui_live:
            apply_changes()
            return
        self.attributes("-alpha", 0.0)
        try:
            apply_changes()
            self.update_idletasks()
            self.update()          # let the repaint finish while invisible
        finally:
            self.attributes("-alpha", 1.0)

    def enter_compact(self):
        if self.compact_mode:
            return

        def apply():
            self.compact_mode = True
            self.compact_bar.place(x=0, y=0, relwidth=1, relheight=1)
            self.update_idletasks()
            # Hug the strip's natural size — the controls are fixed width, so the
            # window should be exactly as wide as they need and no wider.
            self.geometry(f"{self.compact_bar.winfo_reqwidth()}x"
                          f"{self.compact_bar.winfo_reqheight()}")
            self.attributes("-topmost", True)

        self._repaint_hidden(apply)

    def exit_compact(self):
        if not self.compact_mode:
            return

        def apply():
            self.compact_mode = False
            self.compact_bar.place_forget()
            self.attributes("-topmost", False)
            self.geometry(self._full_geometry)

        self._repaint_hidden(apply)

    def toggle_compact(self):
        """TinyTask-style strip <-> full window. Compact is the startup view."""
        self.exit_compact() if self.compact_mode else self.enter_compact()

    def update_live_score(self, target_key, score, is_matched):
        self.live_scores[target_key] = score
        self.live_matches[target_key] = is_matched

    def poll_gui_diagnostics(self):
        """GUI Loop: refreshes progress bars ONLY when values changed — redundant
        reconfigure() calls are wasted redraws."""
        try:
            for key, _title, _crop, color in ui.TEMPLATE_SPECS:
                val = self.live_scores[key]
                matched = self.live_matches[key]
                pct = int(val * 100)
                if self._bar_state.get(key) == (pct, matched):
                    continue  # nothing changed — skip the redraw
                self._bar_state[key] = (pct, matched)
                self.bars[key].set(val)
                self.bar_pcts[key].configure(
                    text=f"{pct}%",
                    text_color=color if matched else T.COLORS["muted"],
                )
        except Exception:
            pass
        self.after(250, self.poll_gui_diagnostics)

    def update_macro_labels(self):
        """Checks files on disk and formats UI labels dynamically."""
        for tag, lbl in (("A", self.macro_a_lbl), ("B", self.macro_b_lbl)):
            path = self.macro_paths[tag]
            if not path:
                lbl.configure(text="not set — record or import", text_color=T.COLORS["muted"])
            elif not os.path.exists(path):
                lbl.configure(text=f"{os.path.basename(path)} · file missing",
                              text_color=T.COLORS["danger"])
            elif self.macro_unsaved[tag]:
                lbl.configure(text=f"unsaved recording · {os.path.getsize(path)} bytes — Save to keep",
                              text_color=T.COLORS["warn"])
            else:
                lbl.configure(text=f"{os.path.basename(path)} · {os.path.getsize(path)} bytes",
                              text_color=T.COLORS["success"])

        for key, btn in self.crop_btns.items():
            path = self.detector.get_template_path(key)
            ready = bool(path and os.path.exists(path))
            btn.configure(
                text_color=T.COLORS["text"] if ready else T.COLORS["muted"],
                border_color=T.COLORS["success"] if ready else T.COLORS["border"],
            )

    def get_macro_path(self, tag):
        """Path for a macro slot, or None when the slot is empty."""
        return self.macro_paths.get(tag)

    def has_macro(self, tag):
        path = self.macro_paths.get(tag)
        return bool(path) and os.path.exists(path)

    def _set_macro(self, tag, path, unsaved=False):
        self.macro_paths[tag] = path
        self.macro_unsaved[tag] = unsaved
        if not unsaved:
            self._save_config()      # only real, user-chosen files are remembered
        self.update_macro_labels()

    def _warn(self, title, message):
        """Blocking problems must be visible even in compact mode, where the
        console window is hidden."""
        print(f"[System] {message}")
        messagebox.showwarning(title, message, parent=self)

    def reset_settings(self):
        """Restores every tunable value (and the hotkeys) to DEFAULT_SETTINGS.
        Leaves macros and cropped templates alone — those are data, not settings."""
        if self._busy():
            self._warn("Busy", "Stop the current activity before resetting settings.")
            return
        if not messagebox.askyesno(
                "Reset settings",
                "Reset thresholds, timings, playback options and hotkeys to their "
                "defaults?\n\nMacros and cropped templates are not affected.",
                parent=self):
            return

        self.threshold_var.set(DEFAULT_SETTINGS["threshold"])
        self.timeout_var.set(DEFAULT_SETTINGS["timeout"])
        self.ping_delay_var.set(DEFAULT_SETTINGS["ping_delay"])
        self.playback_speed_var.set(DEFAULT_SETTINGS["playback_speed"])
        self.infinite_var.set(DEFAULT_SETTINGS["infinite"])
        self.loop_count_var.set(DEFAULT_SETTINGS["loop_count"])
        self.loop_delay_var.set(DEFAULT_SETTINGS["loop_delay"])
        self.on_infinite_toggle()

        # Sliders do not fire their command when set programmatically, so push the
        # labels (and the detector thresholds) by hand.
        self.on_thresh_change(self.threshold_var.get())
        self.on_timeout_change(self.timeout_var.get())
        self.on_ping_change(self.ping_delay_var.get())
        self.on_speed_change(self.playback_speed_var.get())
        self.on_delay_change(self.loop_delay_var.get())

        self.reset_hotkeys(confirm=False)
        self._save_config()
        print("[System] Settings and hotkeys reset to defaults.")

    # Slide / combo listeners
    def on_thresh_change(self, value):
        self.lbl_thresh_val.configure(text=f"{value:.2f}")
        for key in self.detector.thresholds:
            self.detector.thresholds[key] = value

    def on_timeout_change(self, value):
        self.lbl_timeout_val.configure(text=f"Recovery timeout: {int(value)}s")

    def on_ping_change(self, value):
        self.lbl_ping_val.configure(text=f"Ping check delay: {int(value)}s")

    def on_speed_change(self, value):
        self.lbl_speed_val.configure(text=f"Playback speed: {value:.1f}x")

    def on_delay_change(self, value):
        self.lbl_delay_val.configure(text=f"Delay between loops: {value:.1f}s")

    def import_macro(self, tag):
        """Points slot `tag` at an existing file, wherever it lives. Nothing is
        copied, and the path is remembered for next launch."""
        path = filedialog.askopenfilename(
            title=f"Select Macro {tag} JSON",
            filetypes=[("JSON files", "*.json")]
        )
        if path:
            self._set_macro(tag, os.path.abspath(path))
            print(f"[System] Macro {tag} set to: {path}")

    def export_macro(self, tag):
        """Saves the slot to a file the user picks, then adopts it as the slot's
        remembered path — so saving an unsaved recording also makes it stick."""
        source_path = self.get_macro_path(tag)
        if not source_path or not os.path.exists(source_path):
            self._warn("Nothing to save", f"Macro {tag} is empty. Record or import one first.")
            return

        dest_path = filedialog.asksaveasfilename(
            title=f"Save Macro {tag} As",
            defaultextension=".json",
            initialfile=f"macro_{tag}.json",
            filetypes=[("JSON files", "*.json")]
        )
        if dest_path:
            try:
                if os.path.abspath(dest_path) != os.path.abspath(source_path):
                    shutil.copy(source_path, dest_path)
                self._set_macro(tag, os.path.abspath(dest_path))
                print(f"[System] Saved Macro {tag} to: {dest_path}")
            except Exception as e:
                self._warn("Save failed", f"Could not save Macro {tag}: {e}")

    # Macros execution triggers
    def start_recording(self, tag):
        if self._busy():
            print("[System] Busy — stop the current activity before recording.")
            return

        print(f"[System] Staging record mode for Macro {tag}...")
        print("[System] Hiding main window and launching floating HUD status overlay. Minimize lag...")
        
        self._set_ui_state("DISABLED")
        
        # Minimize main app window to prevent screen obstruction
        self.iconify()
        
        # Create and launch the topmost floating recorder HUD
        self.floating_status = ui.FloatingRecorderStatus(self, tag, self.recorder)
        
        def run_rec_delay():
            time.sleep(2.0)
            self.recorder.start()
            
            # Keep loop running until recorder gets ESC keyboard interrupt
            while self.recorder.is_recording:
                time.sleep(0.1)
                
            # A fresh recording goes to a temp file: playable immediately, but not
            # remembered across launches unless the user saves it somewhere.
            save_path = os.path.join(tempfile.gettempdir(), f"playloop_unsaved_{tag}.json")

            # Stop recorder to terminate mouse/keyboard listeners if not already stopped
            self.recorder.stop()
            events = list(self.recorder.events)
            while events and events[-1]["type"] in ("press", "release") and events[-1].get("key") == "Key.esc":
                events.pop()

            self.recorder.events = events
            saved = self.recorder.save(save_path)

            # Restore UI on the main thread (tkinter is not thread-safe)
            def restore_ui():
                if self.floating_status:
                    self.floating_status.close()
                    self.floating_status = None
                self.deiconify()
                self.focus_force()
                self._set_ui_state("NORMAL")
                if saved:
                    self._set_macro(tag, save_path, unsaved=True)
                self.update_macro_labels()
                self.update_status_display("Ready (Idle)", T.STATUS["idle"])
                print(f"[System] Recorded Macro {tag} ({len(events)} events). "
                      f"Use Save to keep it — unsaved recordings are forgotten on exit.")

            self.after(0, restore_ui)
            
        t = threading.Thread(target=run_rec_delay)
        t.daemon = True
        t.start()

    INFINITE_LOOPS = 999999

    def _get_loop_limit(self):
        """Infinite checkbox wins; otherwise the loop count field."""
        if self.infinite_var.get():
            return self.INFINITE_LOOPS
        val = self.loop_count_var.get().strip()
        try:
            n = int(val)
            if n > 0:
                return n
            print(f"[Player] Loop count must be 1 or more (got '{val}'), using 1.")
        except ValueError:
            print(f"[Player] Invalid loop count '{val}', using 1.")
        return 1

    def on_infinite_toggle(self):
        """Greys out the loop count field(s) while Infinite is ticked.

        The dropdown arrow needs its own colour: CustomTkinter dims the text on
        disable but leaves the arrow at full accent, so a dead field still shows
        a bright blue button that reads as clickable — and next to the ticked
        Infinite box it was two blue blocks running together.
        """
        off = self.infinite_var.get()
        state = "disabled" if off else "normal"
        arrow = T.COLORS["border"] if off else T.COLORS["accent"]
        arrow_hover = T.COLORS["border"] if off else T.COLORS["accent_hover"]
        self.loop_count_widgets = [w for w in self.loop_count_widgets if w.winfo_exists()]
        for widget in self.loop_count_widgets:
            widget.configure(state=state, button_color=arrow, button_hover_color=arrow_hover)

    def _busy(self):
        return self.player.is_playing or self.bot.is_running or self.recorder.is_recording

    def test_play(self, tag):
        """Plays a single macro (A or B), looping per the loop count."""
        if self._busy():
            print("[Player] Busy — stop the current activity before test playing.")
            return
        path = self.get_macro_path(tag)
        if not path:
            self._warn(f"Macro {tag} is empty",
                       f"Cannot play: Macro {tag} is not set.\n\n"
                       f"Record {tag}, or use Import to pick an existing .json file.")
            return
        if not os.path.exists(path):
            self._warn(f"Macro {tag} file missing",
                       f"Cannot play: the file for Macro {tag} no longer exists.\n\n{path}")
            self._set_macro(tag, None)
            return

        print(f"[System] Test playing Macro {tag}. Focus Roblox immediately. Press Stop hotkey to abort.")
        self.stop_event.clear()
        self._set_ui_state("DISABLED")
        self.update_status_display(f"Playing Macro {tag}", T.STATUS["farm"])

        def run_playback():
            speed = self.playback_speed_var.get()
            delay = self.loop_delay_var.get()
            loop_limit = self._get_loop_limit()

            for i in range(loop_limit):
                if self.stop_event.is_set():
                    break
                print(f"[Player] Loop {i+1}: playing Macro {tag} (Speed: {speed}x)...")
                if not self.player.play(path, speed_factor=speed, blocking=True):
                    break
                if i < loop_limit - 1 and delay > 0 and not self.stop_event.is_set():
                    print(f"[Player] Waiting delay of {delay} seconds before next loop...")
                    end = time.perf_counter() + delay
                    while time.perf_counter() < end and not self.stop_event.is_set():
                        time.sleep(0.1)

            self.update_status_display("Ready (Idle)", T.STATUS["idle"])
            self.after(0, lambda: self._set_ui_state("NORMAL"))

        t = threading.Thread(target=run_playback, daemon=True)
        t.start()

    def request_stop_all(self):
        """Non-blocking master stop. Safe from any thread (incl. hotkey callback)."""
        self.stop_event.set()
        self.player.request_stop()
        if self.recorder.is_recording:
            self.recorder.stop()

    def stop_all(self):
        """STOP button: aborts test playback and the bot from the main thread."""
        self.request_stop_all()
        if self.bot.is_running:
            self.stop_bot()

    def open_settings_popup(self):
        """Gear popup holding Import/Export for both macros."""
        if getattr(self, "settings_win", None) and self.settings_win.winfo_exists():
            self.settings_win.focus()
            return
        win = ctk.CTkToplevel(self)
        win.title("Import / Export Macros")
        win.attributes("-topmost", True)
        ui.place_beside(win, self, 300, 230)
        self.settings_win = win

        for tag in ("A", "B"):
            ctk.CTkLabel(win, text=f"Macro {tag}", font=ctk.CTkFont(size=13, weight="bold")).pack(pady=(15, 2))
            row = ctk.CTkFrame(win, fg_color="transparent")
            row.pack(fill="x", padx=20)
            row.grid_columnconfigure(0, weight=1)
            row.grid_columnconfigure(1, weight=1)
            ctk.CTkButton(row, text=f"Import {tag}", command=lambda t=tag: self.import_macro(t)).grid(row=0, column=0, padx=4, sticky="ew")
            ctk.CTkButton(row, text=f"Export {tag}", command=lambda t=tag: self.export_macro(t)).grid(row=0, column=1, padx=4, sticky="ew")

    def clear_crop(self, target_key):
        """Deletes a cropped template image so it can be re-captured for OpenCV."""
        path = self.detector.get_template_path(target_key)
        if path and os.path.exists(path):
            try:
                os.remove(path)
                print(f"[Template] Cleared cropped image for '{target_key}'.")
            except Exception as e:
                print(f"[Template] Failed to clear '{target_key}': {e}")
        else:
            print(f"[Template] No cropped image to clear for '{target_key}'.")
        if target_key in self.detector.cache:
            del self.detector.cache[target_key]
        self.live_scores[target_key] = 0.0
        self.live_matches[target_key] = False
        self.update_macro_labels()

    def _set_ui_state(self, state):
        mode = "normal" if state == "NORMAL" else "disabled"
        buttons = [self.btn_rec_a, self.btn_rec_b, self.btn_play_a, self.btn_play_b,
                   self.btn_gear, self.btn_start_bot, self.compact_play]
        buttons.extend(self.crop_btns.values())
        for b in buttons:
            b.configure(state=mode)

    # Diagnostic utilities
    def run_diag_ping(self):
        self.btn_test_ping.configure(state="disabled")
        print("[Diagnostic] Running ping test to 8.8.8.8...")
        def check():
            ok = check_internet()
            if ok:
                print("[Diagnostic] Ping successful! Internet connectivity is ONLINE.")
            else:
                print("[Diagnostic] Ping failed! Internet connectivity is OFFLINE.")
            # Widget updates must go back to the main thread
            self.after(0, lambda: self.btn_test_ping.configure(state="normal"))

        threading.Thread(target=check, daemon=True).start()

    def run_diag_scan(self):
        self.btn_test_match.configure(state="disabled")
        print("[Diagnostic] Forcing scan check for loaded templates...")
        def scan():
            screen = self.detector.capture_gray()
            for key in ["disconnect", "lobby", "hud"]:
                found, conf, loc, w, h = self.detector.match(key, screen)
                self.update_live_score(key, conf, found)
                print(f"[Diagnostic] Scan target '{key}': Found={found}, Match confidence={conf:.2f} at {loc}")
            self.after(0, lambda: self.btn_test_match.configure(state="normal"))

        threading.Thread(target=scan, daemon=True).start()

    def open_snipper(self, target_key):
        print(f"[Snipper] Snipping tool launched for target: {target_key}. Press ESC to cancel crop selection.")
        self.snipper_active = True

        # Completely withdraw window to prevent overlap capture, then let the
        # event loop keep running for the settle delay (a blocking sleep here
        # froze the whole UI).
        self.withdraw()
        self.after(400, lambda: self._launch_snipper(target_key))

    def _launch_snipper(self, target_key):
        def restore():
            # ALWAYS runs, whether the crop was saved or cancelled, so the main
            # window is never left withdrawn (which looks like the app closed).
            self.snipper_active = False
            self.deiconify()
            self.focus_force()
            self.update_macro_labels()

        def on_done(key, image):
            if image is not None:
                filename = self.detector.filenames.get(key, f"roblox_{key}.png")
                save_path = get_resource_path(filename)
                try:
                    image.save(save_path)
                    print(f"[Snipper] Saved cropped image to {save_path}")
                    self.detector.reload_template(key)
                except Exception as e:
                    print(f"[Snipper] Error saving image: {e}")
            else:
                print("[Snipper] Crop cancelled.")
            restore()

        try:
            ui.SnippingTool(self, target_key, on_done)
        except Exception as e:
            print(f"[Snipper] Failed to open snipping tool: {e}")
            restore()

    # ---- Config persistence ----
    def _load_config(self):
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            saved = data.get("hotkeys", {})
            for action in self.hotkey_actions:
                if action in saved and isinstance(saved[action], str):
                    self.hotkeys[action] = saved[action]

            # Remembered macro files. A path that has since been moved or deleted
            # leaves the slot empty rather than pointing at nothing.
            for tag, path in (data.get("macros") or {}).items():
                if tag in self.macro_paths and isinstance(path, str):
                    if os.path.exists(path):
                        self.macro_paths[tag] = path
                    else:
                        print(f"[Config] Macro {tag} file no longer exists, slot cleared: {path}")
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[Config] Failed to load config: {e}")

    def _save_config(self):
        try:
            macros = {tag: path for tag, path in self.macro_paths.items()
                      if path and not self.macro_unsaved[tag]}
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump({"hotkeys": self.hotkeys, "macros": macros}, f, indent=2)
        except Exception as e:
            print(f"[Config] Failed to save config: {e}")

    # ---- Hotkey helpers ----
    @staticmethod
    def _serialize_key(key):
        """Serializes a pynput key the same way recorder.py does."""
        try:
            if key.char is not None:
                return key.char
        except AttributeError:
            pass
        return str(key)

    @staticmethod
    def _pretty_key(serialized):
        return serialized.replace("Key.", "").upper() if serialized else "-"

    def rebind_hotkey(self, action):
        """Opens a modal that captures the next keypress and binds it."""
        if self.rebinding:
            return
        self.rebinding = True  # suppress normal hotkey dispatch while capturing
        win = ctk.CTkToplevel(self)
        win.title("Rebind Hotkey")
        win.attributes("-topmost", True)
        ui.place_beside(win, self, 260, 110)
        ctk.CTkLabel(win, text=f"Press a key for:\n{action}", font=ctk.CTkFont(size=13, weight="bold")).pack(pady=15)
        ctk.CTkLabel(win, text="(Esc closes without changing)", text_color="gray", font=ctk.CTkFont(size=10)).pack()

        def finish(win_ref):
            self.rebinding = False
            try:
                win_ref.destroy()
            except Exception:
                pass

        def on_capture(key):
            serialized = self._serialize_key(key)
            if key != keyboard.Key.esc:
                self.after(0, lambda: self._apply_rebind(action, serialized))
            self.after(0, lambda: finish(win))
            return False  # one-shot: stop this capture listener

        listener = keyboard.Listener(on_press=on_capture)
        listener.daemon = True
        listener.start()
        win.protocol("WM_DELETE_WINDOW", lambda: (listener.stop(), finish(win)))

    def _apply_rebind(self, action, serialized):
        # Prevent binding the same key to two actions
        for other, key in self.hotkeys.items():
            if other != action and key == serialized:
                print(f"[Hotkey] '{self._pretty_key(serialized)}' already bound to {other}. Ignored.")
                return
        self.hotkeys[action] = serialized
        self.hotkey_btns[action].configure(text=self._pretty_key(serialized))
        self._save_config()
        print(f"[Hotkey] {action} rebound to '{self._pretty_key(serialized)}'.")

    def clear_hotkey(self, action):
        """Unbinds an action — not every one needs a key. The empty string can
        never equal a serialized key, so dispatch skips it with no special case."""
        if not self.hotkeys[action]:
            return
        self.hotkeys[action] = ""
        self.hotkey_btns[action].configure(text=self._pretty_key(""))
        self._save_config()
        print(f"[Hotkey] {action} cleared.")

    def reset_hotkeys(self, confirm=True):
        """Restores the default bindings. confirm=False when the settings-wide
        reset has already asked."""
        if confirm and not messagebox.askyesno(
                "Reset hotkeys", "Restore the default key bindings?", parent=self):
            return
        self.hotkeys = dict(DEFAULT_HOTKEYS)
        for action, btn in self.hotkey_btns.items():
            btn.configure(text=self._pretty_key(self.hotkeys[action]))
        self._save_config()
        print("[Hotkey] Bindings reset to defaults.")

    # Global hotkey dispatch (runs on the pynput listener thread)
    def _on_global_key(self, key):
        # Exception-safe: a raise here would silently kill the listener.
        try:
            if self.rebinding:
                return
            pressed = self._serialize_key(key)
            # `k and` — a cleared action holds "", which must never match
            action = next((a for a, k in self.hotkeys.items() if k and k == pressed), None)
            if action is None:
                return

            if action == "stop":
                print("[Hotkey] STOP pressed! Aborting all activity.")
                self.request_stop_all()
                if self.bot.is_running:
                    self.after(0, self.stop_bot)
            elif action == "start_bot":
                self.after(0, self.start_bot)
            elif action == "test_a":
                self.after(0, lambda: self.test_play("A"))
            elif action == "test_b":
                self.after(0, lambda: self.test_play("B"))
            elif action == "record_a":
                self.after(0, lambda: self.start_recording("A"))
            elif action == "record_b":
                self.after(0, lambda: self.start_recording("B"))
        except Exception as e:
            print(f"[Hotkey] Error handling key: {e}")

    # Bot runners
    def start_bot(self):
        if not self.has_macro("A"):
            reason = ("Macro A is not set." if not self.get_macro_path("A")
                      else f"The file for Macro A no longer exists:\n{self.get_macro_path('A')}")
            self._warn("Cannot start PlayLoop",
                       f"{reason}\n\nPlayLoop farms with Macro A, so it is required.\n"
                       f"Record A, or use Import to pick an existing .json file.")
            return
        if not self.has_macro("B"):
            print("[Bot] Note: Macro B is not set — after a reconnect the bot will "
                  "skip the rejoin macro and just wait for the map.")

        print("[Bot] Starting PlayLoop auto farm bot...")
        self._set_ui_state("DISABLED")

        self.bot.start()

    def stop_bot(self):
        self.bot.stop()
        print("[Bot] PlayLoop bot has been deactivated.")

        self._set_ui_state("NORMAL")
        self.update_status_display("Ready (Idle)", T.STATUS["idle"])

    def clear_logs(self):
        self.console_box.configure(state="normal")
        self.console_box.delete("1.0", "end")
        self.console_box.configure(state="disabled")

    def destroy(self):
        self.diag_worker.stop()
        self.bot.stop()
        # stdout is redirected into the console textbox; restore it before the
        # widget goes away or teardown prints crash.
        sys.stdout = getattr(self.sys_stdout_redirector, "original_stdout", sys.stdout)
        try:
            self.detector.close()
        except Exception:
            pass
        super().destroy()


if __name__ == "__main__":
    app = App()
    app.mainloop()
