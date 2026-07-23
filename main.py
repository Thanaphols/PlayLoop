import os
import sys
import time
import json
import shutil
import threading
from tkinter import filedialog
import customtkinter as ctk
from PIL import Image, ImageTk
import pyautogui
import numpy as np
from pynput import keyboard

# Import our custom modules
from detector import TemplateDetector, get_resource_path
from recorder import MacroRecorder
from player import MacroPlayer
from utils import check_internet, kill_roblox, launch_roblox

# Set visual theme
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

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

class FloatingRecorderStatus:
    """Borderless floating overlay showing recording state, elapsed time, and event counts."""
    def __init__(self, parent, tag, recorder_instance):
        self.parent = parent
        self.tag = tag
        self.recorder = recorder_instance
        self.is_active = True
        
        # Create borderless topmost window
        self.win = ctk.CTkToplevel(parent)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.90) # Semi-transparent
        
        # Position in top-right corner of screen
        screen_w, screen_h = pyautogui.size()
        w, h = 280, 50
        x = screen_w - w - 20
        y = 20
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        
        # Outer border frame
        frame = ctk.CTkFrame(self.win, fg_color="#0d0e12", border_width=1, border_color="#ff3344", corner_radius=8)
        frame.pack(fill="both", expand=True)
        
        self.dot_label = ctk.CTkLabel(frame, text="●", text_color="#ff3344", font=ctk.CTkFont(size=18, weight="bold"))
        self.dot_label.pack(side="left", padx=(15, 5))
        
        self.text_label = ctk.CTkLabel(
            frame, 
            text=f"REC {tag}: 00:00 | 0 events", 
            text_color="#ffffff", 
            font=ctk.CTkFont(family="Courier", size=11, weight="bold")
        )
        self.text_label.pack(side="left", padx=5)
        
        # Help label in floating window
        help_label = ctk.CTkLabel(frame, text="[Press ESC to stop]", text_color="gray", font=ctk.CTkFont(size=9))
        help_label.pack(side="right", padx=(0, 15))
        
        self.blink_state = True
        self.start_time = time.time()
        self.update_loop()
        
    def update_loop(self):
        if not self.is_active:
            return
            
        elapsed = int(time.time() - self.start_time)
        mins, secs = divmod(elapsed, 60)
        time_str = f"{mins:02d}:{secs:02d}"
        
        event_count = len(self.recorder.events)
        self.text_label.configure(text=f"REC {self.tag}: {time_str} | {event_count} ev")
        
        # Blink recording dot
        self.blink_state = not self.blink_state
        self.dot_label.configure(text_color="#ff3344" if self.blink_state else "#440e11")
        
        self.win.after(300, self.update_loop)
        
    def close(self):
        self.is_active = False
        try:
            self.win.destroy()
        except Exception:
            pass

class SnippingTool:
    """Allows user to click and drag to crop a template image from the screen."""
    def __init__(self, parent, target_key, callback):
        self.parent = parent
        self.target_key = target_key
        self.callback = callback
        self.finished = False

        # Take full screen screenshot using mss
        import mss
        with mss.mss() as sct:
            monitor = sct.monitors[1]
            sct_img = sct.grab(monitor)
            self.screenshot = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
            self.screen_np = np.array(self.screenshot)

        # Create full screen borderless window
        self.top = ctk.CTkToplevel(parent)
        self.top.attributes("-fullscreen", True)
        self.top.attributes("-topmost", True)
        self.top.config(cursor="cross")

        # Canvas to show screen and draw selection
        self.canvas = ctk.CTkCanvas(self.top, cursor="cross", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        # Dim the image slightly to make selection pop out
        self.dimmed_image = Image.fromarray((self.screen_np * 0.6).astype(np.uint8))
        self.tk_image = ImageTk.PhotoImage(self.dimmed_image, master=self.top)
        self.canvas.create_image(0, 0, anchor="nw", image=self.tk_image)

        self.start_x = None
        self.start_y = None
        self.rect_id = None

        self.canvas.bind("<ButtonPress-1>", self.on_button_press)
        self.canvas.bind("<B1-Motion>", self.on_move_press)
        self.canvas.bind("<ButtonRelease-1>", self.on_button_release)
        self.top.bind("<Escape>", lambda e: self._finish(None))
        # Closing the overlay any other way must still restore the main window.
        self.top.protocol("WM_DELETE_WINDOW", lambda: self._finish(None))

    def _finish(self, image):
        """Called exactly once. Destroys the overlay and reports the result
        (image, or None if cancelled/invalid) so the caller always restores."""
        if self.finished:
            return
        self.finished = True
        try:
            self.top.destroy()
        except Exception:
            pass
        self.callback(self.target_key, image)

    def on_button_press(self, event):
        self.start_x = event.x
        self.start_y = event.y
        self.rect_id = self.canvas.create_rectangle(
            self.start_x, self.start_y, self.start_x, self.start_y,
            outline="#00f5ff", width=2
        )

    def on_move_press(self, event):
        if self.start_x is None:
            return
        cur_x, cur_y = event.x, event.y
        self.canvas.coords(self.rect_id, self.start_x, self.start_y, cur_x, cur_y)

    def on_button_release(self, event):
        if self.start_x is None:
            # Click without a press we tracked — cancel cleanly.
            self._finish(None)
            return

        x1 = min(self.start_x, event.x)
        y1 = min(self.start_y, event.y)
        x2 = max(self.start_x, event.x)
        y2 = max(self.start_y, event.y)

        image = None
        if x2 - x1 > 10 and y2 - y1 > 10:
            image = self.screenshot.crop((x1, y1, x2, y2))
        self._finish(image)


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

    def _relaunch_roblox(self):
        print("[Bot] Relaunching Roblox client...")
        kill_roblox()
        if self._sleep(3.0):
            return
        launch_roblox(self.app.get_roblox_path())
        print("[Bot] Waiting 30 seconds for game launch sequence...")
        self._sleep(30.0)

    def _run_loop(self):
        reconnect_start_time = None
        reconnect_macro_played = False

        while not self._stopping():
            try:
                speed = self.app.playback_speed_var.get()
                delay = self.app.loop_delay_var.get()

                if self.state == "FARM":
                    self.app.update_status_display("BOT ACTIVE: FARMING (A)", "#00ff66")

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
                        if os.path.exists(macro_path):
                            print(f"[Bot] Playing Farm Macro A (Speed: {speed}x)...")
                            self.app.player.play(macro_path, speed_factor=speed)
                        else:
                            print(f"[Bot] Error: Farm Macro file not found at {macro_path}. Stopping Bot.")
                            self.app.after(0, self.app.stop_bot)
                            break

                    self._sleep(1.0)

                elif self.state == "PING_CHECK":
                    self.app.update_status_display("BOT ACTIVE: PING CHECKING", "#ffcc00")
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
                            print("[Bot] Warning: Disconnect template not found. Clicking screen center as fallback.")
                            screen_w, screen_h = pyautogui.size()
                            pyautogui.click(int(screen_w * 0.55), int(screen_h * 0.53))

                        self.state = "LOBBY_WAIT"
                        reconnect_start_time = time.time()
                        self._sleep(2.0)

                elif self.state == "LOBBY_WAIT":
                    self.app.update_status_display("BOT ACTIVE: WAITING FOR LOBBY", "#ff9900")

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
                        print("[Bot] Lobby loading timed out.")
                        self._relaunch_roblox()
                        reconnect_start_time = time.time()
                    else:
                        self._sleep(1.5)

                elif self.state == "RECONNECT":
                    self.app.update_status_display("BOT ACTIVE: RECONNECTING (B)", "#00f5ff")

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
                        print("[Bot] Reconnection timed out.")
                        self.app.player.stop()
                        self._relaunch_roblox()
                        self.state = "LOBBY_WAIT"
                        reconnect_start_time = time.time()
                        reconnect_macro_played = False
                    else:
                        if not self.app.player.is_playing:
                            if not reconnect_macro_played:
                                macro_path = self.app.get_macro_path("B")
                                if os.path.exists(macro_path):
                                    print(f"[Bot] Playing Reconnect Macro B (Speed: {speed}x)...")
                                    self.app.player.play(macro_path, speed_factor=speed)
                                else:
                                    print(f"[Bot] Warning: Reconnect Macro B not found at {macro_path}. Skipping.")
                                reconnect_macro_played = True
                            else:
                                print("[Bot] Reconnect Macro B completed. Moving to Map Wait verification.")
                                self.state = "MAP_WAIT"
                                reconnect_start_time = time.time()
                                continue
                        self._sleep(1.0)

                elif self.state == "MAP_WAIT":
                    self.app.update_status_display("BOT ACTIVE: WAITING FOR MAP READY", "#cc00ff")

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
                        print("[Bot] Map loading timed out.")
                        self._relaunch_roblox()
                        self.state = "LOBBY_WAIT"
                        reconnect_start_time = time.time()
                    else:
                        self._sleep(1.5)

            except Exception as e:
                print(f"[Bot] Error inside state machine loop: {e}")
                self._sleep(2.0)

        self.app.player.stop()
        self.app.update_status_display("Bot Stopped", "gray")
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

    def _run_diagnostics(self):
        while self.is_running:
            if self.app.bot.is_running or self.app.snipper_active:
                time.sleep(0.5)
                continue

            try:
                # One screen grab per cycle, matched against all templates.
                # Grabbing per template was 3x the capture cost and starved the GUI.
                screen = self.app.detector.capture_gray()
                for key in ["disconnect", "lobby", "hud"]:
                    if not self.is_running or self.app.snipper_active:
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
        
        self.title("PlayLoopV0 - Roblox Farm & Reconnect Bot")
        self.geometry("900x750")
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

        # File path states
        self.macro_a_path = os.path.abspath("macro_A.json")
        self.macro_b_path = os.path.abspath("macro_B.json")
        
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
        
        # GUI variables
        self.threshold_var = ctk.DoubleVar(value=0.8)
        self.timeout_var = ctk.IntVar(value=300) # 5 minutes default
        self.ping_delay_var = ctk.IntVar(value=5) # 5 seconds default
        self.playback_speed_var = ctk.DoubleVar(value=1.0)
        self.loop_count_var = ctk.StringVar(value="Infinite")
        self.loop_delay_var = ctk.DoubleVar(value=0.0)

        # Master abort signal shared by bot, test playback and the player.
        self.stop_event = threading.Event()
        self.player.stop_event = self.stop_event

        # Configurable hotkeys (serialized keys, same format as recorder.py)
        self.config_path = os.path.abspath("config.json")
        self.hotkey_actions = ["stop", "start_bot", "test_a", "test_b", "record_a", "record_b"]
        self.default_hotkeys = {
            "stop": "Key.esc",
            "start_bot": "Key.f1",
            "test_a": "Key.f2",
            "test_b": "Key.f3",
            "record_a": "Key.f4",
            "record_b": "Key.f5",
        }
        self.hotkeys = dict(self.default_hotkeys)
        self._load_config()

        self._create_ui()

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

    def _build_template_controls(self, parent, grid_row, key, crop_text):
        """Builds a template block: Crop (full width) + Import / Save / Clear.
        Returns the crop button so callers can keep the self.btn_crop_* ref."""
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid(row=grid_row, column=0, sticky="ew", padx=10, pady=(0, 8))
        frame.grid_columnconfigure((0, 1, 2), weight=1)
        small = ctk.CTkFont(size=10)

        btn_crop = ctk.CTkButton(frame, text=crop_text, height=22, font=small, fg_color="#1f232a", hover_color="#2b313c", command=lambda: self.open_snipper(key))
        btn_crop.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 3))
        ctk.CTkButton(frame, text="📁 Import", height=20, font=small, fg_color="#1f232a", hover_color="#2b313c", command=lambda: self.import_template(key)).grid(row=1, column=0, padx=(0, 2), sticky="ew")
        ctk.CTkButton(frame, text="💾 Save", height=20, font=small, fg_color="#1f232a", hover_color="#2b313c", command=lambda: self.export_template(key)).grid(row=1, column=1, padx=2, sticky="ew")
        ctk.CTkButton(frame, text="✕ Clear", height=20, font=small, fg_color="#3e1a1d", hover_color="#5d2629", command=lambda: self.clear_crop(key)).grid(row=1, column=2, padx=(2, 0), sticky="ew")
        return btn_crop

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

    def _create_ui(self):
        # Grid layout config
        self.grid_columnconfigure(0, weight=5)
        self.grid_columnconfigure(1, weight=4)
        self.grid_rowconfigure(1, weight=1)

        # 1. TOP HEADER BANNER
        header_frame = ctk.CTkFrame(self, height=70, corner_radius=0, border_width=1, border_color="#1f232a")
        header_frame.grid(row=0, column=0, columnspan=2, sticky="nsew", padx=10, pady=(10, 5))
        header_frame.grid_propagate(False)
        header_frame.grid_columnconfigure(0, weight=1)
        header_frame.grid_columnconfigure(1, weight=1)
        
        title_label = ctk.CTkLabel(header_frame, text="P L A Y L O O P   V 0", font=ctk.CTkFont(family="Courier", size=26, weight="bold"), text_color="#00f5ff")
        title_label.grid(row=0, column=0, sticky="w", padx=20, pady=15)
        
        # Glowing state indicator
        state_container = ctk.CTkFrame(header_frame, fg_color="transparent")
        state_container.grid(row=0, column=1, sticky="e", padx=20)
        
        self.status_canvas = ctk.CTkCanvas(state_container, width=15, height=15, bg="#1a1c23", highlightthickness=0)
        self.status_canvas.pack(side="left", padx=5)
        self.status_circle = self.status_canvas.create_oval(2, 2, 13, 13, fill="gray", outline="")
        
        self.status_label = ctk.CTkLabel(state_container, text="Ready (Idle)", font=ctk.CTkFont(size=14, weight="bold"), text_color="gray")
        self.status_label.pack(side="left", padx=5)

        # 2. LEFT COLUMN (Macros, Playback Settings, Core Run controls)
        left_column = ctk.CTkFrame(self, fg_color="transparent")
        left_column.grid(row=1, column=0, sticky="nsew", padx=(10, 5), pady=5)
        left_column.grid_columnconfigure(0, weight=1)
        left_column.grid_rowconfigure(0, weight=1)
        
        # Workspace Frame
        ws_frame = ctk.CTkFrame(left_column, border_width=1, border_color="#1f232a")
        ws_frame.grid(row=0, column=0, sticky="nsew", pady=(0, 5))
        ws_frame.grid_columnconfigure(0, weight=1)
        
        ws_title = ctk.CTkLabel(ws_frame, text="Macro Configuration & Run Mode", font=ctk.CTkFont(size=16, weight="bold"))
        ws_title.grid(row=0, column=0, sticky="w", padx=15, pady=8)
        
        # Macro A UI Component
        macro_a_card = ctk.CTkFrame(ws_frame, fg_color="#161920", border_width=1, border_color="#292e39")
        macro_a_card.grid(row=1, column=0, sticky="ew", padx=15, pady=4)
        macro_a_card.grid_columnconfigure(0, weight=1)
        macro_a_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(macro_a_card, text="Farm Macro A (Loops continuously)", font=ctk.CTkFont(size=13, weight="bold")).grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(5, 2))
        self.macro_a_lbl = ctk.CTkLabel(macro_a_card, text="File: macro_A.json (Not found)", font=ctk.CTkFont(size=11), text_color="gray")
        self.macro_a_lbl.grid(row=1, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 5))

        self.btn_rec_a = ctk.CTkButton(macro_a_card, text="⏺  Record A", fg_color="#3e1a1d", hover_color="#5d2629", border_color="#ff4a5a", border_width=1, command=lambda: self.start_recording("A"))
        self.btn_rec_a.grid(row=2, column=0, padx=(10, 5), pady=(0, 8), sticky="ew")
        self.btn_play_a = ctk.CTkButton(macro_a_card, text="▶  Test Play A", fg_color="#1b3d2b", hover_color="#27583e", border_color="#00ff66", border_width=1, command=lambda: self.test_play("A"))
        self.btn_play_a.grid(row=2, column=1, padx=(5, 10), pady=(0, 8), sticky="ew")

        # Macro B UI Component
        macro_b_card = ctk.CTkFrame(ws_frame, fg_color="#161920", border_width=1, border_color="#292e39")
        macro_b_card.grid(row=2, column=0, sticky="ew", padx=15, pady=4)
        macro_b_card.grid_columnconfigure(0, weight=1)
        macro_b_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(macro_b_card, text="Reconnect Macro B (Runs once to join map)", font=ctk.CTkFont(size=13, weight="bold")).grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(5, 2))
        self.macro_b_lbl = ctk.CTkLabel(macro_b_card, text="File: macro_B.json (Not found)", font=ctk.CTkFont(size=11), text_color="gray")
        self.macro_b_lbl.grid(row=1, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 5))

        self.btn_rec_b = ctk.CTkButton(macro_b_card, text="⏺  Record B", fg_color="#3e1a1d", hover_color="#5d2629", border_color="#ff4a5a", border_width=1, command=lambda: self.start_recording("B"))
        self.btn_rec_b.grid(row=2, column=0, padx=(10, 5), pady=(0, 8), sticky="ew")
        self.btn_play_b = ctk.CTkButton(macro_b_card, text="▶  Test Play B", fg_color="#1b3d2b", hover_color="#27583e", border_color="#00ff66", border_width=1, command=lambda: self.test_play("B"))
        self.btn_play_b.grid(row=2, column=1, padx=(5, 10), pady=(0, 8), sticky="ew")

        # Playback Settings Card
        play_card = ctk.CTkFrame(ws_frame, fg_color="#161920", border_width=1, border_color="#292e39")
        play_card.grid(row=3, column=0, sticky="ew", padx=15, pady=4)
        play_card.grid_columnconfigure(0, weight=1)
        play_card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(play_card, text="Playback & Run Mode Settings", font=ctk.CTkFont(size=13, weight="bold")).grid(row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(5, 2))

        # Loop Count Settings (editable: type a number or pick Infinite)
        ctk.CTkLabel(play_card, text="Loop Count (type number or Infinite):", font=ctk.CTkFont(size=11)).grid(row=1, column=0, sticky="w", padx=10)
        self.combo_loops = ctk.CTkComboBox(play_card, values=["Infinite", "1", "2", "3", "5", "10"], variable=self.loop_count_var, width=120)
        self.combo_loops.grid(row=1, column=1, padx=10, pady=3, sticky="e")

        # Gear: import/export both macros
        self.btn_gear = ctk.CTkButton(play_card, text="⚙  Import / Export Macros", fg_color="#1f232a", hover_color="#2b313c", border_color="#3a3f4d", border_width=1, command=self.open_settings_popup)
        self.btn_gear.grid(row=4, column=0, columnspan=2, sticky="ew", padx=10, pady=(6, 8))

        # Playback speed multiplier
        self.lbl_speed_val = ctk.CTkLabel(play_card, text=f"Playback Speed: {self.playback_speed_var.get():.1f}x", font=ctk.CTkFont(size=11))
        self.lbl_speed_val.grid(row=2, column=0, sticky="w", padx=10)
        self.slider_speed = ctk.CTkSlider(play_card, from_=0.5, to=2.0, variable=self.playback_speed_var, command=self.on_speed_change, height=15)
        self.slider_speed.grid(row=2, column=1, padx=10, pady=3, sticky="ew")

        # Delay between loops
        self.lbl_delay_val = ctk.CTkLabel(play_card, text=f"Delay between Loops: {self.loop_delay_var.get():.1f}s", font=ctk.CTkFont(size=11))
        self.lbl_delay_val.grid(row=3, column=0, sticky="w", padx=10)
        self.slider_delay = ctk.CTkSlider(play_card, from_=0.0, to=10.0, variable=self.loop_delay_var, command=self.on_delay_change, height=15)
        self.slider_delay.grid(row=3, column=1, padx=10, pady=3, sticky="ew")

        # Bot controls Frame
        controls_frame = ctk.CTkFrame(left_column, border_width=1, border_color="#1f232a")
        controls_frame.grid(row=1, column=0, sticky="ew", pady=(0, 5))
        controls_frame.grid_columnconfigure(0, weight=1)
        controls_frame.grid_columnconfigure(1, weight=1)
        
        self.btn_start_bot = ctk.CTkButton(controls_frame, text="▶  START (PLAYLOOP)", fg_color="#0d3a58", hover_color="#18567f", border_color="#00f5ff", border_width=1, height=40, font=ctk.CTkFont(size=13, weight="bold"), command=self.start_bot)
        self.btn_start_bot.grid(row=0, column=0, padx=10, pady=8, sticky="ew")

        self.btn_stop_bot = ctk.CTkButton(controls_frame, text="⏹  STOP", fg_color="#4f1e22", hover_color="#732b31", border_color="#ff4a5a", border_width=1, height=40, font=ctk.CTkFont(size=13, weight="bold"), command=self.stop_all)
        self.btn_stop_bot.grid(row=0, column=1, padx=10, pady=8, sticky="ew")

        # 3. RIGHT COLUMN (Scrollable frame for CV target templates and variables settings)
        # Using CTkScrollableFrame to fix layout cut off/overflow issue!
        right_column = ctk.CTkScrollableFrame(self, border_width=1, border_color="#1f232a", fg_color="transparent")
        right_column.grid(row=1, column=1, sticky="nsew", padx=(5, 10), pady=5)
        right_column.grid_columnconfigure(0, weight=1)
        
        settings_title = ctk.CTkLabel(right_column, text="Settings & Template Monitor", font=ctk.CTkFont(size=16, weight="bold"))
        settings_title.grid(row=0, column=0, sticky="w", padx=10, pady=(5, 10))
        
        # Template Diagnostics Progress Bars Panel
        diag_panel = ctk.CTkFrame(right_column, fg_color="#161920", border_width=1, border_color="#292e39")
        diag_panel.grid(row=1, column=0, padx=10, pady=5, sticky="ew")
        diag_panel.grid_columnconfigure(0, weight=1)
        
        # Disconnect progress UI
        ctk.CTkLabel(diag_panel, text="1. Disconnect Screen Match", font=ctk.CTkFont(size=11, weight="bold")).grid(row=0, column=0, sticky="w", padx=10, pady=(5, 0))
        bar_frame1 = ctk.CTkFrame(diag_panel, fg_color="transparent")
        bar_frame1.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 5))
        bar_frame1.grid_columnconfigure(0, weight=1)
        self.bar_disc = ctk.CTkProgressBar(bar_frame1, height=8, progress_color="#ff3344")
        self.bar_disc.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.bar_disc.set(0.0)
        self.lbl_disc_pct = ctk.CTkLabel(bar_frame1, text="0%", font=ctk.CTkFont(size=11), width=35)
        self.lbl_disc_pct.grid(row=0, column=1, sticky="e")
        self.btn_crop_disc = self._build_template_controls(diag_panel, 2, "disconnect", "Crop Disconnect Dialog")

        # Lobby progress UI
        ctk.CTkLabel(diag_panel, text="2. Lobby Loading Screen Match", font=ctk.CTkFont(size=11, weight="bold")).grid(row=3, column=0, sticky="w", padx=10, pady=(5, 0))
        bar_frame2 = ctk.CTkFrame(diag_panel, fg_color="transparent")
        bar_frame2.grid(row=4, column=0, sticky="ew", padx=10, pady=(0, 5))
        bar_frame2.grid_columnconfigure(0, weight=1)
        self.bar_lobby = ctk.CTkProgressBar(bar_frame2, height=8, progress_color="#ff9900")
        self.bar_lobby.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.bar_lobby.set(0.0)
        self.lbl_lobby_pct = ctk.CTkLabel(bar_frame2, text="0%", font=ctk.CTkFont(size=11), width=35)
        self.lbl_lobby_pct.grid(row=0, column=1, sticky="e")
        self.btn_crop_lobby = self._build_template_controls(diag_panel, 5, "lobby", "Crop Lobby Target")

        # HUD ready progress UI
        ctk.CTkLabel(diag_panel, text="3. Map HUD Ready Match", font=ctk.CTkFont(size=11, weight="bold")).grid(row=6, column=0, sticky="w", padx=10, pady=(5, 0))
        bar_frame3 = ctk.CTkFrame(diag_panel, fg_color="transparent")
        bar_frame3.grid(row=7, column=0, sticky="ew", padx=10, pady=(0, 5))
        bar_frame3.grid_columnconfigure(0, weight=1)
        self.bar_hud = ctk.CTkProgressBar(bar_frame3, height=8, progress_color="#00ff66")
        self.bar_hud.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.bar_hud.set(0.0)
        self.lbl_hud_pct = ctk.CTkLabel(bar_frame3, text="0%", font=ctk.CTkFont(size=11), width=35)
        self.lbl_hud_pct.grid(row=0, column=1, sticky="e")
        self.btn_crop_hud = self._build_template_controls(diag_panel, 8, "hud", "Crop HUD Ready Target")

        # Threshold Slider
        threshold_lbl = ctk.CTkLabel(right_column, text="Scan Match Threshold (0.5 - 1.0)", font=ctk.CTkFont(size=11, weight="bold"))
        threshold_lbl.grid(row=2, column=0, sticky="w", padx=10, pady=(10, 0))
        self.slider_thresh = ctk.CTkSlider(right_column, from_=0.5, to=1.0, variable=self.threshold_var, command=self.on_thresh_change, height=15)
        self.slider_thresh.grid(row=3, column=0, padx=10, sticky="ew")
        self.lbl_thresh_val = ctk.CTkLabel(right_column, text=f"Value: {self.threshold_var.get():.2f}", text_color="#00f5ff")
        self.lbl_thresh_val.grid(row=4, column=0, sticky="e", padx=10)

        # Timeout Slider
        timeout_lbl = ctk.CTkLabel(right_column, text="Reconnect/Recovery Timeout (Seconds)", font=ctk.CTkFont(size=11, weight="bold"))
        timeout_lbl.grid(row=5, column=0, sticky="w", padx=10, pady=(10, 0))
        self.slider_timeout = ctk.CTkSlider(right_column, from_=30, to=600, variable=self.timeout_var, command=self.on_timeout_change, height=15)
        self.slider_timeout.grid(row=6, column=0, padx=10, sticky="ew")
        self.lbl_timeout_val = ctk.CTkLabel(right_column, text=f"Value: {self.timeout_var.get()}s", text_color="#00f5ff")
        self.lbl_timeout_val.grid(row=7, column=0, sticky="e", padx=10)

        # Ping interval delay
        ping_lbl = ctk.CTkLabel(right_column, text="Ping Check Delay (Seconds)", font=ctk.CTkFont(size=11, weight="bold"))
        ping_lbl.grid(row=8, column=0, sticky="w", padx=10, pady=(10, 0))
        self.slider_ping = ctk.CTkSlider(right_column, from_=2, to=30, variable=self.ping_delay_var, command=self.on_ping_change, height=15)
        self.slider_ping.grid(row=9, column=0, padx=10, sticky="ew")
        self.lbl_ping_val = ctk.CTkLabel(right_column, text=f"Value: {self.ping_delay_var.get()}s", text_color="#00f5ff")
        self.lbl_ping_val.grid(row=10, column=0, sticky="e", padx=10)

        # Roblox path config
        roblox_lbl = ctk.CTkLabel(right_column, text="Custom Roblox Path (Optional)", font=ctk.CTkFont(size=11, weight="bold"))
        roblox_lbl.grid(row=11, column=0, sticky="w", padx=10, pady=(10, 0))
        path_frame = ctk.CTkFrame(right_column, fg_color="transparent")
        path_frame.grid(row=12, column=0, sticky="ew", padx=10, pady=2)
        path_frame.grid_columnconfigure(0, weight=1)
        
        self.entry_roblox_path = ctk.CTkEntry(path_frame, placeholder_text="Use default Windows protocol URI")
        self.entry_roblox_path.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        btn_browse = ctk.CTkButton(path_frame, text="Browse", width=60, command=self.browse_roblox_path)
        btn_browse.grid(row=0, column=1)

        # Diagnostic buttons
        diag_lbl = ctk.CTkLabel(right_column, text="Manual Diagnostics Tests", font=ctk.CTkFont(size=11, weight="bold"))
        diag_lbl.grid(row=13, column=0, sticky="w", padx=10, pady=(10, 0))
        
        diag_frame = ctk.CTkFrame(right_column, fg_color="transparent")
        diag_frame.grid(row=14, column=0, sticky="ew", padx=10, pady=5)
        diag_frame.grid_columnconfigure(0, weight=1)
        diag_frame.grid_columnconfigure(1, weight=1)
        
        self.btn_test_ping = ctk.CTkButton(diag_frame, text="Check Ping", fg_color="#1f232a", hover_color="#2b313c", command=self.run_diag_ping)
        self.btn_test_ping.grid(row=0, column=0, padx=2, sticky="ew")
        
        self.btn_test_match = ctk.CTkButton(diag_frame, text="Force Scan", fg_color="#1f232a", hover_color="#2b313c", command=self.run_diag_scan)
        self.btn_test_match.grid(row=0, column=1, padx=2, sticky="ew")

        # Hotkey configuration
        hk_lbl = ctk.CTkLabel(right_column, text="Hotkeys (click to rebind)", font=ctk.CTkFont(size=11, weight="bold"))
        hk_lbl.grid(row=15, column=0, sticky="w", padx=10, pady=(10, 0))
        hk_panel = ctk.CTkFrame(right_column, fg_color="#161920", border_width=1, border_color="#292e39")
        hk_panel.grid(row=16, column=0, padx=10, pady=5, sticky="ew")
        hk_panel.grid_columnconfigure(0, weight=1)
        hk_panel.grid_columnconfigure(1, weight=0)

        self.hotkey_btns = {}
        hk_titles = {
            "stop": "Stop (abort all)", "start_bot": "Start PlayLoop",
            "test_a": "Test Play A", "test_b": "Test Play B",
            "record_a": "Record A", "record_b": "Record B",
        }
        for i, action in enumerate(self.hotkey_actions):
            ctk.CTkLabel(hk_panel, text=hk_titles[action], font=ctk.CTkFont(size=11)).grid(row=i, column=0, sticky="w", padx=10, pady=3)
            btn = ctk.CTkButton(hk_panel, text=self._pretty_key(self.hotkeys[action]), width=90, height=24, font=ctk.CTkFont(size=11), fg_color="#1f232a", hover_color="#2b313c", command=lambda a=action: self.rebind_hotkey(a))
            btn.grid(row=i, column=1, sticky="e", padx=10, pady=3)
            self.hotkey_btns[action] = btn

        # 4. BOTTOM LOG TEXTBOX (Console feedback)
        console_frame = ctk.CTkFrame(self, border_width=1, border_color="#1f232a")
        console_frame.grid(row=2, column=0, columnspan=2, sticky="nsew", padx=10, pady=(5, 10))
        console_frame.grid_columnconfigure(0, weight=1)
        console_frame.grid_rowconfigure(1, weight=1)
        
        console_header = ctk.CTkFrame(console_frame, height=30, fg_color="transparent")
        console_header.grid(row=0, column=0, sticky="ew", padx=10, pady=2)
        console_lbl = ctk.CTkLabel(console_header, text="Live Console Output Log Feed", font=ctk.CTkFont(family="Courier", size=12, weight="bold"))
        console_lbl.pack(side="left")
        btn_clear = ctk.CTkButton(console_header, text="Clear", width=50, height=20, fg_color="#1f232a", hover_color="#2b313c", command=self.clear_logs)
        btn_clear.pack(side="right")
        
        self.console_box = ctk.CTkTextbox(console_frame, height=130, font=ctk.CTkFont(family="Courier", size=11), text_color="#00f5ff", state="disabled")
        self.console_box.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))

    def update_status_display(self, text, color):
        """Updates status text thread-safely."""
        self.after(1, lambda: self._update_status_gui(text, color))

    def _update_status_gui(self, text, color):
        self.status_label.configure(text=text, text_color=color)
        self.status_canvas.itemconfig(self.status_circle, fill=color)

    def update_live_score(self, target_key, score, is_matched):
        self.live_scores[target_key] = score
        self.live_matches[target_key] = is_matched

    def poll_gui_diagnostics(self):
        """GUI Loop: refreshes progress bars ONLY when values changed. Redundant
        reconfigure() calls force canvas redraws that tear against scrolling."""
        bars = (
            ("disconnect", self.bar_disc, self.lbl_disc_pct, "#ff3344", "#7f2229"),
            ("lobby", self.bar_lobby, self.lbl_lobby_pct, "#ff9900", "#7f4c00"),
            ("hud", self.bar_hud, self.lbl_hud_pct, "#00ff66", "#007f33"),
        )
        try:
            for key, bar, lbl, on_color, off_color in bars:
                val = self.live_scores[key]
                matched = self.live_matches[key]
                pct = int(val * 100)
                prev = self._bar_state.get(key)
                if prev == (pct, matched):
                    continue  # nothing changed — skip the redraw
                self._bar_state[key] = (pct, matched)
                bar.set(val)
                lbl.configure(text=f"{pct}%")
                bar.configure(progress_color=on_color if matched else off_color)
        except Exception:
            pass
        self.after(250, self.poll_gui_diagnostics)

    def update_macro_labels(self):
        """Checks files on disk and formats UI labels dynamically."""
        path_a = self.macro_a_path
        filename_a = os.path.basename(path_a)
        if os.path.exists(path_a):
            self.macro_a_lbl.configure(text=f"File: {filename_a} (Exists, Size: {os.path.getsize(path_a)} bytes)", text_color="#00ff66")
        else:
            self.macro_a_lbl.configure(text=f"File: {filename_a} (Not found)", text_color="gray")

        path_b = self.macro_b_path
        filename_b = os.path.basename(path_b)
        if os.path.exists(path_b):
            self.macro_b_lbl.configure(text=f"File: {filename_b} (Exists, Size: {os.path.getsize(path_b)} bytes)", text_color="#00ff66")
        else:
            self.macro_b_lbl.configure(text=f"File: {filename_b} (Not found)", text_color="gray")

        for key, btn in [("disconnect", self.btn_crop_disc), ("lobby", self.btn_crop_lobby), ("hud", self.btn_crop_hud)]:
            path = self.detector.get_template_path(key)
            if path and os.path.exists(path):
                btn.configure(text_color="#00ff66", border_color="#00ff66")
            else:
                btn.configure(text_color="gray", border_color="gray")

    def get_macro_path(self, tag):
        return self.macro_a_path if tag == "A" else self.macro_b_path

    def get_roblox_path(self):
        val = self.entry_roblox_path.get().strip()
        return val if val else None

    # Slide / combo listeners
    def on_thresh_change(self, value):
        self.lbl_thresh_val.configure(text=f"Value: {value:.2f}")
        for key in self.detector.thresholds:
            self.detector.thresholds[key] = value

    def on_timeout_change(self, value):
        self.lbl_timeout_val.configure(text=f"Value: {int(value)}s")

    def on_ping_change(self, value):
        self.lbl_ping_val.configure(text=f"Value: {int(value)}s")

    def on_speed_change(self, value):
        self.lbl_speed_val.configure(text=f"Playback Speed: {value:.1f}x")

    def on_delay_change(self, value):
        self.lbl_delay_val.configure(text=f"Delay between Loops: {value:.1f}s")

    def browse_roblox_path(self):
        path = filedialog.askopenfilename(
            title="Select Roblox Player Executable", 
            filetypes=[("Executable Files", "*.exe")]
        )
        if path:
            self.entry_roblox_path.delete(0, "end")
            self.entry_roblox_path.insert(0, path)

    def import_macro(self, tag):
        path = filedialog.askopenfilename(
            title=f"Import Macro {tag} JSON", 
            filetypes=[("JSON files", "*.json")]
        )
        if path:
            if tag == "A":
                self.macro_a_path = path
            else:
                self.macro_b_path = path
            print(f"[System] Imported Macro {tag} from: {path}")
            self.update_macro_labels()

    def export_macro(self, tag):
        source_path = self.get_macro_path(tag)
        if not os.path.exists(source_path):
            print(f"[System] Error: No recorded Macro {tag} file exists to export.")
            return
            
        dest_path = filedialog.asksaveasfilename(
            title=f"Export Macro {tag} As",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json")]
        )
        if dest_path:
            try:
                import shutil
                shutil.copy(source_path, dest_path)
                print(f"[System] Successfully exported Macro {tag} to: {dest_path}")
            except Exception as e:
                print(f"[System] Failed to export macro: {e}")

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
        self.floating_status = FloatingRecorderStatus(self, tag, self.recorder)
        
        def run_rec_delay():
            time.sleep(2.0)
            self.recorder.start()
            
            # Keep loop running until recorder gets ESC keyboard interrupt
            while self.recorder.is_recording:
                time.sleep(0.1)
                
            save_path = self.get_macro_path(tag)
            
            # Stop recorder to terminate mouse/keyboard listeners if not already stopped
            self.recorder.stop()
            events = list(self.recorder.events)
            while events and events[-1]["type"] in ("press", "release") and events[-1].get("key") == "Key.esc":
                events.pop()
                
            self.recorder.events = events
            self.recorder.save(save_path)

            # Restore UI on the main thread (tkinter is not thread-safe)
            def restore_ui():
                if self.floating_status:
                    self.floating_status.close()
                    self.floating_status = None
                self.deiconify()
                self.focus_force()
                self._set_ui_state("NORMAL")
                self.update_macro_labels()
                self.update_status_display("Ready (Idle)", "gray")
                print(f"[System] Main window restored. Recording for Macro {tag} saved.")

            self.after(0, restore_ui)
            
        t = threading.Thread(target=run_rec_delay)
        t.daemon = True
        t.start()

    def _get_loop_limit(self):
        """Parses the loop count field: a positive integer, or Infinite."""
        val = self.loop_count_var.get().strip().lower()
        if val in ("", "infinite", "inf", "∞"):
            return 999999
        try:
            n = int(val)
            return n if n > 0 else 999999
        except ValueError:
            print(f"[Player] Invalid loop count '{val}', defaulting to Infinite.")
            return 999999

    def _busy(self):
        return self.player.is_playing or self.bot.is_running or self.recorder.is_recording

    def test_play(self, tag):
        """Plays a single macro (A or B), looping per the loop count."""
        if self._busy():
            print("[Player] Busy — stop the current activity before test playing.")
            return
        path = self.get_macro_path(tag)
        if not os.path.exists(path):
            print(f"[Player] Error: Macro {tag} file missing at {path}")
            return

        print(f"[System] Test playing Macro {tag}. Focus Roblox immediately. Press Stop hotkey to abort.")
        self.stop_event.clear()
        self._set_ui_state("DISABLED")
        self.update_status_display(f"PLAYING MACRO {tag}", "#00ff66")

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

            self.update_status_display("Ready (Idle)", "gray")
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
        win.geometry("300x230")
        win.attributes("-topmost", True)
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
        for b in (self.btn_rec_a, self.btn_rec_b, self.btn_play_a, self.btn_play_b, self.btn_gear,
                  self.btn_start_bot, self.btn_crop_disc, self.btn_crop_lobby, self.btn_crop_hud):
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
            SnippingTool(self, target_key, on_done)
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
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[Config] Failed to load config: {e}")

    def _save_config(self):
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump({"hotkeys": self.hotkeys}, f, indent=2)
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
        return serialized.replace("Key.", "").upper() if serialized else "(none)"

    def rebind_hotkey(self, action):
        """Opens a modal that captures the next keypress and binds it."""
        if self.rebinding:
            return
        self.rebinding = True  # suppress normal hotkey dispatch while capturing
        win = ctk.CTkToplevel(self)
        win.title("Rebind Hotkey")
        win.geometry("260x110")
        win.attributes("-topmost", True)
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

    # Global hotkey dispatch (runs on the pynput listener thread)
    def _on_global_key(self, key):
        # Exception-safe: a raise here would silently kill the listener.
        try:
            if self.rebinding:
                return
            pressed = self._serialize_key(key)
            action = next((a for a, k in self.hotkeys.items() if k == pressed), None)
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
        if not os.path.exists(self.macro_a_path):
            print(f"[Bot] Error: Farm Macro file '{self.macro_a_path}' is missing! Cannot start.")
            return
            
        print("[Bot] Starting PlayLoop auto farm bot...")
        self._set_ui_state("DISABLED")

        self.bot.start()

    def stop_bot(self):
        self.bot.stop()
        print("[Bot] PlayLoop bot has been deactivated.")

        self._set_ui_state("NORMAL")
        self.update_status_display("Ready (Idle)", "gray")

    def clear_logs(self):
        self.console_box.configure(state="normal")
        self.console_box.delete("1.0", "end")
        self.console_box.configure(state="disabled")

    def destroy(self):
        self.diag_worker.stop()
        self.bot.stop()
        try:
            self.detector.close()
        except Exception:
            pass
        super().destroy()


if __name__ == "__main__":
    app = App()
    app.mainloop()
