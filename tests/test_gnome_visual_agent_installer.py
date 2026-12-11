"""Regression tests for the CI-only accessible installer controls."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


AGENT_PATH = Path(__file__).resolve().parents[1] / "scripts/gnome-visual-test-agent.py"
sys.path.insert(0, str(AGENT_PATH.parents[1] / "scripts"))
spec = importlib.util.spec_from_file_location("visual_agent", AGENT_PATH)
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)
host_spec = importlib.util.spec_from_file_location(
    "qemu_interactive", AGENT_PATH.parents[1] / "scripts/qemu-interactive-installer.py"
)
host = importlib.util.module_from_spec(host_spec)
host_spec.loader.exec_module(host)


class State:
    def __init__(self, names):
        self.names = set(names)

    def contains(self, value):
        return value in self.names


class Action:
    def __init__(self, count=1, succeeds=True):
        self.nActions = count
        self.succeeds = succeeds
        self.calls = 0

    def doAction(self, index):
        self.calls += 1
        return self.succeeds and index == 0


class Node:
    def __init__(self, name, role, *, states=(), children=(), actions=0):
        self.name = name
        self.role = role
        self.states = set(states)
        self.children = list(children)
        self.action = Action(actions)

    def getRoleName(self):
        return self.role

    def getState(self):
        return State(self.states)

    def getChildCount(self):
        return len(self.children)

    def getChildAtIndex(self, index):
        return self.children[index]

    def queryAction(self):
        return self.action


class InstallerAccessibilityTests(unittest.TestCase):
    def setUp(self):
        self.pyatspi = types.SimpleNamespace(
            STATE_ACTIVE="active", STATE_SHOWING="showing", STATE_ENABLED="enabled",
            STATE_CHECKED="checked", STATE_SELECTED="selected", STATE_PRESSED="pressed",
        )
        self.button = Node("Next", "push button", states={"showing", "enabled"}, actions=1)
        self.label = Node("Choose your language", "label", states={"showing"})
        self.window = Node(
            "Ubuntu Desktop Bootstrap", "frame", states={"showing", "active"},
            children=[self.label, self.button],
        )
        self.nodes = [self.window, self.label, self.button]
        self.patchers = [
            patch.dict(sys.modules, {"pyatspi": self.pyatspi}),
            patch.object(agent, "_accessible_nodes", side_effect=lambda: iter(self.nodes)),
            patch.object(agent, "_is_showing", side_effect=lambda node: "showing" in node.states),
        ]
        for patcher in self.patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_exact_visible_enabled_action_in_active_installer_window(self):
        result = agent._installer_action("next", "language")
        self.assertEqual(result["window"], "Ubuntu Desktop Bootstrap")
        self.assertEqual(result["page_marker"], "choose your language")
        self.assertEqual(result["button"], "Next")
        self.assertEqual(self.button.action.calls, 1)

    def test_localized_upstream_welcome_title_is_a_known_installer_window(self):
        self.window.name = "Добро пожаловать\nв Ubuntu"
        result = agent._installer_action("next", "language")
        self.assertEqual(result["window"], "Добро пожаловать\nв Ubuntu")
        self.assertEqual(result["page_marker"], "choose your language")
        self.assertEqual(self.button.action.calls, 1)

    def test_exact_localzet_shell_title_is_allowed_only_with_installer_page(self):
        self.window.name = "Localzet OS"
        result = agent._installer_action("next", "language")
        self.assertEqual(result["window"], "Localzet OS")
        self.assertEqual(result["page_marker"], "choose your language")
        self.assertEqual(self.button.action.calls, 1)

    def test_exact_skip_button_advances_the_installer_update_page(self):
        self.window.name = "Localzet OS"
        self.button.name = "Пропустить"
        self.label.name = "Доступно обновление для программы установки"
        result = agent._installer_action("next", "installer-update")
        self.assertEqual(result["page_marker"], "доступно обновление для программы установки")
        self.assertEqual(result["button"], "Пропустить")
        self.assertEqual(self.button.action.calls, 1)

    def test_try_install_page_advances_with_next_without_clicking_radio_option(self):
        self.label.name = "Попробовать или установить Ubuntu"
        result = agent._installer_action("next", "try-install")
        self.assertEqual(result["page_marker"], "попробовать или установить")
        self.assertEqual(result["button"], "Next")
        self.assertEqual(self.button.action.calls, 1)

    def test_selected_interactive_install_mode_advances_with_next(self):
        self.label.name = "Как Вы хотели бы установить Ubuntu? Интерактивная установка"
        result = agent._installer_action("next", "installation-mode")
        self.assertEqual(result["page_marker"], "интерактивная установка")
        self.assertEqual(result["button"], "Next")
        self.assertEqual(self.button.action.calls, 1)

    def test_applications_page_uses_exact_localized_heading(self):
        self.label.name = "Какие приложения хотели бы установить для начала?"
        result = agent._installer_action("next", "applications")
        self.assertEqual(result["page_marker"], "какие приложения хотели бы установить")
        self.assertEqual(result["button"], "Next")

    def test_storage_page_advances_only_through_next_to_disk_chooser(self):
        self.label.name = "Настройка диска"
        result = agent._installer_action("next", "storage")
        self.assertEqual(result["page_marker"], "настройка диска")
        self.assertEqual(result["button"], "Next")
        self.assertNotIn("erase-mode", agent.INSTALLER_ACTIONS)

    def test_filesystem_encryption_page_uses_only_next_without_selecting_encryption(self):
        self.label.name = "Файловая система и шифрование"
        unencrypted = Node("Без шифрования", "radio button",
                           states={"showing", "checked"})
        encrypted = Node("Использовать шифрование с паролем", "radio button",
                         states={"showing"})
        self.window.children.extend((unencrypted, encrypted))
        self.nodes.extend((unencrypted, encrypted))
        result = agent._installer_action("next", "filesystem-encryption")
        self.assertEqual(result["page_marker"], "файловая система и шифрование")
        self.assertEqual(result["button"], "Next")
        self.assertEqual(result["selected_option"], "без шифрования")

    def test_filesystem_encryption_page_stops_without_proven_safe_selection(self):
        self.label.name = "Файловая система и шифрование"
        unencrypted = Node("Без шифрования", "radio button", states={"showing"})
        encrypted = Node("Использовать шифрование с паролем", "radio button",
                         states={"showing", "checked"})
        self.window.children.extend((unencrypted, encrypted))
        self.nodes.extend((unencrypted, encrypted))
        with self.assertRaisesRegex(RuntimeError, "cannot confirm unencrypted"):
            agent._installer_action("next", "filesystem-encryption")
        self.assertEqual(self.button.action.calls, 0)

    def test_filesystem_encryption_page_accepts_pressed_toggle_state(self):
        self.label.name = "Файловая система и шифрование"
        unencrypted = Node("Без шифрования", "toggle button",
                           states={"showing", "pressed"})
        encrypted = Node("Использовать шифрование с паролем", "toggle button",
                         states={"showing"})
        self.window.children.extend((unencrypted, encrypted))
        self.nodes.extend((unencrypted, encrypted))
        result = agent._installer_action("next", "filesystem-encryption")
        self.assertEqual(result["selected_option"], "без шифрования")

    def test_zero_duplicate_disabled_or_hidden_actions_fail_closed(self):
        cases = (
            ([Node("Continue", "push button", states={"showing", "enabled"}, actions=0)],
             "found 0"),
            ([self.button, Node("Continue", "push button", states={"showing", "enabled"}, actions=1)],
             "found 2"),
            ([Node("Next", "push button", states={"showing"}, actions=1)], "found 0"),
            ([Node("Next", "push button", states={"enabled"}, actions=1)], "found 0"),
        )
        for buttons, message in cases:
            with self.subTest(message=message):
                self.window.children = [self.label, *buttons]
                self.nodes = [self.window, self.label, *buttons]
                with self.assertRaisesRegex(RuntimeError, message):
                    agent._installer_action("next", "language")

    def test_wrong_window_page_or_ambiguous_active_window_fails_closed(self):
        self.window.name = "Files"
        with self.assertRaisesRegex(RuntimeError, "not the Ubuntu"):
            agent._installer_action("next", "language")
        self.window.name = "Ubuntu Desktop Bootstrap"
        self.label.name = "Welcome"
        with self.assertRaisesRegex(RuntimeError, "does not expose"):
            agent._installer_action("next", "language")
        self.label.name = "Choose your language"
        other = Node("Ubuntu Desktop Bootstrap", "window", states={"showing", "active"})
        self.nodes = [self.window, self.label, self.button, other]
        with self.assertRaisesRegex(RuntimeError, "one active installer window"):
            agent._installer_action("next", "language")

    def test_protocol_rejects_unapproved_or_mismatched_actions(self):
        self.assertEqual(
            agent.validate_request({"id": 1, "op": "installer_action",
                                    "args": {"action": "next", "page": "language"}}),
            (1, "installer_action", {"action": "next", "page": "language"}),
        )
        for action, page in (("confirm", "confirmation"), ("erase-mode", "language"),
                             ("try-install", "try-install"),
                             ("interactive-install", "installation-mode"),
                             ("next", "confirmation")):
            with self.subTest(action=action, page=page):
                with self.assertRaises(agent.RequestError):
                    agent.validate_request({"id": 2, "op": "installer_action",
                                            "args": {"action": action, "page": page}})

    def test_control_agent_is_only_installed_for_visual_test_live(self):
        root = AGENT_PATH.parents[1]
        customizer = (root / "packaging/live/customize-rootfs.sh").read_text()
        service = (root / "packaging/live/localzet-visual-test-agent.service").read_text()
        self.assertIn('if [[ "${LOCALZET_LIVE_VISUAL_TEST:-0}" == 1 ]]; then', customizer)
        self.assertIn("ConditionKernelCommandLine=boot=casper", service)
        self.assertIn("ConditionKernelCommandLine=localzet.visual-test=1", service)
        self.assertIn("ConditionPathExists=/usr/lib/localzet/gnome-visual-test-agent.py", service)

    def test_guest_and_host_share_the_same_exact_action_contract(self):
        self.assertEqual(agent.INSTALLER_ACTIONS, host.ACCESSIBLE_ACTION_BUTTONS)
        self.assertEqual(agent.INSTALLER_ACTION_PAGES, host.ACCESSIBLE_ACTION_PAGES)
        for page, markers in agent.INSTALLER_PAGES.items():
            self.assertEqual(set(markers), set(host.SCREENS[page]), page)


if __name__ == "__main__":
    unittest.main()
