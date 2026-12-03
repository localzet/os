import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "apps/localzet-gaming/localzet-game-run"
SPEC = importlib.util.spec_from_loader(
    "localzet_game_run", SourceFileLoader("localzet_game_run", str(LAUNCHER)),
)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class GamingLauncherTests(unittest.TestCase):
    def test_command_is_passed_without_shell_and_power_profile_is_temporary(self):
        calls = []

        def execute(command, *, check):
            calls.append((command, check))
            return SimpleNamespace(returncode=23)

        result = MODULE.run(
            ["--profile", "performance", "--", "gamemoderun", "/games/a game", "--flag"],
            which=lambda name: "/usr/bin/powerprofilesctl" if name == "powerprofilesctl" else None,
            execute=execute,
        )
        self.assertEqual(result, 23)
        self.assertEqual(calls, [(
            [
                "/usr/bin/powerprofilesctl", "launch", "--profile", "performance",
                "--reason", "Localzet game session", "--appid", "com.localzet.OSGame",
                "--", "gamemoderun", "/games/a game", "--flag",
            ],
            False,
        )])

    def test_power_saver_can_be_selected_for_a_low_power_session(self):
        command = MODULE.command_for("powerprofilesctl", "power-saver", ["game"])
        self.assertEqual(command[3], "power-saver")
        self.assertEqual(command[-1], "game")

    def test_missing_separator_or_command_fails_closed(self):
        self.assertEqual(MODULE.run(["game"], which=lambda _name: None), 2)
        with patch.object(MODULE.argparse.ArgumentParser, "error", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                MODULE.run(["--profile", "performance", "--"])

    def test_missing_power_profiles_service_tool_is_reported(self):
        self.assertEqual(
            MODULE.run(["--", "game"], which=lambda _name: None),
            127,
        )

    def test_desktop_package_installs_runner_as_an_executable(self):
        builder = (ROOT / "scripts/build-desktop-deb.sh").read_text()
        self.assertIn('install -m 0755 "$repo/apps/localzet-gaming/localzet-game-run"', builder)
        self.assertIn('"$pkg/usr/bin/localzet-game-run"', builder)


if __name__ == "__main__":
    unittest.main()
