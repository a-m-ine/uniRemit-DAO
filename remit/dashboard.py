import asyncio
import os
from pathlib import Path

from channels.layers import get_channel_layer
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.http import (
    FileResponse,
    HttpResponse,
    HttpResponseNotFound,
    StreamingHttpResponse,
)
from django.shortcuts import redirect, render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from rest_framework.decorators import api_view
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from remit.api import (
    AnomalySerializer,
    PlanSerializer,
    ProjectSerializer,
    ReadingSerializer,
    ReceiptSerializer,
    full_plans,
)
from remit.auth_api import AuthThrottle, RegisterSerializer
from remit.events import TELEMETRY_GROUP
from remit.models import (
    Anomaly,
    BoundaryNotification,
    Evidence,
    FXRoute,
    OnChainReceipt,
    Reading,
    RegionalProject,
    StakeholderUser,
)
from remit.permissions import visible_remittances
from remit.skills.fx import latest_readings
from remit.telemetry.detector import evaluate

DEMO_ACCOUNTS = {"diaspora", "audit-kasserine", "audit-sidi-bouzid", "admin-demo", "service-demo"}


def bundle_path():
    value = os.getenv("TUNIREMIT_BUNDLE_PATH")
    return Path(value) if value else None


@require_GET
@ensure_csrf_cookie
def home(request):
    context = {
        "demo_mode": settings.DEMO_MODE,
        "bundle": bool(bundle_path() and bundle_path().is_file()),
        "show_login": request.GET.get("connexion") == "1",
    }
    template = "remit/dashboard.html" if request.user.is_authenticated else "remit/login.html"
    return render(request, template, context)


@require_http_methods(["GET", "POST"])
def session_register(request):
    if request.user.is_authenticated:
        return redirect("home")
    template = "remit/register.html"
    if request.method == "GET":
        return render(request, template)
    if not AuthThrottle().allow_request(request, view=None):
        return render(request, template, {
            "registration_error": "Trop de tentatives. Réessayez dans une minute.",
        }, status=429)

    username = request.POST.get("username", "")
    registration = RegisterSerializer(data={
        "username": username,
        "password": request.POST.get("password", ""),
    })
    try:
        registration.is_valid(raise_exception=True)
        user = registration.save()
    except ValidationError as error:
        errors = {
            field: messages if isinstance(messages, list) else [messages]
            for field, messages in error.detail.items()
        }
        return render(request, template, {
            "errors": errors,
            "registration_username": username[:150],
        }, status=400)
    login(request, user)
    return redirect("home")


@require_POST
def session_login(request):
    role = request.POST.get("demo_role", "")
    if role:
        if not settings.DEMO_MODE or role not in DEMO_ACCOUNTS:
            return HttpResponse(status=403)
        user = authenticate(request, username=role, password="TuniRemit-Labo-2026")
    else:
        user = authenticate(request, username=request.POST.get("username", ""), password=request.POST.get("password", ""))
    if not user:
        return render(request, "remit/login.html", {"login_error": "Identifiants invalides.",
                                                    "demo_mode": settings.DEMO_MODE}, status=401)
    login(request, user)
    return redirect("home")


@require_POST
def session_logout(request):
    logout(request)
    return redirect("home")


@require_GET
def download_bundle(request):
    path = bundle_path()
    if not request.user.is_authenticated or not path or not path.is_file():
        return HttpResponseNotFound()
    return FileResponse(path.open("rb"), as_attachment=True, filename="TuniRemit-DAO_G12_BI1.zip")


@require_GET
async def events(request):
    if not (await request.auser()).is_authenticated:
        return HttpResponse(status=401)
    layer = get_channel_layer()

    async def send():
        channel = await layer.new_channel("sse")
        await layer.group_add(TELEMETRY_GROUP, channel)
        try:
            yield 'event: online\ndata: {"status":"online"}\n\n'
            while True:
                try:
                    await asyncio.wait_for(layer.receive(channel), timeout=14)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                else:
                    yield 'event: telemetry\ndata: {"changed":true}\n\n'
        finally:
            await layer.group_discard(TELEMETRY_GROUP, channel)

    result = StreamingHttpResponse(send(), content_type="text/event-stream")
    result["Cache-Control"] = "no-cache, no-transform"
    result["X-Accel-Buffering"] = "no"
    return result


@api_view(["GET"])
def snapshot(request):
    user = request.user
    route_code = request.query_params.get("route", "fr-coop")
    routes = FXRoute.objects.filter(enabled=True).order_by("corridor", "code")
    latest = latest_readings(routes)
    route_reading = latest.get(route_code)
    rows = list(Reading.objects.filter(route_id=route_code).select_related("anomaly")
                .order_by("-observed_at", "-received_at")[:40])
    alerts = Anomaly.objects.select_related("reading", "reading__anomaly").order_by("-created_at")
    catalogue = RegionalProject.objects.filter(verified=True).order_by("-impact_score", "code")
    plans = visible_remittances(user).order_by("-created_at")
    receipts = OnChainReceipt.objects.filter(remittance__in=plans).order_by("-timestamp")
    queue = Evidence.objects.none()
    if user.role == StakeholderUser.Role.AUDITOR:
        queue = Evidence.objects.filter(
            milestone__remittance__governorate=user.governorate,
            status__in=[Evidence.Status.PENDING, Evidence.Status.APPROVED],
        ).select_related("milestone").order_by("created_at")
    notifications = []
    if user.role in (StakeholderUser.Role.AUDITOR, StakeholderUser.Role.ADMIN, StakeholderUser.Role.SERVICE):
        inbox = BoundaryNotification.objects.select_related("event").order_by("-created_at")
        if user.role == StakeholderUser.Role.AUDITOR:
            inbox = inbox.filter(event__payload__governorate=user.governorate)
        notifications = [{"message": item.message, "at": item.created_at, "kind": item.event.kind} for item in inbox[:8]]
    return Response({
        "routes": [{"code": r.pk, "name": r.name, "corridor": r.corridor,
                    "spread_bps": latest[r.pk].spread_bps if r.pk in latest else None} for r in routes],
        "active_route": route_code,
        "latest": ReadingSerializer(route_reading).data if route_reading else None,
        "readings": ReadingSerializer(reversed(rows), many=True).data,
        "projects": ProjectSerializer(catalogue, many=True).data,
        "alerts": AnomalySerializer(alerts[:20], many=True).data,
        "critical_count": alerts.filter(severity=Anomaly.Severity.CRITICAL, acknowledged_at__isnull=True).count(),
        "plans": PlanSerializer(full_plans(plans)[:25], many=True).data,
        "receipts": ReceiptSerializer(receipts[:20], many=True).data,
        "receipt_count": receipts.count(), "review_count": queue.count(), "project_count": catalogue.count(),
        "metrics": evaluate(), "notifications": notifications,
    })
