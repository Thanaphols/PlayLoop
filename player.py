import time
import json
import threading
from pynput import mouse, keyboard

def get_pynput_key(key_str):
    """Converts a key string representation back to pynput Key or character."""
    if key_str.startswith("Key."):
        key_name = key_str.split(".")[1]
        try:
            return getattr(keyboard.Key, key_name)
        except AttributeError:
            print(f"[Player] Warning: Unknown special key {key_str}")
            return None
    # Strip quotes if necessary (e.g. "'a'" -> "a")
    if len(key_str) == 3 and key_str.startswith("'") and key_str.endswith("'"):
        return key_str[1]
    return key_str

def get_pynput_button(button_str):
    """Converts button string to pynput Button object."""
    try:
        return getattr(mouse.Button, button_str)
    except AttributeError:
        print(f"[Player] Warning: Unknown mouse button {button_str}. Defaulting to left.")
        return mouse.Button.left

class MacroPlayer:
    def __init__(self):
        self.mouse_controller = mouse.Controller()
        self.keyboard_controller = keyboard.Controller()
        self.is_playing = False
        self.abort_flag = threading.Event()
        # App-level master stop signal (injected by App). Observed but never
        # cleared here, so a stop that arrives between plays is not lost.
        self.stop_event = None
        self.playback_thread = None

    def _aborted(self):
        return self.abort_flag.is_set() or (self.stop_event is not None and self.stop_event.is_set())

    def _sleep_check_abort(self, duration):
        """Sleeps in small chunks to remain responsive to the abort flag."""
        step = 0.02
        start_sleep = time.perf_counter()
        while time.perf_counter() - start_sleep < duration:
            if self._aborted():
                return True
            time.sleep(min(step, duration - (time.perf_counter() - start_sleep)))
        return self._aborted()

    def _playback_loop(self, events, speed_factor=1.0):
        print(f"[Player] Playback thread started. Executing {len(events)} events (Speed: {speed_factor:.1f}x).")
        start_time = time.perf_counter()

        try:
            for event in events:
                if self._aborted():
                    break
                
                # Scale target timestamp by speed factor
                target_elapsed = event["time"] / speed_factor
                current_elapsed = time.perf_counter() - start_time
                wait_time = target_elapsed - current_elapsed
                
                if wait_time > 0:
                    if self._sleep_check_abort(wait_time):
                        break

                # Execute action
                event_type = event["type"]
                
                if event_type == "move":
                    self.mouse_controller.position = (event["x"], event["y"])
                    
                elif event_type == "click":
                    btn = get_pynput_button(event["button"])
                    # Move to click coordinate first
                    self.mouse_controller.position = (event["x"], event["y"])
                    if event["pressed"]:
                        self.mouse_controller.press(btn)
                    else:
                        self.mouse_controller.release(btn)
                        
                elif event_type == "scroll":
                    # Move to position
                    self.mouse_controller.position = (event["x"], event["y"])
                    # dx, dy
                    self.mouse_controller.scroll(event["dx"], event["dy"])
                    
                elif event_type == "press":
                    key = get_pynput_key(event["key"])
                    if key is not None:
                        try:
                            self.keyboard_controller.press(key)
                        except Exception as e:
                            print(f"[Player] Error pressing key {key}: {e}")
                            
                elif event_type == "release":
                    key = get_pynput_key(event["key"])
                    if key is not None:
                        try:
                            self.keyboard_controller.release(key)
                        except Exception as e:
                            print(f"[Player] Error releasing key {key}: {e}")
                            
        except Exception as e:
            print(f"[Player] Exception occurred during playback: {e}")
        finally:
            self.is_playing = False
            print("[Player] Playback finished.")

    def play(self, file_path, speed_factor=1.0, blocking=False):
        """Loads and plays back a macro JSON file with configurable speed."""
        if self.is_playing:
            print("[Player] Warning: Playback already in progress.")
            return False

        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                events = json.load(f)
        except Exception as e:
            print(f"[Player] Failed to load macro from {file_path}: {e}")
            return False

        if not events:
            print(f"[Player] Warning: No events found in {file_path}")
            return False

        self.is_playing = True
        self.abort_flag.clear()
        
        self.playback_thread = threading.Thread(target=self._playback_loop, args=(events, speed_factor))
        self.playback_thread.daemon = True
        self.playback_thread.start()
        
        if blocking:
            self.playback_thread.join()
            
        return True

    def request_stop(self):
        """Non-blocking abort signal. Safe to call from a listener thread."""
        self.abort_flag.set()

    def stop(self):
        """Signals playback to abort and waits for the thread. Call from a
        worker/main thread only — never from the global hotkey callback."""
        self.abort_flag.set()
        if self.playback_thread:
            self.playback_thread.join(timeout=2.0)
            self.playback_thread = None
        self.is_playing = False
