"""Load and validate independent model execution profiles."""
import json
from pathlib import Path
from app.paths import user_config_dir
from app.models import ModelProfile

PROFILE_DIR = user_config_dir() / "profiles"


class ProfileStore:
    def __init__(self, directory: Path = PROFILE_DIR):
        self.directory = Path(directory)

    def all(self) -> list[ModelProfile]:
        profiles = []
        ids = set()
        ports = set()
        containers = set()
        for path in sorted(self.directory.glob("*.json")):
            try:
                profile = ModelProfile.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid profile {path}: {exc}") from exc
            if profile.id in ids or profile.port in ports or profile.container_name in containers:
                raise ValueError(f"Duplicate ID, port, or container in {path}")
            ids.add(profile.id)
            ports.add(profile.port)
            containers.add(profile.container_name)
            profiles.append(profile)
        return profiles

    def get(self, profile_id: str) -> ModelProfile:
        for profile in self.all():
            if profile.id == profile_id:
                return profile
        raise KeyError(f"Unknown model profile: {profile_id}")
