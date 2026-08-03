"""Atajos de teclado globales vía el portal XDG GlobalShortcuts.

Funciona en Wayland (KDE y GNOME) incluso con un juego en primer plano:
el compositor captura la tecla y el portal nos avisa por D-Bus. La primera
vez, el escritorio muestra un diálogo para que el usuario apruebe los
atajos; después quedan recordados (y son editables en los ajustes de
atajos del sistema).

Todo es asíncrono sobre el bucle GLib: no llamar desde hilos sin bucle.
"""

from __future__ import annotations

import os
from typing import Callable

from gi.repository import Gio, GLib

from .config import STOP_ID

PORTAL_BUS = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
IFACE_SHORTCUTS = "org.freedesktop.portal.GlobalShortcuts"
IFACE_REQUEST = "org.freedesktop.portal.Request"
IFACE_SESSION = "org.freedesktop.portal.Session"


def portal_available() -> bool:
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            PORTAL_BUS, PORTAL_PATH, "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (IFACE_SHORTCUTS, "version")),
            None, Gio.DBusCallFlags.NONE, 2000, None,
        )
        return True
    except GLib.Error:
        return False


class GlobalShortcuts:
    """Sesión del portal GlobalShortcuts ligada a un mapa nombre->atajo.

    on_activated(nombre) se invoca cuando el usuario pulsa el atajo global
    (desde el bucle GLib; el trabajo pesado debe irse a un hilo).
    """

    def __init__(self, on_activated: Callable[[str], None],
                 on_status: Callable[[str], None] | None = None):
        self.on_activated = on_activated
        self.on_status = on_status or (lambda msg: None)
        self.bus: Gio.DBusConnection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.session_handle: str | None = None
        self._counter = 0
        self._generation = 0
        self._subscriptions: list[int] = []
        self._closed = False

        sub = self.bus.signal_subscribe(
            PORTAL_BUS, IFACE_SHORTCUTS, "Activated", PORTAL_PATH, None,
            Gio.DBusSignalFlags.NONE, self._on_activated_signal,
        )
        self._subscriptions.append(sub)

    # ---- plumbing de requests del portal ----

    def _token(self) -> str:
        self._counter += 1
        return f"pipepad_{os.getpid()}_{self._counter}"

    def _request_path(self, token: str) -> str:
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        return f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

    def _call_with_response(self, method: str, params: GLib.Variant,
                            token: str, callback: Callable[[int, dict], None]) -> None:
        """Llama a un método del portal y entrega la señal Response al callback."""
        sub_holder: list[int] = []

        def on_response(_bus, _sender, _path, _iface, _signal, args):
            code, results = args.unpack()
            if sub_holder:
                self.bus.signal_unsubscribe(sub_holder[0])
                if sub_holder[0] in self._subscriptions:
                    self._subscriptions.remove(sub_holder[0])
            callback(code, results or {})

        sub = self.bus.signal_subscribe(
            PORTAL_BUS, IFACE_REQUEST, "Response", self._request_path(token), None,
            Gio.DBusSignalFlags.NO_MATCH_RULE, on_response,
        )
        sub_holder.append(sub)
        self._subscriptions.append(sub)

        def on_call_done(_bus, res):
            try:
                self.bus.call_finish(res)
            except GLib.Error as e:
                self.on_status(f"Portal de atajos no disponible: {e.message}")

        self.bus.call(
            PORTAL_BUS, PORTAL_PATH, IFACE_SHORTCUTS, method, params,
            None, Gio.DBusCallFlags.NONE, 10000, None, on_call_done,
        )

    # ---- API ----

    def start(self, keymap: dict[str, str]) -> None:
        """Crea la sesión y registra los atajos (asíncrono)."""
        self._generation += 1
        gen = self._generation
        token = self._token()
        session_token = self._token()

        def on_session(code: int, results: dict) -> None:
            if code != 0:
                self.on_status("El escritorio rechazó la sesión de atajos globales.")
                return
            handle = results.get("session_handle")
            if self._closed or gen != self._generation:
                # Respuesta tardía de una sesión ya sustituida por un rebind:
                # cerrarla para no dejar atajos fantasma en el compositor.
                self._close_handle(handle)
                return
            self.session_handle = handle
            if keymap:
                self._bind(keymap)

        params = GLib.Variant("(a{sv})", ({
            "handle_token": GLib.Variant("s", token),
            "session_handle_token": GLib.Variant("s", session_token),
        },))
        self._call_with_response("CreateSession", params, token, on_session)

    def _bind(self, keymap: dict[str, str]) -> None:
        if not self.session_handle:
            return
        token = self._token()
        shortcuts = [
            (name, {
                "description": GLib.Variant(
                    "s", "PipePad: detener todo" if name == STOP_ID
                    else f"PipePad: {name}"),
                "preferred_trigger": GLib.Variant("s", trigger),
            })
            for name, trigger in sorted(keymap.items())
        ]

        def on_bound(code: int, _results: dict) -> None:
            if code == 0:
                self.on_status(f"Atajos globales activos ({len(shortcuts)}).")
            else:
                self.on_status("Atajos globales cancelados por el usuario.")

        params = GLib.Variant("(oa(sa{sv})sa{sv})", (
            self.session_handle, shortcuts, "",
            {"handle_token": GLib.Variant("s", token)},
        ))
        self._call_with_response("BindShortcuts", params, token, on_bound)

    def rebind(self, keymap: dict[str, str]) -> None:
        """El portal solo permite BindShortcuts una vez por sesión: recrear."""
        self._generation += 1  # invalida cualquier CreateSession pendiente
        self._close_session()
        if keymap:
            self.start(keymap)

    def _on_activated_signal(self, _bus, _sender, _path, _iface, _signal, args) -> None:
        session, shortcut_id, _timestamp, _opts = args.unpack()
        if session == self.session_handle:
            self.on_activated(shortcut_id)

    def _close_handle(self, handle: str | None) -> None:
        if not handle:
            return
        try:
            self.bus.call_sync(
                PORTAL_BUS, handle, IFACE_SESSION, "Close",
                None, None, Gio.DBusCallFlags.NONE, 2000, None,
            )
        except GLib.Error:
            pass

    def _close_session(self) -> None:
        self._close_handle(self.session_handle)
        self.session_handle = None

    def close(self) -> None:
        self._closed = True
        self._generation += 1
        self._close_session()
        for sub in self._subscriptions:
            self.bus.signal_unsubscribe(sub)
        self._subscriptions.clear()
