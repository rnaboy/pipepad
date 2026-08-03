"""Daemon de PipePad: socket Unix con protocolo JSON por líneas.

Permite controlar el soundboard desde la CLI (`pipepad play xd`) mientras
la GUI o el daemon están abiertos — ideal para atajos de teclado globales.
"""

from __future__ import annotations

import json
import os
import socket
import socketserver
import threading
from pathlib import Path

from .audio import AudioError, Engine
from .config import Config

SOCK_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "pipepad"
SOCK_PATH = SOCK_DIR / "pipepad.sock"


class DaemonError(RuntimeError):
    pass


def _prepare_socket_path() -> None:
    """Limpia un socket huérfano; falla si hay otro daemon vivo."""
    SOCK_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(SOCK_DIR, 0o700)
    if not SOCK_PATH.exists():
        return
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(1.0)
    try:
        probe.connect(str(SOCK_PATH))
    except OSError:
        SOCK_PATH.unlink(missing_ok=True)
    else:
        raise DaemonError("Ya hay un daemon de PipePad ejecutándose.")
    finally:
        probe.close()


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        daemon: Daemon = self.server.daemon  # type: ignore[attr-defined]
        line = self.rfile.readline(65536)
        if not line:
            return
        try:
            req = json.loads(line)
            resp = daemon.dispatch(req)
        except AudioError as e:
            resp = {"ok": False, "error": str(e)}
        except Exception as e:  # noqa: BLE001 — el daemon nunca debe morir por un comando
            resp = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        try:
            self.wfile.write(json.dumps(resp, ensure_ascii=False).encode() + b"\n")
        except OSError:
            pass  # el cliente cortó la conexión; no es fatal


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = False


class Daemon:
    """Sirve el protocolo de control sobre un Engine compartido."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None
        self._done = threading.Event()
        self._stop_lock = threading.Lock()

    # ---- protocolo ----

    def dispatch(self, req: dict) -> dict:
        cmd = req.get("cmd")
        if cmd == "play":
            if req.get("path"):
                path = Path(req["path"])
                self.engine.play_path(
                    path, volume=req.get("volume"), monitor=req.get("monitor")
                )
                return {"ok": True, "playing": path.name}
            resolved = self.engine.play_name(
                req.get("name", ""), volume=req.get("volume"), monitor=req.get("monitor")
            )
            return {"ok": True, "playing": resolved}
        if cmd == "stop":
            return {"ok": True, "stopped": self.engine.stop()}
        if cmd == "list":
            return {"ok": True, "sounds": sorted(self.engine.sounds())}
        if cmd == "status":
            return {
                "ok": True,
                "mic_active": self.engine.mic.is_active(),
                "playing": self.engine.player.playing(),
                "sounds_dir": str(self.engine.cfg.dir),
                "volume": self.engine.cfg.volume,
                "monitor": self.engine.cfg.monitor,
            }
        if cmd == "set":
            key, value = req.get("key"), req.get("value")
            if key == "volume":
                self.engine.cfg.volume = max(0.0, min(2.0, float(value)))
            elif key == "monitor":
                self.engine.cfg.monitor = bool(value)
            else:
                return {"ok": False, "error": f"Clave desconocida: {key}"}
            self.engine.cfg.save()
            return {"ok": True}
        if cmd == "quit":
            threading.Thread(target=self.stop, daemon=True).start()
            return {"ok": True, "bye": True}
        return {"ok": False, "error": f"Comando desconocido: {cmd}"}

    # ---- ciclo de vida ----

    def start(self) -> None:
        """Crea el socket y arranca el hilo servidor (no bloquea)."""
        _prepare_socket_path()
        self._server = _Server(str(SOCK_PATH), _Handler)
        self._server.daemon = self  # type: ignore[attr-defined]
        os.chmod(SOCK_PATH, 0o600)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="pipepad-server", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        # Intercambio atómico: stop() puede llegar a la vez desde el hilo de
        # dispatch('quit'), una señal y el finally de la GUI.
        with self._stop_lock:
            server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()
            SOCK_PATH.unlink(missing_ok=True)
        self._done.set()

    def run_forever(self) -> None:
        """Modo daemon en primer plano (pipepad daemon)."""
        import signal

        self.engine.ensure_mic()
        self.start()

        def _sig(_signum, _frame):
            self._done.set()

        signal.signal(signal.SIGINT, _sig)
        signal.signal(signal.SIGTERM, _sig)
        print(f"PipePad daemon listo — socket: {SOCK_PATH}")
        print("Micrófono virtual activo: «PipePad-Microphone»")
        try:
            self._done.wait()
        finally:
            try:
                self.stop()
            finally:
                self.engine.shutdown()


def send(req: dict, timeout: float = 10.0) -> dict | None:
    """Envía un comando al daemon.

    Devuelve None solo si NO hay daemon (imposible conectar). Si el daemon
    existe pero falla la comunicación (timeout, respuesta inválida), lanza
    DaemonError: el llamante no debe caer al modo one-shot en ese caso, o
    el mismo sonido se dispararía dos veces.
    """
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout)
    try:
        try:
            client.connect(str(SOCK_PATH))
        except OSError:
            return None
        try:
            client.sendall(json.dumps(req, ensure_ascii=False).encode() + b"\n")
            data = b""
            while not data.endswith(b"\n"):
                chunk = client.recv(65536)
                if not chunk:
                    break
                data += chunk
            if not data.strip():
                raise DaemonError("El daemon cerró la conexión sin responder.")
            return json.loads(data)
        except OSError as e:
            raise DaemonError(
                f"El daemon no respondió ({e}). Prueba 'pipepad status' "
                "o reinícialo con 'pipepad quit' + 'pipepad daemon'."
            ) from e
        except ValueError as e:
            raise DaemonError(f"Respuesta inválida del daemon: {e}") from e
    finally:
        client.close()
