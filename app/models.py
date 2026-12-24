"""Validated model execution profiles."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ModelProfile:
    id: str
    name: str
    model_path: Path
    compose_file: Path
    env_file: Path
    container_name: str
    port: int
    alias: str
    context_length: int = 131072
    gpu_layers: int = 99
    backend: str = "docker-compose"

    @classmethod
    def from_dict(cls, data: dict) -> "ModelProfile":
        required = ("id", "name", "model_path", "compose_file", "env_file", "container_name", "port", "alias")
        missing = [key for key in required if key not in data]
        if missing:
            raise ValueError(f"Missing profile fields: {', '.join(missing)}")
        if not isinstance(data["port"], int) or isinstance(data["port"], bool) or not 1 <= data["port"] <= 65535:
            raise ValueError("Profile port must be between 1 and 65535")
        if data.get("backend", "docker-compose") != "docker-compose":
            raise ValueError("Unsupported runtime backend")
        if not isinstance(data.get("context_length", 131072), int) or data.get("context_length", 131072) <= 0:
            raise ValueError("Invalid context length")
        if not isinstance(data.get("gpu_layers", 99), int) or data.get("gpu_layers", 99) < -1:
            raise ValueError("Invalid GPU layers")
        for key in ("id", "name", "container_name", "alias"):
            if not isinstance(data[key], str) or not data[key].strip():
                raise ValueError(f"Invalid {key}")
        return cls(
            id=data["id"], name=data["name"],
            model_path=Path(data["model_path"]).expanduser(),
            compose_file=Path(data["compose_file"]).expanduser(),
            env_file=Path(data["env_file"]).expanduser(),
            container_name=data["container_name"], port=data["port"],
            alias=data["alias"], context_length=data.get("context_length", 131072),
            gpu_layers=data.get("gpu_layers", 99), backend=data.get("backend", "docker-compose"),
        )
