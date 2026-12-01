import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class RuntimeConfigTests(unittest.TestCase):
    def test_reader_and_writer_use_separate_file_credentials(self):
        spec = importlib.util.spec_from_file_location('runtime', ROOT / 'docker/runtime.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            secret = Path(folder) / 'password'
            secret.write_text('x@:/ secret\n')
            for role in ('reader', 'writer'):
                env = {'GUILDIT_DATABASE_ROLE': role, 'GUILDIT_DATABASE_PASSWORD_FILE': str(secret),
                       'GUILDIT_QDRANT_API_KEY_FILE': str(secret)}
                actual = module.configured_environment(env)
                self.assertEqual(actual['GUILDIT_POSTGRES_DSN'], f'postgresql://guildit_{role}:x%40%3A%2F%20secret@db:5432/guildit')
                self.assertEqual(actual['GUILDIT_QDRANT_API_KEY'], 'x@:/ secret')
                self.assertNotIn('GUILDIT_POSTGRES_DSN', env)

    def test_unknown_role_is_rejected(self):
        spec = importlib.util.spec_from_file_location('runtime', ROOT / 'docker/runtime.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with self.assertRaises(ValueError):
            module.configured_environment({'GUILDIT_DATABASE_ROLE': 'postgres'})
