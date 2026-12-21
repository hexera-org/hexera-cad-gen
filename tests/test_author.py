import sys
import unittest

from data_gen.author import adapter


class AdapterTests(unittest.TestCase):
    def test_stdin_adapter(self):
        result = adapter(
            [sys.executable, "-c", "import sys; print(sys.stdin.read())"], [1], 10
        )
        self.assertEqual(result, [1])
