from django.urls import path
from django.views.generic.base import RedirectView

from apps.accounts import views as acc
from apps.accounts.authz import public
from apps.alerts import views as al
from apps.analytics import views as an
from apps.core import api
from apps.datasets import views as ds
from apps.portfolio import views as pf
from apps.reports import views as rp
from apps.security import views as sec

root = public(RedirectView.as_view(url="/login", permanent=False))

urlpatterns = [
    path("", root, name="root"),
    path("login", acc.login_view, name="login"),
    path("login/mfa", acc.login_mfa_view, name="login_mfa"),
    path("logout", acc.logout_view, name="logout"),
    path("reauth", acc.reauth_view, name="reauth"),
    path("workspaces", acc.workspace_select, name="workspaces"),
    path("account/password", acc.password_change, name="password_change"),
    path("account/mfa", acc.mfa_enroll, name="mfa_enroll"),
    path("admin/accounts", acc.admin_accounts, name="admin_accounts"),
    path("admin/accounts/create", acc.admin_create_user, name="admin_create_user"),
    path("admin/accounts/<uuid:user_id>/active", acc.admin_set_active, name="admin_set_active"),
    path("admin/accounts/<uuid:user_id>/membership", acc.admin_set_membership, name="admin_set_membership"),
    path("admin/accounts/<uuid:user_id>/mfa-reset", acc.admin_reset_mfa, name="admin_reset_mfa"),
    path("admin/workspaces/create", acc.admin_create_workspace, name="admin_create_workspace"),
    path("summary", an.summary_view, name="summary"),
    path("methodology", an.methodology_view, name="methodology"),
    path("portfolio", pf.portfolio_view, name="portfolio"),
    path("datasets", ds.datasets_view, name="datasets"),
    path("datasets/select", ds.select_dataset, name="select_dataset"),
    path("datasets/template/<str:kind>.csv", ds.schema_template, name="schema_template"),
    path("datasets/imports", ds.import_start, name="import_start"),
    path("datasets/map", ds.map_view, name="map_view"),
    path("datasets/map/upload", ds.map_upload, name="map_upload"),
    path("datasets/map/convert", ds.map_convert, name="map_convert"),
    path("datasets/map/cancel", ds.map_cancel, name="map_cancel"),
    path("datasets/map/check", ds.map_check, name="map_check"),
    path("datasets/map/errors.csv", ds.map_errors_csv, name="map_errors_csv"),
    path("datasets/map/templates", ds.map_template_save, name="map_template_save"),
    path("datasets/map/templates/<uuid:template_id>/delete", ds.map_template_delete, name="map_template_delete"),
    path("datasets/imports/<uuid:job_id>", ds.import_detail, name="import_detail"),
    path("datasets/imports/<uuid:job_id>/upload", ds.import_upload, name="import_upload"),
    path("datasets/imports/<uuid:job_id>/publish", ds.import_publish, name="import_publish"),
    path("analytics/segments", an.segments_view, name="segments"),
    path("analytics/vintage", an.vintage_view, name="vintage"),
    path("analytics/roll-rate", an.roll_rate_view, name="roll_rate"),
    path("analytics/stress", an.stress_view, name="stress"),
    path("analytics/sql", an.sql_workbench, name="sql"),
    path("analytics/quality", an.quality_view, name="quality"),
    path("research", an.research_view, name="research"),
    path("alerts", al.alerts_view, name="alerts"),
    path("alerts/run", al.alerts_run, name="alerts_run"),
    path("alerts/<uuid:alert_id>", al.alert_detail, name="alert_detail"),
    path("alerts/<uuid:alert_id>/transition", al.alert_transition, name="alert_transition"),
    path("reports", rp.reports_view, name="reports"),
    path("reports/create", rp.report_create, name="report_create"),
    path("reports/<uuid:report_id>", rp.report_detail, name="report_detail"),
    path("reports/<uuid:report_id>/approve", rp.report_approve, name="report_approve"),
    path("reports/<uuid:report_id>/download", rp.report_download, name="report_download"),
    path("security", sec.security_view_page, name="security"),
    path("security/verify-chain", sec.verify_chain_view, name="verify_chain"),
    path("security/detect", sec.detect_view, name="security_detect"),
    path("security/alerts/<int:alert_id>/transition", sec.alert_transition, name="security_alert_transition"),
    path("security/audit", sec.audit_events, name="audit_events"),
    path("security/audit/export", sec.audit_summary_export, name="audit_export"),
    path("api/v1/portfolio", api.api_portfolio, name="api_portfolio"),
    path("api/v1/segments", api.api_segments, name="api_segments"),
    path("api/v1/vintage", api.api_vintage, name="api_vintage"),
    path("api/v1/roll-rate", api.api_roll_rate, name="api_roll_rate"),
    path("api/v1/stress", api.api_stress, name="api_stress"),
    path("api/v1/sql/templates", api.api_sql_templates, name="api_sql_templates"),
    path("api/v1/imports", api.api_imports, name="api_imports"),
    path("api/v1/alerts", api.api_alerts, name="api_alerts"),
    path("api/v1/reports", api.api_reports, name="api_reports"),
    path("api/v1/security/evidence", api.api_security_evidence, name="api_security_evidence"),
]

handler400 = "apps.core.views.handler400"
handler403 = "apps.core.views.handler403"
handler404 = "apps.core.views.handler404"
handler500 = "apps.core.views.handler500"
