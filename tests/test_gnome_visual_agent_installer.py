"""Regression tests for the CI-only accessible installer controls."""
import ast
import importlib.util
import json
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import ANY, Mock, patch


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
    def __init__(self, count=1, succeeds=True, callback=None):
        self.nActions = count
        self.succeeds = succeeds
        self.callback = callback
        self.calls = 0

    def doAction(self, index):
        self.calls += 1
        if self.succeeds and index == 0 and self.callback:
            self.callback()
        return self.succeeds and index == 0


class Node:
    def __init__(self, name, role, *, states=(), children=(), actions=0, callback=None):
        self.name = name
        self.role = role
        self.states = set(states)
        self.children = list(children)
        self.action = Action(actions, callback=callback)
        self.component = None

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

    def queryComponent(self):
        return self.component


class InstallerAccessibilityTests(unittest.TestCase):
    def setUp(self):
        self.pyatspi = types.SimpleNamespace(
            STATE_ACTIVE="active", STATE_SHOWING="showing", STATE_ENABLED="enabled",
            STATE_CHECKED="checked", STATE_SELECTED="selected", STATE_PRESSED="pressed",
            STATE_INDETERMINATE="indeterminate", STATE_SENSITIVE="sensitive",
            STATE_SELECTABLE="selectable", STATE_FOCUSED="focused",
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

    def test_inactive_unique_localzet_window_receives_one_focus_request(self):
        window = Node("Localzet Installer", "frame", states={"showing"})
        focus = Mock(side_effect=lambda: window.states.add("active") or True)
        window.component = Mock(grabFocus=focus)
        with patch.object(agent, "_accessible_nodes", return_value=[window]), \
                patch.object(agent.time, "sleep"):
            result = agent._installer_chooser_window(timeout=1)

        self.assertIs(result, window)
        focus.assert_called_once_with()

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

    def test_source_onboarding_requires_the_exact_active_title_and_visible_page(self):
        with self.assertRaisesRegex(RuntimeError, "exact active Localzet OS"):
            agent._installer_action("source-next", "language")
        self.window.name = "Localzet OS"
        self.label.states.remove("showing")
        with self.assertRaisesRegex(RuntimeError, "does not expose"):
            agent._installer_action("source-next", "language")
        self.assertEqual(self.button.action.calls, 0)
        self.label.states.add("showing")
        result = agent._installer_action("source-next", "language")
        self.assertEqual(result["action"], "source-next")
        self.assertEqual(self.button.action.calls, 1)

    def test_source_onboarding_only_skips_updates_and_never_uses_install_or_storage_buttons(self):
        self.window.name = "Localzet OS"
        self.label.name = "Доступно обновление для программы установки"
        update = Node("Update", "push button", states={"showing", "enabled"}, actions=1)
        self.window.children.append(update)
        self.nodes.append(update)
        with self.assertRaisesRegex(RuntimeError, "found 0"):
            agent._installer_action("source-next", "installer-update")
        self.button.name = "Пропустить"
        result = agent._installer_action("source-next", "installer-update")
        self.assertEqual(result["button"], "Пропустить")
        self.assertEqual(update.action.calls, 0)
        self.assertEqual(self.button.action.calls, 1)
        for page in ("storage", "guided-storage", "filesystem-encryption", "confirmation"):
            with self.subTest(page=page), self.assertRaises(agent.RequestError):
                agent.validate_request({"id": 9, "op": "installer_action",
                                        "args": {"action": "source-next", "page": page}})
        with self.assertRaises(agent.RequestError):
            agent._installer_action("source-next", "storage")
        self.assertEqual(self.button.action.calls, 1)

    def test_source_onboarding_refuses_automated_or_ambiguous_installer_selection(self):
        self.window.name = "Localzet OS"
        self.label.name = "Интерактивная установка"
        interactive = Node("Интерактивная установка", "radio button", states={"showing"})
        automated = Node("Automated with Landscape", "radio button", states={"showing", "checked"})
        self.window.children.extend([interactive, automated])
        self.nodes.extend([interactive, automated])
        with self.assertRaisesRegex(RuntimeError, "interactive installation mode"):
            agent._installer_action("source-next", "installation-mode")
        interactive.states.add("checked")
        with self.assertRaisesRegex(RuntimeError, "interactive installation mode"):
            agent._installer_action("source-next", "installation-mode")
        self.assertEqual(self.button.action.calls, 0)
        automated.states.remove("checked")
        result = agent._installer_action("source-next", "installation-mode")
        self.assertEqual(result["selected_option"], "interactive")
        self.assertEqual(self.button.action.calls, 1)
        self.assertEqual(interactive.action.calls, 0)
        self.assertEqual(automated.action.calls, 0)

    def test_storage_page_refuses_next_when_alongside_is_selected(self):
        self.label.name = "Настройка диска Установить Ubuntu рядом с другими разделами"
        alongside = Node("Установить Ubuntu рядом с другими разделами", "radio button",
                         states={"showing", "selected"})
        erase = Node("Стереть диск и установить Ubuntu Предупреждение: будут удалены все данные",
                     "radio button", states={"showing"})
        manual = Node("Ручная установка", "radio button", states={"showing"})
        self.window.children.extend((alongside, erase, manual))
        self.nodes.extend((alongside, erase, manual))
        with self.assertRaisesRegex(RuntimeError, "unless erase mode"):
            agent._installer_action("next", "storage")
        self.assertEqual(self.button.action.calls, 0)

    def test_storage_next_advances_only_after_exact_erase_selection(self):
        self.label.name = "Настройка диска"
        alongside = Node("Установить Ubuntu рядом с другими разделами", "radio button",
                         states={"showing"})
        erase = Node("Стереть диск и установить Ubuntu", "radio button",
                     states={"showing", "checked"})
        manual = Node("Ручная установка", "radio button", states={"showing"})
        self.window.children.extend((alongside, erase, manual))
        self.nodes.extend((alongside, erase, manual))
        result = agent._installer_action("next", "storage")
        self.assertEqual(result["selected_option"], "erase")
        self.assertEqual(self.button.action.calls, 1)

    def test_storage_next_refuses_manual_selection(self):
        self.label.name = "Настройка диска"
        alongside = Node("Установить Ubuntu рядом с другими разделами", "radio button",
                         states={"showing"})
        erase = Node("Стереть диск и установить Ubuntu", "radio button", states={"showing"})
        manual = Node("Ручная установка", "radio button", states={"showing", "selected"})
        self.window.children.extend((alongside, erase, manual))
        self.nodes.extend((alongside, erase, manual))
        with self.assertRaisesRegex(RuntimeError, "unless erase mode"):
            agent._installer_action("next", "storage")
        self.assertEqual(self.button.action.calls, 0)

    def test_storage_warning_does_not_override_selected_alongside_option(self):
        self.label.name = "Настройка диска Предупреждение: будут удалены все данные"
        alongside = Node("Установить Ubuntu рядом с другими разделами", "radio button",
                         states={"showing", "selected"})
        erase = Node("Стереть диск и установить Ubuntu Предупреждение: будут удалены все данные",
                     "radio button", states={"showing"})
        manual = Node("Ручная установка", "radio button", states={"showing"})
        self.window.children.extend((alongside, erase, manual))
        self.nodes.extend((alongside, erase, manual))
        result = agent._installer_inspect("storage")
        self.assertEqual(result["selected_option"], "alongside")
        self.assertEqual(self.button.action.calls, 0)

    def test_storage_inspection_is_read_only_and_returns_the_selected_mode(self):
        self.label.name = "Настройка диска Предупреждение: будут удалены все данные"
        alongside = Node("Установить Ubuntu рядом с другими разделами", "radio button",
                         states={"showing", "selected"})
        erase = Node("Стереть диск и установить Ubuntu", "radio button", states={"showing"})
        manual = Node("Ручная установка", "radio button", states={"showing"})
        self.window.children.extend((alongside, erase, manual))
        self.nodes.extend((alongside, erase, manual))
        result = agent._installer_inspect("storage")
        self.assertEqual(result["page"], "storage")
        self.assertEqual(result["selected_option"], "alongside")
        self.assertEqual(self.button.action.calls, 0)

    def test_storage_inspection_accepts_bootstrap_variant_without_alongside_option(self):
        self.label.name = "Настройка диска Предупреждение: будут удалены все данные"
        erase = Node("Стереть диск и установить Ubuntu Предупреждение: будут удалены данные",
                     "check box", states={"showing", "checked"})
        manual = Node("Ручная установка для опытных пользователей",
                      "check box", states={"showing"})
        self.window.children.extend((erase, manual))
        self.nodes.extend((erase, manual))

        result = agent._installer_inspect("storage")

        self.assertEqual(result["selected_option"], "erase")
        self.assertEqual(self.button.action.calls, 0)

    def test_storage_inspection_rejects_unobserved_option_subsets(self):
        self.label.name = "Настройка диска"
        controls = [
            Node("Установить Ubuntu рядом с другими разделами", "check box",
                 states={"showing"}),
            Node("Стереть диск и установить Ubuntu", "check box",
                 states={"showing", "checked"}),
        ]
        self.window.children.extend(controls)
        self.nodes.extend(controls)

        with self.assertRaisesRegex(RuntimeError, "cannot confirm one storage mode"):
            agent._installer_inspect("storage")

        self.assertEqual(self.button.action.calls, 0)

    def test_storage_page_fails_closed_for_missing_ambiguous_or_unknown_selection(self):
        self.label.name = "Настройка диска"
        cases = [
            ({"alongside": {"showing"}, "erase": {"showing"}, "manual": {"showing"}},
             "cannot confirm one storage mode"),
            ({"alongside": {"showing", "checked"}, "erase": {"showing", "checked"},
              "manual": {"showing"}}, "cannot confirm one storage mode"),
        ]
        labels = {
            "alongside": "Установить Ubuntu рядом с другими разделами",
            "erase": "Стереть диск и установить Ubuntu",
            "manual": "Ручная установка",
        }
        for states, message in cases:
            with self.subTest(states=states):
                controls = [Node(labels[key], "radio button", states=value)
                            for key, value in states.items()]
                self.window.children.extend(controls)
                self.nodes.extend(controls)
                with self.assertRaisesRegex(RuntimeError, message):
                    agent._installer_inspect("storage")
                self.assertEqual(self.button.action.calls, 0)
                self.window.children = [self.label, self.button]
                self.nodes = [self.window, self.label, self.button]
        controls = [
            Node(labels["alongside"], "radio button", states={"showing"}),
            Node(labels["erase"], "radio button", states={"showing"}),
            Node(labels["manual"], "radio button", states={"showing"}),
            Node("Install Ubuntu in a custom way", "radio button",
                 states={"showing", "checked"}),
        ]
        self.window.children.extend(controls)
        self.nodes.extend(controls)
        with self.assertRaisesRegex(RuntimeError, "cannot confirm one storage mode"):
            agent._installer_inspect("storage")
        self.assertEqual(self.button.action.calls, 0)

    def test_storage_page_rejects_duplicate_accessible_mode_and_does_not_click(self):
        self.label.name = "Настройка диска"
        controls = [
            Node("Установить Ubuntu рядом с другими разделами", "radio button",
                 states={"showing", "checked"}),
            Node("Установить Ubuntu рядом с другими разделами", "radio button",
                 states={"showing"}),
            Node("Стереть диск и установить Ubuntu", "radio button", states={"showing"}),
            Node("Ручная установка", "radio button", states={"showing"}),
        ]
        self.window.children.extend(controls)
        self.nodes.extend(controls)
        with self.assertRaisesRegex(RuntimeError, "cannot confirm one storage mode"):
            agent._installer_inspect("storage")
        self.assertEqual(self.button.action.calls, 0)

    def test_installer_selects_only_unique_erase_option_then_reads_it_back(self):
        self.label.name = "Настройка диска"
        alongside = Node("Установить Ubuntu рядом с другими разделами", "radio button",
                         states={"showing", "selected"})
        manual = Node("Ручная установка", "radio button", states={"showing"})

        def select_erase():
            erase.states.add("checked")
            alongside.states.discard("selected")

        erase = Node("Стереть диск и установить Ubuntu", "radio button",
                     states={"showing", "enabled"}, actions=1, callback=select_erase)
        self.window.children.extend((alongside, erase, manual))
        self.nodes.extend((alongside, erase, manual))
        result = agent._installer_select("storage", "erase")
        self.assertEqual(result["selected_option"], "erase")
        self.assertEqual(erase.action.calls, 1)

    def test_storage_selection_refuses_duplicate_or_unknown_erase_control(self):
        self.label.name = "Настройка диска"
        controls = [
            Node("Установить Ubuntu рядом с другими разделами", "radio button", states={"showing"}),
            Node("Стереть диск и установить Ubuntu", "radio button", states={"showing", "enabled"}, actions=1),
            Node("Стереть диск и установить Ubuntu", "radio button", states={"showing", "enabled"}, actions=1),
            Node("Ручная установка", "radio button", states={"showing"}),
        ]
        self.window.children.extend(controls)
        self.nodes.extend(controls)
        with self.assertRaisesRegex(RuntimeError, "cannot confirm one storage mode"):
            agent._installer_select("storage", "erase")
        self.assertEqual(sum(node.action.calls for node in controls), 0)

    def test_installer_selection_refuses_wrong_window_or_unknown_page(self):
        self.window.name = "Files"
        with self.assertRaisesRegex(RuntimeError, "not the Ubuntu"):
            agent._installer_select("storage", "erase")
        self.window.name = "Ubuntu Desktop Bootstrap"
        with self.assertRaises(agent.RequestError):
            agent._installer_select("guided-storage", "erase")

    def test_encryption_page_refuses_next_when_encrypted_toggle_is_checked(self):
        self.label.name = "Файловая система и шифрование"
        toggle = Node("Encrypt the installation", "check box",
                      states={"showing", "checked"})
        self.window.children.append(toggle)
        self.nodes.append(toggle)
        with self.assertRaisesRegex(RuntimeError, "unless no-encryption"):
            agent._installer_action("next", "filesystem-encryption")
        self.assertEqual(self.button.action.calls, 0)

    def test_encryption_selection_unchecks_only_one_known_toggle(self):
        self.label.name = "Файловая система и шифрование"

        def uncheck():
            toggle.states.discard("checked")

        toggle = Node("Encrypt the installation", "check box",
                      states={"showing", "enabled", "checked"}, actions=1,
                      callback=uncheck)
        self.window.children.append(toggle)
        self.nodes.append(toggle)
        result = agent._installer_select("filesystem-encryption", "none")
        self.assertEqual(result["selected_option"], "none")
        self.assertEqual(toggle.action.calls, 1)

    def test_encryption_selection_refuses_ambiguous_toggle(self):
        self.label.name = "Файловая система и шифрование"
        first = Node("Encrypt the installation", "check box",
                     states={"showing", "enabled", "checked"}, actions=1)
        second = Node("Use encryption", "switch",
                      states={"showing", "enabled"}, actions=1)
        self.window.children.extend((first, second))
        self.nodes.extend((first, second))
        with self.assertRaisesRegex(RuntimeError, "cannot confirm one filesystem encryption"):
            agent._installer_select("filesystem-encryption", "none")
        self.assertEqual((first.action.calls, second.action.calls), (0, 0))

    def test_encryption_selection_refuses_indeterminate_toggle(self):
        self.label.name = "Файловая система и шифрование"
        toggle = Node("Encrypt the installation", "check box",
                      states={"showing", "enabled", "indeterminate"}, actions=1)
        self.window.children.append(toggle)
        self.nodes.append(toggle)
        with self.assertRaisesRegex(RuntimeError, "indeterminate state"):
            agent._installer_inspect("filesystem-encryption")
        with self.assertRaisesRegex(RuntimeError, "indeterminate state"):
            agent._installer_action("next", "filesystem-encryption")
        self.assertEqual(toggle.action.calls, 0)

    def test_encryption_page_next_requires_no_encryption(self):
        self.label.name = "Файловая система и шифрование"
        none = Node("Без шифрования", "radio button", states={"showing", "selected"})
        encrypted = Node("Шифровать установку", "radio button", states={"showing"})
        self.window.children.extend((none, encrypted))
        self.nodes.extend((none, encrypted))
        result = agent._installer_action("next", "filesystem-encryption")
        self.assertEqual(result["selected_option"], "none")
        self.assertEqual(self.button.action.calls, 1)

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
        self.assertEqual(
            agent.validate_request({"id": 3, "op": "installer_inspect",
                                    "args": {"page": "storage"}}),
            (3, "installer_inspect", {"page": "storage"}),
        )
        self.assertEqual(
            agent.validate_request({"id": 5, "op": "installer_select",
                                    "args": {"page": "storage", "option": "erase"}}),
            (5, "installer_select", {"page": "storage", "option": "erase"}),
        )
        self.assertEqual(
            agent.validate_request({"id": 6, "op": "installer_select",
                                    "args": {"page": "filesystem-encryption", "option": "none"}}),
            (6, "installer_select", {"page": "filesystem-encryption", "option": "none"}),
        )
        self.assertEqual(
            agent.validate_request({"id": 4, "op": "installer_inspect",
                                    "args": {"page": "filesystem-encryption"}}),
            (4, "installer_inspect", {"page": "filesystem-encryption"}),
        )
        for page, option in (("storage", "manual"), ("filesystem-encryption", "encrypted"),
                             ("guided-storage", "erase")):
            with self.subTest(page=page, option=option), self.assertRaises(agent.RequestError):
                agent.validate_request({"id": 7, "op": "installer_select",
                                        "args": {"page": page, "option": option}})

    def test_localzet_installer_test_channel_exposes_only_fixed_no_argument_operations(self):
        for operation in ("installer_prepare_test", "installer_review_state"):
            request = {"id": 40, "op": operation, "args": {}}
            with self.subTest(operation=operation):
                self.assertEqual(agent.validate_request(request), (40, operation, {}))
                for args in ({"command": "sh"}, {"target_serial": "other-disk"},
                             {"password": "arbitrary"}):
                    with self.subTest(args=args), self.assertRaises(agent.RequestError):
                        agent.validate_request(request | {"args": args})

        for stage in ("open", "select", "focus"):
            request = {"id": 40, "op": "installer_stage_test", "args": {"stage": stage}}
            self.assertEqual(agent.validate_request(request), (40, "installer_stage_test", {"stage": stage}))
        for invalid in ({}, {"stage": "install"}, {"stage": "select", "target": "other"}):
            with self.subTest(invalid=invalid), self.assertRaises(agent.RequestError):
                agent.validate_request({"id": 41, "op": "installer_stage_test", "args": invalid})

        for operation in ("run", "shell", "installer_confirm", "installer_install"):
            with self.subTest(operation=operation), self.assertRaises(agent.RequestError):
                agent.validate_request({"id": 41, "op": operation, "args": {}})

    def test_installer_review_state_confirms_active_confirmation_without_clicking_install(self):
        marker = Node("Review your choices", "label", states={"showing"})
        install = Node("Install Ubuntu", "push button", states={"showing", "enabled"}, actions=1)
        window = Node("Ubuntu Desktop Bootstrap", "frame", states={"showing", "active"},
                      children=[marker, install])
        self.nodes = [window, marker, install]
        with patch.object(agent, "_session_is_graphical_user"), \
                patch.object(agent, "_subiquity_confirmation_state", return_value="NEEDS_CONFIRMATION"):
            result = agent._installer_review_state(timeout=1)
        self.assertEqual(result["page"], "confirmation")
        self.assertEqual(result["installer_state"], "NEEDS_CONFIRMATION")
        self.assertIs(result["active"], True)
        self.assertIs(result["final_confirmation_started"], False)
        self.assertEqual(result["confirmation_button"], "Install Ubuntu")
        self.assertEqual(install.action.calls, 0)

    def test_installer_review_state_rejects_non_confirmation_and_non_pending_installer(self):
        marker = Node("Choose your language", "label", states={"showing"})
        install = Node("Install Ubuntu", "push button", states={"showing", "enabled"}, actions=1)
        window = Node("Ubuntu Desktop Bootstrap", "frame", states={"showing", "active"},
                      children=[marker, install])
        self.nodes = [window, marker, install]
        cases = (("wrong page", None), ("confirmation page but installer writing", "INSTALLING"))
        for label, state in cases:
            if label == "confirmation page but installer writing":
                marker.name = "Review your choices"
            else:
                marker.name = "Choose your language"
            with self.subTest(case=label), \
                    patch.object(agent, "_session_is_graphical_user"), \
                    patch.object(agent, "_subiquity_confirmation_state", return_value=state), \
                    patch.object(agent.time, "monotonic", side_effect=(0, 0, 2)), \
                    patch.object(agent.time, "sleep"), \
                    self.assertRaises(TimeoutError):
                agent._installer_review_state(timeout=1)
            self.assertEqual(install.action.calls, 0)

    def test_installer_failure_diagnostics_capture_visible_controls_and_filtered_journal(self):
        journal = Mock(stdout=(
            "unrelated background message\n"
            "Traceback (most recent call last):\n"
            "RuntimeError: installer window failed\n"
        ))
        coredumps = Mock(stdout="python3 1234 0 0 0 localzet-installer")
        with patch.object(agent.subprocess, "run", side_effect=[journal, coredumps]) as run:
            result = agent._installer_failure_diagnostics()

        self.assertIn("frame:Ubuntu Desktop Bootstrap", result)
        self.assertIn("label:Choose your language", result)
        self.assertIn("RuntimeError: installer window failed", result)
        self.assertIn("localzet-installer", result)
        self.assertNotIn("unrelated background message", result)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].args[0], [
            "journalctl", "--boot", "--no-pager", "--quiet", "--output=cat", "--lines=240",
        ])
        self.assertEqual(run.call_args_list[1].args[0], [
            "coredumpctl", "--no-pager", "--no-legend", "list", "--since", "-20min",
        ])
        for call in run.call_args_list:
            self.assertEqual(call.kwargs, {
                "check": False, "capture_output": True, "text": True, "timeout": 8,
            })

    def test_installer_failure_diagnostics_expands_only_known_crash_report_details(self):
        traceback = Node("Traceback: Gtk error", "label", states={"showing"})
        nodes = []
        details = Node("Показать подробности", "push button", states={"showing"},
                       actions=1, callback=lambda: nodes.append(traceback))
        report = Node("Извините, возникла внутренняя ошибка Localzet OS 0.1.",
                      "label", states={"showing"})
        nodes.extend((report, details))
        output = Mock(stdout="Traceback: Gtk error")
        with patch.object(agent, "_accessible_nodes", side_effect=lambda: iter(nodes)), \
                patch.object(agent, "_is_showing", side_effect=lambda node: "showing" in node.states), \
                patch.object(agent.subprocess, "run", side_effect=[output, Mock(stdout="")]), \
                patch.object(agent.time, "sleep"):
            result = agent._installer_failure_diagnostics()

        self.assertEqual(details.action.calls, 1)
        self.assertIn("label:Traceback: Gtk error", result)

    def test_wait_for_installer_control_stops_on_crash_report(self):
        report = Node("Извините, возникла внутренняя ошибка Localzet OS 0.1.",
                      "label", states={"showing"})
        with patch.object(agent, "_installer_chooser_window", side_effect=TimeoutError("inactive window")) as chooser_window, \
                patch.object(agent, "_chooser_descendants", return_value=[report]), \
                patch.object(agent, "_accessible_nodes", return_value=[report]), \
                patch.object(agent, "_installer_failure_diagnostics", return_value="diagnostics"), \
                self.assertRaisesRegex(RuntimeError, "crash reporter appeared.*diagnostics"):
            agent._wait_chooser_control("Target disk", {"list item"}, timeout=5)
        chooser_window.assert_called_once()

    def chooser_fixture(self):
        target = Node("Target disk: LZ_UI_TARGET", "list item",
                      states={"showing", "sensitive", "selectable"}, actions=1)
        control = Node("Target disk: LZ_UI_KEEP", "list item",
                       states={"showing", "sensitive", "selectable"}, actions=1)
        parent = Node("Disks", "list box", states={"showing"}, children=[control, target])
        target.parent = parent
        control.parent = parent

        def select(index):
            if index != 1:
                return False
            target.states.add("selected")
            return True

        select_child = Mock(side_effect=select)
        parent.querySelection = Mock(return_value=Mock(selectChild=select_child))
        warning = Node(agent.INSTALLER_TEST_WARNING, "check box", states={"showing", "sensitive"})
        review = Node(agent.INSTALLER_TEST_REVIEW, "push button", states={"showing"}, actions=1)
        window = Node("Localzet Installer", "frame", states={"showing", "active"},
                      children=[parent, warning, review])
        self.nodes = [window, parent, target, control, warning, review]
        return target, control, warning, review, select_child

    def test_gtk4_target_uses_sensitive_and_exact_parent_selection_not_generic_action(self):
        target, control, _warning, _review, select_child = self.chooser_fixture()
        agent._select_test_target(deadline=time.monotonic() + 2)
        select_child.assert_called_once_with(1)
        self.assertIn("selected", target.states)
        self.assertNotIn("selected", control.states)
        self.assertEqual(target.action.calls, 0)
        self.assertEqual(control.action.calls, 0)

    def test_unselectable_or_enabled_without_sensitive_target_never_receives_selection(self):
        for states in ({"showing", "enabled", "selectable"}, {"showing", "sensitive"}):
            target, _control, _warning, _review, select_child = self.chooser_fixture()
            target.states = states
            with self.subTest(states=states), self.assertRaises(RuntimeError):
                agent._select_test_target(deadline=time.monotonic() + 2)
            select_child.assert_not_called()

    def test_gtk4_warning_requires_exact_serial_selection_focus_and_checked_state(self):
        target, control, warning, review, _select_child = self.chooser_fixture()
        target.states.add("selected")
        observed, _nodes = agent._test_acknowledgement_state(
            checked=False, deadline=time.monotonic() + 2)
        self.assertIs(observed["focused"], False)
        warning.states.update({"focused", "checked"})
        observed, _nodes = agent._test_acknowledgement_state(
            checked=True, deadline=time.monotonic() + 2)
        self.assertIs(observed["focused"], True)
        with self.assertRaisesRegex(RuntimeError, "unexpected acknowledgement"):
            agent._test_acknowledgement_state(checked=False, deadline=time.monotonic() + 2)
        control.states.add("selected")
        with self.assertRaisesRegex(RuntimeError, "unexpected disk selection"):
            agent._test_acknowledgement_state(checked=True, deadline=time.monotonic() + 2)
        control.states.remove("selected")
        review.states.add("sensitive")
        with self.assertRaisesRegex(RuntimeError, "review must still be disabled"):
            agent._test_acknowledgement_state(checked=True, deadline=time.monotonic() + 2)
        self.assertEqual(warning.action.calls, 0)

    def test_gtk4_entry_requires_sensitive_and_review_click_is_not_generic(self):
        field = Node("Имя пользователя", "text", states={"showing", "enabled"})
        field.queryEditableText = Mock(return_value=Mock(setTextContents=Mock(return_value=True)))
        field.queryText = Mock(return_value=Mock(characterCount=4, getText=Mock(return_value="test")))
        with self.assertRaisesRegex(RuntimeError, "not sensitive"):
            agent._set_test_entry([field], "Имя пользователя", "test")
        field.queryEditableText.assert_not_called()
        field.states = {"showing", "sensitive"}
        agent._set_test_entry([field], "Имя пользователя", "test")
        field.queryEditableText.return_value.setTextContents.assert_called_once_with("test")
        target, _keep, warning, review, _select_child = self.chooser_fixture()
        target.states.add("selected")
        review.states.add("sensitive")
        with self.assertRaisesRegex(RuntimeError, "requires the active, acknowledged"):
            agent._activate_test_review(deadline=time.monotonic() + 2)
        warning.states.add("checked")
        review.action.getName = Mock(return_value="other")
        with self.assertRaisesRegex(RuntimeError, "click is not uniquely available"):
            agent._activate_test_review(deadline=time.monotonic() + 2)
        self.assertEqual(review.action.calls, 0)
        review.action.getName.return_value = "click"
        self.assertEqual(agent._activate_test_review(deadline=time.monotonic() + 2),
                         agent.INSTALLER_TEST_REVIEW)
        self.assertEqual(review.action.calls, 1)

    def test_qmp_keyboard_is_bounded_and_only_focused_warning_can_receive_space(self):
        opened = {"window": "Localzet Installer", "target_serial": "LZ_UI_TARGET",
                  "target_selected": False}
        warning = opened | {"target_selected": True, "warning": host.INSTALLER_WARNING,
                            "checked": False, "focused": False}
        qmp, guest = Mock(), Mock()
        guest.call.side_effect = [opened, warning, warning, warning | {"focused": True}]
        with patch.object(host, "frame", return_value={"active_frame": True}) as frame, \
                patch.object(host.visual, "press") as press, patch.object(host.time, "sleep"):
            report = {}
            host.capture_chooser_and_acknowledge(qmp, guest, Path("."), [], report)
        self.assertEqual([call.args[1] for call in press.call_args_list], ["tab", "spc"])
        self.assertEqual([call.args[2] for call in frame.call_args_list],
                         ["02-localzet-chooser", "03-serial-bound-warning"])
        self.assertIs(report["wipe_warning_focused_ui"]["focused"], True)
        for unverified in (
            warning | {"window": "Ubuntu Desktop Bootstrap", "focused": True},
            warning | {"warning": "other target", "focused": True},
            warning | {"target_serial": "LZ_UI_KEEP", "focused": True},
            warning | {"checked": True, "focused": True},
            warning | {"focused": "yes"},
        ):
            with self.subTest(unverified=unverified), \
                    patch.object(host, "frame", return_value={"active_frame": True}), \
                    patch.object(host.visual, "press") as press:
                guest.call.side_effect = [opened, warning, unverified]
                with self.assertRaises(RuntimeError):
                    host.capture_chooser_and_acknowledge(qmp, guest, Path("."), [], {})
                press.assert_not_called()

        guest.call.side_effect = [opened, warning] + [warning] * (host.INSTALLER_TAB_LIMIT + 1)
        with patch.object(host, "frame", return_value={"active_frame": True}), \
                patch.object(host.visual, "press") as press, patch.object(host.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "could not be focused"):
                host.capture_chooser_and_acknowledge(qmp, guest, Path("."), [], {})
        self.assertEqual([call.args[1] for call in press.call_args_list],
                         ["tab"] * host.INSTALLER_TAB_LIMIT)

    def test_ci_controls_match_the_actual_localized_gtk_labels(self):
        root = AGENT_PATH.parents[1]
        app = (root / "apps/localzet-installer/localzet-installer.py").read_text(encoding="utf-8")
        calls = [node for node in ast.walk(ast.parse(app)) if isinstance(node, ast.Call)]
        labels = {node.args[0].value for node in calls
                  if isinstance(node.func, ast.Name)
                  and node.func.id == "_field" and node.args
                  and isinstance(node.args[0], ast.Constant)}
        self.assertEqual(set(agent.INSTALLER_TEST_ACCOUNT), labels)
        buttons = {kw.value.value for node in calls
                   if isinstance(node.func, ast.Attribute) and node.func.attr == "Button"
                   for kw in node.keywords if kw.arg == "label"
                   and isinstance(kw.value, ast.Constant)}
        self.assertIn(agent.INSTALLER_TEST_REVIEW, buttons)

    def test_handoff_deadlines_outlive_nested_operations(self):
        app_path = AGENT_PATH.parents[1] / "apps/localzet-installer/localzet-installer.py"
        app = ast.parse(app_path.read_text(encoding="utf-8"))
        helper_timeout = next(
            ast.literal_eval(node.value) for node in app.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "PREPARE_HELPER_TIMEOUT"
                    for target in node.targets)
        )
        self.assertLess(helper_timeout, agent.INSTALLER_CHOOSER_CLOSE_TIMEOUT)
        self.assertLessEqual(15 + 45 + 45 + agent.INSTALLER_CHOOSER_CLOSE_TIMEOUT
                             + agent.INSTALLER_REVIEW_STATE_TIMEOUT,
                             agent.INSTALLER_TEST_FLOW_TIMEOUT)
        self.assertLess(agent.INSTALLER_TEST_FLOW_TIMEOUT, host.INSTALLER_GUEST_FLOW_TIMEOUT)
        self.assertLess(agent.INSTALLER_REVIEW_STATE_TIMEOUT, host.INSTALLER_REVIEW_STATE_RPC_TIMEOUT)
        app_strings = {node.value for node in ast.walk(app)
                       if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        self.assertTrue(set(agent.INSTALLER_CHOOSER_REFUSALS) <= app_strings)

    def test_handoff_wait_allows_the_gtk_helper_time_and_closure_is_not_review_proof(self):
        window = Node("Localzet Installer", "frame", states={"showing"})
        with patch.object(agent, "_accessible_nodes", side_effect=[[window], []]), \
                patch.object(agent.time, "monotonic", side_effect=[100.0, 130.0, 210.0]), \
                patch.object(agent.time, "sleep"):
            agent._wait_for_chooser_handoff(deadline=500.0)

    def test_handoff_wait_reports_only_allowlisted_status_within_chooser(self):
        refusal = "Системный помощник отклонил запрос. Диск не изменён."
        secret = "EXAMPLE-SECRET-DO-NOT-REPORT"
        account = Node(secret, "password text", states={"showing"})
        raw_status = Node(f"unexpected backend message: {secret}", "label", states={"showing"})
        status = Node(refusal, "label", states={"showing"})
        window = Node("Localzet Installer", "frame", states={"showing"},
                      children=[account, raw_status, status])
        with patch.object(agent, "_accessible_nodes", return_value=[window]):
            with self.assertRaises(RuntimeError) as raised:
                agent._wait_for_chooser_handoff(deadline=time.monotonic() + 2.0)
        self.assertEqual(str(raised.exception),
                         "Localzet chooser reported a handoff refusal: helper-rejected")
        self.assertNotIn(secret, str(raised.exception))

    def test_handoff_wait_exposes_a_fixed_structured_code_only(self):
        status = Node(agent.PREPARE_DIAGNOSTIC_LABEL.format("restart-response"),
                      "label", states={"showing"})
        secret = Node(agent.PREPARE_DIAGNOSTIC_LABEL.format("unknown-private-code"),
                      "label", states={"showing"})
        window = Node("Localzet Installer", "frame", states={"showing"},
                      children=[status, secret])
        with patch.object(agent, "_accessible_nodes", return_value=[window]):
            with self.assertRaises(RuntimeError) as caught:
                agent._wait_for_chooser_handoff(deadline=time.monotonic() + 2.0)
        self.assertEqual(str(caught.exception),
                         "Localzet chooser reported a handoff refusal: restart-response")

    def test_handoff_wait_never_echoes_unknown_or_foreign_messages_on_timeout(self):
        raw_status = Node("EXAMPLE-SECRET-DO-NOT-REPORT", "label", states={"showing"})
        refusal = Node("Системный помощник отклонил запрос. Диск не изменён.", "label",
                       states={"showing"})
        window = Node("Localzet Installer", "frame", states={"showing"}, children=[raw_status])
        foreign = Node("Ubuntu Desktop Bootstrap", "frame", states={"showing"}, children=[refusal])
        with patch.object(agent, "_accessible_nodes", return_value=[window, foreign]), \
                patch.object(agent.time, "monotonic", side_effect=[100.0, 100.0, 225.0]), \
                patch.object(agent.time, "sleep"):
            with self.assertRaises(TimeoutError) as raised:
                agent._wait_for_chooser_handoff(deadline=1000.0)
        self.assertEqual(str(raised.exception),
                         "Localzet chooser did not close before the handoff deadline; final review not verified")

    def test_prepare_test_uses_only_the_fixed_disposable_disk_and_account(self):
        inventory = {"disks": [{"serial": "LZ_UI_TARGET",
                                "identity": "serial:LZ_UI_TARGET",
                                "status": "manual_review_only",
                                "rotational": False, "blockers": []}]}
        nodes = object()
        review_state = {"window": "Ubuntu Desktop Bootstrap", "page": "confirmation",
                        "active": True, "final_confirmation_started": False}
        with patch.object(agent, "_session_is_graphical_user"), \
                patch.object(agent.subprocess, "run", return_value=Mock(stdout=json.dumps(inventory))) as run, \
                patch.object(agent, "_test_acknowledgement_state", return_value=({}, nodes)) as acknowledged, \
                patch.object(agent, "_set_test_entry") as set_entry, \
                patch.object(agent, "_activate_test_review", return_value=agent.INSTALLER_TEST_REVIEW) as open_review, \
                patch.object(agent, "_accessible_nodes", return_value=[]), \
                patch.object(agent, "_installer_review_state", return_value=review_state) as inspect_review:
            result = agent._installer_prepare_test()

        run.assert_called_once()
        self.assertEqual(run.call_args.args[0],
                         ["/usr/lib/localzet/localzet-installer-helper", "inventory"])
        self.assertTrue(0 < run.call_args.kwargs["timeout"] <= 15)
        deadline = acknowledged.call_args.kwargs["deadline"]
        acknowledged.assert_called_once_with(checked=True, deadline=deadline)
        self.assertEqual(set_entry.call_count, 4)
        self.assertEqual(
            {(call.args[1], call.args[2], call.kwargs["password"])
             for call in set_entry.call_args_list},
            {("Ваше имя", "Localzet Disposable Test", False),
             ("Имя пользователя", "localzet-test", False),
             ("Пароль", "Localzet-Test-12345!", True),
             ("Повторите пароль", "Localzet-Test-12345!", True)},
        )
        open_review.assert_called_once_with(deadline=deadline)
        inspect_review.assert_called_once_with(timeout=120, deadline=deadline)
        self.assertEqual(result["target_serial"], "LZ_UI_TARGET")
        self.assertEqual(result["target_identity"], "serial:LZ_UI_TARGET")
        self.assertEqual(result["target_status"], "manual_review_only")
        self.assertIs(result["target_rotational"], False)
        self.assertIs(result["target_selected"], True)
        self.assertIs(result["ready"], True)
        self.assertNotIn("Localzet-Test-12345!", json.dumps(result))

    def test_prepare_test_refuses_ambiguous_or_unbound_disposable_serial_before_opening_ui(self):
        valid = {"serial": "LZ_UI_TARGET", "identity": "serial:LZ_UI_TARGET",
                 "status": "manual_review_only", "rotational": False, "blockers": []}
        invalid_inventories = (
            {"disks": []},
            {"disks": [valid, valid.copy()]},
            {"disks": [{**valid, "identity": "serial:LZ_UI_KEEP"}]},
            {"disks": [{**valid, "status": "blocked", "rotational": None,
                         "blockers": ["Rotational disk or SSD status unknown"]}]},
            {"disks": [{**valid, "rotational": None}]},
        )
        for inventory in invalid_inventories:
            with self.subTest(inventory=inventory), \
                    patch.object(agent, "_session_is_graphical_user"), \
                    patch.object(agent.subprocess, "run", return_value=Mock(stdout=json.dumps(inventory))), \
                    patch.object(agent, "_open_installer_chooser") as open_chooser, \
                    self.assertRaises(RuntimeError) as raised:
                agent._installer_stage_test("open")
                open_chooser.assert_not_called()
                if inventory["disks"] and inventory["disks"][0].get("blockers"):
                    self.assertIn("Rotational disk or SSD status unknown", str(raised.exception))
                if inventory["disks"] and inventory["disks"][0].get("rotational") is None:
                    self.assertIn("rotational=None", str(raised.exception))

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
