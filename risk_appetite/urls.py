from django.urls import path
from . import views, readiness_views, taxonomy_views, governance_views, workspace_views, monitoring_views, predictive_views

urlpatterns = [
    path('predictive/<int:pk>/', predictive_views.predictive, name='raf-predictive'),
    path('predictions/<int:pk>/', predictive_views.prediction_detail, name='raf-prediction'),
    path('monitoring/', monitoring_views.dashboard, name='raf-dashboard'),
    path('alerts/', monitoring_views.alerts, name='raf-alerts'),
    path('alerts/<int:pk>/', monitoring_views.alert_detail, name='raf-alert'),
    path("authorizations/", workspace_views.authorization_register, name="raf-authorizations"),
    path("authorizations/<int:pk>/decision/", workspace_views.authorization_action, name="raf-authorization-action"),
    path("simulation/", workspace_views.simulation, name="raf-simulation"),
    path("simulation/<int:pk>/", workspace_views.simulation, name="raf-simulation-version"),
    path("history/", workspace_views.snapshots, name="raf-history"),
    path("history/<int:pk>/", workspace_views.snapshot_detail, name="raf-snapshot"),
    path("", views.section, name="raf-home"),
    path("governance/", governance_views.governance_review, name="raf-governance"),
    path("taxonomy/", taxonomy_views.taxonomy_review, name="raf-taxonomy"),
    path("readiness/", readiness_views.readiness, name="raf-readiness"),
    path("new/", views.editor, name="raf-new"),
    path("version/<int:pk>/", views.editor, name="raf-detail"),
    path("version/<int:pk>/bindings/", views.bindings, name="raf-bindings"),
    path("version/<int:pk>/<slug:action>/", views.transition, name="raf-action"),
    path("<slug:slug>/", views.section, name="raf-section"),
]
