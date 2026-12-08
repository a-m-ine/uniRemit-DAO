import hmac
import uuid

import grpc
from django.conf import settings
from django.db.models import Prefetch
from rest_framework import serializers, viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import exception_handler

from remit.chain import chain_call
from remit.domain import DomainError
from remit.models import (
    Anomaly,
    BoundaryNotification,
    Evidence,
    Milestone,
    OnChainReceipt,
    OutboxEvent,
    Reading,
    RegionalProject,
    Remittance,
    StakeholderUser,
)
from remit.permissions import Investor, Operator, RegionalAuditor, visible_remittances
from remit.telemetry.detector import evaluate
from remit.telemetry.simulator import SCENARIOS, stream
from remit.workflow import (
    acknowledge_anomaly,
    authorise_funding,
    create_plan,
    fund,
    review_evidence,
    settle,
    submit_evidence,
    verify_opening,
)


def handle_exception(exc, context):
    if isinstance(exc, DomainError):
        return Response({"detail": str(exc)}, status=exc.status)
    if isinstance(exc, grpc.RpcError):
        return Response({"detail": "Service de télémétrie gRPC indisponible."}, status=503)
    return exception_handler(exc, context)


class ProjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = RegionalProject
        fields = ["code", "name", "governorate", "sector", "description", "impact_score", "risk_score", "verified"]


class ReadingSerializer(serializers.ModelSerializer):
    severity = serializers.SerializerMethodField()

    class Meta:
        model = Reading
        fields = ["id", "route", "observed_at", "spread_bps", "liquidity_millimes", "lag_minutes", "unverified_draw",
                  "isolation_score", "rolling_z", "model_flag", "forecast_bps", "protocol", "severity"]

    def get_severity(self, obj):
        anomaly = getattr(obj, "anomaly", None)
        return anomaly.severity if anomaly else "OK"


class AnomalySerializer(serializers.ModelSerializer):
    reading = ReadingSerializer(read_only=True)

    class Meta:
        model = Anomaly
        fields = ["id", "reading", "severity", "reasons", "created_at", "acknowledged_at"]


class ReceiptSerializer(serializers.ModelSerializer):
    class Meta:
        model = OnChainReceipt
        fields = ["id", "remittance", "kind", "sequence", "chain_id", "contract_address", "tx_hash",
                  "block_number", "amount_millimes", "commitment", "timestamp"]


class EvidenceSerializer(serializers.ModelSerializer):
    sequence = serializers.IntegerField(source="milestone.sequence", read_only=True)
    remittance = serializers.UUIDField(source="milestone.remittance_id", read_only=True)

    class Meta:
        model = Evidence
        fields = ["id", "remittance", "sequence", "status", "reason", "invoice_reference", "commitment",
                  "created_at", "reviewed_at"]


class MilestoneSerializer(serializers.ModelSerializer):
    evidences = EvidenceSerializer(read_only=True, many=True)

    class Meta:
        model = Milestone
        fields = ["sequence", "title", "amount_millimes", "evidences"]


class PlanSerializer(serializers.ModelSerializer):
    project = ProjectSerializer(read_only=True)
    trace = serializers.JSONField(source="execution.trace", read_only=True, default=list)
    milestones = MilestoneSerializer(read_only=True, many=True)
    receipts = ReceiptSerializer(read_only=True, many=True)

    class Meta:
        model = Remittance
        fields = ["id", "original_intent", "amount_cents", "corridor", "governorate", "project",
                  "route", "status", "quote", "block_reason", "trace", "milestones", "receipts",
                  "created_at", "funded_at"]


def full_plans(rows):
    return rows.select_related("project", "execution").prefetch_related(
        Prefetch("milestones", queryset=Milestone.objects.prefetch_related("evidences")), "receipts",
    )


class ProjectViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ProjectSerializer
    queryset = RegionalProject.objects.filter(verified=True).order_by("governorate", "code")

    def get_queryset(self):
        region = self.request.query_params.get("governorate")
        return self.queryset.filter(governorate=region) if region else self.queryset


class ReadingViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ReadingSerializer

    def get_queryset(self):
        rows = Reading.objects.select_related("anomaly").order_by("-observed_at", "-received_at")
        route = self.request.query_params.get("route")
        return rows.filter(route_id=route) if route else rows


class AnomalyViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AnomalySerializer

    def get_queryset(self):
        rows = Anomaly.objects.select_related("reading", "reading__anomaly").order_by("-created_at")
        severity = self.request.query_params.get("severity")
        return rows.filter(severity=severity) if severity else rows


class PlanViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = PlanSerializer

    def get_queryset(self):
        rows = full_plans(visible_remittances(self.request.user)).order_by("-created_at")
        phase = self.request.query_params.get("status")
        return rows.filter(status=phase) if phase else rows


class ReceiptViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ReceiptSerializer

    def get_queryset(self):
        rows = OnChainReceipt.objects.filter(
            remittance__in=visible_remittances(self.request.user),
        ).order_by("-timestamp")
        kind = self.request.query_params.get("kind")
        return rows.filter(kind=kind) if kind else rows


class IntentInput(serializers.Serializer):
    text = serializers.CharField(min_length=5, max_length=500)
    request_key = serializers.UUIDField(default=uuid.uuid4)


class EvidenceInput(serializers.Serializer):
    sequence = serializers.IntegerField(min_value=1, max_value=2)
    invoice_reference = serializers.RegexField(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,39}$", max_length=40)


class DecisionInput(serializers.Serializer):
    approve = serializers.BooleanField()


class SimulationInput(serializers.Serializer):
    scenario = serializers.ChoiceField(choices=[*SCENARIOS, "normal"])
    route = serializers.SlugField(default="fr-coop", max_length=32)
    seed = serializers.IntegerField(default=73, min_value=0, max_value=1_000_000)


def validate(cls, request):
    data = cls(data=request.data)
    data.is_valid(raise_exception=True)
    return data.validated_data


@api_view(["GET"])
@permission_classes([AllowAny])
def healthz(request):
    return Response({"status": "ok", "application": "TuniRemit-DAO"})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def profile(request):
    user = request.user
    return Response({"username": user.username, "name": user.get_short_name(), "role": user.role,
                     "role_label": user.get_role_display(), "governorate": user.governorate,
                     "identity_verified": user.identity_verified_at is not None})


@api_view(["POST"])
@permission_classes([Investor])
def intent(request):
    payload = validate(IntentInput, request)
    plan = create_plan(request.user, **payload)
    return Response(PlanSerializer(plan).data, status=201)


@api_view(["POST"])
@permission_classes([Investor])
def confirm(request, plan_id):
    authorise_funding(plan_id, request.user)
    return Response(PlanSerializer(fund(plan_id)).data)


@api_view(["POST"])
@permission_classes([Investor])
def evidence(request, plan_id):
    payload = validate(EvidenceInput, request)
    item = submit_evidence(plan_id, request.user, payload["sequence"], payload["invoice_reference"].upper())
    return Response(EvidenceSerializer(item).data, status=201)


@api_view(["POST"])
@permission_classes([RegionalAuditor])
def review(request, evidence_id):
    decision = validate(DecisionInput, request)["approve"]
    item = review_evidence(evidence_id, request.user, decision)
    if decision and item.status == Evidence.Status.APPROVED:
        item = settle(evidence_id, request.user)
    return Response(EvidenceSerializer(item).data)


@api_view(["POST"])
@permission_classes([Operator])
def acknowledge(request, anomaly_id):
    alert = acknowledge_anomaly(anomaly_id, request.user)
    return Response(AnomalySerializer(alert).data)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def verify_receipt(request, receipt_id):
    receipt = (OnChainReceipt.objects.filter(pk=receipt_id, remittance__in=visible_remittances(request.user))
               .select_related("evidence", "evidence__milestone").first())
    if not receipt:
        raise NotFound("Reçu introuvable.")
    on_chain = chain_call("verify", receipt)
    return Response({
        **ReceiptSerializer(receipt).data, "verified_on_chain": on_chain,
        "verified_private_opening": verify_opening(receipt.evidence) if receipt.evidence_id else None,
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def metrics(request):
    return Response(evaluate())


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def simulate(request):
    if not settings.DEMO_MODE and request.user.role not in {StakeholderUser.Role.ADMIN, StakeholderUser.Role.SERVICE}:
        raise DomainError("Simulation réservée à l’opérateur.", 403)
    payload = validate(SimulationInput, request)
    try:
        result = stream(seed=payload["seed"],
                        scenario=None if payload["scenario"] == "normal" else payload["scenario"],
                        route_code=payload["route"])
    except ValueError as error:
        raise DomainError(str(error), 400) from error
    return Response({"accepted": result.accepted_count, "duplicates": result.duplicate_count,
                     "anomalies": result.anomaly_count, "protocol": "gRPC"})


def check_boundary_key(request, expected):
    if not expected or not hmac.compare_digest(expected, request.headers.get("X-Tuniremit-Key", "")):
        raise DomainError("Connecteur non autorisé.", 403)


@api_view(["POST"])
@permission_classes([AllowAny])
def inbound_intent(request):
    check_boundary_key(request, settings.WEBHOOK_SECRET)
    data = request.data
    username = data.get("username")
    owner = StakeholderUser.objects.filter(
        username=username, is_active=True, role=StakeholderUser.Role.INVESTOR,
    ).first() if isinstance(username, str) else None
    if owner is None:
        raise NotFound("Compte de simulation inconnu.")
    result = create_plan(owner, **validate(IntentInput, request))
    return Response({"id": str(result.pk), "status": result.status}, status=201)


@api_view(["POST"])
@permission_classes([AllowAny])
def receive_notification(request):
    check_boundary_key(request, settings.N8N_SHARED_SECRET)
    try:
        event_id = uuid.UUID(str(request.data.get("event_id", "")))
    except ValueError as error:
        raise DomainError("Identifiant d’événement invalide.", 400) from error
    event = OutboxEvent.objects.filter(pk=event_id).first()
    if event is None or not isinstance(request.data.get("message"), str):
        raise NotFound("Événement inconnu.")
    BoundaryNotification.objects.get_or_create(event=event, defaults={"message": request.data["message"][:240]})
    return Response({"accepted": True, "event_id": str(event_id)})
