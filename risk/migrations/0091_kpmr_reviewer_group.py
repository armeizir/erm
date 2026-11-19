from django.contrib.auth.management import create_permissions
from django.db import migrations

GROUP = "Reviewer KPMR - Sub Bidang Manajemen Risiko"
MODELS = ("kpmrperiode", "kpmrindikatorresmi", "kpmrsubindikatorresmi")


def create_group(apps, schema_editor):
    # Permission rows are normally created after migrate; make sure they exist.
    config = apps.get_app_config("risk")
    config.models_module = True
    create_permissions(config, verbosity=0, apps=apps)
    config.models_module = None
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    group, _ = Group.objects.get_or_create(name=GROUP)
    codenames = [f"{action}_{model}" for action in ("add", "change") for model in MODELS]
    group.permissions.set(
        Permission.objects.filter(content_type__app_label="risk", codename__in=codenames)
    )


class Migration(migrations.Migration):
    dependencies = [
        ("risk", "0090_whatsappmonitoringdelivery"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [migrations.RunPython(create_group, migrations.RunPython.noop)]
