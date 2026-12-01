import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RootlessGtkScriptTests(unittest.TestCase):
    def test_on_demand_hint_has_a_real_line_break(self):
        source = (ROOT / "src/localzet/containers_app.py").read_text(encoding="utf-8")
        self.assertIn('"Снимок не запрошен.\\nВыберите', source)
        self.assertNotIn('"Снимок не запрошен.\\\\nВыберите', source)

    def test_rootless_selection_does_not_use_debounced_search(self):
        smoke = (ROOT / "scripts/ci/containers-rootless-gtk.py").read_text(encoding="utf-8")
        selector = smoke.split("def select_fixture():", 1)[1].split("\n\n\ndef capture", 1)[0]
        self.assertIn('assert app.search.get_text() == ""', selector)
        self.assertNotIn("app.search.set_text(", selector)
        self.assertIn("Metrics action did not start", smoke)
        self.assertIn("Logs action did not start", smoke)

    def test_selected_container_explains_on_demand_detail_snapshots(self):
        source = (ROOT / "src/localzet/containers_app.py").read_text(encoding="utf-8")
        self.assertIn("Снимок не запрошен.", source)
        self.assertIn("Выберите «Метрики» или «Логи»", source)
        smoke = (ROOT / "scripts/ci/containers-rootless-gtk.py").read_text(encoding="utf-8")
        self.assertIn('capture("rootless-container-overview")', smoke)
        self.assertIn("selected container explains on-demand metrics/logs", smoke)

    def test_compose_studio_wraps_long_image_ids_and_localizes_removal(self):
        source = (ROOT / "src/localzet/containers_app.py").read_text(encoding="utf-8")
        compose = source[source.index("def compose_studio("):source.index("def rootless_dialog(")]
        self.assertIn("editor = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)", compose)
        self.assertIn("preview = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR", compose)
        self.assertIn('("down", "Удалить")', compose)
        self.assertIn("Удалить контейнеры проекта?", compose)

    def test_advance_does_not_shadow_container_state_helper(self):
        path = ROOT / "scripts/ci/containers-rootless-gtk.py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        advance = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "advance"
        )
        assignments = [
            node.lineno for node in ast.walk(advance)
            if isinstance(node, ast.Name)
            and node.id == "state"
            and isinstance(node.ctx, (ast.Store, ast.Del))
        ]
        self.assertEqual(assignments, [])
        self.assertTrue(any(
            isinstance(node, ast.FunctionDef) and node.name == "state"
            for node in tree.body
        ))

    def test_real_rootless_compose_gtk_script_is_wired_into_ci(self):
        workflow = (ROOT / ".github/workflows/containers-rootless.yml").read_text(encoding="utf-8")
        self.assertIn("scripts/ci/containers-rootless-gtk.py", workflow)
        self.assertIn("xvfb-run -a", workflow)
        self.assertIn("GSK_RENDERER=cairo", workflow)
        self.assertIn("localzet-rootless-compose:fixture", workflow)
        self.assertIn('CMD ["/bin/busybox","sleep","600"]', workflow)
        self.assertIn("LOCALZET_ROOTLESS_CI_IMAGE=localzet-rootless-compose:fixture", workflow)
        self.assertIn("LOCALZET_ROOTLESS_CI_LOG=localzet-rootless-ready", workflow)
        self.assertIn("rootless Compose Studio lifecycle", workflow)
        self.assertIn("gsettings set org.gnome.desktop.interface color-scheme 'prefer-dark'", workflow)
        self.assertIn("out/containers-rootless-gtk/", workflow)


if __name__ == "__main__":
    unittest.main()
