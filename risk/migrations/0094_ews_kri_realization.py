from django.db import migrations,models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies=[("risk","0093_ews_fx_monitoring"),("corporate_risk","0029_kri_monitoring")]
    operations=[
        migrations.AddField(model_name="ewsrule",name="kri_setup",field=models.OneToOneField(blank=True,null=True,editable=False,on_delete=django.db.models.deletion.PROTECT,related_name="ews_rule",to="corporate_risk.krimonitorsetup")),
        migrations.AddField(model_name="ewsrule",name="kri_activation",field=models.CharField(blank=True,editable=False,max_length=32)),
        migrations.AlterField(model_name="ewsrule",name="source",field=models.CharField("Sumber nilai",max_length=20,choices=[('actual','Aktual indikator (terverifikasi)'),('forecast','Prediksi metric (RiskForecastResult)'),('baseline','Baseline korporat'),('worst','Worst Case korporat'),('best','Best Case korporat'),('probability','Probabilitas tidak tercapai (%)'),('loss','Potential loss korporat'),('fx_deviation','Kurs USD: deviasi merugikan (%)'),('fx_impact','Kurs USD: tambahan beban arus kas (Rp)'),('kri_realization','KRI realisasi terverifikasi MRK')])),
    ]
