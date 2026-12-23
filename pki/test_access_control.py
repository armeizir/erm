from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings

from .access_control import (
    ADMIN, OFFICER, APPROVER, HOLDER,
    AUDITOR, VERIFIER,
    require_registry_access,
    require_certificate_access,
    require_request_review,
    require_request_approval,
    require_audit_access,
    require_policy_access,
    require_document_verification,
)


@override_settings(PKI_LAB_ONLY=True)
class PKIAccessControlTests(TestCase):

    def setUp(self):
        User = get_user_model()

        self.user = User.objects.create_user(
            username="pki_security_test"
        )
        self.other = User.objects.create_user(
            username="pki_other_test"
        )

    def grant(self, role):
        group, _ = Group.objects.get_or_create(
            name=role
        )
        self.user.groups.add(group)

    def request_for(self, owner, reviewer=None):
        return SimpleNamespace(
            user_id=owner.pk,
            reviewed_by_id=(
                reviewer.pk if reviewer else None
            ),
        )

    def test_no_role_denied(self):
        with self.assertRaises(PermissionDenied):
            require_registry_access(self.user)

    def test_admin_registry_access(self):
        self.grant(ADMIN)
        require_registry_access(self.user)

    def test_holder_own_certificate(self):
        self.grant(HOLDER)
        require_certificate_access(
            self.user, self.request_for(self.user)
        )

    def test_holder_other_certificate_denied(self):
        self.grant(HOLDER)
        with self.assertRaises(PermissionDenied):
            require_certificate_access(
                self.user, self.request_for(self.other)
            )

    def test_holder_registry_denied(self):
        self.grant(HOLDER)
        with self.assertRaises(PermissionDenied):
            require_registry_access(self.user)

    def test_officer_review_allowed(self):
        self.grant(OFFICER)
        require_request_review(
            self.user, self.request_for(self.other)
        )

    def test_officer_self_review_denied(self):
        self.grant(OFFICER)
        with self.assertRaises(PermissionDenied):
            require_request_review(
                self.user, self.request_for(self.user)
            )

    def test_officer_approval_denied(self):
        self.grant(OFFICER)
        with self.assertRaises(PermissionDenied):
            require_request_approval(
                self.user, self.request_for(self.other)
            )

    def test_approver_allowed(self):
        self.grant(APPROVER)
        require_request_approval(
            self.user, self.request_for(self.other)
        )

    def test_self_approval_denied(self):
        self.grant(APPROVER)
        with self.assertRaises(PermissionDenied):
            require_request_approval(
                self.user, self.request_for(self.user)
            )

    def test_reviewer_approval_denied(self):
        self.grant(APPROVER)
        with self.assertRaises(PermissionDenied):
            require_request_approval(
                self.user,
                self.request_for(self.other, self.user)
            )

    def test_conflicting_roles_denied(self):
        self.grant(OFFICER)
        self.grant(APPROVER)
        with self.assertRaises(PermissionDenied):
            require_request_approval(
                self.user, self.request_for(self.other)
            )

    def test_auditor_read_access(self):
        self.grant(AUDITOR)
        require_audit_access(self.user)

    def test_auditor_policy_denied(self):
        self.grant(AUDITOR)
        with self.assertRaises(PermissionDenied):
            require_policy_access(self.user)

    def test_admin_policy_access(self):
        self.grant(ADMIN)
        require_policy_access(self.user)

    def test_verifier_access(self):
        self.grant(VERIFIER)
        require_document_verification(self.user)

    def test_inactive_user_denied(self):
        self.grant(ADMIN)
        self.user.is_active = False
        with self.assertRaises(PermissionDenied):
            require_registry_access(self.user)

    def test_superuser_without_role_denied(self):
        self.user.is_superuser = True
        with self.assertRaises(PermissionDenied):
            require_registry_access(self.user)

    @override_settings(PKI_LAB_ONLY=False)
    def test_non_lab_denied(self):
        self.grant(ADMIN)
        with self.assertRaises(PermissionDenied):
            require_registry_access(self.user)
