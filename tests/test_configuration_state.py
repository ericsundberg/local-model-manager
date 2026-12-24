import unittest
from app.inference_settings import assess_configuration, compare_commands

BASE = ['--model','/models/a.gguf','--ctx-size','131072','--n-gpu-layers','99',
        '--parallel','1','--flash-attn','auto','--jinja','--alias','models/a.gguf']

class ConfigurationStateTests(unittest.TestCase):
    def test_matching(self):
        self.assertEqual(assess_configuration(BASE, BASE[:], 'running').status, 'in_sync')

    def test_pending_context(self):
        old = BASE[:]
        old[old.index('--ctx-size') + 1] = '8192'
        state = assess_configuration(BASE, old, 'exited')
        self.assertEqual(state.status, 'pending')
        self.assertIn('context_length', state.differences)

    def test_pending_extra_flag(self):
        self.assertIn('Other llama.cpp arguments', compare_commands(BASE, BASE + ['--verbose']))

    def test_absent(self):
        self.assertEqual(assess_configuration(BASE, None, 'absent').status, 'not_deployed')

    def test_unknown(self):
        self.assertEqual(assess_configuration(BASE, None, 'running').status, 'unknown')

    def test_stopped_but_matching(self):
        self.assertEqual(assess_configuration(BASE, BASE, 'exited').status, 'in_sync')

    def test_malformed_deployed(self):
        state = assess_configuration(BASE, ['--model', '/models/a.gguf'], 'running')
        self.assertEqual(state.status, 'pending')
        self.assertIsNone(state.deployed)

if __name__ == '__main__':
    unittest.main()
