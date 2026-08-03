"""Configuración persistente de PipePad (~/.config/pipepad/config.json)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, asdict, field, fields
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "pipepad"
CONFIG_FILE = CONFIG_DIR / "config.json"

# Id reservado en el portal de atajos para "detener todo" (no es un sonido).
STOP_ID = "__stop__"


@dataclass
class Config:
    sounds_dir: str = "~/Music/soundpad"
    volume: float = 1.0          # volumen hacia el micrófono virtual (0.0 - 2.0)
    monitor: bool = True         # reproducir también por los altavoces
    monitor_volume: float = 1.0  # volumen del monitoreo local
    set_default: bool = True     # poner el mic virtual como entrada por defecto
    keep_devices: bool = False   # no destruir el mic virtual al salir
    keepalive: bool = True       # flujo continuo de silencio (evita cortes en Discord/juegos)
    exclusive: bool = True       # lanzar un sonido corta el anterior
    saturation: int = 0          # 0 = normal, 1 = media, 2 = alta
    keymap: dict = field(default_factory=dict)  # nombre de sonido -> atajo ("F6", "CTRL+F1")
    stop_key: str = ""           # atajo global para detener todo (p. ej. "F12")
    auto_unmute: bool = True     # desmutear juegos que abren el mic silenciados
    yt_dlp: str = "yt-dlp"       # binario usado por `pipepad add <url>`

    @property
    def dir(self) -> Path:
        return Path(self.sounds_dir).expanduser()

    def portal_keymap(self) -> dict:
        """Atajos para el portal: sonidos + el reservado de detener todo."""
        full = dict(self.keymap)
        if self.stop_key:
            full[STOP_ID] = self.stop_key
        return full

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        if not CONFIG_FILE.exists():
            return cfg
        try:
            data = json.loads(CONFIG_FILE.read_text())
            if not isinstance(data, dict):
                raise ValueError("el contenido no es un objeto JSON")
        except (OSError, ValueError) as e:
            # Conservar el archivo dañado: un save() posterior no debe destruir
            # la configuración que el usuario escribió a mano.
            backup = CONFIG_FILE.with_name("config.json.bad")
            try:
                CONFIG_FILE.replace(backup)
                extra = f" (copia guardada en {backup})"
            except OSError:
                extra = ""
            print(f"Aviso: config.json inválido ({e}); "
                  f"se usan los valores por defecto{extra}.", file=sys.stderr)
            return cfg

        defaults = cls()
        valid_keys = {f.name for f in fields(cls)}
        for key, value in data.items():
            # Solo campos reales del dataclass: claves como "dir" o "save"
            # chocarían con la property/el método y romperían el setattr.
            if key not in valid_keys:
                continue
            default = getattr(defaults, key)
            try:
                if isinstance(default, bool):
                    if isinstance(value, bool):
                        coerced = value
                    elif isinstance(value, str) and value.lower() in ("true", "false"):
                        coerced = value.lower() == "true"
                    else:
                        raise ValueError(value)
                elif isinstance(default, int):
                    coerced = int(value)
                elif isinstance(default, float):
                    coerced = float(value)
                elif isinstance(default, str):
                    if not isinstance(value, str):
                        raise ValueError(value)
                    coerced = value
                elif isinstance(default, dict):
                    if not (isinstance(value, dict)
                            and all(isinstance(k, str) and isinstance(v, str)
                                    for k, v in value.items())):
                        raise ValueError(value)
                    coerced = value
                else:
                    coerced = value
            except (TypeError, ValueError):
                print(f"Aviso: valor inválido para '{key}' en config.json; "
                      f"se usa el valor por defecto.", file=sys.stderr)
                continue
            setattr(cfg, key, coerced)
        cfg.volume = max(0.0, min(2.0, cfg.volume))
        cfg.monitor_volume = max(0.0, min(2.0, cfg.monitor_volume))
        cfg.saturation = max(0, min(2, cfg.saturation))
        return cfg

    def save(self) -> None:
        # Escritura atómica: se guarda en cada tick del deslizador de volumen;
        # un corte a mitad de write no debe dejar un config.json truncado.
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=CONFIG_DIR, prefix=".config-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps(asdict(self), indent=2, ensure_ascii=False) + "\n")
            os.replace(tmp, CONFIG_FILE)
        finally:
            Path(tmp).unlink(missing_ok=True)
