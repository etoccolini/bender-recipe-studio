"""Opt-in, private Unix-socket browser display for a single web transfer.

Linux only. No TCP listener, no recording and no desktop of the workspace user.
The HTTP gateway must authorize each noVNC asset and WebSocket upgrade.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import signal
import stat
import subprocess
import tempfile
import time

from .upload import UploadError


BROWSER_PATH = "/browser/vnc.html#autoconnect=1&resize=scale&path=websockify&reconnect=0&shared=0"
REQUIRED_COMMANDS = ("Xtigervnc", "xauth", "xdpyinfo", "websockify")


def check_gateway(directory):
    if os.name != "posix" or os.geteuid() == 0:
        raise UploadError("Invio web: serve un utente Linux dedicato non root.")
    if not directory.is_absolute() or directory.resolve() != directory:
        raise UploadError("Directory gateway non assoluta o con link simbolici.")
    info = directory.stat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_gid != os.getegid() or stat.S_IMODE(info.st_mode) != 0o750):
        raise UploadError("Directory gateway: proprietario e gruppo dedicati, permessi 0750.")
    if not all(shutil.which(command) for command in REQUIRED_COMMANDS):
        raise UploadError("Dipendenze server del browser privato assenti.")


def start_process(argv, env=None):
    return subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)


def stop_process(process):
    if process is None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=3)


def wait_socket(process, path):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        if path.is_socket():
            return
        time.sleep(0.1)
    raise UploadError("Avvio del browser privato non riuscito; nessun invio eseguito.")


@contextmanager
def remote_display(directory):
    # Import Linux-only functionality lazily: Windows desktop remains supported.
    import fcntl

    check_gateway(directory)
    gateway = directory / "bridge.sock"
    lock_path = directory / "gateway.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UploadError("Un browser privato è già attivo.") from None
        if gateway.exists() or gateway.is_symlink():
            raise UploadError("Socket gateway già presente; verificare il servizio prima di riprovare.")
        with tempfile.TemporaryDirectory(prefix="session-", dir=directory) as tmp:
            private = Path(tmp)
            auth = private / "Xauthority"
            auth.touch(mode=0o600)
            rfb = private / "rfb.sock"
            display = ":97"
            env = dict(os.environ, DISPLAY=display, XAUTHORITY=str(auth))
            desktop = proxy = None
            try:
                # The cookie is passed on stdin, not on the command line.
                subprocess.run(["xauth", "-f", str(auth)], input=(
                    f"add {display} MIT-MAGIC-COOKIE-1 {secrets.token_hex(16)}\n"
                ).encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    check=True, timeout=5)
                desktop = start_process([
                    "Xtigervnc", display, "-geometry", "1024x768", "-depth", "24",
                    "-auth", str(auth), "-nolisten", "tcp", "-rfbport", "-1",
                    "-rfbunixpath", str(rfb), "-rfbunixmode", "0600",
                    "-SecurityTypes", "None", "-AcceptCutText=0", "-SendCutText=0",
                    "-AlwaysShared=0", "-DisconnectClients=0", "-desktop", "Bender",
                ], env)
                wait_socket(desktop, rfb)
                if stat.S_IMODE(rfb.stat().st_mode) != 0o600:
                    raise UploadError("Permessi del socket RFB non sicuri.")
                subprocess.run(["xdpyinfo", "-display", display], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               check=True, timeout=5)
                proxy = start_process([
                    "websockify", "--unix-listen", str(gateway),
                    "--unix-listen-mode", "0660", "--unix-target", str(rfb),
                ])
                wait_socket(proxy, gateway)
                info = gateway.stat()
                if stat.S_IMODE(info.st_mode) != 0o660 or info.st_gid != os.getegid():
                    raise UploadError("Permessi del socket WebSocket non sicuri.")

                def disconnect():
                    nonlocal proxy
                    if proxy is not None:
                        stop_process(proxy)
                        proxy = None
                        if gateway.is_socket():
                            gateway.unlink()

                yield env, disconnect
            except (subprocess.SubprocessError, OSError):
                raise UploadError("Errore di avvio o arresto del browser privato.") from None
            finally:
                try:
                    stop_process(proxy)
                finally:
                    try:
                        stop_process(desktop)
                    finally:
                        if gateway.is_socket():
                            gateway.unlink()
