import tempfile
import unittest
from pathlib import Path
from app.resources import MIB, assess_model_memory


class MemoryAssessmentTests(unittest.TestCase):
    def test_sufficient_memory_is_not_guarantee(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / 'model.gguf'
            with model.open('wb') as handle:
                handle.truncate(3 * MIB)
            result = assess_model_memory(model, 6 * MIB, reserve_mib=1)
            self.assertFalse(result.warning)
            self.assertEqual(result.model_mib, 3)

    def test_insufficient_memory_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / 'model.gguf'
            with model.open('wb') as handle:
                handle.truncate(5 * MIB)
            result = assess_model_memory(model, 4 * MIB, reserve_mib=1)
            self.assertTrue(result.warning)

    def test_unknown_memory_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / 'model.gguf'
            model.touch()
            self.assertTrue(assess_model_memory(model, None).warning)

    def test_missing_model_raises(self):
        with self.assertRaises(FileNotFoundError):
            assess_model_memory(Path('/nonexistent/local-model-manager-gguf'), 0)
