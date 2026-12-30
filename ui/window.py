
"""Main GTK4 application window."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import threading

from gi.repository import Gtk, GLib, Gio

from app.gpu import GPUMonitor
from app.registry import ModelRegistry
from app.provisioning import DeploymentProvisioner, available_port
from app.runtime import RuntimeController
from app.resources import assess_model_memory
from app.inference_settings import InferenceConfiguration, InferenceSettings, FLASH_MODES


@Gtk.Template(filename=str(Path(__file__).resolve().parent / "resources/window.ui"))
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
        self.provisioner = DeploymentProvisioner(registry=self.registry)
        self.gpu_monitor = GPUMonitor()
        self.gpu_bars = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.gpu_bars.set_hexpand(True)
        self.gpu_label.get_parent().append(self.gpu_bars)
        self.controller = RuntimeController()
        self.inference_config = InferenceConfiguration()
        self.profiles = self.controller.all_profiles()
        self.profile_ids = {profile.id for profile in self.profiles}
        self.profile_paths = {profile.model_path.resolve() for profile in self.profiles}
        self.profile_widgets = {}
        self.profile_states = {profile.id: "checking" for profile in self.profiles}
        self.busy_profiles = set()
        self.configuration_states = {}
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="model-manager")
        self._closed = False
        self._status_poll_active = False
        self._poll_generation = 0
        self.refresh_source_id = None

        self.refresh_button.connect("clicked", self.on_refresh)
        self.add_model_button.connect("clicked", self.on_add_model)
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
        unmanaged = [
            model for model in registered
            if Path(model["path"]).resolve() not in self.profile_paths
        ]
        self.empty_label.set_visible(not self.profiles and not unmanaged)

        for profile in self.profiles:
            self.add_profile_row(profile)
        for model in unmanaged:
            self.add_model_row(model)

        self.update_summary()

    def update_summary(self):
        ready = sum(self.profile_states.get(p.id) == "ready" for p in self.profiles)
        self.status_label.set_text(
            f"{len(self.profiles)} managed models · {ready} ready · "
            f"{len(self.registry.all())} registry entries"
        )

    @staticmethod
    def format_gguf_size(path):
        """Return the actual GGUF file size in GiB."""
        try:
            size_bytes = Path(path).stat().st_size
        except OSError:
            return "Unavailable"
        return f"{size_bytes / (1024 ** 3):.2f} GiB"

    def add_profile_row(self, profile):
        row = Gtk.ListBoxRow()
        row.add_css_class("model-row")
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{side}")(10)

        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        details.set_hexpand(True)

        heading = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        name = Gtk.Label(label=profile.name, xalign=0)
        name.add_css_class("model-name")
        name.set_ellipsize(3)
        name.set_hexpand(True)
        name.set_tooltip_text(str(profile.model_path))
        heading.append(name)

        status = Gtk.Label(label="Checking…", xalign=1)
        status.add_css_class("runtime-status")
        details.append(heading)

        description = Gtk.Label(
            label=f"Docker Compose · :{profile.port} · {profile.context_length:,} context",
            xalign=0,
        )
        description.add_css_class("dim-label")
        description.set_ellipsize(3)
        description.set_tooltip_text(
            f"Model: {profile.model_path}\n"
            f"Container: {profile.container_name}\n"
            f"Endpoint: http://127.0.0.1:{profile.port}"
        )
        details.append(description)

        info = Gtk.Button.new_from_icon_name("dialog-information-symbolic")
        info.set_valign(Gtk.Align.CENTER)
        info.set_tooltip_text("View model configuration")
        info.connect("clicked", self.on_profile_info, profile)

        settings_button = Gtk.Button.new_from_icon_name("emblem-system-symbolic")
        settings_button.set_valign(Gtk.Align.CENTER)
        settings_button.set_tooltip_text("Edit inference settings (stop model first)")
        settings_button.connect("clicked", self.on_profile_settings, profile.id)

        toggle = Gtk.Switch()
        toggle.set_valign(Gtk.Align.CENTER)
        toggle.set_halign(Gtk.Align.END)
        toggle.set_tooltip_text("Start or stop the model server")
        handler_id = toggle.connect(
            "notify::active", self.on_profile_toggled, profile.id
        )

        size_label = Gtk.Label(
            label=self.format_gguf_size(profile.model_path),
            xalign=1,
        )
        size_label.add_css_class("dim-label")
        size_label.set_size_request(105, -1)
        size_label.set_tooltip_text(f"GGUF disk size: {profile.model_path}")

        remove_button = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        remove_button.set_valign(Gtk.Align.CENTER)
        remove_button.set_tooltip_text("Remove deployment")
        remove_button.connect(
            "clicked", self.on_remove_deployment, profile
        )

        content.append(details)
        content.append(size_label)
        content.append(status)
        content.append(info)
        content.append(settings_button)
        content.append(toggle)
        content.append(remove_button)

        row.set_child(content)
        self.model_list.append(row)
        self.profile_widgets[profile.id] = (toggle, status, handler_id)
        self.profile_widgets[profile.id + ":description"] = description
        self.profile_widgets[profile.id + ":remove"] = remove_button
        self.render_profile(profile.id)

    def render_profile(self, profile_id):
        widgets = self.profile_widgets.get(profile_id)
        if not widgets:
            return
        toggle, label, handler_id = widgets
        state = self.profile_states.get(profile_id, "checking")
        busy = profile_id in self.busy_profiles
        labels = {
            "ready": "Ready", "starting": "Starting…",
            "stopping": "Stopping…", "stopped": "Stopped",
            "checking": "Checking…", "error": "Error — retry",
            "missing": "Missing", "running": "Loading…",
        }
        config_state = self.configuration_states.get(profile_id)
        status_text = labels.get(state, state.capitalize())
        if config_state and config_state.status == "pending":
            status_text += " · Changes pending"
        label.set_text(status_text)

        description = self.profile_widgets.get(profile_id + ":description")
        if description is not None:
            profile = next(
                profile for profile in self.profiles
                if profile.id == profile_id
            )
            context = (
                config_state.desired.context_length if config_state
                else profile.context_length
            )
            description.set_text(
                f"Docker Compose · :{profile.port} · {context:,} context"
            )
            if config_state and config_state.status == "pending":
                description.set_tooltip_text(
                    "Saved settings differ from existing container. Start to apply changes."
                )

        for css_class in ("runtime-ready", "memory-warning"):
            label.remove_css_class(css_class)
        if state == "ready":
            label.add_css_class("runtime-ready")
        elif state in ("error", "missing"):
            label.add_css_class("memory-warning")

        toggle.set_sensitive(
            not busy and state not in ("checking", "missing", "starting", "stopping")
        )
        toggle.handler_block(handler_id)
        try:
            toggle.set_active(state in ("ready", "starting", "running"))
        finally:
            toggle.handler_unblock(handler_id)

        remove_button = self.profile_widgets.get(profile_id + ":remove")
        if remove_button is not None:
            remove_button.set_sensitive(not busy)

    def on_remove_deployment(self, _button, profile):
        if profile.id in self.busy_profiles:
            return

        dialog = Gtk.AlertDialog()
        dialog.set_message("Remove model deployment?")
        dialog.set_detail(
            f"{profile.name}\n\n"
            "This will stop and remove its Docker Compose deployment and "
            "delete the deployment files created by Local Model Manager.\n\n"
            "The original GGUF file and its registry entry will be preserved."
        )
        dialog.set_buttons(["Cancel", "Remove"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)
        dialog.choose(
            self,
            None,
            self._remove_deployment_confirmed,
            profile.id,
        )

    def _remove_deployment_confirmed(self, dialog, result, profile_id):
        try:
            response = dialog.choose_finish(result)
        except GLib.Error:
            return

        if response != 1 or self._closed:
            return

        if profile_id in self.busy_profiles:
            return

        self.busy_profiles.add(profile_id)
        self._poll_generation += 1
        self.render_profile(profile_id)
        self.executor.submit(self._perform_deployment_removal, profile_id)

    def _perform_deployment_removal(self, profile_id):
        try:
            self.provisioner.remove(profile_id)
            error = None
        except Exception as exc:
            error = str(exc)

        GLib.idle_add(
            self._deployment_removal_finished,
            profile_id,
            error,
        )

    def _deployment_removal_finished(self, profile_id, error):
        if self._closed:
            return GLib.SOURCE_REMOVE

        self.busy_profiles.discard(profile_id)
        self._poll_generation += 1

        if error:
            self.render_profile(profile_id)
            self.show_message("Unable to remove deployment", error)
            self.poll_statuses()
            return GLib.SOURCE_REMOVE

        self.profiles = self.controller.all_profiles()
        self.profile_ids = {profile.id for profile in self.profiles}
        self.profile_paths = {
            profile.model_path.resolve() for profile in self.profiles
        }

        self.profile_states.pop(profile_id, None)
        self.configuration_states.pop(profile_id, None)

        self.refresh_models()
        self.poll_statuses()
        self.refresh_gpu()
        return GLib.SOURCE_REMOVE

    def on_profile_info(self, _button, profile):
        self.executor.submit(self._read_profile_info, profile)

    def _read_profile_info(self, profile):
        try:
            state = self.inference_config.configuration_state(profile)
            error = None
        except Exception as exc:
            state, error = None, str(exc)
        GLib.idle_add(self._profile_info_loaded, profile, state, error)

    def _profile_info_loaded(self, profile, state, error):
        if self._closed:
            return GLib.SOURCE_REMOVE
        if error:
            self.show_message("Unable to verify model configuration", error)
            return GLib.SOURCE_REMOVE
        try:
            size_mib = (profile.model_path.stat().st_size + 1048575) // 1048576
            size = f"{size_mib:,} MiB"
        except OSError:
            size = "Unavailable"
        desired = state.desired
        status_labels = {
            "in_sync": "In sync", "pending": "Changes pending",
            "not_deployed": "Not deployed", "unknown": "Unable to verify",
        }
        differences = (
            "\nDifferences: " + ", ".join(state.differences)
            if state.differences else ""
        )
        self.show_message(
            f"{profile.name} — effective configuration",
            f"GGUF: {profile.model_path}\n"
            f"GGUF file size: {size}\n"
            f"Docker Compose: {profile.compose_file}\n"
            f"Environment: {profile.env_file}\n"
            f"Container: {profile.container_name}\n"
            f"Endpoint: http://127.0.0.1:{profile.port}\n\n"
            f"Configuration: {status_labels[state.status]}{differences}\n"
            f"Context: {desired.context_length:,}\n"
            f"GPU layers: {desired.gpu_layers}\n"
            f"Parallel slots: {desired.parallel}\n"
            f"Flash attention: {desired.flash_attention}\n"
            f"Model alias: {desired.alias}\n"
            f"{state.detail}"
        )
        return GLib.SOURCE_REMOVE

    def on_profile_settings(self, _button, profile_id):
        if profile_id in self.busy_profiles:
            self.show_message("Model busy", "Wait for the current operation to finish.")
            return
        if self.profile_states.get(profile_id) != "stopped":
            self.show_message(
                "Stop model first",
                "Inference settings can only be changed while the model is stopped.",
            )
            return
        profile = self.controller.profiles.get(profile_id)
        self.executor.submit(self._read_inference_settings, profile)

    def _read_inference_settings(self, profile):
        try:
            settings = self.inference_config.read(profile)
            error = None
        except Exception as exc:
            settings, error = None, str(exc)
        GLib.idle_add(self._settings_loaded, profile, settings, error)

    def _settings_loaded(self, profile, settings, error):
        if self._closed:
            return GLib.SOURCE_REMOVE
        if error:
            self.show_message("Unable to read effective Compose settings", error)
            return GLib.SOURCE_REMOVE

        dialog = Gtk.Dialog(
            title=f"Inference settings — {profile.name}",
            transient_for=self,
            modal=True,
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Save", Gtk.ResponseType.ACCEPT)
        area = dialog.get_content_area()
        area.set_margin_top(16)
        area.set_margin_bottom(16)
        area.set_margin_start(16)
        area.set_margin_end(16)
        area.set_spacing(12)

        grid = Gtk.Grid(column_spacing=16, row_spacing=12)
        area.append(grid)
        controls = {}

        def add_row(index, title, widget):
            label = Gtk.Label(label=title, xalign=0)
            grid.attach(label, 0, index, 1, 1)
            widget.set_hexpand(True)
            grid.attach(widget, 1, index, 1, 1)
            return widget

        controls["context"] = add_row(
            0, "Context tokens", Gtk.SpinButton.new_with_range(1, 1048576, 1)
        )
        controls["context"].set_value(settings.context_length)
        controls["layers"] = add_row(
            1, "GPU layers", Gtk.SpinButton.new_with_range(-1, 999, 1)
        )
        controls["layers"].set_value(settings.gpu_layers)
        controls["parallel"] = add_row(
            2, "Parallel slots", Gtk.SpinButton.new_with_range(1, 256, 1)
        )
        controls["parallel"].set_value(settings.parallel)
        controls["flash"] = add_row(
            3, "Flash attention", Gtk.DropDown.new_from_strings(list(FLASH_MODES))
        )
        controls["flash"].set_selected(FLASH_MODES.index(settings.flash_attention))
        controls["alias"] = add_row(4, "Model alias", Gtk.Entry())
        controls["alias"].set_text(settings.alias)

        note = Gtk.Label(
            label="Saving changes the next Docker Compose launch, not a running server.",
            xalign=0,
            wrap=True,
        )
        note.add_css_class("dim-label")
        area.append(note)

        def on_response(dlg, response):
            if response != Gtk.ResponseType.ACCEPT:
                dlg.destroy()
                return
            try:
                candidate = InferenceSettings(
                    context_length=controls["context"].get_value_as_int(),
                    gpu_layers=controls["layers"].get_value_as_int(),
                    parallel=controls["parallel"].get_value_as_int(),
                    flash_attention=FLASH_MODES[controls["flash"].get_selected()],
                    alias=controls["alias"].get_text().strip(),
                )
                candidate.validate()
            except (ValueError, IndexError) as exc:
                self.show_message("Invalid inference settings", exc)
                return
            dlg.destroy()
            self.busy_profiles.add(profile.id)
            self.render_profile(profile.id)
            self.executor.submit(
                self._save_inference_settings, profile, candidate
            )

        dialog.connect("response", on_response)
        dialog.present()
        return GLib.SOURCE_REMOVE

    def _save_inference_settings(self, profile, settings):
        try:
            self.inference_config.save(profile, settings)
            error = None
        except Exception as exc:
            error = str(exc)
        GLib.idle_add(self._settings_saved, profile.id, error)

    def _settings_saved(self, profile_id, error):
        if self._closed:
            return GLib.SOURCE_REMOVE
        self.busy_profiles.discard(profile_id)
        self._poll_generation += 1
        self.render_profile(profile_id)
        if error:
            self.show_message("Unable to save inference settings", error)
        else:
            self.show_message(
                "Settings saved",
                "The next start will use the manager's validated Compose override.",
            )
        self.poll_statuses()
        return GLib.SOURCE_REMOVE

    def _confirm_start(self, profile_id):
        """Require confirmation only if a lower-bound VRAM check indicates risk."""
        profile = self.controller.profiles.get(profile_id)
        try:
            stats = self.gpu_monitor.get_stats()
            available = max(
                (gpu.available_bytes for gpu in stats),
                default=None,
            )
            assessment = assess_model_memory(profile.model_path, available)
        except OSError as error:
            self.show_message("Cannot start model", error)
            self.render_profile(profile_id)
            return

        if not assessment.warning:
            self._launch_action(profile_id, "start")
            return

        available_text = (
            "unknown" if assessment.available_mib is None
            else f"{assessment.available_mib:,} MiB"
        )
        dialog = Gtk.AlertDialog()
        dialog.set_message("GPU memory may be insufficient")
        dialog.set_detail(
            f"{profile.name}\n"
            f"GGUF file size: {assessment.model_mib:,} MiB\n"
            f"Free VRAM: {available_text}\n"
            f"Reserve: {assessment.reserve_mib:,} MiB\n\n"
            f"{assessment.reason}\n"
            "This is an approximate check, not a reliable peak VRAM forecast. "
            "Starting may fail or spill into system memory. Continue?"
        )
        dialog.set_buttons(["Cancel", "Start anyway"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)
        dialog.choose(self, None, self._start_confirmed, profile_id)

    def _start_confirmed(self, dialog, result, profile_id):
        try:
            selected = dialog.choose_finish(result)
        except GLib.Error:
            selected = 0
        if selected == 1 and not self._closed:
            self._launch_action(profile_id, "start")
        else:
            self.render_profile(profile_id)

    def _launch_action(self, profile_id, action):
        if self._closed or profile_id in self.busy_profiles:
            return
        self.busy_profiles.add(profile_id)
        self._poll_generation += 1
        self.profile_states[profile_id] = (
            "starting" if action == "start" else "stopping"
        )
        self.render_profile(profile_id)
        self.executor.submit(self._perform_action, profile_id, action)

    def on_profile_toggled(self, toggle, _pspec, profile_id):
        if profile_id in self.busy_profiles or self._closed:
            return
        action = "start" if toggle.get_active() else "stop"
        if action == "start":
            self._confirm_start(profile_id)
        else:
            self._launch_action(profile_id, action)

    def _perform_action(self, profile_id, action):
        try:
            if action == "start":
                result = self.controller.start(
                    profile_id, wait=True, timeout=180
                )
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
        self._poll_generation += 1
        self.profile_states[profile_id] = result
        self.render_profile(profile_id)
        self.update_summary()
        self.refresh_gpu()
        if error:
            self.warning_label.set_text(f"{profile_id}: {error}")
            self.warning_label.set_visible(True)
            self.show_message(f"Unable to manage {profile_id}", error)
        self.poll_statuses()
        return GLib.SOURCE_REMOVE

    def poll_statuses(self):
        if self._closed or self._status_poll_active:
            return
        self._status_poll_active = True
        generation = self._poll_generation
        self.executor.submit(self._fetch_statuses, generation)

    def _fetch_statuses(self, generation):
        results = {}
        for profile in self.profiles:
            try:
                runtime_status = self.controller.status(profile.id)
                configuration = self.inference_config.configuration_state(profile)
                results[profile.id] = (runtime_status, configuration, None)
            except Exception as exc:
                results[profile.id] = ("error", None, str(exc))
        GLib.idle_add(self._statuses_received, results, generation)

    def _statuses_received(self, results, generation):
        self._status_poll_active = False
        if self._closed or generation != self._poll_generation:
            return GLib.SOURCE_REMOVE
        errors = []
        for profile_id, (state, configuration, error) in results.items():
            if profile_id in self.busy_profiles:
                continue
            self.profile_states[profile_id] = state
            if configuration is not None:
                self.configuration_states[profile_id] = configuration
            self.render_profile(profile_id)
            if error:
                errors.append(f"{profile_id}: {error}")
        self.warning_label.set_text("\n".join(errors))
        self.warning_label.set_visible(bool(errors))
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

        name = Gtk.Label(label=model["name"], xalign=0)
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

        location = Gtk.Label(label=str(path), xalign=0)
        location.add_css_class("dim-label")
        location.set_ellipsize(3)
        location.set_tooltip_text(str(path))

        details.append(name)
        details.append(description)
        details.append(location)

        if not exists:
            missing = Gtk.Label(label="Model file missing", xalign=0)
            missing.add_css_class("memory-warning")
            details.append(missing)

        configure_button = Gtk.Button(label="Configure")
        configure_button.set_valign(Gtk.Align.CENTER)
        configure_button.set_sensitive(exists)
        configure_button.set_tooltip_text(
            "Create a llama.cpp Docker Compose deployment"
        )
        configure_button.connect("clicked", self.on_configure_model, model)

        remove_button = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        remove_button.set_tooltip_text("Remove model registration")
        remove_button.set_valign(Gtk.Align.CENTER)
        remove_button.connect("clicked", self.on_remove_model, model)

        size_label = Gtk.Label(
            label=self.format_gguf_size(path),
            xalign=1,
        )
        size_label.add_css_class("dim-label")
        size_label.set_size_request(105, -1)
        size_label.set_tooltip_text(f"GGUF disk size: {path}")

        content.append(details)
        content.append(size_label)
        content.append(configure_button)
        content.append(remove_button)
        row.set_child(content)
        self.model_list.append(row)

    def on_configure_model(self, _button, model):
        try:
            proposed_port = available_port(
                self.controller.all_profiles(),
                self.registry.all(),
                exclude_registry_id=model["id"],
            )
        except Exception as exc:
            self.show_message("Unable to allocate port", str(exc))
            return

        dialog = Gtk.Dialog(
            title="Configure model deployment",
            transient_for=self,
            modal=True,
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Create deployment", Gtk.ResponseType.ACCEPT)
        area = dialog.get_content_area()
        area.set_spacing(10)
        for side in ("top", "bottom", "start", "end"):
            getattr(area, f"set_margin_{side}")(16)

        fields = (
            ("Name", "name", model["name"]),
            ("Port", "port", str(proposed_port)),
            ("Context length", "context_length", str(model.get("context_length", 131072))),
            ("GPU layers", "gpu_layers", str(model.get("gpu_layers", 99))),
            ("Parallel slots", "parallel", "1"),
            ("Flash attention (auto/on/off)", "flash_attention", "auto"),
            ("Alias (optional)", "alias", ""),
            ("External Docker network (optional)", "network", ""),
        )
        entries = {}
        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        for index, (label, key, default) in enumerate(fields):
            caption = Gtk.Label(label=label, xalign=0)
            entry = Gtk.Entry()
            entry.set_text(default)
            entry.set_hexpand(True)
            grid.attach(caption, 0, index, 1, 1)
            grid.attach(entry, 1, index, 1, 1)
            entries[key] = entry
        area.append(grid)
        dialog.connect("response", self._configure_response, model, entries)
        dialog.present()

    def _configure_response(self, dialog, response, model, entries):
        if response != Gtk.ResponseType.ACCEPT:
            dialog.destroy()
            return
        values = {
            key: entry.get_text().strip()
            for key, entry in entries.items()
        }
        try:
            kwargs = dict(
                name=values["name"],
                port=int(values["port"]),
                context_length=int(values["context_length"]),
                gpu_layers=int(values["gpu_layers"]),
                parallel=int(values["parallel"]),
                flash_attention=values["flash_attention"],
                alias=values["alias"] or None,
                network=values["network"] or None,
                registry_id=model["id"],
            )
        except ValueError as exc:
            self.show_message("Invalid deployment settings", str(exc))
            return

        dialog.destroy()
        self.add_model_button.set_sensitive(False)
        self.executor.submit(self._create_deployment, model, kwargs)

    def _create_deployment(self, model, kwargs):
        try:
            profile = self.provisioner.create(model["path"], **kwargs)
            error = None
        except Exception as exc:
            profile, error = None, str(exc)
        GLib.idle_add(self._deployment_created, profile, error)

    def _deployment_created(self, profile, error):
        if self._closed:
            return GLib.SOURCE_REMOVE
        self.add_model_button.set_sensitive(True)
        if error:
            self.show_message("Unable to create deployment", error)
            return GLib.SOURCE_REMOVE

        self.profiles = self.controller.all_profiles()
        self.profile_ids = {item.id for item in self.profiles}
        self.profile_paths = {
            item.model_path.resolve() for item in self.profiles
        }
        self.profile_states[profile.id] = "checking"
        self._poll_generation += 1
        self.refresh_models()
        self.poll_statuses()
        self.refresh_gpu()
        return GLib.SOURCE_REMOVE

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
            self.show_message("File selection failed", error.message)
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
            self.show_message("Unable to register model", error)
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

    def on_remove_confirmed(self, dialog, result, model_id):
        try:
            response = dialog.choose_finish(result)
        except GLib.Error:
            return

        if response != 1:
            return

        try:
            self.registry.remove(model_id)
        except OSError as error:
            self.show_message("Unable to remove registration", error)
            return

        self.refresh_models()

    def refresh_gpu(self):
        stats = self.gpu_monitor.get_stats()

        while child := self.gpu_bars.get_first_child():
            self.gpu_bars.remove(child)

        if not stats:
            self.gpu_label.set_text("GPU memory statistics unavailable")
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

            total = gpu.total_mib
            if total <= 0:
                caption = Gtk.Label(
                    label=f"{gpu.name}: capacity unavailable",
                    xalign=0,
                )
                caption.add_css_class("dim-label")
                self.gpu_bars.append(caption)
                continue

            fraction = max(0.0, min(1.0, gpu.used_mib / total))
            group = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL,
                spacing=4,
            )
            bar = Gtk.ProgressBar()
            bar.add_css_class("vram-progress")
            bar.set_hexpand(True)
            bar.set_fraction(fraction)
            bar.set_show_text(False)
            bar.set_tooltip_text(
                f"{gpu.used_mib:,.0f} MiB used of {total:,.0f} MiB "
                f"({fraction * 100:.1f}%)"
            )
            group.append(bar)
            self.gpu_bars.append(group)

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
