import ast
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

FOUNDATION_APPS = ("core", "masterdata")
BUSINESS_APPS = {
    "risk", "monthly_report", "corporate_risk", "icofr", "smt", "awareness",
    "reassessment", "km", "kpmr", "imports", "risk_appetite",
}


def imported_modules(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module


class FoundationLayerTests(SimpleTestCase):
    """core and masterdata sit under every other app, so importing one of them back makes a cycle."""

    def test_foundation_apps_do_not_import_business_apps(self):
        base = Path(settings.BASE_DIR)
        offenders = []
        for app in FOUNDATION_APPS:
            for path in sorted((base / app).rglob("*.py")):
                rel = path.relative_to(base)
                if {"migrations", "scripts"} & set(rel.parts) or path.name.startswith("test"):
                    continue
                offenders += [
                    f"{rel}: {module}"
                    for module in imported_modules(path)
                    if module.split(".")[0] in BUSINESS_APPS
                ]
        self.assertEqual(offenders, [])
