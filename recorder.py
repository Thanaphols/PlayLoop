import time
import json
from pynput import mouse, keyboard

class MacroRecorder:
    def __init__(self):
        self.events = []
        self.start_time = None
        self.mouse_listener = None
        self.keyboard_listener = None
        self.is_recording = False
        
    def _get_elapsed_time(self):
        if self.start_time is None:
            return 0.0
        return time.perf_counter() - self.start_time

    def _on_move(self, x, y):
        if not self.is_recording:
            return
        self.events.append({
            "time": self._get_elapsed_time(),
            "type": "move",
            "x": x,
            "y": y
        })

    def _on_click(self, x, y, button, pressed):
        if not self.is_recording:
            return
        # Serialize button name (e.g. Button.left -> 'left')
        button_name = button.name
        self.events.append({
            "time": self._get_elapsed_time(),
            "type": "click",
            "x": x,
            "y": y,
            "button": button_name,
            "pressed": pressed
        })

    def _on_scroll(self, x, y, dx, dy):
        if not self.is_recording:
            return
        self.events.append({
            "time": self._get_elapsed_time(),
            "type": "scroll",
            "x": x,
            "y": y,
            "dx": dx,
            "dy": dy
        })

    def _on_press(self, key):
        if not self.is_recording:
            return
        
        # Serialize key
        try:
            key_val = key.char
        except AttributeError:
            key_val = str(key)  # E.g. 'Key.space', 'Key.shift'

        self.events.append({
            "time": self._get_elapsed_time(),
            "type": "press",
            "key": key_val
        })

    def _on_release(self, key):
        if not self.is_recording:
            return
            
        try:
            key_val = key.char
        except AttributeError:
            key_val = str(key)

        self.events.append({
            "time": self._get_elapsed_time(),
            "type": "release",
            "key": key_val
        })

    def start(self):
        """Starts recording keyboard and mouse events."""
        if self.is_recording:
            return
        
        self.events = []
        self.start_time = time.perf_counter()
        self.is_recording = True
        
        # Start mouse listener in background
        self.mouse_listener = mouse.Listener(
            on_move=self._on_move,
            on_click=self._on_click,
            on_scroll=self._on_scroll
        )
        self.mouse_listener.start()
        
        # Start keyboard listener in background
        self.keyboard_listener = keyboard.Listener(
            on_press=self._on_press,
            on_release=self._on_release
        )
        self.keyboard_listener.start()
        print("[Recorder] Recording started.")

    def stop(self, save_path=None):
        """Stops recording and returns the list of events. Optionally saves to JSON."""
        if not self.is_recording:
            return []
            
        self.is_recording = False
        
        if self.mouse_listener:
            self.mouse_listener.stop()
            self.mouse_listener = None
            
        if self.keyboard_listener:
            self.keyboard_listener.stop()
            self.keyboard_listener = None
            
        print(f"[Recorder] Recording stopped. Total events captured: {len(self.events)}")
        
        # Optionally filter out the very last event if it's the stop command itself
        # This is usually handled by the main application by discarding trailing hotkeys.
        
        if save_path:
            self.save(save_path)
            
        return self.events

    def save(self, file_path):
        """Saves recorded events to a JSON file."""
        try:
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(self.events, f, indent=2)
            print(f"[Recorder] Macro saved to {file_path}")
            return True
        except Exception as e:
            print(f"[Recorder] Failed to save macro to {file_path}: {e}")
            return False
