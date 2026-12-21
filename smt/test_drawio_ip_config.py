from unittest import TestCase
from smt.drawio_config import editor_url


class DrawioIPConfigTests(TestCase):

    def test_internal_port_url_policy(self):
        cases = [
            ("https://10.28.22.131:8443/", ""),
            ("https://erm.plnbatam.com/", ""),
            ("https://erm.plnbatam.com:8444/", ""),
            ("http://erm.plnbatam.com:8443/", ""),
            ("https://erm.plnbatam.com:8443/",
             "https://erm.plnbatam.com:8443/"),
            ("https://erm.plnbatam.com:8443",
             "https://erm.plnbatam.com:8443/"),
            ("http://127.0.0.1:8765/",
             "http://127.0.0.1:8765/"),
            ("http://10.28.22.131:8443/", ""),
            ("https://10.28.22.132:8443/", ""),
            ("https://10.28.22.131:443/", ""),
            ("https://erm.plnbatam.com:8443/?test=1", ""),
            ("https://erm.plnbatam.com:8443/#test", ""),
            ("https://example.com/", ""),
            ("https://user@erm.plnbatam.com:8443/", ""),
        ]

        for url, expected in cases:
            with self.subTest(url=url):
                self.assertEqual(
                    editor_url({"PRISMA_DRAWIO_URL": url}),
                    expected,
                )
