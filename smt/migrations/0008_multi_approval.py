from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('smt', '0007_process_diagram_output')]
    operations = [
        migrations.AddField(model_name='document', name='approval_team',
                            field=models.JSONField(blank=True, default=dict, editable=False)),
        migrations.AddField(model_name='document', name='approval_progress',
                            field=models.JSONField(blank=True, default=dict, editable=False)),
    ]
