import unittest
from .drawio_config import editor_url


class DrawioConfigTests(unittest.TestCase):
    def check(self, value, expected="", **extra):
        self.assertEqual(editor_url({"PRISMA_DRAWIO_URL": value, **extra}), expected)

    def test_not_configured(self):
        self.assertEqual(editor_url({}), "")

    def test_exact_internal(self):
        self.check("https://drawio.plnbatam.com/", "https://drawio.plnbatam.com/")
        self.check("https://drawio.plnbatam.com", "https://drawio.plnbatam.com/")

    def test_wrong_internal_origins(self):
        for value in [
            "http://drawio.plnbatam.com/", "https://drawio.plnbatam.com.evil.test/",
            "https://evil.test/drawio.plnbatam.com/", "https://drawio.plnbatam.com:8443/",
            "https://drawio.plnbatam.com@evil.test/", "https://user@drawio.plnbatam.com/",
            "https://drawio.plnbatam.com/?x=1", "https://drawio.plnbatam.com/#x",
            "https://drawio.plnbatam.com/other", "https://erm.plnbatam.com/drawio/",
            "https://drawio.plnbatam.com\\@evil.test/", " https://drawio.plnbatam.com/",
            "https://drawio.plnbatam.com/\n",
        ]:
            with self.subTest(value=value):
                self.check(value)

    def test_loopback(self):
        for url in ["http://localhost:8080/", "http://127.0.0.1:8080/", "http://localhost/"]:
            self.check(url, url)

    def test_invalid_loopback(self):
        for url in ["http://localhost:abc/", "http://localhost:99999/", "http://localhost:0/",
                    "http://localhost.evil.test/", "http://127.0.0.1@evil.test/",
                    "http://localhost:8080/#", "http://localhost:8080/?",
                    "http://127.0.0.1:8080?x=1", "http://localhost:8080#x", "http://[oops"]:
            with self.subTest(url=url):
                self.check(url)

    def test_external_rejected_in_prod(self):
        self.check("https://embed.diagrams.net/", PRISMA_DRAWIO_DUMMY_ONLY="1",
                   DJANGO_SETTINGS_MODULE="riskproject.settings.prod")

    def test_dummy_dev_requires_explicit_flag(self):
        self.check("https://embed.diagrams.net/", DJANGO_SETTINGS_MODULE="riskproject.settings.dev")
        self.check("https://embed.diagrams.net/", "https://embed.diagrams.net/",
                   PRISMA_DRAWIO_DUMMY_ONLY="1", DJANGO_SETTINGS_MODULE="riskproject.settings.dev")
