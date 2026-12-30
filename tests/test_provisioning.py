
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import ProfileStore
from app.registry import ModelRegistry
from app.provisioning import DeploymentProvisioner, available_port


class ProvisioningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.model = self.root / 'Qwen3-1.7B-Q4_K_M.gguf'
        self.model.write_bytes(b'GGUF')
        self.store = ProfileStore(self.root / 'profiles')
        self.registry = ModelRegistry(self.root / 'models.json')
        self.entry = self.registry.add(self.model)
        self.calls = []

        def runner(args, timeout=30):
            self.calls.append(args)
            return '{}'

        self.provisioner = DeploymentProvisioner(
            self.store,
            self.registry,
            self.root / 'deployments',
            runner,
        )

    def test_existing_registry_entry_can_be_provisioned(self):
        profile = self.provisioner.create(
            self.model,
            registry_id=self.entry['id'],
            render_gid=987,
        )
        self.assertEqual(profile.port, 8001)
        self.assertTrue(profile.compose_file.is_file())
        self.assertEqual(len(self.store.all()), 1)
        command = json.loads(
            profile.compose_file.read_text()
        )['services']['llama']['command']
        self.assertEqual(
            command[command.index('--ctx-size') + 1],
            '131072',
        )
        self.assertNotIn('--chat-template-kwargs', command)
        self.assertEqual(len(self.calls), 1)

    def test_invalid_compose_does_not_save_profile(self):
        def fail(args, timeout=30):
            raise RuntimeError('Invalid Compose')

        self.provisioner.runner = fail
        with self.assertRaises(RuntimeError):
            self.provisioner.create(
                self.model,
                registry_id=self.entry['id'],
                render_gid=987,
            )
        self.assertEqual(self.store.all(), [])
        self.assertFalse(
            (self.root / 'deployments' / 'qwen3-1-7b-q4-k-m').exists()
        )

    def test_registry_port_collision_is_avoided(self):
        self.registry.models.append({'id': 'another', 'port': 8001})
        profile = self.provisioner.create(
            self.model,
            registry_id=self.entry['id'],
            render_gid=987,
        )
        self.assertEqual(profile.port, 8002)

    def test_existing_profile_cannot_be_overwritten(self):
        self.provisioner.create(
            self.model,
            registry_id=self.entry['id'],
            render_gid=987,
        )
        with self.assertRaises(ValueError):
            self.provisioner.create(
                self.model,
                registry_id=self.entry['id'],
                render_gid=987,
            )

    def test_remove_deployment_preserves_model_and_registry(self):
        profile = self.provisioner.create(
            self.model,
            registry_id=self.entry['id'],
            render_gid=987,
        )

        deployment_dir = profile.compose_file.parent
        profile_file = self.store.directory / f'{profile.id}.json'
        override = self.root / 'overrides' / f'{profile.id}.compose.json'
        override.parent.mkdir(parents=True)
        override.write_text('{"services": {}}')

        with patch(
            'app.inference_settings.override_path',
            return_value=override,
        ):
            self.provisioner.remove(profile.id)

        self.assertFalse(deployment_dir.exists())
        self.assertFalse(profile_file.exists())
        self.assertFalse(override.exists())

        self.assertTrue(self.model.is_file())
        self.assertEqual(
            [entry['id'] for entry in self.registry.all()],
            [self.entry['id']],
        )

        down_calls = [
            call for call in self.calls if 'down' in call
        ]
        self.assertEqual(len(down_calls), 1)
        self.assertNotIn('--volumes', down_calls[0])
        self.assertNotIn('-v', down_calls[0])
        self.assertNotIn('--rmi', down_calls[0])

        with self.assertRaises(KeyError):
            self.store.get(profile.id)

    def test_remove_deployment_preserves_files_when_compose_down_fails(self):
        profile = self.provisioner.create(
            self.model,
            registry_id=self.entry['id'],
            render_gid=987,
        )

        deployment_dir = profile.compose_file.parent
        profile_file = self.store.directory / f'{profile.id}.json'
        override = self.root / 'overrides' / f'{profile.id}.compose.json'
        override.parent.mkdir(parents=True)
        override.write_text('{"services": {}}')

        def failing_runner(args, timeout=30):
            if 'down' in args:
                raise RuntimeError('Docker Compose teardown failed')
            return '{}'

        self.provisioner.runner = failing_runner

        with patch(
            'app.inference_settings.override_path',
            return_value=override,
        ):
            with self.assertRaises(RuntimeError):
                self.provisioner.remove(profile.id)

        self.assertTrue(deployment_dir.is_dir())
        self.assertTrue(profile_file.is_file())
        self.assertTrue(override.is_file())
        self.assertTrue(self.model.is_file())

        self.assertEqual(
            [entry['id'] for entry in self.registry.all()],
            [self.entry['id']],
        )
        self.assertEqual(self.store.get(profile.id).id, profile.id)


if __name__ == '__main__':
    unittest.main()
