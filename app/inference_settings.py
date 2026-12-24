"""Edit effective llama.cpp Compose commands without rewriting existing deployments.

A manager-owned JSON document is a valid Compose override file. Only the
`command` field is overridden; image, devices, volumes, networks and ports
remain in the original deployment.
"""
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.paths import user_config_dir
from app.models import ModelProfile
from app.process import run_command

OVERRIDE_DIR = user_config_dir() / "overrides"
SUPPORTED = ("--ctx-size", "--n-gpu-layers", "--parallel", "--flash-attn", "--alias")
FLASH_MODES = ("auto", "on", "off")


def override_path(profile: ModelProfile, directory: Path = OVERRIDE_DIR) -> Path:
    return Path(directory) / f"{profile.id}.compose.json"


@dataclass(frozen=True)
class InferenceSettings:
    context_length: int
    gpu_layers: int
    parallel: int
    flash_attention: str
    alias: str

    def validate(self):
        for name, value, low, high in (
            ("context_length", self.context_length, 1, 1048576),
            ("gpu_layers", self.gpu_layers, -1, 999),
            ("parallel", self.parallel, 1, 256),
        ):
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{name} must be between {low} and {high}")
        if self.flash_attention not in FLASH_MODES:
            raise ValueError("Flash attention must be auto, on, or off")
        if not isinstance(self.alias, str) or not self.alias.strip() or len(self.alias) > 256:
            raise ValueError("Alias must be nonempty and at most 256 characters")
        if any(ord(c) < 32 for c in self.alias):
            raise ValueError("Alias cannot contain control characters")


def extract_settings(command: list[str]) -> InferenceSettings:
    values = {}
    for flag in SUPPORTED:
        if command.count(flag) != 1:
            raise ValueError(f"Expected exactly one {flag} in Compose command")
        index = command.index(flag)
        if index + 1 >= len(command):
            raise ValueError(f"Missing value for {flag}")
        values[flag] = command[index + 1]
    settings = InferenceSettings(
        int(values["--ctx-size"]),
        int(values["--n-gpu-layers"]),
        int(values["--parallel"]),
        values["--flash-attn"],
        values["--alias"],
    )
    settings.validate()
    return settings


def replace_settings(command: list[str], settings: InferenceSettings) -> list[str]:
    settings.validate()
    result = list(command)
    values = {
        "--ctx-size": str(settings.context_length),
        "--n-gpu-layers": str(settings.gpu_layers),
        "--parallel": str(settings.parallel),
        "--flash-attn": settings.flash_attention,
        "--alias": settings.alias,
    }
    # Require known flags so that unknown command structures are never damaged.
    extract_settings(result)
    for flag, value in values.items():
        result[result.index(flag) + 1] = value
    return result


class InferenceConfiguration:
    def __init__(self, runner=run_command, directory: Path = OVERRIDE_DIR):
        self.runner = runner
        self.directory = Path(directory)

    def path(self, profile):
        return override_path(profile, self.directory)

    def _compose_json(self, profile, override=None):
        args = ["docker", "compose", "-f", str(profile.compose_file)]
        if override is not None:
            args.extend(["-f", str(override)])
        args.extend(["--env-file", str(profile.env_file), "config", "--format", "json"])
        return json.loads(self.runner(args, timeout=30))

    def _command(self, profile, override=None):
        data = self._compose_json(profile, override)
        try:
            command = data["services"]["llama"]["command"]
        except (KeyError, TypeError) as exc:
            raise ValueError("Compose must define services.llama.command") from exc
        if not isinstance(command, list) or not all(isinstance(s, str) for s in command):
            raise ValueError("Compose llama command must be an argument list")
        return command

    def read(self, profile):
        path = self.path(profile)
        return extract_settings(self._command(profile, path if path.is_file() else None))

    def save(self, profile, settings: InferenceSettings):
        """Validate candidate with Compose, then atomically install it.

        The caller must ensure the container is stopped before invoking save.
        """
        settings.validate()
        if not profile.compose_file.is_file() or not profile.env_file.is_file():
            raise FileNotFoundError("Compose or environment file missing")
        from app.runtimes.docker import DockerRuntime
        state = DockerRuntime(self.runner).container_status(profile)
        if state not in ("exited", "dead", "absent"):
            raise RuntimeError(f"Stop {profile.container_name} before changing settings (state: {state})")

        # Always derive from the ORIGINAL command, not from a prior override.
        command = replace_settings(self._command(profile), settings)
        document = {"services": {"llama": {"command": command}}}
        self.directory.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{profile.id}-", suffix=".compose.json", dir=self.directory
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(document, stream, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            # Compose validates merged configuration before anything is replaced.
            self._compose_json(profile, Path(temp_name))
            os.replace(temp_name, self.path(profile))
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        return settings


@dataclass(frozen=True)
class ConfigurationState:
    status: str
    desired: InferenceSettings
    deployed: InferenceSettings | None
    differences: tuple[str, ...] = ()
    detail: str = ""


def compare_commands(desired: list[str], deployed: list[str]) -> tuple[str, ...]:
    """Compare complete commands so unrecognized model-specific flags count."""
    if desired == deployed:
        return ()
    try:
        expected = extract_settings(desired)
        actual = extract_settings(deployed)
    except (ValueError, TypeError):
        return ("Full llama.cpp command differs",)
    names = ("context_length", "gpu_layers", "parallel", "flash_attention", "alias")
    differences = [name for name in names if getattr(expected, name) != getattr(actual, name)]
    if replace_settings(deployed, expected) != desired:
        differences.append("Other llama.cpp arguments")
    return tuple(differences)


def assess_configuration(desired: list[str], deployed: list[str] | None,
                         container_status: str) -> ConfigurationState:
    settings = extract_settings(desired)
    if container_status == "absent":
        return ConfigurationState("not_deployed", settings, None,
                                  detail="No container exists; settings apply on first start")
    if deployed is None:
        return ConfigurationState("unknown", settings, None,
                                  detail="Unable to read deployed command")
    differences = compare_commands(desired, deployed)
    try:
        actual = extract_settings(deployed)
    except (ValueError, TypeError):
        actual = None
    if differences:
        return ConfigurationState("pending", settings, actual, differences,
                                  "Existing container differs from desired Compose command")
    return ConfigurationState("in_sync", settings, actual)


def _read_container_command(inspected: dict) -> list[str] | None:
    command = inspected.get("Config", {}).get("Cmd")
    if isinstance(command, list) and all(isinstance(value, str) for value in command):
        return command
    return None


def _configuration_state(self, profile):
    from app.runtimes.docker import DockerRuntime
    docker = DockerRuntime(self.runner)
    desired = self._command(profile, self.path(profile) if self.path(profile).is_file() else None)
    state = docker.container_status(profile)
    if state == "absent":
        return assess_configuration(desired, None, state)
    inspected = docker.inspect(profile)
    return assess_configuration(desired, _read_container_command(inspected), state)


InferenceConfiguration.configuration_state = _configuration_state
