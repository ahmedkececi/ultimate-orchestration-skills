import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _test_env

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "qb-benchmarks" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from config_folder import config_dir


class ConfigFolderTests(unittest.TestCase):
    def test_config_stays_outside_the_real_home(self):
        expected = Path(os.environ["XDG_CONFIG_HOME"]) / "quebee"
        actual = config_dir().resolve()
        self.assertFalse(actual.is_relative_to(_test_env.REAL_HOME), actual)
        self.assertEqual(actual, expected.resolve())

        child = subprocess.check_output([
            sys.executable, "-I", "-B", "-c",
            "import json, sys; sys.path.insert(0, sys.argv[1]); from config_folder import config_dir;"
            " print(json.dumps(str(config_dir())))",
            str(SCRIPTS),
        ], text=True, encoding="utf-8")
        self.assertEqual(Path(json.loads(child)).resolve(), actual)


if __name__ == "__main__":
    unittest.main()
