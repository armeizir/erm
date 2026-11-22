import logging

import ldap

from django.conf import settings

logger = logging.getLogger(__name__)
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import BaseBackend, ModelBackend
from django.contrib.auth.signals import user_logged_in
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.dispatch import receiver

# R1-N14 / C7: refuse a username after LOGIN_FAILURE_LIMIT sign-in attempts without a success within
# LOGIN_FAILURE_WINDOW, before AD or the local fallback sees the password. The count lives in the shared prisma_cache.
# ponytail: per username only; add a per-IP limit once nginx passes a trusted client IP (every request comes from 127.0.0.1).
LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW = 15 * 60


def _login_failure_key(username):
    return "login-fail:" + (username or "").strip().lower().split("@")[0]


def login_throttled(username):
    return cache.get(_login_failure_key(username), 0) >= LOGIN_FAILURE_LIMIT


def _hold_off(username):
    """Count this attempt before any password check; True when the username is held off.

    Counting first keeps parallel requests from all passing the gate while earlier ones are still binding.
    ponytail: get + set is not atomic, so a burst can still slip through in the milliseconds between them;
    a counter table updated with F("count") + 1 closes that if it ever matters.
    """
    key = _login_failure_key(username)
    count = cache.get(key, 0)
    if count >= LOGIN_FAILURE_LIMIT:
        return True  # a refused attempt is not counted, so the block ends on time
    try:
        cache.set(key, count + 1, LOGIN_FAILURE_WINDOW)
    except DatabaseError:
        # ponytail: fail open; while an import holds the SQLite write lock (R3-N04) this attempt goes
        # uncounted instead of turning the login page into a 500. Fixing R3-N04 (C16) removes the gap.
        logger.warning("login throttle: attempt not counted, cache write failed")
    return False


def _clear_attempts(username):
    try:
        cache.delete(_login_failure_key(username))
    except DatabaseError:
        logger.warning("login throttle: count not reset, cache write failed")


@receiver(user_logged_in)
def _reset_login_failures(sender, user, **kwargs):
    # Local fallback: the typed name is the local username. AD sign-ins are reset in PLNLDAPBackend.authenticate.
    _clear_attempts(user.get_username())


class PLNLDAPBackend(BaseBackend):
    LDAP_SERVER = ""
    LDAP_BASE_DN = ""
    LDAP_DOMAIN = ""
    LDAP_USER_FILTER = "(sAMAccountName={username})"
    LDAP_EMAIL_DOMAIN = ""

    def _is_configured_superuser(self, username, email):
        usernames = getattr(settings, "LDAP_SUPERUSER_USERNAMES", set())
        emails = getattr(settings, "LDAP_SUPERUSER_EMAILS", set())
        return username.lower() in usernames or email.lower() in emails

    def _settings(self):
        try:
            from risk.models import AppSetting

            app_setting = AppSetting.get_solo()
            return {
                "enabled": app_setting.ldap_aktif,
                "server": app_setting.ldap_server or self.LDAP_SERVER,
                "base_dn": app_setting.ldap_base_dn or self.LDAP_BASE_DN,
                "domain": app_setting.ldap_domain or self.LDAP_DOMAIN,
                "user_filter": app_setting.ldap_user_filter or self.LDAP_USER_FILTER,
                "email_domain": app_setting.ldap_email_domain or self.LDAP_EMAIL_DOMAIN,
                "debug": app_setting.ldap_debug,
            }
        except Exception:
            return {
                "enabled": getattr(settings, "LDAP_ENABLED", False),
                "server": getattr(settings, "LDAP_SERVER", self.LDAP_SERVER),
                "base_dn": getattr(settings, "LDAP_BASE_DN", self.LDAP_BASE_DN),
                "domain": getattr(settings, "LDAP_DOMAIN", self.LDAP_DOMAIN),
                "user_filter": getattr(settings, "LDAP_USER_FILTER", self.LDAP_USER_FILTER),
                "email_domain": getattr(settings, "LDAP_EMAIL_DOMAIN", self.LDAP_EMAIL_DOMAIN),
                "debug": getattr(settings, "LDAP_DEBUG", False),
            }

    def _resolve_local_user(self, User, *, samaccountname, email, username_email=None):
        """
        Resolve akun lokal dari identitas LDAP.

        Prioritas identitas:
        1. Email case-insensitive.
        2. Username case-insensitive.
        3. Create user baru hanya bila keduanya belum ada.

        Username existing tidak otomatis diganti ketika format
        sAMAccountName AD berubah.
        """
        normalized_email = (email or "").strip().lower()
        # Address a same-name local account must carry (or none) to be reused. Without an AD mail this is
        # username@domain: no email lookup is made, but a same-name account with another address is refused.
        expected_email = normalized_email or (username_email or "").strip().lower()
        normalized_username = (samaccountname or "").strip()

        if not normalized_username:
            raise RuntimeError(
                "LDAP tidak mengembalikan sAMAccountName yang valid."
            )

        # Identitas utama: email.
        if normalized_email:
            email_matches = User.objects.filter(
                email__iexact=normalized_email
            ).order_by("id")

            email_count = email_matches.count()

            if email_count == 1:
                return email_matches.first(), False

            if email_count > 1:
                # Bila database sudah terlanjur duplikat, jangan membuat
                # user ketiga. Username AD hanya digunakan untuk memilih
                # akun existing bila memang ada kecocokan jelas.
                username_match = email_matches.filter(
                    username__iexact=normalized_username
                ).first()

                if username_match is not None:
                    logger.warning(
                        "LDAP duplicate email detected: email=%s "
                        "count=%s; using matching username user_id=%s",
                        normalized_email,
                        email_count,
                        username_match.pk,
                    )
                    return username_match, False

                raise RuntimeError(
                    "Duplicate user email terdeteksi untuk "
                    f"{normalized_email!r}: {email_count} akun. "
                    "Merge akun duplikat sebelum login dilanjutkan."
                )

        # Fallback: username, tetapi case-insensitive.
        username_matches = User.objects.filter(
            username__iexact=normalized_username
        ).order_by("id")

        username_count = username_matches.count()

        if username_count == 1:
            username_user = username_matches.first()
            existing_email = (username_user.email or "").strip().lower()

            # Username boleh menjadi fallback hanya bila:
            # - akun lokal belum memiliki email; atau
            # - email existing sama dengan email LDAP.
            #
            # Jangan menimpa akun yang username-nya sama tetapi
            # ternyata memiliki identitas email berbeda.
            if (
                expected_email
                and existing_email
                and existing_email != expected_email
            ):
                raise RuntimeError(
                    "Username LDAP cocok dengan akun lokal tetapi email berbeda: "
                    f"username={normalized_username!r}, "
                    f"local_email={existing_email!r}, "
                    f"ldap_email={normalized_email!r}."
                )

            return username_user, False

        if username_count > 1:
            raise RuntimeError(
                "Duplicate username case-insensitive terdeteksi untuk "
                f"{normalized_username!r}: {username_count} akun."
            )

        # Benar-benar user baru.
        # Owner decision 2026-11-22: without an AD mail the new account gets username@domain so that
        # notifications reach it, unless another account already holds that address. It is only stored,
        # never used to find an account.
        new_email = normalized_email
        if (
            not new_email
            and "@" in expected_email
            and not expected_email.endswith("@")
            and not User.objects.filter(email__iexact=expected_email).exists()
        ):
            new_email = expected_email
        user = User.objects.create_user(
            username=normalized_username,
            email=new_email,
            is_staff=True,
            is_active=True,
        )
        return user, True

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None
        if _hold_off(username):
            # First backend: stopping here keeps both AD and the local fallback away from this password.
            raise PermissionDenied

        ldap_settings = self._settings()
        if not ldap_settings["enabled"]:
            return None
        if not all([ldap_settings["server"], ldap_settings["base_dn"], ldap_settings["domain"]]):
            return None

        original_username = username
        email_suffix = f"@{ldap_settings['email_domain']}".lower()

        if username.lower().endswith(email_suffix):
            username = username[: -len(email_suffix)]

        bind_username = f"{ldap_settings['domain']}\\{username}"

        if ldap_settings["debug"]:
            print(f"[LDAP DEBUG] original={original_username} normalized={username}")
            print(f"[LDAP DEBUG] binding as {bind_username}")

        conn = None

        try:
            conn = ldap.initialize(ldap_settings["server"])
            conn.set_option(ldap.OPT_PROTOCOL_VERSION, 3)
            conn.set_option(ldap.OPT_REFERRALS, 0)

            # 1. Bind langsung sebagai user login
            conn.simple_bind_s(bind_username, password)

            # 2. Search atribut user setelah bind sukses
            search_filter = ldap_settings["user_filter"].format(username=username)
            attrs = [
                "mail",
                "name",
                "sAMAccountName",
            ]

            result = conn.search_s(
                ldap_settings["base_dn"],
                ldap.SCOPE_SUBTREE,
                search_filter,
                attrs,
            )

            if not result:
                if ldap_settings["debug"]:
                    print("[LDAP DEBUG] search result empty")
                return None

            entry = result[0][1]

            def get_attr(name, default=""):
                value = entry.get(name)
                if not value:
                    return default
                raw = value[0]
                if isinstance(raw, bytes):
                    return raw.decode("utf-8", errors="ignore")
                return str(raw)

            # C5 / R1-N12: no synthetic username@domain when AD has no mail. That address could belong to
            # another local account (a superuser included); without mail the login matches on the username only.
            email = get_attr("mail", "")
            full_name = get_attr("name", username)
            samaccountname = get_attr("sAMAccountName", username)

            if ldap_settings["debug"]:
                print(f"[LDAP DEBUG] bind success, ldap user={samaccountname}, email={email}")

            User = get_user_model()

            # Identitas utama user LDAP adalah email.
            # Perubahan format sAMAccountName tidak boleh membuat akun baru.
            email = (email or "").strip().lower()
            samaccountname = (samaccountname or "").strip()

            user, created = self._resolve_local_user(
                User,
                samaccountname=samaccountname,
                email=email,
                username_email=f"{samaccountname.lower()}@{ldap_settings['email_domain']}",
            )

            # An administrator's deactivation of an existing account wins over LDAP.
            if not created and not user.is_active:
                logger.warning("LDAP login refused for inactive user_id=%s", user.pk)
                return None

            # update data user lokal (new accounts are created active)
            if email:  # an AD entry without mail keeps the local address
                user.email = email
            user.is_staff = True
            if self._is_configured_superuser(samaccountname, email):
                user.is_superuser = True

            # isi first_name / last_name sederhana
            parts = full_name.split()
            if parts:
                user.first_name = parts[0]
                user.last_name = " ".join(parts[1:]) if len(parts) > 1 else ""

            user.save()
            # Reset the name that was counted: after an AD rename it differs from the local username.
            _clear_attempts(original_username)

            return user

        except ldap.INVALID_CREDENTIALS:
            if ldap_settings["debug"]:
                print("[LDAP DEBUG] invalid credentials")
            return None
        except ldap.LDAPError as e:
            if ldap_settings["debug"]:
                print(f"[LDAP DEBUG] LDAP error: {e}")
            return None
        except Exception as e:
            if ldap_settings["debug"]:
                print(f"[LDAP DEBUG] general error: {e}")
            return None
        finally:
            if conn is not None:
                try:
                    conn.unbind_s()
                except Exception:
                    pass

    def get_user(self, user_id):
        User = get_user_model()
        try:
            user = User._default_manager.get(pk=user_id)
        except User.DoesNotExist:
            return None
        return user if user.is_active else None


class SuperuserOnlyModelBackend(ModelBackend):
    """
    Fallback login dengan password lokal, hanya untuk superuser staff aktif
    (akun darurat saat AD tidak bisa dipakai). Akun lain wajib login lewat AD.
    Pemeriksaan izin (has_perm) tetap dilayani ModelBackend untuk semua user,
    termasuk user yang login lewat AD.
    """
    def user_can_authenticate(self, user):
        # Dipakai authenticate() dan get_user(), jadi sesi lama dari fallback
        # milik akun non-superuser ikut ditolak.
        return user.is_superuser and user.is_staff and super().user_can_authenticate(user)
