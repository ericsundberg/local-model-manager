
#!/usr/bin/env python3
"""Local Model Manager — application entry point."""

import gi
from pathlib import Path

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Gdk

from ui.window import MainWindow


class LocalModelManager(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="org.localmodelmanager.app")

    def do_startup(self):
        Gtk.Application.do_startup(self)

        provider = Gtk.CssProvider()
        provider.load_from_path(str(Path(__file__).resolve().parent / "ui/resources/style.css"))

        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

    def do_activate(self):
        window = self.props.active_window
        if window is None:
            window = MainWindow(application=self)

        window.present()


if __name__ == "__main__":
    app = LocalModelManager()
    raise SystemExit(app.run(None))
