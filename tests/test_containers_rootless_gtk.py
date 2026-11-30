import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RootlessGtkScriptTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
