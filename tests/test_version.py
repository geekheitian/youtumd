import unittest
from pathlib import Path

from libs.version import get_package_version


class VersionTests(unittest.TestCase):
    def test_matches_pyproject(self):
        get_package_version.cache_clear()
        version = get_package_version()
        self.assertEqual(version, "0.3.0")
        pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
        self.assertIn(f'version = "{version}"', pyproject.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
