"""P06 Architecture Tests (3 tests) enforcing modular-monolith boundaries."""

from __future__ import annotations

import ast
from pathlib import Path
import unittest


APP_ROOT = Path(__file__).resolve().parents[1]
MODULES = ("Rooms", "Reservations", "Payments", "Notifications")


def _extract_imports(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    return imported


class ModuleBoundaryArchitectureTests(unittest.TestCase):
    def test_09_no_cross_module_internal_imports(self) -> None:
        """No module may import *.internal from any other bounded context."""
        violations: list[str] = []
        for owner in MODULES:
            for py_file in (APP_ROOT / owner).rglob("*.py"):
                for mod in _extract_imports(py_file):
                    for other in MODULES:
                        if other == owner:
                            continue
                        if mod == f"{other}.internal" or mod.startswith(f"{other}.internal."):
                            violations.append(f"{py_file.name} in {owner} imports {mod}")
        self.assertEqual(violations, [], f"Cross-module internal imports detected: {violations}")

    def test_10_only_composition_root_wires_module_internals(self) -> None:
        """Only main.py may wire concrete *.internal classes across multiple modules."""
        wiring_files: list[str] = []
        for py_file in APP_ROOT.glob("*.py"):
            if py_file.name == "main.py":
                continue
            imported = _extract_imports(py_file)
            internal_targets = {
                mod.split(".")[0]
                for mod in imported
                if any(mod == f"{m}.internal" or mod.startswith(f"{m}.internal.") for m in MODULES)
            }
            if internal_targets:
                wiring_files.append(f"{py_file.name}: {sorted(internal_targets)}")
        self.assertEqual(wiring_files, [], f"Non-composition root files wired internals: {wiring_files}")

        # Verify main.py does wire all 4 modules
        main_imports = set(_extract_imports(APP_ROOT / "main.py"))
        for mod in MODULES:
            self.assertIn(f"{mod}.internal", main_imports)

    def test_11_supplier_modules_do_not_depend_on_other_contexts(self) -> None:
        """Rooms, Payments, and Notifications stay isolated from Reservations and each other."""
        isolated = ("Rooms", "Payments", "Notifications")
        violations: list[str] = []
        for owner in isolated:
            for py_file in (APP_ROOT / owner).rglob("*.py"):
                for mod in _extract_imports(py_file):
                    top = mod.split(".")[0]
                    if top in MODULES and top != owner:
                        violations.append(f"{owner}/{py_file.name} depends on {mod}")
        self.assertEqual(violations, [], f"Unexpected cross-context dependency: {violations}")

        # Verify Notifications owns its Confirmation DTO in Notifications/contracts.py
        notif_contracts = (APP_ROOT / "Notifications" / "contracts.py").read_text(encoding="utf-8")
        self.assertIn("class Confirmation", notif_contracts)


if __name__ == "__main__":
    unittest.main()
