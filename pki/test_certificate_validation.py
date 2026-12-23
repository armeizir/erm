import os
import unittest

from pathlib import Path
from datetime import timedelta

from .certificate_validation import (
    CertificateValidationError,
    load_certificate,
    inspect_certificate,
    validate_root,
    validate_issuing,
    validate_user,
)


class CertificateValidationTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.lab = Path(
            os.environ["PRISMA_PKI_LAB"]
        )

        cls.root = load_certificate(
            (cls.lab / "root/root.cert.pem").read_bytes()
        )

        cls.issuing = load_certificate(
            (
                cls.lab / "issuing/issuing.cert.pem"
            ).read_bytes()
        )

        cls.users = [
            load_certificate(
                (
                    cls.lab / "users" / f"{i:02}"
                    / "user.cert.pem"
                ).read_bytes()
            )
            for i in range(1, 6)
        ]

        cls.pin = os.environ[
            "PRISMA_TEST_ROOT_SHA256"
        ].lower()

    def test_root(self):
        meta = validate_root(self.root, self.pin)
        self.assertEqual(meta.key_size, 4096)

    def test_issuing(self):
        meta = validate_issuing(
            self.issuing, self.root, self.pin
        )
        self.assertEqual(meta.path_length, 0)

    def test_all_five_users(self):
        fingerprints = set()

        for cert in self.users:
            with self.subTest(subject=cert.subject):
                meta = validate_user(
                    cert, self.issuing,
                    self.root, self.pin,
                )

                self.assertEqual(meta.key_size, 3072)
                self.assertFalse(meta.is_ca)

                fingerprints.add(
                    meta.fingerprint_sha256
                )

        self.assertEqual(len(fingerprints), 5)

    def test_wrong_trust_anchor(self):
        with self.assertRaises(
            CertificateValidationError
        ):
            validate_root(self.root, "0" * 64)

    def test_wrong_issuer(self):
        with self.assertRaises(
            CertificateValidationError
        ):
            validate_user(
                self.users[0],
                self.root,
                self.root,
                self.pin,
            )

    def test_ca_as_user(self):
        with self.assertRaises(
            CertificateValidationError
        ):
            validate_user(
                self.issuing,
                self.issuing,
                self.root,
                self.pin,
            )

    def test_user_as_ca(self):
        with self.assertRaises(
            CertificateValidationError
        ):
            validate_issuing(
                self.users[0],
                self.root,
                self.pin,
            )

    def test_expired_certificate(self):
        expired = (
            self.users[0].not_valid_after_utc
            + timedelta(seconds=1)
        )

        with self.assertRaises(
            CertificateValidationError
        ):
            validate_user(
                self.users[0],
                self.issuing,
                self.root,
                self.pin,
                now=expired,
            )

    def test_not_yet_valid(self):
        before = (
            self.users[0].not_valid_before_utc
            - timedelta(seconds=1)
        )

        with self.assertRaises(
            CertificateValidationError
        ):
            validate_user(
                self.users[0],
                self.issuing,
                self.root,
                self.pin,
                now=before,
            )

    def test_invalid_pem(self):
        with self.assertRaises(
            CertificateValidationError
        ):
            load_certificate(b"invalid certificate")

    def test_multiple_certificates_rejected(self):
        pem = (
            self.lab / "root/root.cert.pem"
        ).read_bytes()

        with self.assertRaises(
            CertificateValidationError
        ):
            load_certificate(pem + pem)

    def test_private_key_input_rejected(self):
        with self.assertRaises(
            CertificateValidationError
        ):
            load_certificate(
                b"-----BEGIN PRIVATE KEY-----"
            )

    def test_fingerprint_format(self):
        meta = inspect_certificate(self.users[0])
        self.assertEqual(
            len(meta.fingerprint_sha256), 64
        )

        int(meta.fingerprint_sha256, 16)
