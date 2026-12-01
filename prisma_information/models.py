from django.core.exceptions import ValidationError
from django.db import models
from .catalog import CHOICES

class ModuleDocumentLink(models.Model):
    module_key=models.CharField('Bagian flowchart',max_length=30,choices=CHOICES)
    document=models.ForeignKey('smt.Document',on_delete=models.PROTECT,related_name='prisma_information_links',verbose_name='Dokumen PI atau IK')
    note=models.CharField('Keterangan keterkaitan',max_length=240,blank=True)
    active=models.BooleanField('Tampilkan pada informasi PRISMA',default=True)
    order=models.PositiveIntegerField('Urutan',default=0)
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        verbose_name='Tautan modul ke PI dan IK'
        verbose_name_plural='Tautan modul ke PI dan IK'
        ordering=('module_key','order','pk')
        constraints=[models.UniqueConstraint(fields=('module_key','document'),name='prisma_info_unique_module_doc')]
    def clean(self):
        super().clean()
        if self.document_id and self.document.jenis not in ('PI','IK'):
            raise ValidationError({'document':'Pilih dokumen Prosedur Integrasi atau Instruksi Kerja.'})
    def __str__(self):return f'{self.get_module_key_display()} — {self.document.nomor}'
