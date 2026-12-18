import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.application.personal_plan import personal_plan_path
from app.core.config import PROJECT_ROOT, AppSettings, config_file


class ExternalConfigTests(unittest.TestCase):
    def test_external_settings_and_plan_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings_file = root / "settings.yaml"
            settings_file.write_text("app:\n  timezone: UTC\n  offline: true\n", encoding="utf-8")
            plan_file = root / "plan.md"
            env_file = root / "runtime.env"
            env_file.touch()
            with patch.dict(
                "os.environ",
                {"PERSONAL_OPS_CONFIG_DIR": str(root), "PERSONAL_OPS_PLAN_PATH": str(plan_file)},
                clear=True,
            ):
                self.assertEqual(config_file("settings.yaml"), settings_file)
                self.assertEqual(config_file("missing.yaml"), PROJECT_ROOT / "config" / "missing.yaml")
                self.assertTrue(AppSettings.from_sources(env_file=env_file).offline)
                self.assertEqual(personal_plan_path(), plan_file)

    def test_local_runtime_config_cannot_point_inside_checkout(self):
        with patch.dict("os.environ", {"PERSONAL_OPS_CONFIG_DIR": str(PROJECT_ROOT / "config")}):
            with self.assertRaisesRegex(ValueError, "outside the repository"):
                config_file("settings.yaml")
