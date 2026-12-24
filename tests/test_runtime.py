"""Tests that require neither Docker nor GTK."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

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

    def test_status_transitions(self):
        docker = DockerRuntime(Mock())
        with patch.object(docker, "container_status", return_value="running"):
            with patch.object(docker, "is_ready", return_value=False):
                self.assertEqual(docker.status(self.profile), "starting")
            with patch.object(docker, "is_ready", return_value=True):
                self.assertEqual(docker.status(self.profile), "ready")
        with patch.object(docker, "container_status", return_value="exited"):
            self.assertEqual(docker.status(self.profile), "stopped")

    def test_start_waits_for_ready(self):
        docker = DockerRuntime(Mock(return_value=""))
        with patch.object(docker, "status", side_effect=["starting", "ready"]):
            with patch("app.runtimes.docker.time.sleep"):
                self.assertEqual(docker.start(self.profile, wait=True), "ready")

    def test_stop_calls_compose(self):
        runner = Mock(return_value="")
        docker = DockerRuntime(runner)
        with patch.object(docker, "status", return_value="stopped"):
            self.assertEqual(docker.stop(self.profile), "stopped")
        self.assertIn("stop", runner.call_args.args[0])

    def test_start_missing_model(self):
        self.gguf.unlink()
        docker = DockerRuntime(Mock())
        with self.assertRaises(FileNotFoundError):
            docker.start(self.profile)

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
