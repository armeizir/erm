from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [('smt','0005_document_revision_entry'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [migrations.CreateModel(name='ProcessDiagram', fields=[
        ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
        ('version',models.PositiveIntegerField()),('xml',models.TextField()),('created_at',models.DateTimeField(auto_now_add=True)),
        ('created_by',models.ForeignKey(blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL,to=settings.AUTH_USER_MODEL)),
        ('document',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,related_name='process_diagrams',to='smt.document')),
    ],options={'ordering':['-version'],'constraints':[models.UniqueConstraint(fields=('document','version'),name='smt_unique_process_version')]})]
