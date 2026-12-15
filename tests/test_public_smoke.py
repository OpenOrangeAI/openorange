"""Public smoke tests for the open-source OpenOrange CLI package."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PublicCliSmokeTest(unittest.TestCase):
    def _run_oo(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = {"PATH": "", "PYTHONPATH": str(ROOT / "src")}
        return subprocess.run(
            [sys.executable, "-m", "oo_cli", *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def test_version_matches_pyproject(self) -> None:
        version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
        result = self._run_oo("--version")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(version, result.stdout)

    def test_skill_and_references_load(self) -> None:
        skill = self._run_oo("skill")
        self.assertEqual(skill.returncode, 0, skill.stderr)
        self.assertIn("OpenOrange", skill.stdout)
        listed = self._run_oo("skill", "list")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        docs = json.loads(listed.stdout)["docs"]
        self.assertGreaterEqual(len(docs), 10)


if __name__ == "__main__":
    unittest.main()
