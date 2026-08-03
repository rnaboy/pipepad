"""Interfaz GTK4 de PipePad."""

from __future__ import annotations

import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .audio import AudioError, Engine, add_sound  # noqa: E402
from .config import Config  # noqa: E402
from .server import Daemon, DaemonError  # noqa: E402

CSS = b"""
.sound-button {
    font-size: 15px;
    font-weight: 600;
    border-radius: 12px;
    padding: 16px 8px;
}
.status-label {
    font-size: 13px;
    opacity: 0.75;
    padding: 6px;
}
"""


class PipePadWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, engine: Engine):
        super().__init__(application=app, title="PipePad")
        self.engine = engine
        self.set_default_size(600, 520)

        header = Gtk.HeaderBar()
        self.set_titlebar(header)

        stop_btn = Gtk.Button(icon_name="media-playback-stop-symbolic",
                              tooltip_text="Detener todo (Esc)")
        stop_btn.connect("clicked", self.on_stop)
        header.pack_start(stop_btn)

        add_btn = Gtk.Button(icon_name="list-add-symbolic",
                             tooltip_text="Añadir sonido desde un archivo")
        add_btn.connect("clicked", self.on_add)
        header.pack_start(add_btn)

        reload_btn = Gtk.Button(icon_name="view-refresh-symbolic",
                                tooltip_text="Recargar biblioteca")
        reload_btn.connect("clicked", lambda *_: self.populate())
        header.pack_start(reload_btn)

        self.monitor_btn = Gtk.ToggleButton(label="Escucharme",
                                            active=self.engine.cfg.monitor,
                                            tooltip_text="Reproducir también por tus altavoces")
        self.monitor_btn.connect("toggled", self.on_monitor_toggled)
        header.pack_end(self.monitor_btn)

        vol_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        vol_box.append(Gtk.Image.new_from_icon_name("audio-volume-high-symbolic"))
        self.volume = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 150, 5)
        self.volume.set_size_request(130, -1)
        self.volume.set_value(self.engine.cfg.volume * 100)
        self.volume.set_tooltip_text("Volumen hacia el micrófono virtual")
        self.volume.connect("value-changed", self.on_volume_changed)
        vol_box.append(self.volume)
        header.pack_end(vol_box)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                      margin_top=10, margin_bottom=6, margin_start=10, margin_end=10)
        self.set_child(box)

        self.search = Gtk.SearchEntry(placeholder_text="Buscar sonido…")
        self.search.connect("search-changed", lambda *_: self.flow.invalidate_filter())
        box.append(self.search)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        box.append(scroll)
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                homogeneous=True, valign=Gtk.Align.START,
                                column_spacing=8, row_spacing=8,
                                max_children_per_line=4, min_children_per_line=2)
        self.flow.set_filter_func(self._filter)
        scroll.set_child(self.flow)

        self.status = Gtk.Label(label="", xalign=0.0)
        self.status.add_css_class("status-label")
        box.append(self.status)

        keys = Gtk.EventControllerKey()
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
            except AudioError as e:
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
            return ("Micrófono virtual activo: «PipePad-Microphone». "
                    "Elígelo como micrófono en tu juego.")
        self._bg(work)

    def set_status(self, text: str) -> None:
        self.status.set_text(text)

    def _filter(self, child: Gtk.FlowBoxChild) -> bool:
        query = self.search.get_text().strip().lower()
        if not query:
            return True
        button = child.get_child()
        return query in (button.get_label() or "").lower()

    def populate(self) -> None:
        while (child := self.flow.get_first_child()) is not None:
            self.flow.remove(child)
        sounds = self.engine.sounds()
        for name in sounds:
            btn = Gtk.Button(label=name)
            btn.add_css_class("sound-button")
            btn.connect("clicked", self.on_play, name)
            self.flow.append(btn)
        if not sounds:
            self.set_status(f"No hay sonidos en {self.engine.cfg.dir}. "
                            "Usa el botón + o `pipepad add`.")

    # ---- señales ----

    def on_play(self, _btn, name: str) -> None:
        self._bg(lambda: f"▶ {self.engine.play_name(name)}")

    def on_stop(self, *_args) -> None:
        n = self.engine.stop()
        self.set_status(f"⏹ Detenidos {n} sonido(s)." if n else "Nada sonando.")

    def on_monitor_toggled(self, btn: Gtk.ToggleButton) -> None:
        self.engine.cfg.monitor = btn.get_active()
        self.engine.cfg.save()

    def on_volume_changed(self, scale: Gtk.Scale) -> None:
        self.engine.cfg.volume = round(scale.get_value() / 100.0, 2)
        self.engine.cfg.save()

    def on_key(self, _ctrl, keyval, _keycode, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.on_stop()
            return True
        return False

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
        # Otra instancia (GUI o daemon) posee el socket y los dispositivos.
        daemon = None

    app = Gtk.Application(application_id="io.github.rnaboy.PipePad")

    def on_activate(application: Gtk.Application) -> None:
        if not getattr(application, "_css_loaded", False):
            provider = Gtk.CssProvider()
            provider.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            application._css_loaded = True  # noqa: SLF001
        win = application.get_active_window() or PipePadWindow(application, engine)
        win.present()

    app.connect("activate", on_activate)
    try:
        return app.run(None)
    finally:
        # Si daemon es None, otra instancia sirve el socket y es dueña del
        # micrófono virtual: no tocar nada (una segunda GUI lanzada solo
        # activa la primaria y termina al instante).
        if daemon is not None:
            daemon.stop()
            engine.shutdown()
