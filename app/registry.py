
"""Persistent registry for local GGUF models."""

from app.paths import user_config_dir
import json
import os
import tempfile
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = user_config_dir()
REGISTRY_FILE = CONFIG_DIR / "models.json"


class ModelRegistry:
    def __init__(self, path=REGISTRY_FILE):
        self.path = Path(path)
        self.models = []
        self.load()

    def load(self):
        if not self.path.exists():
            self.models = []
            return

        data = json.loads(self.path.read_text(encoding="utf-8"))

        if not isinstance(data, list):
            raise ValueError("Model registry must contain a JSON array")

        self.models = data

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)

        fd, temporary = tempfile.mkstemp(
            prefix=".models-",
            suffix=".json",
            dir=self.path.parent,
        )

        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(self.models, stream, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())

            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def add(self, file_path):
        path = Path(file_path).expanduser().resolve()

        if not path.is_file():
            raise ValueError("Model file does not exist")

        if path.suffix.lower() != ".gguf":
            raise ValueError("Only GGUF files are supported")

        if any(model["path"] == str(path) for model in self.models):
            raise ValueError("This model is already registered")

        used_ports = {
            model.get("port")
            for model in self.models
        }

        port = 8001
        while port in used_ports:
            port += 1

        model = {
            "id": os.urandom(8).hex(),
            "name": path.stem,
            "path": str(path),
            "format": "GGUF",
            "runtime": "llama.cpp",
            "context_length": 131072,
            "port": port,
            "gpu_layers": -1,
        }

        self.models.append(model)

        try:
            self.save()
        except Exception:
            self.models.remove(model)
            raise

        return model

    def remove(self, model_id):
        original = list(self.models)

        self.models = [
            model for model in self.models
            if model["id"] != model_id
        ]

        if len(self.models) == len(original):
            return False

        try:
            self.save()
        except Exception:
            self.models = original
            raise

        return True

    def all(self):
        return list(self.models)
