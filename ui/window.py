"""Main GTK4 application window."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import threading

from gi.repository import Gtk, GLib, Gio

from app.gpu import GPUMonitor
from app.registry import ModelRegistry
from app.runtime import RuntimeController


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
        self.controller = RuntimeController()
        self.profiles = self.controller.all_profiles()
        self.profile_ids = {profile.id for profile in self.profiles}
        self.profile_paths = {profile.model_path.resolve() for profile in self.profiles}
        self.profile_widgets = {}
        self.profile_states = {profile.id: "checking" for profile in self.profiles}
        self.busy_profiles = set()
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="model-manager")
        self._closed = False
        self._status_poll_active = False
        self._state_lock = threading.Lock()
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
        self.poll_statuses()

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

        self.profile_widgets.clear()
        registered = self.registry.all()
        # A registered GGUF already represented by a managed profile is not
        # shown twice. The registry itself remains unchanged.
        unmanaged = [model for model in registered
                     if Path(model["path"]).resolve() not in self.profile_paths]
        self.empty_label.set_visible(not self.profiles and not unmanaged)

        for profile in self.profiles:
            self.add_profile_row(profile)
        for model in unmanaged:
            self.add_model_row(model)

        self.update_summary()
        self.warning_label.set_visible(False)

    def update_summary(self):
        ready = sum(self.profile_states.get(p.id) == "ready" for p in self.profiles)
        self.status_label.set_text(
            f"{len(self.profiles)} managed models · {ready} ready · "
            f"{len(self.registry.all())} registry entries"
        )

    def add_profile_row(self, profile):
        row = Gtk.ListBoxRow()
        row.add_css_class("model-row")
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{side}")(12)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        details.set_hexpand(True)
        name = Gtk.Label(label=profile.name, xalign=0)
        name.add_css_class("model-name")
        details.append(name)
        description = Gtk.Label(
            label=f"Docker Compose · Port {profile.port} · Context {profile.context_length:,}",
            xalign=0,
        )
        description.add_css_class("dim-label")
        details.append(description)
        location = Gtk.Label(label=str(profile.model_path), xalign=0)
        location.add_css_class("dim-label")
        location.set_ellipsize(3)
        location.set_tooltip_text(str(profile.model_path))
        details.append(location)
        status = Gtk.Label(label="Checking…", xalign=0)
        details.append(status)
        toggle = Gtk.Switch()
        toggle.set_valign(Gtk.Align.CENTER)
        handler_id = toggle.connect("notify::active", self.on_profile_toggled, profile.id)
        content.append(details)
        content.append(toggle)
        row.set_child(content)
        self.model_list.append(row)
        self.profile_widgets[profile.id] = (toggle, status, handler_id)
        self.render_profile(profile.id)

    def render_profile(self, profile_id):
        widgets = self.profile_widgets.get(profile_id)
        if not widgets:
            return
        toggle, label, handler_id = widgets
        state = self.profile_states.get(profile_id, "checking")
        busy = profile_id in self.busy_profiles
        label.set_text(state.capitalize())
        label.remove_css_class("memory-warning")
        if state in ("error", "missing"):
            label.add_css_class("memory-warning")
        toggle.set_sensitive(not busy and state not in ("checking", "error", "missing"))
        # Avoid generating a new user action when synchronizing a switch.
        toggle.handler_block(handler_id)
        try:
            toggle.set_active(state in ("ready", "starting", "running"))
        finally:
            toggle.handler_unblock(handler_id)

    def on_profile_toggled(self, toggle, _pspec, profile_id):
        if profile_id in self.busy_profiles or self._closed:
            return
        action = "start" if toggle.get_active() else "stop"
        self.busy_profiles.add(profile_id)
        self.profile_states[profile_id] = "starting" if action == "start" else "stopping"
        self.render_profile(profile_id)
        self.executor.submit(self._perform_action, profile_id, action)

    def _perform_action(self, profile_id, action):
        try:
            if action == "start":
                result = self.controller.start(profile_id, wait=True, timeout=180)
            else:
                result = self.controller.stop(profile_id)
            error = None
        except Exception as exc:
            result, error = "error", str(exc)
        GLib.idle_add(self._action_finished, profile_id, result, error)

    def _action_finished(self, profile_id, result, error):
        if self._closed:
            return GLib.SOURCE_REMOVE
        self.busy_profiles.discard(profile_id)
        self.profile_states[profile_id] = result
        self.render_profile(profile_id)
        self.update_summary()
        self.refresh_gpu()
        if error:
            self.show_message(f"Unable to manage {profile_id}", error)
        self.poll_statuses()
        return GLib.SOURCE_REMOVE

    def poll_statuses(self):
        if self._closed or self._status_poll_active:
            return
        self._status_poll_active = True
        self.executor.submit(self._fetch_statuses)

    def _fetch_statuses(self):
        results = {}
        for profile in self.profiles:
            try:
                results[profile.id] = (self.controller.status(profile.id), None)
            except Exception as exc:
                results[profile.id] = ("error", str(exc))
        GLib.idle_add(self._statuses_received, results)

    def _statuses_received(self, results):
        self._status_poll_active = False
        if self._closed:
            return GLib.SOURCE_REMOVE
        for profile_id, (state, error) in results.items():
            if profile_id in self.busy_profiles:
                continue
            self.profile_states[profile_id] = state
            self.render_profile(profile_id)
            if error:
                self.warning_label.set_text(f"{profile_id}: {error}")
                self.warning_label.set_visible(True)
        self.update_summary()
        return GLib.SOURCE_REMOVE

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
        self.poll_statuses()
        return GLib.SOURCE_CONTINUE

    def on_refresh(self, _button):
        self.refresh_models()
        self.refresh_gpu()
        self.poll_statuses()

    def on_close(self, _window):
        self._closed = True
        self.executor.shutdown(wait=False, cancel_futures=True)
        if self.refresh_source_id is not None:
            GLib.source_remove(self.refresh_source_id)
            self.refresh_source_id = None

        return False
