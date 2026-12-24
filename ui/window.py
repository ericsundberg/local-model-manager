
"""Main GTK4 application window."""

from pathlib import Path

from gi.repository import Gtk, GLib, Gio

from app.gpu import GPUMonitor
from app.registry import ModelRegistry


@Gtk.Template(filename="ui/resources/window.ui")
class MainWindow(Gtk.ApplicationWindow):
    __gtype_name__ = "LocalModelManagerWindow"

    model_list = Gtk.Template.Child()
    status_label = Gtk.Template.Child()
    warning_label = Gtk.Template.Child()
    gpu_label = Gtk.Template.Child()
    refresh_button = Gtk.Template.Child()
    add_model_button = Gtk.Template.Child()
    empty_label = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        self.registry = ModelRegistry()
        self.gpu_monitor = GPUMonitor()
        self.refresh_source_id = None

        self.refresh_button.connect(
            "clicked", self.on_refresh
        )
        self.add_model_button.connect(
            "clicked", self.on_add_model
        )
        self.connect("close-request", self.on_close)

        self.refresh_models()
        self.refresh_gpu()

        self.refresh_source_id = GLib.timeout_add_seconds(
            3, self.periodic_refresh
        )

    def show_message(self, title, message):
        dialog = Gtk.AlertDialog()
        dialog.set_message(title)
        dialog.set_detail(str(message))
        dialog.set_buttons(["OK"])
        dialog.show(self)

    def refresh_models(self):
        while child := self.model_list.get_first_child():
            self.model_list.remove(child)

        models = self.registry.all()
        self.empty_label.set_visible(not models)

        for model in models:
            self.add_model_row(model)

        self.status_label.set_text(
            f"{len(models)} models registered · "
            "Server management not yet enabled"
        )

        self.warning_label.set_visible(False)

    def add_model_row(self, model):
        row = Gtk.ListBoxRow()
        row.add_css_class("model-row")

        content = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
        )

        content.set_margin_top(12)
        content.set_margin_bottom(12)
        content.set_margin_start(12)
        content.set_margin_end(12)

        details = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=4,
        )
        details.set_hexpand(True)

        name = Gtk.Label(
            label=model["name"],
            xalign=0,
        )
        name.add_css_class("model-name")
        name.set_ellipsize(3)
        name.set_tooltip_text(model["name"])

        path = Path(model["path"])
        exists = path.is_file()

        description = Gtk.Label(
            label=(
                f"{model['runtime']} · "
                f"Port {model['port']} · "
                f"Context {model['context_length']:,}"
            ),
            xalign=0,
        )
        description.add_css_class("dim-label")

        location = Gtk.Label(
            label=str(path),
            xalign=0,
        )
        location.add_css_class("dim-label")
        location.set_ellipsize(3)
        location.set_tooltip_text(str(path))

        details.append(name)
        details.append(description)
        details.append(location)

        if not exists:
            missing = Gtk.Label(
                label="Model file missing",
                xalign=0,
            )
            missing.add_css_class("memory-warning")
            details.append(missing)

        toggle = Gtk.Switch()
        toggle.set_valign(Gtk.Align.CENTER)
        toggle.set_sensitive(False)
        toggle.set_tooltip_text(
            "Available after runtime integration"
        )

        remove_button = Gtk.Button.new_from_icon_name(
            "user-trash-symbolic"
        )
        remove_button.set_tooltip_text(
            "Remove model registration"
        )
        remove_button.set_valign(Gtk.Align.CENTER)
        remove_button.connect(
            "clicked",
            self.on_remove_model,
            model,
        )

        content.append(details)
        content.append(toggle)
        content.append(remove_button)

        row.set_child(content)
        self.model_list.append(row)

    def on_add_model(self, _button):
        dialog = Gtk.FileDialog()
        dialog.set_title("Register GGUF Model")

        file_filter = Gtk.FileFilter()
        file_filter.set_name("GGUF models")
        file_filter.add_pattern("*.gguf")
        file_filter.add_pattern("*.GGUF")

        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(file_filter)

        dialog.set_filters(filters)
        dialog.set_default_filter(file_filter)

        dialog.open(self, None, self.on_file_selected)

    def on_file_selected(self, dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error as error:
            if error.matches(
                Gtk.DialogError.quark(),
                Gtk.DialogError.DISMISSED,
            ):
                return

            self.show_message(
                "File selection failed", error.message
            )
            return

        if file is None:
            return

        path = file.get_path()

        if path is None:
            self.show_message(
                "Unsupported location",
                "Please select a local GGUF file.",
            )
            return

        try:
            self.registry.add(path)
        except (OSError, ValueError) as error:
            self.show_message(
                "Unable to register model", error
            )
            return

        self.refresh_models()
        self.refresh_gpu()

    def on_remove_model(self, _button, model):
        dialog = Gtk.AlertDialog()
        dialog.set_message("Remove model registration?")
        dialog.set_detail(
            f"{model['name']}\n\n"
            "The GGUF file will not be deleted."
        )
        dialog.set_buttons(["Cancel", "Remove"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)

        dialog.choose(
            self,
            None,
            self.on_remove_confirmed,
            model["id"],
        )

    def on_remove_confirmed(
        self, dialog, result, model_id
    ):
        try:
            response = dialog.choose_finish(result)
        except GLib.Error:
            return

        if response != 1:
            return

        try:
            self.registry.remove(model_id)
        except OSError as error:
            self.show_message(
                "Unable to remove registration", error
            )
            return

        self.refresh_models()

    def refresh_gpu(self):
        stats = self.gpu_monitor.get_stats()

        if not stats:
            self.gpu_label.set_text(
                "GPU memory statistics unavailable"
            )
            return

        lines = []

        for gpu in stats:
            lines.append(
                f"{gpu.name}\n"
                f"Total: {gpu.total_mib:,.0f} MiB   "
                f"Used: {gpu.used_mib:,.0f} MiB   "
                f"Available: {gpu.available_mib:,.0f} MiB\n"
                f"Memory utilization: {gpu.utilization:.1f}%"
            )

        self.gpu_label.set_text("\n\n".join(lines))

    def periodic_refresh(self):
        self.refresh_gpu()
        return GLib.SOURCE_CONTINUE

    def on_refresh(self, _button):
        self.refresh_models()
        self.refresh_gpu()

    def on_close(self, _window):
        if self.refresh_source_id is not None:
            GLib.source_remove(self.refresh_source_id)
            self.refresh_source_id = None

        return False
