"""Motor de audio: micrófono virtual PipeWire y reproducción de sonidos."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .config import Config

SINK_NAME = "pipepad_sink"
MIC_NAME = "pipepad_mic"
SINK_DESC = "PipePad"
# pipewire-pulse 1.6 trunca las descripciones con espacios: usar guion.
MIC_DESC = "PipePad-Microphone"

# Formatos que pw-play reproduce directamente (libsndfile).
PLAYABLE = {".wav", ".mp3", ".flac", ".ogg", ".oga", ".aiff", ".aif"}
# Formatos que convertimos a wav en caché con ffmpeg.
CONVERTIBLE = {".m4a", ".aac", ".opus", ".webm", ".mp4", ".mkv", ".wma"}

CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "pipepad"
STATE_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "pipepad"
PREV_DEFAULT_FILE = STATE_DIR / "prev_default_source"
SETUP_LOCK_FILE = STATE_DIR / "setup.lock"


class AudioError(RuntimeError):
    """Error de audio con mensaje apto para mostrar al usuario."""


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, **kw)
    except FileNotFoundError as e:
        raise AudioError(f"No se encontró el comando '{cmd[0]}'. ¿Está instalado?") from e


class _SetupLock:
    """flock entre procesos para serializar setup/teardown del mic virtual."""

    def __enter__(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._f = open(SETUP_LOCK_FILE, "w")
        fcntl.flock(self._f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self._f, fcntl.LOCK_UN)
        self._f.close()


class VirtualMic:
    """Crea y destruye el par sink nulo + fuente virtual de PipePad.

    El audio se reproduce hacia `pipepad_sink`; su monitor está enlazado a
    `pipepad_mic` (media.class=Audio/Source/Virtual), que los juegos ven
    como un micrófono normal llamado "PipePad-Microphone".
    """

    def modules(self) -> list[str]:
        """IDs de los módulos pactl cargados por PipePad."""
        out = _run(["pactl", "list", "short", "modules"]).stdout
        ids = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and (
                f"sink_name={SINK_NAME}" in parts[2] or f"sink_name={MIC_NAME}" in parts[2]
            ):
                ids.append(parts[0])
        return ids

    def _node_exists(self, kind: str, name: str) -> bool:
        out = _run(["pactl", "list", "short", kind]).stdout
        return any(
            len(p := line.split("\t")) >= 2 and p[1] == name for line in out.splitlines()
        )

    def is_active(self) -> bool:
        return self._node_exists("sinks", SINK_NAME) and self._node_exists("sources", MIC_NAME)

    def setup(self, set_default: bool = True) -> bool:
        """Garantiza que el micrófono virtual existe. Devuelve True si creó algo."""
        with _SetupLock():
            created = False
            if not self._node_exists("sinks", SINK_NAME):
                r = _run([
                    "pactl", "load-module", "module-null-sink",
                    "media.class=Audio/Sink",
                    f"sink_name={SINK_NAME}",
                    f"sink_properties=device.description={SINK_DESC}",
                ])
                if r.returncode != 0:
                    raise AudioError(f"No pude crear el sink de PipePad: {r.stderr.strip()}")
                created = True
            if not self._node_exists("sources", MIC_NAME):
                r = _run([
                    "pactl", "load-module", "module-null-sink",
                    "media.class=Audio/Source/Virtual",
                    f"sink_name={MIC_NAME}",
                    f"sink_properties=device.description={MIC_DESC}",
                ])
                if r.returncode != 0:
                    raise AudioError(f"No pude crear el micrófono virtual: {r.stderr.strip()}")
                created = True

            self._link()
            # Solo al crear: si el mic ya existía, no pelear con el usuario
            # si cambió su entrada por defecto a mano.
            if set_default and created:
                self._make_default()
            return created

    def _link(self) -> None:
        """Enlaza sink.monitor -> mic.input, con reintentos hasta que los puertos existan."""
        pairs = [
            (f"{SINK_NAME}:monitor_FL", f"{MIC_NAME}:input_FL"),
            (f"{SINK_NAME}:monitor_FR", f"{MIC_NAME}:input_FR"),
        ]
        deadline = time.monotonic() + 5.0
        pending = list(pairs)
        while pending:
            still = []
            for out_port, in_port in pending:
                r = _run(["pw-link", out_port, in_port])
                if r.returncode == 0 or "File exists" in r.stderr:
                    continue
                still.append((out_port, in_port))
            pending = still
            if pending:
                if time.monotonic() > deadline:
                    raise AudioError(
                        "No pude enlazar el sink con el micrófono virtual "
                        f"({', '.join(p[0] for p in pending)})."
                    )
                time.sleep(0.15)

    def _make_default(self) -> None:
        current = _run(["pactl", "get-default-source"]).stdout.strip()
        if current and current != MIC_NAME:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            PREV_DEFAULT_FILE.write_text(current)
        _run(["pactl", "set-default-source", MIC_NAME])

    def teardown(self) -> int:
        """Descarga los módulos de PipePad y restaura la entrada por defecto."""
        with _SetupLock():
            ids = self.modules()
            for mod_id in ids:
                _run(["pactl", "unload-module", mod_id])
            if PREV_DEFAULT_FILE.exists():
                prev = PREV_DEFAULT_FILE.read_text().strip()
                if prev:
                    _run(["pactl", "set-default-source", prev])
                PREV_DEFAULT_FILE.unlink(missing_ok=True)
            return len(ids)


class Player:
    """Reproduce sonidos hacia el micrófono virtual (y opcionalmente en local)."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._procs: list[subprocess.Popen] = []
        self._lock = threading.Lock()
        self._convert_lock = threading.Lock()

    def _spawn(self, cmd: list[str]) -> subprocess.Popen:
        try:
            return subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except FileNotFoundError as e:
            raise AudioError(f"No se encontró el comando '{cmd[0]}'. ¿Está instalado?") from e

    def play(self, path: Path, volume: float | None = None, monitor: bool | None = None) -> None:
        vol = self.cfg.volume if volume is None else volume
        vol = max(0.0, min(2.0, float(vol)))
        use_monitor = self.cfg.monitor if monitor is None else monitor
        src = self._playable_path(Path(path))

        procs = [self._spawn(["pw-play", "--target", SINK_NAME, "--volume", f"{vol:.2f}", str(src)])]
        if use_monitor:
            mvol = max(0.0, min(2.0, float(self.cfg.monitor_volume)))
            procs.append(self._spawn(["pw-play", "--volume", f"{mvol:.2f}", str(src)]))
        with self._lock:
            self._reap_locked()
            self._procs.extend(procs)

    def _cache_path(self, path: Path) -> Path:
        # La clave incluye la ruta completa: dos archivos distintos con el
        # mismo stem no deben compartir entrada de caché.
        key = hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:12]
        return CACHE_DIR / f"{path.stem}-{key}.wav"

    def _playable_path(self, path: Path) -> Path:
        if not path.exists():
            raise AudioError(f"El archivo no existe: {path}")
        if path.suffix.lower() in PLAYABLE:
            return path
        cached = self._cache_path(path)
        with self._convert_lock:
            if cached.exists() and cached.stat().st_mtime >= path.stat().st_mtime:
                return cached
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            # Conversión atómica: ffmpeg escribe a un temporal y se publica
            # con os.replace, para que una interrupción no deje una caché
            # truncada que pasaría el chequeo de frescura para siempre.
            fd, tmp = tempfile.mkstemp(dir=CACHE_DIR, suffix=".tmp.wav")
            os.close(fd)
            try:
                r = _run([
                    "ffmpeg", "-y", "-v", "error", "-i", str(path),
                    "-vn", "-ar", "48000", tmp,
                ])
                if r.returncode != 0:
                    raise AudioError(f"ffmpeg no pudo convertir {path.name}: {r.stderr.strip()}")
                os.replace(tmp, cached)
            finally:
                Path(tmp).unlink(missing_ok=True)
        return cached

    def _reap_locked(self) -> None:
        self._procs = [p for p in self._procs if p.poll() is None]

    def playing(self) -> int:
        with self._lock:
            self._reap_locked()
            return len(self._procs)

    def stop_all(self) -> int:
        with self._lock:
            self._reap_locked()
            procs, self._procs = self._procs, []
        for p in procs:
            p.terminate()
        deadline = time.monotonic() + 1.0
        for p in procs:
            try:
                p.wait(timeout=max(0.05, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                p.kill()
        return len(procs)

    def wait(self) -> None:
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            p.wait()


def list_sounds(directory: Path) -> dict[str, Path]:
    """Mapa nombre -> ruta de los sonidos de la biblioteca."""
    sounds: dict[str, Path] = {}
    if not directory.is_dir():
        return sounds
    for f in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
        if f.is_file() and f.suffix.lower() in PLAYABLE | CONVERTIBLE:
            sounds[f.stem] = f
    return sounds


def resolve(name: str, sounds: dict[str, Path]) -> str:
    """Resuelve un nombre (exacto, sin mayúsculas, prefijo o subcadena única)."""
    if name in sounds:
        return name
    low = name.lower()
    exact = [n for n in sounds if n.lower() == low]
    if len(exact) == 1:
        return exact[0]
    prefix = [n for n in sounds if n.lower().startswith(low)]
    if len(prefix) == 1:
        return prefix[0]
    sub = [n for n in sounds if low in n.lower()]
    if len(sub) == 1:
        return sub[0]
    candidates = prefix or sub
    if candidates:
        raise AudioError(f"Nombre ambiguo '{name}': {', '.join(sorted(candidates)[:8])}")
    raise AudioError(f"No encuentro el sonido '{name}'. Prueba con 'pipepad list'.")


def _safe_stem(name: str) -> str:
    """Valida un nombre de sonido: sin separadores de ruta ni '..'."""
    if (not name or name in (".", "..") or "/" in name or "\\" in name
            or name != Path(name).name):
        raise AudioError(f"Nombre no válido: {name!r} (no puede contener '/' ni '..').")
    return name


def add_sound(src: str, name: str | None, cfg: Config) -> Path:
    """Añade un sonido a la biblioteca desde un archivo local o una URL (yt-dlp)."""
    cfg.dir.mkdir(parents=True, exist_ok=True)
    if name is not None:
        name = _safe_stem(name)

    if re.match(r"^https?://", src):
        if name is not None:
            expected = cfg.dir / f"{name}.mp3"
            if expected.exists():
                raise AudioError(f"Ya existe '{name}' en la biblioteca; "
                                 "usa otro nombre o bórralo antes.")
            # '%' es metacarácter en las plantillas -o de yt-dlp: escapar.
            tmpl_name = name.replace("%", "%%")
        else:
            tmpl_name = "%(title)s"
        template = str(cfg.dir / f"{tmpl_name}.%(ext)s")
        r = _run([
            cfg.yt_dlp, "-x", "--audio-format", "mp3", "--audio-quality", "0",
            "-S", "codec:h264", "--no-playlist", "--no-simulate",
            "--print", "after_move:filepath", "-o", template, src,
        ])
        if r.returncode != 0:
            tail = (r.stderr.strip() or r.stdout.strip()).splitlines()[-1:]
            raise AudioError(f"yt-dlp falló: {' '.join(tail)}")
        result = r.stdout.strip().splitlines()
        if not result or not Path(result[-1]).exists():
            raise AudioError("yt-dlp terminó pero no encuentro el archivo descargado.")
        return Path(result[-1])

    path = Path(src).expanduser()
    if not path.is_file():
        raise AudioError(f"El archivo no existe: {path}")
    stem = name if name is not None else _safe_stem(path.stem)
    suffix = path.suffix.lower() if path.suffix.lower() in PLAYABLE else ".mp3"
    dest = cfg.dir / f"{stem}{suffix}"
    if dest.exists():
        if path.resolve() == dest.resolve():
            raise AudioError(f"'{stem}' ya está en la biblioteca.")
        raise AudioError(f"Ya existe '{stem}' en la biblioteca; "
                         "usa otro nombre o bórralo antes.")
    try:
        if path.suffix.lower() in PLAYABLE:
            shutil.copy2(path, dest)
        else:
            r = _run([
                "ffmpeg", "-y", "-v", "error", "-i", str(path),
                "-vn", "-codec:a", "libmp3lame", "-q:a", "2", str(dest),
            ])
            if r.returncode != 0:
                raise AudioError(f"ffmpeg no pudo convertir {path.name}: {r.stderr.strip()}")
    except OSError as e:
        raise AudioError(f"No pude guardar {dest.name}: {e}") from e
    return dest


class Engine:
    """Fachada que agrupa micrófono virtual, reproductor y biblioteca."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.mic = VirtualMic()
        self.player = Player(cfg)
        self._mic_lock = threading.Lock()

    def ensure_mic(self) -> None:
        # Serializa hilos del mismo proceso (GUI + servidor); _SetupLock
        # serializa además procesos distintos (one-shot vs daemon).
        with self._mic_lock:
            self.mic.setup(set_default=self.cfg.set_default)

    def sounds(self) -> dict[str, Path]:
        return list_sounds(self.cfg.dir)

    def play_name(self, name: str, volume: float | None = None,
                  monitor: bool | None = None) -> str:
        sounds = self.sounds()
        resolved = resolve(name, sounds)
        self.ensure_mic()
        self.player.play(sounds[resolved], volume=volume, monitor=monitor)
        return resolved

    def play_path(self, path: Path, volume: float | None = None,
                  monitor: bool | None = None) -> None:
        self.ensure_mic()
        self.player.play(path, volume=volume, monitor=monitor)

    def stop(self) -> int:
        return self.player.stop_all()

    def shutdown(self, keep: bool | None = None) -> None:
        self.player.stop_all()
        keep_devices = self.cfg.keep_devices if keep is None else keep
        if not keep_devices:
            self.mic.teardown()
