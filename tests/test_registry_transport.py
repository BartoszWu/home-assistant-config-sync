"""Both registry consumers must accept large responses without unbounded reads."""
import os
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

EXPORT = Path(__file__).resolve().parents[1] / 'export'


class RegistryTransportTests(unittest.TestCase):
    def test_bounded_registry_response_size(self):
        for script in ('exporter.py', 'managed_config_exporter.py'):
            with self.subTest(script=script):
                # Stop before authentication, network access or staging writes.
                client = Mock()
                client.connect.side_effect = ConnectionAbortedError
                with patch.dict(os.environ, SUPERVISOR_TOKEN='fixture'), \
                     patch.object(sys, 'path', [str(EXPORT), *sys.path]), \
                     patch.dict(sys.modules, {'websockets.sync.client': client}), \
                     self.assertRaises(ConnectionAbortedError):
                    runpy.run_path(str(EXPORT / script))
                limit = client.connect.call_args.kwargs.get('max_size', 1024 ** 2)
                self.assertIsInstance(limit, int)
                self.assertGreaterEqual(limit, 2 * 1024 ** 2)
                self.assertLessEqual(limit, 4 * 1024 ** 2)
