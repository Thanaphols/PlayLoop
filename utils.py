import os
import subprocess

def check_internet(host="8.8.8.8", timeout_ms=1000):
    """
    Pings a host (default Google DNS 8.8.8.8) to check for internet connectivity.
    Returns True if connection is active, False otherwise.
    Uses CREATE_NO_WINDOW to run silently without popping up cmd windows.
    """
    try:
        # On Windows, -n 1 is 1 packet, -w is timeout in milliseconds
        creation_flags = 0
        if os.name == 'nt':
            creation_flags = subprocess.CREATE_NO_WINDOW
            
        res = subprocess.run(
            ["ping", "-n", "1", "-w", str(timeout_ms), host],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=creation_flags
        )
        return res.returncode == 0
    except Exception as e:
        print(f"[Utils] Error during ping check: {e}")
        return False

