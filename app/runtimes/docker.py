"""Manage existing, explicitly configured Docker Compose deployments."""
import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from app.models import ModelProfile
from app.process import run_command


class DockerRuntime:
    def __init__(self, runner=run_command):
        self.runner = runner

    def _compose(self, profile: ModelProfile, *action: str, timeout: float = 60) -> str:
        if not profile.compose_file.is_file():
            raise FileNotFoundError(f"Compose file not found: {profile.compose_file}")
        if not profile.env_file.is_file():
            raise FileNotFoundError(f"Environment file not found: {profile.env_file}")
        from app.inference_settings import override_path
        args = ["docker", "compose", "-f", str(profile.compose_file)]
        managed = override_path(profile)
        if managed.is_file():
            args.extend(["-f", str(managed)])
        args.extend(["--env-file", str(profile.env_file), *action])
        return self.runner(args, timeout=timeout)

    def inspect(self, profile: ModelProfile) -> dict:
        output = self.runner(["docker", "inspect", profile.container_name], timeout=15)
        data = json.loads(output)
        if not isinstance(data, list) or not data:
            raise ValueError("Unexpected Docker inspect response")
        return data[0]

    def container_status(self, profile: ModelProfile) -> str:
        try:
            state = self.inspect(profile).get("State", {})
            return str(state.get("Status", "unknown"))
        except Exception as exc:
            # Only a genuinely missing container should be treated as absent.
            # Docker daemon and permission failures must remain visible.
            from app.process import CommandError
            if isinstance(exc, CommandError) and "no such object" in str(exc).lower():
                return "absent"
            raise

    def is_ready(self, profile: ModelProfile) -> bool:
        try:
            with urlopen(f"http://127.0.0.1:{profile.port}/health", timeout=2) as response:
                payload = json.load(response)
                return response.status == 200 and payload.get("status") == "ok"
        except (OSError, URLError, HTTPError, ValueError):
            return False

    def status(self, profile: ModelProfile) -> str:
        state = self.container_status(profile)
        if state == "running":
            return "ready" if self.is_ready(profile) else "starting"
        if state == "restarting":
            return "starting"
        if state in ("created", "exited", "dead", "absent"):
            return "stopped"
        return state

    def start(self, profile: ModelProfile, wait: bool = False, timeout: float = 180) -> str:
        if not profile.model_path.is_file():
            raise FileNotFoundError(f"GGUF file not found: {profile.model_path}")
        self._compose(profile, "up", "-d", timeout=90)
        if not wait:
            return self.status(profile)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            current = self.status(profile)
            if current == "ready":
                return current
            if current == "stopped":
                raise RuntimeError(f"Container {profile.container_name} stopped during startup")
            time.sleep(2)
        raise TimeoutError(f"Model {profile.id} did not become ready within {timeout}s")

    def stop(self, profile: ModelProfile) -> str:
        self._compose(profile, "stop", timeout=90)
        return self.status(profile)

    def restart(self, profile: ModelProfile, wait: bool = False, timeout: float = 180) -> str:
        self.stop(profile)
        return self.start(profile, wait=wait, timeout=timeout)
