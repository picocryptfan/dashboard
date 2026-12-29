"""Starts a program in a group of its own. The system ends Dashboard together with everything it started: at a logout, or all at once when memory
runs out. What makes a radio send must not go in the same moment: it has to see that Dashboard is gone, and end the sending."""
import os
import shutil
import subprocess
import threading

HOW = ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--slice=app.slice"]              # it becomes the program itself: same number, same pipes
AS_IS = "--expand-environment=no"               # or it fills in ${NAME} in the words of the command. Before systemd 254 it neither did that nor knew the switch
_can, _lock = None, threading.Lock()            # _can: the words to begin with, [] when it can't be done


def can():
    """Tried once. Without systemd there are no such groups, and nothing that would end them at once either."""
    global _can
    with _lock:
        if _can is None:
            _can = []
            for how in ([*HOW, AS_IS, "--"], [*HOW, "--"]) if shutil.which(HOW[0]) else ():
                try:
                    if subprocess.run([*how, "true"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5).returncode == 0:
                        _can = how
                        break
                except (OSError, subprocess.SubprocessError):
                    break
        return _can


def apart(cmd, folder=None):
    """The command that starts cmd in a group of its own. A program that isn't there is left as it is, so that starting it says so. folder: where it will run."""
    there = os.access(os.path.join(folder or ".", cmd[0]), os.X_OK) if os.sep in cmd[0] else shutil.which(cmd[0])
    return [*can(), *cmd] if there else list(cmd)
