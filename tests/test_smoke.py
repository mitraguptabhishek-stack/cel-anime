"""Smoke tests for the Cel package."""

import unittest

import cel


class TestSmoke(unittest.TestCase):
    def test_package_has_version(self) -> None:
        self.assertIsInstance(cel.__version__, str)
        self.assertTrue(len(cel.__version__) > 0)


if __name__ == "__main__":
    unittest.main()
