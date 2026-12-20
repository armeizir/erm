from django.conf import settings
from django.conf.urls.static import static
from django.urls import path, include

from risk.views import dashboard, export_rcc_excel, kpmr_review_view, kpmr_update_item
from riskproject.admin_site import risk_admin_site
from risk.mrk_wa_views import center as mrk_wa_center

from risk.bod_phase2 import bod_phase2_api
from risk.executive_signage import (
    executive_risk_dashboard,
    executive_risk_ai_decision,
)
from risk.executive_risk_v2 import executive_risk_v2_dashboard

urlpatterns = [
    path("risk-appetite/", include("risk_appetite.urls")),
    path("strategy-risk-map/", include("risk.strategy_risk_map_urls")),
    path("executive-risk/", executive_risk_dashboard, name="executive_risk_dashboard"),
    path(
        "executive-risk-v2/",
        executive_risk_v2_dashboard,
        name="executive_risk_v2_dashboard"
    ),
    path(
        "executive-risk/<int:risk_id>/ai-decision/",
        executive_risk_ai_decision,
        name="executive_risk_ai_decision",
    ),
    path("api/bod-phase2/", bod_phase2_api, name="bod_phase2_api"),
    path("", dashboard, name="dashboard"),

    path("rcc/", dashboard, name="rcc_dashboard"),
    path("rcc/export/excel/", export_rcc_excel, name="rcc_export_excel"),

    path("kpmr/review/<int:summary_id>/", kpmr_review_view, name="kpmr_review"),
    path("kpmr/update-item/", kpmr_update_item, name="kpmr_update_item"),

    # PRISMA_MRK_WA_CENTER_V3
    path("admin/mrk-whatsapp/", risk_admin_site.admin_view(mrk_wa_center), name="mrk_wa_center"),
    path("admin/", risk_admin_site.urls),

    # ✅ PENTING: kasih prefix
    path("montecarlo/", include("corporate_risk.urls")),


    path("corporate-risk/", include("corporate_risk.urls")),
    path("awareness/", include("awareness.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
