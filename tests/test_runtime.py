"""Tests that require neither Docker nor GTK."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from app.config import ProfileStore
from app.models import ModelProfile
from app.runtimes.docker import DockerRuntime
from app.runtime import RuntimeController


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.gguf = root / "model.gguf"
        self.gguf.touch()
        self.compose = root / "compose.yaml"
        self.compose.write_text("services: {}\n")
        self.env = root / ".env"
        self.env.touch()
        self.profile = ModelProfile.from_dict({
            "id": "test", "name": "Test", "model_path": str(self.gguf),
            "compose_file": str(self.compose), "env_file": str(self.env),
            "container_name": "test-container", "port": 8123, "alias": "test"
        })

    def tearDown(self):
        self.tmp.cleanup()

    def test_compose_command(self):
        runner = Mock(return_value="")
        docker = DockerRuntime(runner)
        docker._compose(self.profile, "stop")
        runner.assert_called_once_with([
            "docker", "compose", "-f", str(self.compose), "--env-file", str(self.env), "stop"
        ], timeout=60)

    def test_inspect(self):
        runner = Mock(return_value=json.dumps([{"State": {"Status": "running"}}]))
        docker = DockerRuntime(runner)
        self.assertEqual(docker.container_status(self.profile), "running")

    def test_profile_store(self):
        directory = Path(self.tmp.name) / "profiles"
        directory.mkdir()
        (directory / "test.json").write_text(json.dumps({
            "id": "test", "name": "Test", "model_path": str(self.gguf),
            "compose_file": str(self.compose), "env_file": str(self.env),
            "container_name": "test-container", "port": 8123, "alias": "test"
        }))
        store = ProfileStore(directory)
        self.assertEqual(store.get("test").context_length, 131072)
        self.assertEqual(RuntimeController(profiles=store).all_profiles()[0].id, "test")


if __name__ == "__main__":
    unittest.main()
