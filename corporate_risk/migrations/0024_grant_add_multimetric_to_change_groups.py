from django.conf import settings
from django.db import migrations


def grant_add_to_change_holders(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    perms = {
        p.codename: p
        for p in Permission.objects.filter(
            content_type__app_label="corporate_risk",
            codename__in=[
                "add_multimetricmontecarloresult",
                "change_multimetricmontecarloresult",
            ],
        )
    }
    add, change = perms.get("add_multimetricmontecarloresult"), perms.get("change_multimetricmontecarloresult")
    if not (add and change):
        return  # fresh database: no group can hold the permission yet
    for group in Group.objects.filter(permissions=change):
        group.permissions.add(add)
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    for user in User.objects.filter(user_permissions=change):
        user.user_permissions.add(add)


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("corporate_risk", "0023_ai_insight_context_and_decision_draft"),
    ]

    operations = [
        migrations.RunPython(grant_add_to_change_holders, migrations.RunPython.noop),
    ]
