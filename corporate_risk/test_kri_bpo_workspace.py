from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from .kri_bpo_workspace import parse_selection


class BPOWorkspaceTests(SimpleTestCase):

    def test_valid_selection(self):
        token = "a" * 64
        self.assertEqual(
            parse_selection(["1:" + token]),
            {1: token}
        )

    def test_empty_selection(self):
        with self.assertRaises(ValidationError):
            parse_selection([])

    def test_duplicate_selection(self):
        value = "1:" + "a" * 64
        with self.assertRaises(ValidationError):
            parse_selection([value, value])

    def test_invalid_selection(self):
        for value in (
            "invalid",
            "0:" + "a" * 64,
            "1:wrong",
            "1:" + "z" * 64,
        ):
            with self.assertRaises(ValidationError):
                parse_selection([value])

    def test_batch_limit(self):
        values = [
            str(pk) + ":" + "a" * 64
            for pk in range(1, 52)
        ]
        with self.assertRaises(ValidationError):
            parse_selection(values)
