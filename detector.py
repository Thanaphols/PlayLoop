import os
import sys
import cv2
import numpy as np
import mss

def get_resource_path(relative_path):
    """ Get absolute path to resource, works for dev and for PyInstaller """
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)

class TemplateDetector:
    def __init__(self, thresholds=None):
        self.thresholds = thresholds or {
            "disconnect": 0.8,
            "lobby": 0.8,
            "hud": 0.8
        }
        
        self.filenames = {
            "disconnect": "roblox_disconnect.png",
            "lobby": "roblox_lobby.png",
            "hud": "game_hud_ready.png"
        }
        
        self.cache = {}
        self.reload_all()
        # Initialize mss instance (thread-safe on Windows)
        self.sct = mss.mss()

    def get_template_path(self, target_key):
        if target_key in self.filenames:
            return get_resource_path(self.filenames[target_key])
        return None

    def _load_single_template(self, target_key):
        path = self.get_template_path(target_key)
        if not path or not os.path.exists(path):
            return False
            
        try:
            img_gray = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
            if img_gray is not None:
                self.cache[target_key] = img_gray
                return True
        except Exception as e:
            print(f"[Detector] Failed to load {target_key} template: {e}")
            
        return False

    def reload_template(self, target_key):
        """Forces a reload of a specific template."""
        if target_key in self.cache:
            del self.cache[target_key]
        return self._load_single_template(target_key)

    def reload_all(self):
        """Attempts to load all defined templates into cache."""
        for key in self.filenames:
            self._load_single_template(key)

    def capture_gray(self):
        """Grabs the primary monitor once as a grayscale frame, or None on error.
        Reuse one frame across several match() calls instead of re-grabbing per
        template — screen capture is the expensive part."""
        try:
            monitor = self.sct.monitors[1]
            screenshot = self.sct.grab(monitor)
            screen_np = np.array(screenshot)
            return cv2.cvtColor(screen_np, cv2.COLOR_BGRA2GRAY)
        except Exception as e:
            print(f"[Detector] Screen capture failed: {e}")
            return None

    def match(self, target_key, screen_gray):
        """Matches one template against an already-captured grayscale frame."""
        if screen_gray is None:
            return False, 0.0, (0, 0), 0, 0

        if target_key not in self.cache:
            if not self._load_single_template(target_key):
                return False, 0.0, (0, 0), 0, 0

        template = self.cache[target_key]
        h, w = template.shape[:2]
        threshold = self.thresholds.get(target_key, 0.8)

        # matchTemplate requires the template to fit inside the frame
        if h > screen_gray.shape[0] or w > screen_gray.shape[1]:
            return False, 0.0, (0, 0), w, h

        try:
            res = cv2.matchTemplate(screen_gray, template, cv2.TM_CCOEFF_NORMED)
            min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(res)
            max_val = max(0.0, min(1.0, float(max_val)))
            return max_val >= threshold, max_val, max_loc, w, h
        except Exception as e:
            print(f"[Detector] Error matching template '{target_key}': {e}")
            return False, 0.0, (0, 0), 0, 0

    def detect(self, target_key):
        """Captures the screen and matches against the specified template key."""
        return self.match(target_key, self.capture_gray())

    def close(self):
        try:
            self.sct.close()
        except Exception:
            pass
