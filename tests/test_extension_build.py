from __future__ import annotations

import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

BUILD_SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "build_extension.py"


class ExtensionBuildTests(unittest.TestCase):
    def test_leaves_out_hidden_and_developer_files(self):
        spec = importlib.util.spec_from_file_location("build_extension", BUILD_SCRIPT)
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        packaged = {"__init__.py", "docs/guide.md", "insomniac_asset_io/core/iso.py"}
        left_out = {
            ".mypy_cache/3.13/cache.json",
            ".venv/Lib/site-packages/module.py",
            ".vscode/settings.json",
            "insomniac_asset_io/.idea/workspace.xml",
            "insomniac_asset_io/__pycache__/iso.pyc",
            ".gitignore",
            "tests/test_iso.py",
            "debug.log",
        }
        with tempfile.TemporaryDirectory() as temporary:
            # A hidden folder above the project must not exclude everything.
            root = Path(temporary) / ".worktrees" / "project"
            for name in packaged | left_out:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("content", encoding="utf-8")
            output = root / "dist" / "extension.zip"
            with (
                mock.patch.object(build, "ROOT", root),
                mock.patch.object(build, "OUTPUT", output),
                mock.patch("builtins.print"),
            ):
                build.main()
            with zipfile.ZipFile(output) as archive:
                names = set(archive.namelist())

        self.assertEqual(names, packaged)


if __name__ == "__main__":
    unittest.main()
