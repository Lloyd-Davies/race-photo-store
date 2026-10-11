"""Safety and integrity checks for the private measurement harness."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('benchmark', Path(__file__).parents[1] / 'benchmark-workflow.py')
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class BenchmarkSafetyTests(unittest.TestCase):
    def test_os_lock_rejects_second_experiment_and_releases(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(benchmark, 'PRIVATE', Path(directory)):
            with benchmark.experiment_lock():
                with self.assertRaises((RuntimeError, BlockingIOError)):
                    with benchmark.experiment_lock():
                        self.fail('Concurrent experiment accepted')
            with benchmark.experiment_lock():
                pass

    def test_independent_integrity_detects_truncation_with_same_presence(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory) / 'source', Path(directory) / 'server'
            first.write_bytes(b'jpeg-content')
            second.write_bytes(first.read_bytes())
            self.assertEqual(benchmark.digest(first), benchmark.digest(second))
            second.write_bytes(b'')
            self.assertTrue(second.exists())
            self.assertNotEqual(benchmark.digest(first), benchmark.digest(second))

    def test_low_headroom_refuses_work(self):
        with patch.object(benchmark.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 0})()):
            with self.assertRaisesRegex(RuntimeError, 'headroom'):
                benchmark.headroom(1)


if __name__ == '__main__':
    unittest.main()
