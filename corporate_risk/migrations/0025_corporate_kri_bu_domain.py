from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('corporate_risk', '0024_corporate_kri_draft')]
    operations = [
        migrations.AlterField(
            model_name='corporatekridraft',
            name='domain',
            field=models.CharField(max_length=2, choices=[('TI', 'TI'), ('OT', 'OT'), ('BU', 'BID/UB')]),
        ),
    ]
