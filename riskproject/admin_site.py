from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from risk.backends import login_throttled
from django.apps import apps
from django.urls import reverse
from masterdata.models import (
    BusinessArea,
    CompanyCode,
    Directorate,
    Division,
    OrganizationUnit,
    PersonnelArea,
    PersonnelSubArea,
)
from monthly_report.models import (
    MonthlyRiskReport,
    MonthlyRiskReportChange,
    MonthlyRiskReportItem,
    MonthlyRiskReportKMAlignment,
    MonthlyRiskReportLossEvent,
    MonthlyRiskReportSubmissionLog,
)
from corporate_risk.models import (
    MonteCarloMetricHistory,
    MultiMetricAIInsightKorporat,
    MultiMetricMonteCarloResult,
    RiskMetric,
)

from core.access_policy import (
    organizational_groups_for_user,
    user_has_organizational_scope,
)

from risk.models import (
    AppSetting,
    KnowledgeBaseArticle,
    KnowledgeBaseCategory,
    KontrakManajemen,
    BagianKontrakManajemen,
    ItemKontrakManajemen,
    MasterTemplateKM,
    MasterBagianKM,
    RKAPItem,
    RKMSummary,
    RKMItem,
    ReAssessmentSummary,
    ReAssessmentItem,
    KPMRSummary,
    KPMRItem,
    RiskManagementReview,
    ProfilRisikoKorporatSummary,
    ProfilRisikoKorporatItem,
    ProfilRisikoKorporatSumber,
    KategoriRisiko,
    MasterJenisExistingControl,
    MasterEfektivitasKontrol,
    MasterKategoriDampak,
    MasterJenisProgramRKAP,
    MasterJenisRencanaPerlakuanRisiko,
    MasterLevelRisiko,
    MasterOpsiPerlakuanRisiko,
    MasterPosAnggaran,
    MasterSkalaDampak,
    MasterSkalaProbabilitas,
    PenugasanUnitBisnis,
    RiskMatrix,
    SasaranKBUMN,
    TaksonomiT3,
)


class ThrottledLoginForm(AdminAuthenticationForm):
    def get_invalid_login_error(self):
        if login_throttled(self.cleaned_data.get("username")):
            return ValidationError(
                "Terlalu banyak percobaan login gagal untuk akun ini. Coba lagi dalam 15 menit.",
                code="throttled",
            )
        return super().get_invalid_login_error()


class RiskAdminSite(AdminSite):
    login_form = ThrottledLoginForm
    site_header = "Manajemen Risiko PLN Batam"
    site_title = "Manajemen Risiko PLN Batam"
    index_title = "Dashboard Enterprise"
    metric_history_input_url = "/corporate-risk/metric-history-input/"

    def each_context(self, request):
        context = super().each_context(request)
        app_setting = AppSetting.get_solo()
        self.site_header = app_setting.nama_aplikasi
        self.site_title = app_setting.nama_aplikasi
        context["app_setting"] = app_setting
        context["sidebar_sections"] = self._sidebar_sections(request)
        return context

    def _bid_ub_allowed_menu_urls(self):
        """
        Whitelist menu untuk user Bidang / Unit Bisnis non-superuser.

        Hanya lima kelompok bisnis:
        1. KM
        2. RKM
        3. Profil Risiko Bidang/Unit Bisnis
        4. Laporan Risiko Bulanan
        5. KPMR
        """
        return {
            # 1. Kontrak Manajemen
            "/admin/risk/kontrakmanajemen/",
            "/admin/risk/itemkontrakmanajemen/",

            # 2. Rencana Kerja Manajemen
            "/admin/risk/rkmsummary/",
            "/admin/risk/rkmitem/",

            # 3. Profil Risiko Bidang / Unit Bisnis
            "/admin/risk/reassessmentsummary/",
            "/admin/risk/reassessmentitem/",
            "/admin/risk/picontrolassessment/",
            "/admin/risk/risktreatmentchangerequest/",
            "/admin/risk/profilecompletenessmonitor/",
            "/admin/risk/profilecompletenessassessment/",
            "/admin/risk/profilecompletenessnotificationlog/",

            # 4. Laporan Risiko Bulanan
            reverse(
                "risk_admin:"
                "monthly_report_monthlyriskreport_changelist"
            ),
            reverse(
                "risk_admin:"
                "monthly_report_monthlyriskreportitem_changelist"
            ),
            reverse(
                "risk_admin:"
                "monthly_report_monthlyriskreportkmalignment_changelist"
            ),
            reverse(
                "risk_admin:"
                "monthly_report_monthlyriskreportchange_changelist"
            ),
            reverse(
                "risk_admin:"
                "monthly_report_monthlyriskreportlossevent_changelist"
            ),
            reverse(
                "risk_admin:"
                "monthly_report_monthlyriskreportsubmissionlog_changelist"
            ),

            # 5. KPMR
            "/admin/risk/kpmrsummary/",
            "/admin/risk/kpmritem/",

            # SMT: tetap mengikuti izin model Django
            "/admin/smt/prosedurintegrasi/",
            "/admin/smt/instruksikerja/",
            # ICoFR Phase 1 (permission tetap ditentukan oleh Django model permissions)
            "/admin/icofr/icofrperiod/",
            "/admin/icofr/rcmset/",
            "/admin/icofr/rcmrisk/",
            "/admin/icofr/rcmcontrol/",
            "/admin/icofr/rcmentry/",
            "/admin/icofr/rcmmapping/",
            "/admin/icofr/rcmimportbatch/",
            # ICoFR Phase 2
            "/admin/icofr/icofrschedule/",
            "/admin/icofr/icofrdistributionbatch/",
            "/admin/icofr/icofrworkitem/",
            "/admin/icofr/icofrquestion/",
            "/admin/icofr/questionnairesubmission/",
            "/admin/icofr/csaineffectivenesscategory/",
            "/admin/icofr/csaassessment/",
            "/admin/icofr/csaassessmentreviewlog/",
            "/admin/icofr/csasample/",
        }

    def _allowed_menu_urls(self, request):
        allowed_urls = {
            model["admin_url"]
            for app in self.get_app_list(request)
            for model in app.get("models", [])
            if model.get("admin_url")
        }

        if (
            request.user.is_active
            and request.user.is_staff
            and request.user.has_perm(
                "awareness.view_campaign_report"
            )
        ):
            allowed_urls.add(
                "/admin/awareness/awarenesscampaign/report/"
            )

        # Defense-in-depth:
        # user BID/UB non-superuser tidak boleh melihat menu
        # di luar lima kelompok yang telah ditetapkan.
        if user_has_organizational_scope(request.user):
            allowed_urls &= self._bid_ub_allowed_menu_urls()

        # KRI governance remains scoped by workflow unit membership, not global admin.
        from corporate_risk import kri_workflow as kwf
        from corporate_risk.kri_workflow_views import scope as kri_scope
        if kwf.staff(request.user) and (request.user.is_superuser or kwf.mrk(request.user) or request.user.has_perm(kwf.SUBMIT)):
            from django.core.exceptions import PermissionDenied
            try:
                visible=kri_scope(request.user)
                if request.user.is_superuser or kwf.mrk(request.user) or visible.exists():
                    allowed_urls.update({
                        "/admin/corporate_risk/corporatekridraft/quality/",
                        "/admin/corporate_risk/corporatekridraft/workflow/",
                        "/admin/corporate_risk/corporatekridraft/takeout/",
                    })
            except PermissionDenied:
                pass
        return allowed_urls

    def _can_access_metric_history_input(self, request):
        user = request.user
        return (
            user.is_active
            and user.is_staff
            and (
                user.has_perm("corporate_risk.add_montecarlometrichistory")
                or user.has_perm("corporate_risk.change_montecarlometrichistory")
            )
        )

    def _filter_dashboard_sections(self, sections, allowed_urls):
        visible_sections = []
        for section in sections:
            visible_items = [
                nav_item
                for nav_item in section["items"]
                if nav_item["url"].split("?", 1)[0] in allowed_urls
            ]
            if visible_items:
                visible_sections.append({**section, "items": visible_items})
        return visible_sections

    def _assigned_units_for_user(self, user):
        """
        Dashboard memakai Group organisasi BID/UB sebagai scope data.
        """
        return organizational_groups_for_user(user)

    def _unit_limited_count(self, request, model, unit_lookup):
        queryset = model.objects.all()
        if request.user.is_superuser:
            return queryset.count()
        return queryset.filter(
            **{f"{unit_lookup}__in": self._assigned_units_for_user(request.user)}
        ).count()

    def _safe_model_count(self, app_label, model_name):
        try:
            return apps.get_model(app_label, model_name).objects.count()
        except Exception:
            return 0

    def _dashboard_stat_cards(self, stats, allowed_urls):
        cards = [
            ("RKAP", stats["rkap"], "/admin/risk/rkapitem/"),
            ("Korporat", stats["corporate"], "/admin/risk/profilrisikokorporatsummary/"),
            ("KM", stats["km"], "/admin/risk/kontrakmanajemen/"),
            ("RKM", stats["rkm"], "/admin/risk/rkmsummary/"),
            ("Profil Risiko Unit/Bidang", stats["reassessment"], "/admin/risk/reassessmentsummary/"),
            ("KPMR", stats["kpmr"], "/admin/risk/kpmrsummary/"),
            ("SPIN", stats.get("icofr", 0), reverse("risk_admin:icofr_rcmset_changelist")),
            ("Laporan Bulanan", stats["monthly_report"], reverse("risk_admin:monthly_report_monthlyriskreport_changelist")),
            ("Risk Awareness", stats["awareness"], "/admin/awareness/awarenesscampaign/"),
            ("Knowledge Base", stats["knowledge_base"], reverse("risk_admin:risk_knowledgebasearticle_changelist")),
            ("Organisasi", stats["organization"], reverse("risk_admin:masterdata_organizationunit_changelist")),
        ]
        return [
            {"label": label, "value": value}
            for label, value, url in cards
            if url in allowed_urls
        ]

    def _sidebar_sections(self, request):
        allowed_urls = set(self._allowed_menu_urls(request))

        # PRISMA_KRI_MENU_V2
        kri_root = "/admin/corporate_risk/corporatekridraft/"

        if kri_root + "workflow/" in allowed_urls:
            allowed_urls.update({
                kri_root + "progress/",
                kri_root + "weight-scenarios/",
                kri_root + "monitor/",
            })

        if (
            request.user.is_active
            and request.user.is_staff
            and request.user.is_superuser
            and kri_root in allowed_urls
        ):
            allowed_urls.add(kri_root + "ba/")

        def item(label, url):
            return {"label": label, "url": url}

        sections = [
            {
                "level": "Strategic Level",
                "groups": [
                    {
                        "title": "RKAP",
                        "items": [
                            item("RKAP Item", "/admin/risk/rkapitem/"),
                        ],
                    },
                    {
                        # KM_KORPORAT_STRATEGIC_MENU_V1
                        "title": "Kontrak Manajemen Korporat",
                        "items": [
                            item(
                                "KM Korporat",
                                "/admin/risk/kontrakmanajemenkorporat/",
                            ),
                            item(
                                "Item KM Korporat",
                                "/admin/risk/itemkontrakmanajemenkorporat/",
                            ),
                        ],
                    },
                    {
                        "title": "Profil Risiko Korporat",
                        "items": [
                            item("Profil Risiko Korporat", "/admin/risk/profilrisikokorporatsummary/"),
                            item("Buku Profil Risiko Korporat", "/admin/risk_book/riskprofilebook/"),
                            item("Persetujuan Buku Profil Risiko", "/admin/risk_book/riskprofilebook/approval-inbox/"),
                            item("Item Risiko Korporat", "/admin/risk/profilrisikokorporatitem/"),
                            item("Sumber Risiko Korporat", "/admin/risk/profilrisikokorporatsumber/"),
                        ],
                    },
                    {
                        # PRISMA_KRI_MENU_V1
                        "title": "Key Risk Indicator (KRI)",
                        "items": [
                            item("Dashboard Progres KRI", "/admin/corporate_risk/corporatekridraft/progress/"),
                            item("Matriks KRI Korporat", "/admin/corporate_risk/corporatekridraft/"),
                            item("KRI Quality & Readiness", "/admin/corporate_risk/corporatekridraft/quality/"),
                            item("Workflow Verifikasi KRI", "/admin/corporate_risk/corporatekridraft/workflow/"),
                            item("Review Keputusan Take Out", "/admin/corporate_risk/corporatekridraft/takeout/"),
                            item("Review Pembobotan KRI", "/admin/corporate_risk/corporatekridraft/weight-scenarios/"),
                            item("BA Kesepakatan KRI", "/admin/corporate_risk/corporatekridraft/ba/"),
                            item("Realisasi & Monitoring KRI", "/admin/corporate_risk/corporatekridraft/monitor/"),
                            item("Pengaturan EWS Korporat", "/admin/risk/ewsrule/"),
                            item("Peringatan dan Tindak Lanjut EWS", "/admin/risk/ewsalert/"),
                        ],
                    },
                    {
                        "title": "Monte Carlo Korporat",
                        "items": [
                            item("Risk Metrics", "/admin/corporate_risk/riskmetric/"),
                            item("Metric History", "/admin/corporate_risk/montecarlometrichistory/"),
                            item("Multi Metric Monte Carlo Results", "/admin/corporate_risk/multimetricmontecarloresult/"),
                            item("Multi Metric AI Insight", "/admin/corporate_risk/multimetricaiinsightkorporat/"),
                        ],
                    },
                ],
            },
            {
                "level": "Management Level",
                "groups": [
                    {
                        "title": "Kontrak Manajemen (KM)",
                        "items": [
                            item("Template KM", "/admin/risk/mastertemplatekm/"),
                            item("Kontrak Manajemen Unit/Bidang", "/admin/risk/kontrakmanajemen/"),
                            item("Item Kontrak Manajemen", "/admin/risk/itemkontrakmanajemen/"),
                        ],
                    },
                    {
                        "title": "Rencana Kerja Manajemen (RKM)",
                        "items": [
                            item("RKM Unit/Bidang", "/admin/risk/rkmsummary/"),
                            item("Item RKM", "/admin/risk/rkmitem/"),
                        ],
                    },
                    {
                        "title": "Risk Awareness",
                        "items": [
                            item("Program Awareness", "/admin/awareness/awarenesscampaign/"),
                            item("Bank Soal", "/admin/awareness/awarenessquestion/"),
                            item("Attempt User", "/admin/awareness/awarenessattempt/"),
                            item("Report Awareness", "/admin/awareness/awarenesscampaign/report/"),
                        ],
                    },
                ],
            },
            {
                "level": "Operational Level",
                "groups": [
                    {
                        "title": "Profil Risiko Bidang/Unit Bisnis",
                        "items": [
                            item("Profil Risiko Unit/Bidang", "/admin/risk/reassessmentsummary/"),
                            item("Monitoring Kelengkapan", "/admin/risk/profilecompletenessmonitor/"),
                            item("Item Risiko Unit/Bidang", "/admin/risk/reassessmentitem/"),
                            item("Penilaian Efektivitas Kontrol (PI MRK-02)", "/admin/risk/picontrolassessment/"),
                            item("Perubahan Rencana Perlakuan", "/admin/risk/risktreatmentchangerequest/"),
                        ],
                    },
                    {
                        "title": "Laporan Risiko Bulanan",
                        "items": [
                            item("Laporan Risiko Bulanan", reverse("risk_admin:monthly_report_monthlyriskreport_changelist")),
                            item("Item Laporan Risiko", reverse("risk_admin:monthly_report_monthlyriskreportitem_changelist")),
                            item("Kesesuaian KM", reverse("risk_admin:monthly_report_monthlyriskreportkmalignment_changelist")),
                            item("III.D - Perubahan Profil/Strategi", reverse("risk_admin:monthly_report_monthlyriskreportchange_changelist")),
                            item("III.E - Loss Event Database", reverse("risk_admin:monthly_report_monthlyriskreportlossevent_changelist")),
                            item("Log Submit/Approval", reverse("risk_admin:monthly_report_monthlyriskreportsubmissionlog_changelist")),
                        ],
                    },
                ],
            },
            {
                "level": "Evaluation Level",
                "groups": [
                    {
                        "title": "KPMR",
                        "items": [
                            item("KPMR Unit/Bidang", "/admin/risk/kpmrsummary/"),
                            item("Item KPMR", "/admin/risk/kpmritem/"),
                        ],
                    },
                ],
            },
            {
                "level": "Assurance & Control",
                "groups": [
                    {
                        "title": "SPIN — Sistem Pengendalian Intern",
                        "items": [
                            item("Periode SPIN", reverse("risk_admin:icofr_icofrperiod_changelist")),
                            item("RCM SPIN — Semua Cakupan", reverse("risk_admin:icofr_rcmset_changelist")),
                            item("ICOFR — Pelaporan Keuangan", reverse("risk_admin:icofr_rcmset_changelist") + "?scope_icofr__exact=1"),
                            item("Risiko RCM", reverse("risk_admin:icofr_rcmrisk_changelist")),
                            item("Pengendalian RCM", reverse("risk_admin:icofr_rcmcontrol_changelist")),
                            item("Entry RCM", reverse("risk_admin:icofr_rcmentry_changelist")),
                            item("Mapping RCM", reverse("risk_admin:icofr_rcmmapping_changelist")),
                            item("Penjadwalan", reverse("risk_admin:icofr_icofrschedule_changelist")),
                            item("Pelaksana Risk Control", reverse("risk_admin:icofr_icofrworkitem_changelist")),
                            item("Master Kuesioner", reverse("risk_admin:icofr_icofrquestion_changelist")),
                            item("Kuesioner", reverse("risk_admin:icofr_questionnairesubmission_changelist")),
                            item("Master Ketidakefektifan", reverse("risk_admin:icofr_csaineffectivenesscategory_changelist")),
                            item("CSA Line 1", reverse("risk_admin:icofr_csaassessment_changelist")),
                            item("Riwayat Review CSA", reverse("risk_admin:icofr_csaassessmentreviewlog_changelist")),
                            item("Sampel CSA", reverse("risk_admin:icofr_csasample_changelist")),
                            item("Riwayat Distribusi", reverse("risk_admin:icofr_icofrdistributionbatch_changelist")),
                            item("Riwayat Import RCM", reverse("risk_admin:icofr_rcmimportbatch_changelist")),
                        ],
                    },
                    {
                        "title": "SMT (Sistem Manajemen Terintegrasi)",
                        "items": [
                            item("Prosedur Integrasi (PI)", reverse("risk_admin:smt_prosedurintegrasi_changelist")),
                            item("Instruksi Kerja (IK)", reverse("risk_admin:smt_instruksikerja_changelist")),
                        ],
                    },
                ],
            },
            {
                "level": "Support Modules",
                "groups": [
                    {
                        "title": "Master Organisasi",
                        "items": [
                            item("Company Code", reverse("risk_admin:masterdata_companycode_changelist")),
                            item("Business Area", reverse("risk_admin:masterdata_businessarea_changelist")),
                            item("Personnel Area", reverse("risk_admin:masterdata_personnelarea_changelist")),
                            item("Personnel Sub Area", reverse("risk_admin:masterdata_personnelsubarea_changelist")),
                            item("Directorate", reverse("risk_admin:masterdata_directorate_changelist")),
                            item("Division", reverse("risk_admin:masterdata_division_changelist")),
                            item("Organization Unit", reverse("risk_admin:masterdata_organizationunit_changelist")),
                            item(
                                "Penugasan User",
                                reverse(
                                    "risk_admin:"
                                    "masterdata_organizationunituserassignment_changelist"
                                ),
                            ),
                        ],
                    },
                    {
                        "title": "Master Data Risiko",
                        "items": [
                            item("Taksonomi T3", "/admin/risk/taksonomit3/"),
                            item("Kategori Risiko", "/admin/risk/kategoririsiko/"),
                            item("Sasaran KBUMN", "/admin/risk/sasarankbumn/"),
                            item("Jenis Existing Control", "/admin/risk/masterjenisexistingcontrol/"),
                            item("Penilaian Efektivitas Kontrol", "/admin/risk/masterefektivitaskontrol/"),
                            item("Kategori Dampak", "/admin/risk/masterkategoridampak/"),
                            item("Skala Dampak", "/admin/risk/masterskaladampak/"),
                            item("Skala Probabilitas", "/admin/risk/masterskalaprobabilitas/"),
                            item("Level Risiko", "/admin/risk/masterlevelrisiko/"),
                            item("Matriks Risiko", "/admin/risk/riskmatrix/"),
                            item("Opsi Perlakuan Risiko", "/admin/risk/masteropsiperlakuanrisiko/"),
                            item("Jenis Rencana Perlakuan Risiko", "/admin/risk/masterjenisrencanaperlakuanrisiko/"),
                            item("Pos Anggaran", "/admin/risk/masterposanggaran/"),
                            item("Jenis Program Dalam RKAP", "/admin/risk/masterjenisprogramrkap/"),
                        ],
                    },
                    {
                        "title": "Authentication and Authorization",
                        "items": [
                            item("Bidang / Unit Bisnis", "/admin/auth/group/"),
                            item("Users", "/admin/auth/user/"),
                        ],
                    },
                    {
                        "title": "Pengaturan Sistem",
                        "items": [
                            item("Pengaturan Aplikasi, Logo, LDAP & AI", reverse("risk_admin:risk_appsetting_changelist")),
                            item("Tahun Buku", reverse("risk_admin:masterdata_tahunbuku_changelist")),
                            item("Periode Laporan", reverse("risk_admin:masterdata_periodelaporan_changelist")),
                        ],
                    },
                    {
                        "title": "Knowledge Base",
                        "items": [
                            item("Kategori Knowledge Base", reverse("risk_admin:risk_knowledgebasecategory_changelist")),
                            item("Artikel Knowledge Base", reverse("risk_admin:risk_knowledgebasearticle_changelist")),
                        ],
                    },
                ],
            },
        ]

        visible_sections = []
        for section in sections:
            visible_groups = []
            for group in section["groups"]:
                visible_items = [
                    nav_item
                    for nav_item in group["items"]
                    if nav_item["url"].split("?", 1)[0] in allowed_urls
                ]
                if visible_items:
                    visible_groups.append({**group, "items": visible_items})
            if visible_groups:
                visible_sections.append({**section, "groups": visible_groups})
        # PRISMA_MRK_WA_CENTER_V3
        if request.user.is_active and request.user.is_staff and request.user.is_superuser:
            wa_group = {"title": "Notifikasi", "items": [{"label": "Notifikasi WhatsApp MRK", "url": reverse("mrk_wa_center")}]}
            wa_section = next((s for s in visible_sections if s["level"].casefold() == "penguatan risiko"), None)
            if wa_section is not None:
                wa_section["groups"].append(wa_group)
            else:
                visible_sections.insert(0, {"level": "Penguatan Risiko", "groups": [wa_group]})
        return visible_sections

    def index(self, request, extra_context=None):
        extra_context = extra_context or {}

        stats = {
            "rkap": self._unit_limited_count(request, RKAPItem, "unit_penanggung_jawab"),
            "corporate": ProfilRisikoKorporatSummary.objects.count(),
            "km": self._unit_limited_count(request, KontrakManajemen, "unit_bisnis"),
            "template_km": MasterTemplateKM.objects.count(),
            "rkm": self._unit_limited_count(request, RKMSummary, "unit_bisnis"),
            "reassessment": self._unit_limited_count(request, ReAssessmentSummary, "unit_bisnis"),
            "kpmr": self._unit_limited_count(request, KPMRSummary, "unit_bisnis"),
            "risk_review": self._unit_limited_count(request, RiskManagementReview, "unit_bisnis"),
            "monthly_report": self._unit_limited_count(
                request,
                MonthlyRiskReport,
                "reassessment__unit_bisnis",
            ),
            "monthly_report_detail": (
                self._unit_limited_count(request, MonthlyRiskReportItem, "report__reassessment__unit_bisnis")
                + self._unit_limited_count(request, MonthlyRiskReportKMAlignment, "report_item__report__reassessment__unit_bisnis")
                + self._unit_limited_count(request, MonthlyRiskReportChange, "report__reassessment__unit_bisnis")
                + self._unit_limited_count(request, MonthlyRiskReportLossEvent, "report__reassessment__unit_bisnis")
                + self._unit_limited_count(request, MonthlyRiskReportSubmissionLog, "report__reassessment__unit_bisnis")
            ),
            "organization": (
                CompanyCode.objects.count()
                + BusinessArea.objects.count()
                + PersonnelArea.objects.count()
                + PersonnelSubArea.objects.count()
                + Directorate.objects.count()
                + Division.objects.count()
                + OrganizationUnit.objects.count()
            ),
            "monte_carlo": (
                RiskMetric.objects.count()
                + MonteCarloMetricHistory.objects.count()
                + MultiMetricMonteCarloResult.objects.count()
                + MultiMetricAIInsightKorporat.objects.count()
            ),
            "awareness": (
                self._safe_model_count("awareness", "AwarenessCampaign")
                + self._safe_model_count("awareness", "AwarenessQuestion")
            ),
            "icofr": self._safe_model_count("icofr", "RCMSet"),
            "users": User.objects.count(),
            "units": Group.objects.count(),
            "settings": AppSetting.objects.count(),
            "knowledge_base": (
                KnowledgeBaseCategory.objects.count()
                + KnowledgeBaseArticle.objects.count()
            ),
            "masters": (
                KategoriRisiko.objects.count()
                + MasterJenisExistingControl.objects.count()
                + MasterEfektivitasKontrol.objects.count()
                + MasterKategoriDampak.objects.count()
                + MasterJenisProgramRKAP.objects.count()
                + MasterJenisRencanaPerlakuanRisiko.objects.count()
                + MasterLevelRisiko.objects.count()
                + MasterOpsiPerlakuanRisiko.objects.count()
                + MasterPosAnggaran.objects.count()
                + MasterSkalaDampak.objects.count()
                + MasterSkalaProbabilitas.objects.count()
                + RiskMatrix.objects.count()
                + SasaranKBUMN.objects.count()
                + TaksonomiT3.objects.count()
            ),
        }

        sections = [
            {
                "title": "Pengaturan Sistem",
                "level": "settings",
                "color": "settings",
                "count": stats["settings"],
                "featured": True,
                "items": [
                    {
                        "label": "Pengaturan Aplikasi, Logo, LDAP & AI",
                        "url": reverse("risk_admin:risk_appsetting_changelist"),
                    },
                    {
                        "label": "Tahun Buku",
                        "url": reverse("risk_admin:masterdata_tahunbuku_changelist"),
                    },
                    {
                        "label": "Periode Laporan",
                        "url": reverse("risk_admin:masterdata_periodelaporan_changelist"),
                    },
                ],
            },
            {
                "title": "RKAP",
                "level": "strategic",
                "color": "teal",
                "count": stats["rkap"],
                "items": [
                    {"label": "RKAP Item", "url": "/admin/risk/rkapitem/"},
                ],
            },
            {
                "title": "Profil Risiko Korporat",
                "level": "strategic",
                "color": "corporate",
                "count": stats["corporate"],
                "items": [
                    {"label": "Profil Risiko Korporat", "url": "/admin/risk/profilrisikokorporatsummary/"},
                    {"label": "Buku Profil Risiko Korporat", "url": "/admin/risk_book/riskprofilebook/"},
                    {"label": "Persetujuan Buku Profil Risiko", "url": "/admin/risk_book/riskprofilebook/approval-inbox/"},
                    {"label": "Item Risiko Korporat", "url": "/admin/risk/profilrisikokorporatitem/"},
                    {"label": "Sumber Risiko Korporat", "url": "/admin/risk/profilrisikokorporatsumber/"},
                ],
            },
            {
                "title": "Monte Carlo Korporat",
                "level": "strategic",
                "color": "montecarlo",
                "count": stats["monte_carlo"],
                "items": [
                    {"label": "Risk Metrics", "url": "/admin/corporate_risk/riskmetric/"},
                    {"label": "Metric History", "url": "/admin/corporate_risk/montecarlometrichistory/"},
                    {"label": "Multi Metric Monte Carlo Results", "url": "/admin/corporate_risk/multimetricmontecarloresult/"},
                    {"label": "Multi Metric AI Insight", "url": "/admin/corporate_risk/multimetricaiinsightkorporat/"},
                ],
            },
            {
                "title": "Kontrak Manajemen (KM)",
                "level": "management",
                "color": "km",
                "count": stats["km"],
                "items": [
                    {"label": "Template KM", "url": "/admin/risk/mastertemplatekm/"},
                    {"label": "Kontrak Manajemen Unit/Bidang", "url": "/admin/risk/kontrakmanajemen/"},
                    {"label": "Item Kontrak Manajemen", "url": "/admin/risk/itemkontrakmanajemen/"},
                ],
            },
            {
                "title": "Risk Awareness",
                "level": "management",
                "color": "settings",
                "count": stats["awareness"],
                "items": [
                    {"label": "Program Awareness", "url": "/admin/awareness/awarenesscampaign/"},
                    {"label": "Bank Soal", "url": "/admin/awareness/awarenessquestion/"},
                    {"label": "Attempt User", "url": "/admin/awareness/awarenessattempt/"},
                    {"label": "Report Awareness", "url": "/admin/awareness/awarenesscampaign/report/"},
                ],
            },
            {
                "title": "Rencana Kerja Manajemen (RKM)",
                "level": "management",
                "color": "rkm",
                "count": stats["rkm"],
                "items": [
                    {"label": "RKM Unit/Bidang", "url": "/admin/risk/rkmsummary/"},
                    {"label": "Item RKM", "url": "/admin/risk/rkmitem/"},
                ],
            },
            {
                "title": "Profil Risiko Bidang/Unit Bisnis",
                "level": "operational",
                "color": "reassessment",
                "count": stats["reassessment"],
                "items": [
                    {"label": "Profil Risiko Unit/Bidang", "url": "/admin/risk/reassessmentsummary/"},
                    {"label": "Monitoring Kelengkapan", "url": "/admin/risk/profilecompletenessmonitor/"},
                    {"label": "Item Risiko Unit/Bidang", "url": "/admin/risk/reassessmentitem/"},
                    {"label": "Perubahan Rencana Perlakuan", "url": "/admin/risk/risktreatmentchangerequest/"},
                ],
            }, 
            {
                "title": "Laporan Risiko Bulanan",
                "level": "operational",
                "color": "orange",
                "count": stats["monthly_report"],
                "items": [
                    {
                        "label": "Laporan Risiko Bulanan",
                        "url": reverse("risk_admin:monthly_report_monthlyriskreport_changelist"),
                    },
                    {
                        "label": "Item Laporan Risiko",
                        "url": reverse("risk_admin:monthly_report_monthlyriskreportitem_changelist"),
                    },
                    {
                        "label": "Kesesuaian KM",
                        "url": reverse("risk_admin:monthly_report_monthlyriskreportkmalignment_changelist"),
                    },
                    {
                        "label": "III.D - Perubahan Profil/Strategi",
                        "url": reverse("risk_admin:monthly_report_monthlyriskreportchange_changelist"),
                    },
                    {
                        "label": "III.E - Loss Event Database",
                        "url": reverse("risk_admin:monthly_report_monthlyriskreportlossevent_changelist"),
                    },
                    {
                        "label": "Log Submit/Approval",
                        "url": reverse("risk_admin:monthly_report_monthlyriskreportsubmissionlog_changelist"),
                    },
                ],
            },
            {
                "title": "KPMR",
                "level": "evaluation",
                "color": "kpmr",
                "count": stats["kpmr"],
                "items": [
                    {"label": "KPMR Unit/Bidang", "url": "/admin/risk/kpmrsummary/"},
                    {"label": "Item KPMR", "url": "/admin/risk/kpmritem/"},
                ],
            },
            {
                "title": "Review Manajemen Risiko",
                "level": "evaluation",
                "color": "reassessment",
                "count": stats["risk_review"],
                "items": [
                    {"label": "Hasil Review MR", "url": "/admin/risk/riskmanagementreview/"},
                ],
            },
            {
                "title": "SPIN — Sistem Pengendalian Intern",
                "level": "evaluation",
                "color": "corporate",
                "count": stats["icofr"],
                "items": [
                    {"label": "RCM SPIN — Semua Cakupan", "url": reverse("risk_admin:icofr_rcmset_changelist")},
                    {"label": "ICOFR — Pelaporan Keuangan", "url": reverse("risk_admin:icofr_rcmset_changelist") + "?scope_icofr__exact=1"},
                    {"label": "Mapping RCM", "url": reverse("risk_admin:icofr_rcmmapping_changelist")},
                    {"label": "Penjadwalan", "url": reverse("risk_admin:icofr_icofrschedule_changelist")},
                    {"label": "Kuesioner", "url": reverse("risk_admin:icofr_questionnairesubmission_changelist")},
                    {"label": "CSA Line 1", "url": reverse("risk_admin:icofr_csaassessment_changelist")},
                ],
            },
            {
                "title": "Master Organisasi",
                "level": "support",
                "color": "organization",
                "count": stats["organization"],
                "items": [
                    {
                        "label": "Company Code",
                        "url": reverse("risk_admin:masterdata_companycode_changelist"),
                    },
                    {
                        "label": "Business Area",
                        "url": reverse("risk_admin:masterdata_businessarea_changelist"),
                    },
                    {
                        "label": "Personnel Area",
                        "url": reverse("risk_admin:masterdata_personnelarea_changelist"),
                    },
                    {
                        "label": "Personnel Sub Area",
                        "url": reverse("risk_admin:masterdata_personnelsubarea_changelist"),
                    },
                    {
                        "label": "Directorate",
                        "url": reverse("risk_admin:masterdata_directorate_changelist"),
                    },
                    {
                        "label": "Division",
                        "url": reverse("risk_admin:masterdata_division_changelist"),
                    },
                    {
                        "label": "Organization Unit",
                        "url": reverse("risk_admin:masterdata_organizationunit_changelist"),
                    },
                    {
                        "label": "Penugasan User",
                        "url": reverse(
                            "risk_admin:"
                            "masterdata_organizationunituserassignment_changelist"
                        ),
                    },
                ],
            },
            {
                "title": "Knowledge Base",
                "level": "support",
                "color": "settings",
                "count": stats["knowledge_base"],
                "items": [
                    {
                        "label": "Kategori Knowledge Base",
                        "url": reverse("risk_admin:risk_knowledgebasecategory_changelist"),
                    },
                    {
                        "label": "Artikel Knowledge Base",
                        "url": reverse("risk_admin:risk_knowledgebasearticle_changelist"),
                    },
                ],
            },
            {
                "title": "Master Data Risiko",
                "level": "support",
                "color": "master",
                "count": stats["masters"],
                "items": [
                    {"label": "Taksonomi T3", "url": "/admin/risk/taksonomit3/"},
                    {"label": "Kategori Risiko", "url": "/admin/risk/kategoririsiko/"},
                    {"label": "Sasaran KBUMN", "url": "/admin/risk/sasarankbumn/"},
                    {"label": "Jenis Existing Control", "url": "/admin/risk/masterjenisexistingcontrol/"},
                    {"label": "Penilaian Efektivitas Kontrol", "url": "/admin/risk/masterefektivitaskontrol/"},
                    {"label": "Kategori Dampak", "url": "/admin/risk/masterkategoridampak/"},
                    {"label": "Skala Dampak", "url": "/admin/risk/masterskaladampak/"},
                    {"label": "Skala Probabilitas", "url": "/admin/risk/masterskalaprobabilitas/"},
                    {"label": "Level Risiko", "url": "/admin/risk/masterlevelrisiko/"},
                    {"label": "Matriks Risiko", "url": "/admin/risk/riskmatrix/"},
                    {"label": "Opsi Perlakuan Risiko", "url": "/admin/risk/masteropsiperlakuanrisiko/"},
                    {"label": "Jenis Rencana Perlakuan Risiko", "url": "/admin/risk/masterjenisrencanaperlakuanrisiko/"},
                    {"label": "Pos Anggaran", "url": "/admin/risk/masterposanggaran/"},
                    {"label": "Jenis Program Dalam RKAP", "url": "/admin/risk/masterjenisprogramrkap/"},
                ],
            },
            {
                "title": "Authentication and Authorization",
                "level": "support",
                "color": "auth",
                "count": stats["users"],
                "items": [
                    {"label": "Bidang / Unit Bisnis", "url": "/admin/auth/group/"},
                    {"label": "Users", "url": "/admin/auth/user/"},
                ],
            },
        ]

        allowed_urls = self._allowed_menu_urls(request)
        dashboard_sections = self._filter_dashboard_sections(
            sections,
            allowed_urls,
        )
        extra_context["dashboard_stats"] = stats
        extra_context["dashboard_stat_cards"] = self._dashboard_stat_cards(stats, allowed_urls)
        extra_context["dashboard_sections"] = dashboard_sections
        extra_context["dashboard_visible_levels"] = {
            section["level"]
            for section in dashboard_sections
        }
        return super().index(request, extra_context=extra_context)


risk_admin_site = RiskAdminSite(name="risk_admin")
