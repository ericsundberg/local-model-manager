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
        self.provisioner = DeploymentProvisioner(self.store, self.registry,
                                                 self.root / 'deployments', runner)

    def test_existing_registry_entry_can_be_provisioned(self):
        profile = self.provisioner.create(self.model, registry_id=self.entry['id'],
                                          render_gid=987)
        self.assertEqual(profile.port, 8001)
        self.assertTrue(profile.compose_file.is_file())
        self.assertEqual(len(self.store.all()), 1)
        command = json.loads(profile.compose_file.read_text())['services']['llama']['command']
        self.assertEqual(command[command.index('--ctx-size') + 1], '131072')
        self.assertNotIn('--chat-template-kwargs', command)
        self.assertEqual(len(self.calls), 1)

    def test_invalid_compose_does_not_save_profile(self):
        def fail(args, timeout=30):
            raise RuntimeError('Invalid Compose')
        self.provisioner.runner = fail
        with self.assertRaises(RuntimeError):
            self.provisioner.create(self.model, registry_id=self.entry['id'], render_gid=987)
        self.assertEqual(self.store.all(), [])
        self.assertFalse((self.root / 'deployments' / 'qwen3-1-7b-q4-k-m').exists())

    def test_registry_port_collision_is_avoided(self):
        self.registry.models.append({'id': 'another', 'port': 8001})
        profile = self.provisioner.create(self.model, registry_id=self.entry['id'], render_gid=987)
        self.assertEqual(profile.port, 8002)

    def test_existing_profile_cannot_be_overwritten(self):
        self.provisioner.create(self.model, registry_id=self.entry['id'], render_gid=987)
        with self.assertRaises(ValueError):
            self.provisioner.create(self.model, registry_id=self.entry['id'], render_gid=987)


if __name__ == '__main__':
    unittest.main()
