"""Scripts print names in any language, also into a Windows pipe with an old code page."""

from pathlib import Path
import unittest

import _test_env  # noqa: F401

SCRIPTS = Path(__file__).resolve().parent.parent / "skills/qb-benchmarks/scripts"


class StdioTests(unittest.TestCase):
    def test_every_command_switches_its_output_to_utf8(self):
        for path in sorted(SCRIPTS.glob("*.py")):
            source = path.read_text(encoding="utf-8")
            if "def main(" in source and "print(" in source:
                with self.subTest(script=path.name):
                    self.assertIn("_configure_stdio()", source.split("def main(", 1)[1])


if __name__ == "__main__":
    unittest.main()
