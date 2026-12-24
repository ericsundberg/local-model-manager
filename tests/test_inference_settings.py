"""Inference settings tests: no Docker daemon or GTK required."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.models import ModelProfile
from app.inference_settings import (
    InferenceConfiguration, InferenceSettings, extract_settings, replace_settings,
)
from app.runtimes.docker import DockerRuntime

BASE_COMMAND = [
    "--model", "/models/model.gguf", "--host", "0.0.0.0", "--port", "8080",
    "--ctx-size", "131072", "--n-gpu-layers", "99", "--parallel", "1",
    "--flash-attn", "auto", "--chat-template-kwargs", '{"enable_thinking":false}',
    "--alias", "models/qwen.gguf",
]


class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, args, timeout=30):
        self.calls.append(list(args))
        if args[:2] == ["docker", "inspect"]:
            return json.dumps([{"State": {"Status": "exited"}}])
        if "config" in args:
            command = BASE_COMMAND
            if args.count("-f") == 2:
                override = Path(args[[i for i, arg in enumerate(args) if arg == "-f"][1] + 1])
                command = json.loads(override.read_text())["services"]["llama"]["command"]
            return json.dumps({"services": {"llama": {"command": command}}})
        return ""


class InferenceSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        compose = root / "compose.yaml"
        compose.write_text("services: {}\n")
        env = root / ".env"
        env.touch()
        model = root / "model.gguf"
        model.touch()
        self.profile = ModelProfile.from_dict({
            "id": "qwen", "name": "Qwen", "model_path": str(model),
            "compose_file": str(compose), "env_file": str(env),
            "container_name": "llama-test", "port": 8001,
            "alias": "models/qwen.gguf",
        })
        self.runner = FakeRunner()
        self.config = InferenceConfiguration(self.runner, root / "overrides")

    def tearDown(self):
        self.tmp.cleanup()

    def test_preserves_model_specific_flags(self):
        updated = replace_settings(BASE_COMMAND, InferenceSettings(
            131072, 60, 2, "on", "models/updated.gguf"))
        self.assertIn("--chat-template-kwargs", updated)
        self.assertEqual(updated[updated.index("--ctx-size") + 1], "131072")
        self.assertEqual(updated[updated.index("--parallel") + 1], "2")
        self.assertEqual(extract_settings(updated).gpu_layers, 60)

    def test_save_and_read_effective_override(self):
        settings = InferenceSettings(131072, 75, 2, "auto", "models/qwen.gguf")
        self.config.save(self.profile, settings)
        self.assertEqual(self.config.read(self.profile), settings)
        override = self.config.path(self.profile)
        self.assertTrue(override.is_file())
        docker = DockerRuntime(self.runner)
        with patch("app.inference_settings.override_path", return_value=override):
            docker._compose(self.profile, "up", "-d")
        self.assertIn(str(override), self.runner.calls[-1])
        self.assertIn("-f", self.runner.calls[-1])

    def test_reject_invalid_values(self):
        with self.assertRaises(ValueError):
            InferenceSettings(0, 99, 1, "auto", "model").validate()
        with self.assertRaises(ValueError):
            InferenceSettings(131072, 99, 1, "invalid", "model").validate()

    def test_reject_running_container(self):
        original = self.runner
        class RunningRunner(FakeRunner):
            def __call__(self, args, timeout=30):
                if args[:2] == ["docker", "inspect"]:
                    return json.dumps([{"State": {"Status": "running"}}])
                return super().__call__(args, timeout)
        self.config.runner = RunningRunner()
        with self.assertRaises(RuntimeError):
            self.config.save(self.profile, InferenceSettings(131072, 99, 1, "auto", "model"))
        self.assertFalse(self.config.path(self.profile).exists())

    def test_failed_compose_validation_does_not_replace_existing_override(self):
        good = InferenceSettings(131072, 99, 1, "auto", "models/qwen.gguf")
        self.config.save(self.profile, good)
        original = self.config.path(self.profile).read_bytes()
        class FailingRunner(FakeRunner):
            def __call__(self, args, timeout=30):
                if "config" in args and args.count("-f") == 2:
                    raise RuntimeError("Compose validation failed")
                return super().__call__(args, timeout)
        self.config.runner = FailingRunner()
        with self.assertRaises(RuntimeError):
            self.config.save(self.profile, InferenceSettings(131072, 88, 1, "auto", "models/qwen.gguf"))
        self.assertEqual(self.config.path(self.profile).read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
