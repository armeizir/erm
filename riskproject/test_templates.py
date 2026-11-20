import os

from django.conf import settings
from django.template import TemplateSyntaxError, engines
from django.test import SimpleTestCase


class ProjectTemplatesCompileTests(SimpleTestCase):
    """A template that does not compile only fails when someone opens its page, so check them all here."""

    def test_every_project_template_compiles(self):
        engine = engines["django"]
        broken = []
        for template_dir in map(str, engine.template_dirs):
            if not template_dir.startswith(str(settings.BASE_DIR)):
                continue  # Django's own templates
            for root, _, files in os.walk(template_dir):
                for name in files:
                    if name.startswith("."):
                        continue
                    path = os.path.join(root, name)
                    with open(path, encoding="utf-8") as fh:
                        source = fh.read()
                    try:
                        engine.from_string(source)
                    except TemplateSyntaxError as exc:
                        broken.append(f"{os.path.relpath(path, settings.BASE_DIR)}: {exc}")
        self.assertEqual(broken, [])
