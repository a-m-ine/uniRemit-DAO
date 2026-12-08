from django.contrib import admin
from django.urls import include, path
from django.views.decorators.csrf import csrf_exempt
from rest_framework.routers import DefaultRouter

from remit import api, auth_api, dashboard
from remit.graphql_api import GraphQLGateway, schema

router = DefaultRouter()
router.register("projects", api.ProjectViewSet, basename="project")
router.register("telemetry", api.ReadingViewSet, basename="telemetry")
router.register("anomalies", api.AnomalyViewSet, basename="anomaly")
router.register("remittances", api.PlanViewSet, basename="remittance")
router.register("receipts", api.ReceiptViewSet, basename="receipt")

urlpatterns = [
    path("", dashboard.home, name="home"),
    path("inscription/", dashboard.session_register, name="session-register"),
    path("session/login/", dashboard.session_login, name="session-login"),
    path("session/logout/", dashboard.session_logout, name="session-logout"),
    path("project-package/", dashboard.download_bundle, name="project-package"),
    path("events/", dashboard.events, name="events"),
    path("healthz/", api.healthz, name="healthz"),
    path("admin/", admin.site.urls),
    path("graphql/", csrf_exempt(GraphQLGateway.as_view(schema=schema, graphql_ide="graphiql",
                                                       allow_queries_via_get=False))),
    path("api/auth/register/", auth_api.register),
    path("api/auth/login/", auth_api.LoginTokenView.as_view()),
    path("api/auth/refresh/", auth_api.RefreshTokenView.as_view()),
    path("api/auth/profile/", api.profile),
    path("api/auth/sms/start/", auth_api.sms_start),
    path("api/auth/sms/verify/", auth_api.sms_verify),
    path("api/auth/passkey/register/options/", auth_api.passkey_create_options),
    path("api/auth/passkey/register/verify/", auth_api.passkey_create_verify),
    path("api/auth/passkey/login/options/", auth_api.passkey_login_options),
    path("api/auth/passkey/login/verify/", auth_api.passkey_login_verify),
    path("api/v1/dashboard/", dashboard.snapshot),
    path("api/v1/darja-intent/", api.intent),
    path("api/v1/remittances/<uuid:plan_id>/confirm/", api.confirm),
    path("api/v1/remittances/<uuid:plan_id>/evidence/", api.evidence),
    path("api/v1/evidence/<uuid:evidence_id>/review/", api.review),
    path("api/v1/receipts/<int:receipt_id>/verify/", api.verify_receipt),
    path("api/v1/anomalies/<int:anomaly_id>/acknowledge/", api.acknowledge),
    path("api/v1/ml/metrics/", api.metrics),
    path("api/v1/simulator/", api.simulate),
    path("api/v1/webhooks/intent/", api.inbound_intent),
    path("api/v1/webhooks/notification/", api.receive_notification),
    path("api/v1/", include(router.urls)),
]
