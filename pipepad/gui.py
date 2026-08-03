"""Interfaz GTK4 de PipePad."""

from __future__ import annotations

import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import hotkeys  # noqa: E402
from .audio import AudioError, Engine, add_sound  # noqa: E402
from .config import Config, STOP_ID  # noqa: E402
from .server import Daemon, DaemonError, send  # noqa: E402

CSS = b"""
.sound-row { padding: 4px 8px; }
.sound-name { font-size: 15px; font-weight: 600; }
.key-button { font-family: monospace; font-size: 12px; min-width: 90px; }
.status-label { font-size: 13px; opacity: 0.75; padding: 6px; }
"""

SATURATION_LABELS = {0: "Sat: No", 1: "Sat: Media", 2: "Sat: Alta"}

# keyvals que son solo modificadores: no asignables por sí mismos
_MODIFIER_KEYVALS = {
    Gdk.KEY_Shift_L, Gdk.KEY_Shift_R, Gdk.KEY_Control_L, Gdk.KEY_Control_R,
    Gdk.KEY_Alt_L, Gdk.KEY_Alt_R, Gdk.KEY_Super_L, Gdk.KEY_Super_R,
    Gdk.KEY_Meta_L, Gdk.KEY_Meta_R, Gdk.KEY_ISO_Level3_Shift, Gdk.KEY_Caps_Lock,
}


def _trigger_from_event(keyval: int, state: Gdk.ModifierType) -> str | None:
    """Convierte una pulsación GTK al formato de atajos del portal XDG."""
    if keyval in _MODIFIER_KEYVALS:
        return None
    mods = []
    if state & Gdk.ModifierType.CONTROL_MASK:
        mods.append("CTRL")
    if state & Gdk.ModifierType.ALT_MASK:
        mods.append("ALT")
    if state & Gdk.ModifierType.SHIFT_MASK:
        mods.append("SHIFT")
    if state & Gdk.ModifierType.SUPER_MASK:
        mods.append("LOGO")
    name = Gdk.keyval_name(Gdk.keyval_to_lower(keyval))
    if not name:
        return None
    return "+".join(mods + [name])


class PipePadWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, engine: Engine,
                 daemon: Daemon | None):
        super().__init__(application=app, title="PipePad")
        self.engine = engine
        self.daemon = daemon  # None => otro proceso posee socket y portal
        self._capture_name: str | None = None
        self._capture_button: Gtk.Button | None = None
        self.set_default_size(620, 560)

        header = Gtk.HeaderBar()
        self.set_titlebar(header)

        stop_btn = Gtk.Button(icon_name="media-playback-stop-symbolic",
                              tooltip_text="Detener todo (Esc)")
        stop_btn.connect("clicked", self.on_stop)
        header.pack_start(stop_btn)

        self.stop_key_btn = Gtk.Button(
            label=self.engine.cfg.stop_key or "＋ tecla",
            tooltip_text="Tecla global para detener todo (Retroceso borra)")
        self.stop_key_btn.add_css_class("key-button")
        self.stop_key_btn.connect("clicked", self.on_assign_key, STOP_ID)
        header.pack_start(self.stop_key_btn)

        add_btn = Gtk.Button(icon_name="list-add-symbolic",
                             tooltip_text="Añadir sonido desde un archivo")
        add_btn.connect("clicked", self.on_add)
        header.pack_start(add_btn)

        reload_btn = Gtk.Button(icon_name="view-refresh-symbolic",
                                tooltip_text="Recargar biblioteca")
        reload_btn.connect("clicked", lambda *_: self.populate())
        header.pack_start(reload_btn)

        self.sat_btn = Gtk.Button(label=SATURATION_LABELS[self.engine.cfg.saturation],
                                  tooltip_text="Saturación del audio (3 niveles)")
        self.sat_btn.connect("clicked", self.on_saturation)
        header.pack_end(self.sat_btn)

        self.monitor_btn = Gtk.ToggleButton(label="Escucharme",
                                            active=self.engine.cfg.monitor,
                                            tooltip_text="Reproducir también por tus altavoces")
        self.monitor_btn.connect("toggled", self.on_monitor_toggled)
        header.pack_end(self.monitor_btn)

        vol_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        vol_box.append(Gtk.Image.new_from_icon_name("audio-volume-high-symbolic"))
        self.volume = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 5)
        self.volume.set_size_request(120, -1)
        self.volume.set_value(self.engine.cfg.volume * 100)
        self.volume.set_tooltip_text("Volumen hacia el micrófono virtual")
        self.volume.connect("value-changed", self.on_volume_changed)
        vol_box.append(self.volume)
        header.pack_end(vol_box)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                      margin_top=10, margin_bottom=6, margin_start=10, margin_end=10)
        self.set_child(box)

        self.search = Gtk.SearchEntry(placeholder_text="Buscar sonido…")
        self.search.connect("search-changed", lambda *_: self.listbox.invalidate_filter())
        box.append(self.search)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        box.append(scroll)
        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.listbox.add_css_class("boxed-list")
        self.listbox.set_filter_func(self._filter)
        self.listbox.connect("row-activated", self.on_row_activated)
        scroll.set_child(self.listbox)

        self.status = Gtk.Label(label="", xalign=0.0)
        self.status.add_css_class("status-label")
        box.append(self.status)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)

        self.populate()
        self._init_mic()

    # ---- helpers ----

    def _bg(self, work: Callable[[], str], on_done: Callable[[], None] | None = None) -> None:
        """Ejecuta trabajo con subprocesos (pactl/ffmpeg/pw-play) fuera del
        hilo GTK y publica el resultado en la etiqueta de estado."""
        def runner() -> None:
            try:
                msg = work()
            except (AudioError, DaemonError) as e:
                msg = f"⚠ {e}"
            def finish() -> bool:
                self.set_status(msg)
                if on_done is not None:
                    on_done()
                return False
            GLib.idle_add(finish)
        threading.Thread(target=runner, daemon=True).start()

    def _init_mic(self) -> None:
        def work() -> str:
            self.engine.ensure_mic()
            return ("Micrófono virtual «PipePad Microphone» activo. "
                    "Asigna teclas con el botón de cada sonido.")
        self._bg(work)

    def set_status(self, text: str) -> None:
        self.status.set_text(text)

    def _filter(self, row: Gtk.ListBoxRow) -> bool:
        query = self.search.get_text().strip().lower()
        if not query:
            return True
        return query in getattr(row, "sound_name", "").lower()

    def populate(self) -> None:
        while (row := self.listbox.get_first_child()) is not None:
            self.listbox.remove(row)
        sounds = self.engine.sounds()
        keymap = self.engine.cfg.keymap
        for name in sounds:
            row = Gtk.ListBoxRow()
            row.sound_name = name
            row.add_css_class("sound-row")
            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10,
                           margin_top=4, margin_bottom=4, margin_start=6, margin_end=6)
            hbox.append(Gtk.Image.new_from_icon_name("media-playback-start-symbolic"))
            label = Gtk.Label(label=name, xalign=0.0, hexpand=True)
            label.add_css_class("sound-name")
            hbox.append(label)
            key_btn = Gtk.Button(label=keymap.get(name, "＋ tecla"),
                                 tooltip_text="Asignar tecla global (Retroceso borra)")
            key_btn.add_css_class("key-button")
            key_btn.connect("clicked", self.on_assign_key, name)
            hbox.append(key_btn)
            row.set_child(hbox)
            self.listbox.append(row)
        if not sounds:
            self.set_status(f"No hay sonidos en {self.engine.cfg.dir}. "
                            "Usa el botón + o `pipepad add`.")

    # ---- reproducción ----

    def on_row_activated(self, _list, row: Gtk.ListBoxRow) -> None:
        self._play(row.sound_name)

    def _play(self, name: str) -> None:
        def work() -> str:
            if self.daemon is None:
                # Un daemon externo posee los dispositivos: reproducir allí,
                # para que el modo exclusivo corte también sus sonidos.
                resp = send({"cmd": "play", "name": name}, timeout=120.0)
                if resp is not None:
                    if resp.get("ok"):
                        return f"▶ {resp['playing']}"
                    return f"⚠ {resp.get('error')}"
                # El daemon externo ya no está: seguir en local.
            return f"▶ {self.engine.play_name(name)}"
        self._bg(work)

    def on_stop(self, *_args) -> None:
        def work() -> str:
            n = self.engine.stop()
            if self.daemon is None:
                resp = send({"cmd": "stop"})
                if resp is not None and resp.get("ok"):
                    n += int(resp.get("stopped", 0))
            return f"⏹ Detenidos {n} sonido(s)." if n else "Nada sonando."
        self._bg(work)

    # ---- asignación de teclas ----

    def _binding_label(self, name: str) -> str:
        if name == STOP_ID:
            return self.engine.cfg.stop_key or "＋ tecla"
        return self.engine.cfg.keymap.get(name, "＋ tecla")

    def on_assign_key(self, btn: Gtk.Button, name: str) -> None:
        if self._capture_button is not None:
            self._capture_button.set_label(self._binding_label(self._capture_name))
        self._capture_name = name
        self._capture_button = btn
        btn.set_label("Pulsa una tecla…")
        shown = "detener todo" if name == STOP_ID else name
        self.set_status(f"Asignando tecla a «{shown}» — Esc cancela, Retroceso borra.")

    def _store_binding(self, name: str, trigger: str | None) -> None:
        if name == STOP_ID:
            self.engine.cfg.stop_key = trigger or ""
        elif trigger is None:
            self.engine.cfg.keymap.pop(name, None)
        else:
            self.engine.cfg.keymap[name] = trigger

    def _apply_binding(self, name: str, trigger: str | None) -> None:
        """Guarda el atajo y lo (re)registra en el portal del proceso dueño."""
        if self.daemon is not None:
            self._store_binding(name, trigger)
            self.engine.cfg.save()
            self.daemon._sync_hotkeys()  # noqa: SLF001 — mismo proceso
        else:
            # Otro proceso (daemon/GUI) posee el portal: pedírselo por socket.
            try:
                cmd: dict = {"cmd": "unbind" if trigger is None else "bind"}
                if name == STOP_ID:
                    cmd["stop"] = True
                else:
                    cmd["name"] = name
                if trigger is not None:
                    cmd["trigger"] = trigger
                resp = send(cmd)
                if resp is None or not resp.get("ok"):
                    self.set_status(f"⚠ No pude guardar el atajo: "
                                    f"{(resp or {}).get('error', 'sin daemon')}")
                    return
                self._store_binding(name, trigger)
            except DaemonError as e:
                self.set_status(f"⚠ {e}")
                return
        shown = "detener todo" if name == STOP_ID else name
        if trigger is None:
            self.set_status(f"Atajo de «{shown}» borrado.")
        else:
            self.set_status(f"«{shown}» → {trigger}. Si el sistema pide "
                            "confirmación, acéptala para que funcione en juegos.")

    def on_key(self, _ctrl, keyval, _keycode, state) -> bool:
        if self._capture_name is not None:
            name, btn = self._capture_name, self._capture_button
            if keyval == Gdk.KEY_Escape:
                btn.set_label(self._binding_label(name))
                self._capture_name = self._capture_button = None
                self.set_status("Asignación cancelada.")
                return True
            if keyval == Gdk.KEY_BackSpace:
                self._capture_name = self._capture_button = None
                self._apply_binding(name, None)
                btn.set_label(self._binding_label(name))
                return True
            trigger = _trigger_from_event(keyval, state)
            if trigger is None:
                return True  # modificador suelto: seguir esperando
            self._capture_name = self._capture_button = None
            self._apply_binding(name, trigger)
            # el atajo solo cambia si el guardado tuvo éxito: reflejar la verdad
            btn.set_label(self._binding_label(name))
            return True
        if keyval == Gdk.KEY_Escape:
            self.on_stop()
            return True
        return False

    # ---- ajustes ----

    def _forward_set(self, key: str, value) -> None:
        """Con daemon externo, replicar el ajuste en su proceso: los atajos
        globales y los play por socket usan la config de ese proceso."""
        if self.daemon is not None:
            return

        def work() -> None:
            try:
                send({"cmd": "set", "key": key, "value": value}, timeout=2.0)
            except DaemonError:
                pass

        threading.Thread(target=work, daemon=True).start()

    def on_saturation(self, btn: Gtk.Button) -> None:
        self.engine.cfg.saturation = (self.engine.cfg.saturation + 1) % 3
        self.engine.cfg.save()
        btn.set_label(SATURATION_LABELS[self.engine.cfg.saturation])
        self._forward_set("saturation", self.engine.cfg.saturation)

    def on_monitor_toggled(self, btn: Gtk.ToggleButton) -> None:
        self.engine.cfg.monitor = btn.get_active()
        self.engine.cfg.save()
        self._forward_set("monitor", self.engine.cfg.monitor)

    def on_volume_changed(self, scale: Gtk.Scale) -> None:
        self.engine.cfg.volume = round(scale.get_value() / 100.0, 2)
        self.engine.cfg.save()
        self._forward_set("volume", self.engine.cfg.volume)

    # ---- añadir sonidos ----

    def on_add(self, _btn) -> None:
        dialog = Gtk.FileDialog(title="Añadir sonido")
        audio_filter = Gtk.FileFilter()
        audio_filter.set_name("Audio / vídeo")
        for pattern in ("*.mp3", "*.wav", "*.ogg", "*.flac", "*.m4a",
                        "*.opus", "*.webm", "*.mp4", "*.mkv"):
            audio_filter.add_pattern(pattern)
        dialog.set_default_filter(audio_filter)
        dialog.open(self, None, self._on_add_finish)

    def _on_add_finish(self, dialog: Gtk.FileDialog, result) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return  # cancelado
        path = gfile.get_path()
        if not path:
            return
        self.set_status("Convirtiendo…")
        self._bg(lambda: f"Añadido: {add_sound(path, None, self.engine.cfg).stem}",
                 on_done=self.populate)


def run(cfg: Config) -> int:
    engine = Engine(cfg)
    daemon: Daemon | None = Daemon(engine)
    try:
        daemon.start()
    except DaemonError:
        # Otra instancia (GUI o daemon) posee el socket, el portal de atajos
        # y los dispositivos.
        daemon = None

    if daemon is not None and hotkeys.portal_available():
        def on_hotkey(name: str) -> None:
            if name == STOP_ID:
                threading.Thread(target=engine.stop, daemon=True).start()
                return
            threading.Thread(
                target=lambda: _play_from_hotkey(engine, name), daemon=True
            ).start()

        daemon.hotkeys_factory = lambda: hotkeys.GlobalShortcuts(on_hotkey)

    app = Gtk.Application(application_id="io.github.rnaboy.PipePad")

    def on_activate(application: Gtk.Application) -> None:
        if not getattr(application, "_css_loaded", False):
            provider = Gtk.CssProvider()
            provider.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            application._css_loaded = True  # noqa: SLF001
        win = application.get_active_window()
        if win is None:
            win = PipePadWindow(application, engine, daemon)
            if daemon is not None and daemon.hotkeys_factory is not None \
                    and (engine.cfg.keymap or engine.cfg.stop_key):
                daemon.hotkeys = daemon.hotkeys_factory()
                daemon.hotkeys.start(engine.cfg.portal_keymap())
        win.present()

    app.connect("activate", on_activate)
    try:
        return app.run(None)
    finally:
        # Si daemon es None, otra instancia sirve el socket y es dueña del
        # micrófono virtual: no tocar nada (una segunda GUI lanzada solo
        # activa la primaria y termina al instante).
        if daemon is not None:
            if daemon.hotkeys is not None:
                daemon.hotkeys.close()
            daemon.stop()
            engine.shutdown()


def _play_from_hotkey(engine: Engine, name: str) -> None:
    try:
        engine.play_name(name)
    except AudioError:
        pass
