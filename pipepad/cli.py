"""CLI de PipePad."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .audio import AudioError, Engine, VirtualMic, add_sound, list_sounds
from .config import Config
from .server import Daemon, DaemonError, send

TRUE_WORDS = ("1", "true", "si", "sí", "on", "yes")


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pipepad",
        description="Soundboard con micrófono virtual para Linux (PipeWire). "
                    "Sin argumentos abre la interfaz gráfica.",
    )
    p.add_argument("--version", action="version", version=f"pipepad {__version__}")
    sub = p.add_subparsers(dest="command")

    sub.add_parser("gui", help="abrir la interfaz gráfica (por defecto)")
    sub.add_parser("daemon", help="daemon sin interfaz (para usar solo la CLI)")

    play = sub.add_parser("play", help="reproducir un sonido por nombre o ruta")
    play.add_argument("name", help="nombre del sonido (admite prefijos) o ruta a un archivo")
    play.add_argument("--volume", "-v", type=float, default=None,
                      help="volumen hacia el mic virtual (0.0-2.0)")
    group = play.add_mutually_exclusive_group()
    group.add_argument("--monitor", dest="monitor", action="store_true", default=None,
                       help="escucharlo también por los altavoces")
    group.add_argument("--no-monitor", dest="monitor", action="store_false",
                       help="no reproducirlo en local")

    sub.add_parser("stop", help="detener todos los sonidos")
    sub.add_parser("list", help="listar sonidos de la biblioteca")
    sub.add_parser("status", help="estado del daemon y del micrófono virtual")
    sub.add_parser("setup", help="crear el micrófono virtual y dejarlo activo")
    sub.add_parser("teardown", help="destruir el micrófono virtual")
    sub.add_parser("quit", help="cerrar el daemon")

    add = sub.add_parser("add", help="añadir un sonido (archivo local o URL vía yt-dlp)")
    add.add_argument("source", help="ruta de archivo o URL (YouTube, TikTok, …)")
    add.add_argument("name", nargs="?", default=None, help="nombre con el que guardarlo")

    bind = sub.add_parser("bind", help="asignar un atajo global a un sonido")
    bind.add_argument("name", help='nombre del sonido, o "stop" para el atajo de detener todo')
    bind.add_argument("trigger", help="atajo, p. ej. F6 o CTRL+F1")
    unbind = sub.add_parser("unbind", help="quitar el atajo global de un sonido")
    unbind.add_argument("name", help='nombre del sonido, o "stop"')

    cfg_cmd = sub.add_parser(
        "set", help="cambiar configuración (volume, monitor, saturation, exclusive)")
    cfg_cmd.add_argument("key", choices=["volume", "monitor", "saturation", "exclusive"])
    cfg_cmd.add_argument("value")
    return p


def _cmd_play(args, cfg: Config) -> int:
    candidate = Path(args.name).expanduser()
    is_path = "/" in args.name or candidate.is_file()
    if is_path and not candidate.is_file():
        print(f"Error: el archivo no existe: {candidate}", file=sys.stderr)
        return 1

    req: dict = {"cmd": "play"}
    if is_path:
        req["path"] = str(candidate.resolve())
    else:
        req["name"] = args.name
    if args.volume is not None:
        req["volume"] = args.volume
    if args.monitor is not None:
        req["monitor"] = args.monitor

    # Timeout amplio: el primer play de un formato convertible puede
    # requerir una conversión ffmpeg larga en el daemon.
    resp = send(req, timeout=120.0)
    if resp is not None:
        if resp.get("ok"):
            print(f"▶ {resp['playing']}")
            return 0
        print(f"Error: {resp.get('error')}", file=sys.stderr)
        return 1

    # Sin daemon: modo one-shot. Deja el mic virtual activo al terminar
    # para que el juego lo siga viendo entre sonido y sonido.
    engine = Engine(cfg)
    if is_path:
        engine.play_path(candidate, volume=args.volume, monitor=args.monitor)
        print(f"▶ {candidate.name}")
    else:
        resolved = engine.play_name(args.name, volume=args.volume, monitor=args.monitor)
        print(f"▶ {resolved}")
    engine.player.wait()
    return 0


def _cmd_set(args, cfg: Config) -> int:
    value: float | int | bool
    if args.key == "volume":
        try:
            value = max(0.0, min(2.0, float(args.value)))
        except ValueError:
            print(f"Error: '{args.value}' no es un número.", file=sys.stderr)
            return 1
    elif args.key == "saturation":
        try:
            value = max(0, min(2, int(args.value)))
        except ValueError:
            print(f"Error: '{args.value}' debe ser 0, 1 o 2.", file=sys.stderr)
            return 1
    else:  # monitor, exclusive
        value = args.value.lower() in TRUE_WORDS

    resp = send({"cmd": "set", "key": args.key, "value": value})
    if resp is None:
        setattr(cfg, args.key, value)
        cfg.save()
    elif not resp.get("ok"):
        print(f"Error: {resp.get('error')}", file=sys.stderr)
        return 1
    print("OK")
    return 0


def _cmd_bind(args, cfg: Config) -> int:
    is_stop = args.name.lower() == "stop"  # palabra reservada
    req: dict = {"cmd": args.command}
    if is_stop:
        req["stop"] = True
    else:
        req["name"] = args.name
    if args.command == "bind":
        req["trigger"] = args.trigger
    resp = send(req)
    if resp is not None:
        if not resp.get("ok"):
            print(f"Error: {resp.get('error')}", file=sys.stderr)
            return 1
        if args.command == "bind":
            print(f"«{resp['bound']}» → {resp['trigger']}. Si el sistema pide "
                  "confirmación, acéptala.")
        else:
            print(f"Atajo de «{resp['unbound']}» borrado.")
        return 0

    # Sin daemon: guardar en la config; el portal lo registrará cuando
    # arranquen la GUI o el daemon.
    from .audio import list_sounds, resolve
    if args.command == "bind":
        if is_stop:
            cfg.stop_key = args.trigger
            shown = "detener"
        else:
            shown = resolve(args.name, list_sounds(cfg.dir))
            cfg.keymap[shown] = args.trigger
        cfg.save()
        print(f"«{shown}» → {args.trigger} (se activará al abrir PipePad).")
    else:
        if is_stop:
            removed = cfg.stop_key or None
            cfg.stop_key = ""
        else:
            removed = cfg.keymap.pop(args.name, None)
            if removed is None:
                # Igual que con daemon: admitir prefijos ("aya" → "ayayayay").
                try:
                    resolved = resolve(args.name, list_sounds(cfg.dir))
                    removed = cfg.keymap.pop(resolved, None)
                except AudioError:
                    removed = None
        cfg.save()
        print("Atajo borrado." if removed else "No había ese atajo.")
    return 0


def _cmd_simple(command: str, cfg: Config) -> int:
    if command == "stop":
        resp = send({"cmd": "stop"})
        if resp is not None and resp.get("ok"):
            print(f"⏹ Detenidos {resp['stopped']} sonido(s).")
        else:
            print("No hay daemon activo (nada que detener).")
        return 0

    if command == "list":
        resp = send({"cmd": "list"})
        names = resp["sounds"] if resp and resp.get("ok") else sorted(list_sounds(cfg.dir))
        if not names:
            print(f"Biblioteca vacía ({cfg.dir}). Añade sonidos con 'pipepad add'.")
            return 0
        for n in names:
            print(n)
        return 0

    if command == "status":
        resp = send({"cmd": "status"})
        mic = VirtualMic()
        print(f"Daemon:            {'activo' if resp else 'no'}")
        print(f"Micrófono virtual: {'activo' if mic.is_active() else 'no'}")
        if resp and resp.get("ok"):
            print(f"Sonando ahora:     {resp['playing']}")
            print(f"Biblioteca:        {resp['sounds_dir']}")
            print(f"Volumen:           {float(resp['volume']):.2f}  |  Monitor: "
                  f"{'sí' if resp['monitor'] else 'no'}")
            print(f"Saturación:        {resp.get('saturation', 0)}  |  Exclusivo: "
                  f"{'sí' if resp.get('exclusive', True) else 'no'}")
            keymap = resp.get("keymap") or {}
            if keymap:
                print("Atajos:            "
                      + ", ".join(f"{k}={v}" for k, v in sorted(keymap.items())))
            if resp.get("stop_key"):
                print(f"Tecla de detener:  {resp['stop_key']}")
        else:
            print(f"Biblioteca:        {cfg.dir} ({len(list_sounds(cfg.dir))} sonidos)")
        return 0

    if command == "setup":
        VirtualMic().setup(set_default=cfg.set_default, keepalive=cfg.keepalive)
        print("Micrófono virtual «PipePad Microphone» activo. "
              "Selecciónalo en tu juego o déjalo como entrada por defecto.")
        return 0

    if command == "teardown":
        n = VirtualMic().teardown()
        print(f"Descargados {n} módulo(s)." if n else "No había nada que limpiar.")
        return 0

    if command == "quit":
        resp = send({"cmd": "quit"})
        print("Daemon cerrado." if resp else "No hay daemon activo.")
        return 0

    raise AssertionError(command)


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    cfg = Config.load()
    try:
        if args.command in (None, "gui"):
            from .gui import run  # importa GTK solo cuando hace falta
            return run(cfg)
        if args.command == "daemon":
            Daemon(Engine(cfg)).run_forever()
            return 0
        if args.command == "play":
            return _cmd_play(args, cfg)
        if args.command == "add":
            dest = add_sound(args.source, args.name, cfg)
            print(f"Añadido: {dest.stem}  ({dest})")
            return 0
        if args.command == "set":
            return _cmd_set(args, cfg)
        if args.command in ("bind", "unbind"):
            return _cmd_bind(args, cfg)
        return _cmd_simple(args.command, cfg)
    except (AudioError, DaemonError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
