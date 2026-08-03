"""Motor de audio: micrófono virtual PipeWire y reproducción de sonidos."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import signal as _signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .config import Config

SINK_NAME = "pipepad_sink"
MIC_NAME = "pipepad_mic"
SINK_DESC = "PipePad"
MIC_DESC = "PipePad Microphone"

# Formatos que pw-play reproduce directamente (libsndfile).
PLAYABLE = {".wav", ".mp3", ".flac", ".ogg", ".oga", ".aiff", ".aif"}
# Formatos que convertimos a wav en caché con ffmpeg.
CONVERTIBLE = {".m4a", ".aac", ".opus", ".webm", ".mp4", ".mkv", ".wma"}

# Niveles de saturación (efecto "micrófono roto"): ganancia + clipping.
SATURATION_FILTERS = {
    1: "volume=9dB,asoftclip=type=tanh:output=0.9",    # media
    2: "volume=17dB,asoftclip=type=hard:output=0.9",   # alta
}

CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "pipepad"
STATE_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "pipepad"
PREV_DEFAULT_FILE = STATE_DIR / "prev_default_source"
SETUP_LOCK_FILE = STATE_DIR / "setup.lock"
KEEPALIVE_PIDFILE = STATE_DIR / "keepalive.pid"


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

    Los nodos se crean con pw-cli (no pactl) para poder fijar propiedades
    completas: descripción con espacios, `session.suspend-timeout-seconds=0`
    y `node.pause-on-idle=false`, que evitan que WirePlumber suspenda los
    nodos entre sonido y sonido (causa de audio entrecortado en Discord y
    Steam). `object.linger=true` hace que sobrevivan al proceso creador.

    Además, un flujo "keepalive" de silencio continuo mantiene el grafo
    siempre activo, como hace Soundpad: los juegos reciben una señal
    constante en lugar de un micrófono que aparece y desaparece.
    """

    # ---- nodos ----

    def _nodes(self) -> dict[str, list[int]]:
        """IDs de los nodos PipePad, por node.name."""
        r = _run(["pw-dump"])
        found: dict[str, list[int]] = {SINK_NAME: [], MIC_NAME: []}
        try:
            objects = json.loads(r.stdout)
        except ValueError:
            return found
        for obj in objects:
            props = ((obj.get("info") or {}).get("props")) or {}
            name = props.get("node.name")
            if name in found and isinstance(obj.get("id"), int):
                found[name].append(obj["id"])
        return found

    def is_active(self) -> bool:
        nodes = self._nodes()
        return bool(nodes[SINK_NAME]) and bool(nodes[MIC_NAME])

    def _create_node(self, name: str, media_class: str, desc: str) -> None:
        props = (
            "{ factory.name=support.null-audio-sink "
            f"node.name={name} "
            f"media.class={media_class} "
            f'node.description="{desc}" '
            "object.linger=true "
            "audio.position=[FL,FR] "
            "node.pause-on-idle=false "
            "session.suspend-timeout-seconds=0 }"
        )
        r = _run(["pw-cli", "create-node", "adapter", props])
        if r.returncode != 0:
            raise AudioError(f"No pude crear el nodo {name}: {r.stderr.strip()}")

    def setup(self, set_default: bool = True, keepalive: bool = True) -> bool:
        """Garantiza que el micrófono virtual existe. Devuelve True si creó algo."""
        with _SetupLock():
            nodes = self._nodes()
            created = False
            if not nodes[SINK_NAME]:
                self._create_node(SINK_NAME, "Audio/Sink", SINK_DESC)
                created = True
            if not nodes[MIC_NAME]:
                self._create_node(MIC_NAME, "Audio/Source/Virtual", MIC_DESC)
                created = True

            self._link()
            if keepalive:
                self._start_keepalive()
            else:
                self._stop_keepalive()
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

    # ---- keepalive ----

    def _keepalive_pid(self) -> int | None:
        try:
            pid = int(KEEPALIVE_PIDFILE.read_text().strip())
        except (OSError, ValueError):
            return None
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
        except OSError:
            return None
        return pid if ("pw-cat" in cmdline and SINK_NAME in cmdline) else None

    def _start_keepalive(self) -> None:
        if self._keepalive_pid() is not None:
            return
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        # Silencio continuo hacia el sink: mantiene los nodos en RUNNING para
        # que las apps de voz reciban una señal constante. start_new_session
        # lo desacopla del proceso que lo lanzó (sobrevive al one-shot CLI).
        proc = subprocess.Popen(
            ["pw-cat", "-p", "--raw", "--format", "s16", "--rate", "48000",
             "--channels", "2", "--target", SINK_NAME, "/dev/zero"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        KEEPALIVE_PIDFILE.write_text(str(proc.pid))

    def _stop_keepalive(self) -> None:
        pid = self._keepalive_pid()
        if pid is not None:
            try:
                os.kill(pid, _signal.SIGTERM)
            except OSError:
                pass
        KEEPALIVE_PIDFILE.unlink(missing_ok=True)

    # ---- streams de captura ----

    def unmute_captures(self) -> int:
        """Desmutea streams de captura enganchados al micrófono virtual.

        PipeWire recuerda volumen y silencio por tipo de stream
        (module-stream-restore): si un juego quedó guardado como muteado
        (le ocurrió a CS2, con media.role=game), abre el micrófono con el
        volumen a 0 y "no se te oye" aunque el enrutado esté perfecto.
        Devuelve cuántos streams corrigió.
        """
        r = _run(["pw-dump"])
        try:
            objects = json.loads(r.stdout)
        except ValueError:
            return 0
        mic_ids: set[int] = set()
        links: list[tuple[int, int]] = []  # (nodo de salida, nodo de entrada)
        streams: dict[int, dict] = {}
        for obj in objects:
            if not isinstance(obj.get("id"), int):
                continue
            info = obj.get("info") or {}
            props = info.get("props") or {}
            if props.get("node.name") == MIC_NAME:
                mic_ids.add(obj["id"])
            if obj.get("type") == "PipeWire:Interface:Link":
                out_n = info.get("output-node-id")
                in_n = info.get("input-node-id")
                if isinstance(out_n, int) and isinstance(in_n, int):
                    links.append((out_n, in_n))
            if props.get("media.class") == "Stream/Input/Audio":
                streams[obj["id"]] = obj
        fixed = 0
        for sid in {i for o, i in links if o in mic_ids}:
            obj = streams.get(sid)
            if obj is None:
                continue
            info = obj.get("info") or {}
            serial = (info.get("props") or {}).get("object.serial")
            muted = silent = False
            for p in (info.get("params") or {}).get("Props") or []:
                if "mute" in p:
                    muted = bool(p.get("mute"))
                    vols = p.get("channelVolumes") or []
                    silent = bool(vols) and max(vols) < 0.001
            if serial is not None and (muted or silent):
                _run(["pactl", "set-source-output-mute", str(serial), "0"])
                _run(["pactl", "set-source-output-volume", str(serial), "100%"])
                fixed += 1
        return fixed

    # ---- teardown ----

    def _legacy_modules(self) -> list[str]:
        """Módulos pactl de versiones anteriores de PipePad (migración)."""
        out = _run(["pactl", "list", "short", "modules"]).stdout
        ids = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and (
                f"sink_name={SINK_NAME}" in parts[2] or f"sink_name={MIC_NAME}" in parts[2]
            ):
                ids.append(parts[0])
        return ids

    def teardown(self) -> int:
        """Destruye los nodos de PipePad y restaura la entrada por defecto."""
        with _SetupLock():
            self._stop_keepalive()
            # Keepalives huérfanos (pidfile perdido): mejor esfuerzo. Anclado
            # a ^pw-cat para no matar procesos que solo mencionen el patrón.
            if shutil.which("pkill"):
                _run(["pkill", "-U", str(os.getuid()), "-f",
                      f"^pw-cat .*--target {SINK_NAME}"])
            count = 0
            for mod_id in self._legacy_modules():
                _run(["pactl", "unload-module", mod_id])
                count += 1
            nodes = self._nodes()
            for ids in nodes.values():
                for node_id in ids:
                    _run(["pw-cli", "destroy", str(node_id)])
                    count += 1
            if PREV_DEFAULT_FILE.exists():
                prev = PREV_DEFAULT_FILE.read_text().strip()
                if prev:
                    _run(["pactl", "set-default-source", prev])
                PREV_DEFAULT_FILE.unlink(missing_ok=True)
            return count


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

    def play(self, path: Path, volume: float | None = None, monitor: bool | None = None,
             saturation: int | None = None) -> None:
        vol = self.cfg.volume if volume is None else volume
        vol = max(0.0, min(2.0, float(vol)))
        use_monitor = self.cfg.monitor if monitor is None else monitor
        sat = self.cfg.saturation if saturation is None else saturation
        sat = max(0, min(2, int(sat)))
        src = self._playable_path(Path(path), sat)

        procs = [self._spawn(["pw-play", "--target", SINK_NAME, "--volume", f"{vol:.2f}", str(src)])]
        if use_monitor:
            mvol = max(0.0, min(2.0, float(self.cfg.monitor_volume)))
            procs.append(self._spawn(["pw-play", "--volume", f"{mvol:.2f}", str(src)]))
        with self._lock:
            self._reap_locked()
            self._procs.extend(procs)

    def _cache_path(self, path: Path, sat: int) -> Path:
        # La clave incluye la ruta completa: dos archivos distintos con el
        # mismo stem no deben compartir entrada de caché.
        key = hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:12]
        return CACHE_DIR / f"{path.stem}-{key}-s{sat}.wav"

    def _playable_path(self, path: Path, sat: int = 0) -> Path:
        if not path.exists():
            raise AudioError(f"El archivo no existe: {path}")
        if sat == 0 and path.suffix.lower() in PLAYABLE:
            return path
        cached = self._cache_path(path, sat)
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
                cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-vn", "-ar", "48000"]
                if sat in SATURATION_FILTERS:
                    cmd += ["-af", SATURATION_FILTERS[sat]]
                cmd.append(tmp)
                r = _run(cmd)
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
                p.wait()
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
            self.mic.setup(set_default=self.cfg.set_default,
                           keepalive=self.cfg.keepalive)
        if self.cfg.auto_unmute:
            # En segundo plano: no retrasar el sonido que se va a disparar.
            threading.Thread(target=self._unmute_quiet, daemon=True).start()

    def _unmute_quiet(self) -> None:
        try:
            self.mic.unmute_captures()
        except AudioError:
            pass

    def sounds(self) -> dict[str, Path]:
        return list_sounds(self.cfg.dir)

    def play_name(self, name: str, volume: float | None = None,
                  monitor: bool | None = None, saturation: int | None = None) -> str:
        sounds = self.sounds()
        resolved = resolve(name, sounds)
        self.ensure_mic()
        if self.cfg.exclusive:
            self.player.stop_all()
        self.player.play(sounds[resolved], volume=volume, monitor=monitor,
                         saturation=saturation)
        return resolved

    def play_path(self, path: Path, volume: float | None = None,
                  monitor: bool | None = None, saturation: int | None = None) -> None:
        self.ensure_mic()
        if self.cfg.exclusive:
            self.player.stop_all()
        self.player.play(path, volume=volume, monitor=monitor, saturation=saturation)

    def stop(self) -> int:
        return self.player.stop_all()

    def shutdown(self, keep: bool | None = None) -> None:
        self.player.stop_all()
        keep_devices = self.cfg.keep_devices if keep is None else keep
        if not keep_devices:
            self.mic.teardown()
