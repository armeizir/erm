from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('smt', '0006_process_diagram')]
    operations = [
        migrations.AddField(model_name='processdiagram', name='preview_png', field=models.BinaryField(null=True, blank=True, editable=False)),
        migrations.AddField(model_name='processdiagram', name='include_pdf', field=models.BooleanField(default=True)),
        migrations.AddField(model_name='processdiagram', name='placement', field=models.CharField(max_length=12, default='lampiran', choices=[('lampiran','Lampiran'),('prosedur','Prosedur')])),
        migrations.AddField(model_name='processdiagram', name='orientation', field=models.CharField(max_length=12, default='auto', choices=[('auto','Otomatis'),('portrait','Portrait'),('landscape','Landscape')])),
    ]
