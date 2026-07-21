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

def kill_roblox():
    """
    Forcefully terminates the RobloxPlayerBeta process.
    """
    try:
        creation_flags = 0
        if os.name == 'nt':
            creation_flags = subprocess.CREATE_NO_WINDOW
            
        res = subprocess.run(
            ["taskkill", "/f", "/im", "RobloxPlayerBeta.exe"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=creation_flags
        )
        print(f"[Utils] taskkill executed. Return code: {res.returncode}")
        return True
    except Exception as e:
        print(f"[Utils] Error killing Roblox process: {e}")
        return False

def launch_roblox(custom_path=None):
    """
    Launches Roblox. If a custom executable path is provided and exists,
    launches that path. Otherwise, tries to start via windows URI protocol.
    """
    try:
        if custom_path and os.path.exists(custom_path):
            # Launch the executable in a separate process
            subprocess.Popen([custom_path], shell=False)
            print(f"[Utils] Relaunched Roblox via path: {custom_path}")
            return True
        
        # Fallback to standard protocol registration (opens Roblox app)
        if os.name == 'nt':
            subprocess.run(
                ["cmd.exe", "/c", "start", "roblox-player:"],
                shell=True,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            print("[Utils] Relaunched Roblox via roblox-player: protocol link")
            return True
        else:
            print("[Utils] Warning: Protocol launch is only supported on Windows.")
            return False
    except Exception as e:
        print(f"[Utils] Error relaunching Roblox: {e}")
        return False
