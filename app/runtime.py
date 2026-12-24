"""Profile-aware runtime orchestration (backend-only, no GTK dependencies)."""
from app.config import ProfileStore
from app.runtimes.docker import DockerRuntime


class RuntimeController:
    def __init__(self, profiles=None, docker=None):
        self.profiles = profiles if profiles is not None else ProfileStore()
        self.docker = docker if docker is not None else DockerRuntime()

    def all_profiles(self):
        return self.profiles.all()

    def status(self, profile_id: str) -> str:
        return self.docker.status(self.profiles.get(profile_id))

    def start(self, profile_id: str, *, wait: bool = False, timeout: float = 180) -> str:
        return self.docker.start(self.profiles.get(profile_id), wait=wait, timeout=timeout)

    def stop(self, profile_id: str) -> str:
        return self.docker.stop(self.profiles.get(profile_id))

    def restart(self, profile_id: str, *, wait: bool = False, timeout: float = 180) -> str:
        return self.docker.restart(self.profiles.get(profile_id), wait=wait, timeout=timeout)
