import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('smt', '0008_multi_approval'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(name='ApprovalRound', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('uid', models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
            ('state', models.CharField(default='preparing', max_length=16)),
            ('roster', models.JSONField(default=list)),
            ('content_hash', models.CharField(max_length=64)),
            ('stamp', models.CharField(max_length=64)),
            ('url', models.URLField(max_length=500)),
            ('final_pdf', models.BinaryField(editable=False, null=True)),
            ('pdf_hash', models.CharField(blank=True, max_length=64)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('document', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='electronic_rounds', to='smt.document')),
        ]),
        migrations.CreateModel(name='ApprovalEvent', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('role', models.CharField(max_length=16)),
            ('action', models.CharField(max_length=16)),
            ('name', models.CharField(max_length=255)),
            ('position', models.CharField(blank=True, max_length=255)),
            ('note', models.TextField(blank=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ('round', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='events', to='smt.approvalround')),
        ], options={'ordering': ['id']}),
        migrations.CreateModel(name='ApprovalMail', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('email', models.EmailField(max_length=254)),
            ('stage', models.CharField(max_length=16)),
            ('state', models.CharField(default='queued', max_length=16)),
            ('subject', models.CharField(max_length=200)),
            ('body', models.TextField()),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('recipient', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ('round', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='mail', to='smt.approvalround')),
        ]),
        migrations.AddConstraint(model_name='approvalround', constraint=models.UniqueConstraint(
            fields=('document',), condition=models.Q(state__in=['preparing','verifying','approving']), name='smt_one_open_electronic_round')),
        migrations.AddConstraint(model_name='approvalevent', constraint=models.UniqueConstraint(
            fields=('round','actor'), condition=models.Q(action='sign'), name='smt_one_electronic_sign_per_actor')),
        migrations.AddConstraint(model_name='approvalmail', constraint=models.UniqueConstraint(
            fields=('round','recipient','stage'), name='smt_one_electronic_email_per_stage')),
    ]
