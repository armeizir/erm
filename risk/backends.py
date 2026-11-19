import logging

import ldap

from django.conf import settings

logger = logging.getLogger(__name__)
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import BaseBackend, ModelBackend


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

    def _resolve_local_user(self, User, *, samaccountname, email):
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
                normalized_email
                and existing_email
                and existing_email != normalized_email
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
        user = User.objects.create_user(
            username=normalized_username,
            email=normalized_email,
            is_staff=True,
            is_active=True,
        )
        return user, True

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None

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
                "employeeID",
                "title",
                "department",
                "manager",
                "distinguishedName",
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

            dn, entry = result[0]

            def get_attr(name, default=""):
                value = entry.get(name)
                if not value:
                    return default
                raw = value[0]
                if isinstance(raw, bytes):
                    return raw.decode("utf-8", errors="ignore")
                return str(raw)

            email = get_attr("mail", f"{username.lower()}@{ldap_settings['email_domain']}")
            full_name = get_attr("name", username)
            samaccountname = get_attr("sAMAccountName", username)
            employee_id = get_attr("employeeID", "")
            title = get_attr("title", "")
            department = get_attr("department", "")
            manager = get_attr("manager", "")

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
            )

            # An administrator's deactivation of an existing account wins over LDAP.
            if not created and not user.is_active:
                logger.warning("LDAP login refused for inactive user_id=%s", user.pk)
                return None

            # update data user lokal (new accounts are created active)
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

            # simpan atribut tambahan ke session kalau perlu
            if request is not None:
                request.session["ldap_name"] = full_name
                request.session["ldap_email"] = email
                request.session["ldap_employee_id"] = employee_id
                request.session["ldap_title"] = title
                request.session["ldap_department"] = department
                request.session["ldap_manager"] = manager
                request.session["ldap_dn"] = dn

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
    Fallback login lokal untuk admin Django.
    User harus aktif dan berstatus staff agar bisa masuk ke admin.
    """
    def authenticate(self, request, username=None, password=None, **kwargs):
        user = super().authenticate(
            request,
            username=username,
            password=password,
            **kwargs
        )
        if user and user.is_active and user.is_staff:
            return user
        return None
