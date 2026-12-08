import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q


class StakeholderUser(AbstractUser):
    class Role(models.TextChoices):
        INVESTOR = "INVESTOR", "Diaspora"
        AUDITOR = "AUDITOR", "Auditeur régional"
        ADMIN = "ADMIN", "Administrateur national"
        SERVICE = "SERVICE", "Service agentique"

    role = models.CharField(max_length=16, choices=Role, default=Role.INVESTOR)
    governorate = models.CharField(max_length=48, blank=True, db_index=True)
    preferred_dialect = models.CharField(max_length=10, default="fr")
    wallet_address = models.CharField(max_length=42, blank=True)
    identity_verified_at = models.DateTimeField(blank=True, null=True)


class Passkey(models.Model):
    user = models.ForeignKey(StakeholderUser, on_delete=models.CASCADE, related_name="passkeys")
    credential_id = models.CharField(max_length=1024, unique=True)
    public_key = models.BinaryField()
    sign_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)


class SMSChallenge(models.Model):
    user = models.OneToOneField(StakeholderUser, on_delete=models.CASCADE)
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)


class Corridor(models.TextChoices):
    FRANCE = "FR-TN", "France → Tunisie"
    GERMANY = "DE-TN", "Allemagne → Tunisie"
    ITALY = "IT-TN", "Italie → Tunisie"


class FXRoute(models.Model):
    code = models.SlugField(max_length=32, primary_key=True)
    name = models.CharField(max_length=72)
    corridor = models.CharField(max_length=8, choices=Corridor)
    mid_rate = models.DecimalField(max_digits=7, decimal_places=4)
    fixed_fee_cents = models.PositiveIntegerField()
    nominal_spread_bps = models.PositiveSmallIntegerField()
    nominal_liquidity = models.PositiveBigIntegerField(help_text="Millimes TND")
    enabled = models.BooleanField(default=True)

    class Meta:
        indexes = [models.Index(fields=["corridor", "enabled"])]
        constraints = [models.CheckConstraint(condition=Q(mid_rate__gt=0), name="fx_positive_rate")]


class RegionalProject(models.Model):
    code = models.SlugField(max_length=40, primary_key=True)
    name = models.CharField(max_length=100)
    governorate = models.CharField(max_length=48)
    sector = models.CharField(max_length=48)
    description = models.CharField(max_length=240)
    impact_score = models.PositiveSmallIntegerField()
    risk_score = models.PositiveSmallIntegerField()
    beneficiary_slot = models.PositiveSmallIntegerField()
    verified = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=["governorate", "verified"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(impact_score__lte=100, risk_score__lte=100, beneficiary_slot__gte=2),
                name="project_scores_and_beneficiary",
            ),
        ]


class Reading(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    route = models.ForeignKey(FXRoute, on_delete=models.PROTECT, related_name="readings")
    observed_at = models.DateTimeField()
    received_at = models.DateTimeField(auto_now_add=True)
    spread_bps = models.PositiveSmallIntegerField()
    liquidity_millimes = models.PositiveBigIntegerField()
    lag_minutes = models.PositiveIntegerField()
    unverified_draw = models.BooleanField(default=False)
    isolation_score = models.FloatField()
    rolling_z = models.FloatField(null=True)
    model_flag = models.BooleanField(default=False)
    forecast_bps = models.FloatField(null=True)
    protocol = models.CharField(max_length=8, default="gRPC")

    class Meta:
        indexes = [models.Index(fields=["route", "-observed_at"])]
        constraints = [
            models.CheckConstraint(condition=Q(spread_bps__lte=10_000), name="reading_valid_spread"),
        ]


class Anomaly(models.Model):
    class Severity(models.TextChoices):
        WATCH = "WATCH", "À surveiller"
        CRITICAL = "CRITICAL", "Critique"

    reading = models.OneToOneField(Reading, on_delete=models.PROTECT, related_name="anomaly")
    severity = models.CharField(max_length=10, choices=Severity)
    reasons = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(StakeholderUser, on_delete=models.PROTECT, null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["severity", "-created_at"])]


class Remittance(models.Model):
    class Status(models.TextChoices):
        PLANNING = "PLANNING", "Analyse en cours"
        PROPOSED = "PROPOSED", "À confirmer"
        BLOCKED = "BLOCKED", "Bloqué"
        AUTHORISED = "AUTHORISED", "Dépôt autorisé"
        FUNDED = "FUNDED", "Sous séquestre"
        COMPLETED = "COMPLETED", "Terminé"

    id = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    owner = models.ForeignKey(StakeholderUser, on_delete=models.PROTECT, related_name="remittances")
    original_intent = models.CharField(max_length=500)
    request_key = models.UUIDField(default=uuid.uuid4, editable=False)
    amount_cents = models.PositiveIntegerField(null=True, blank=True)
    corridor = models.CharField(max_length=8, choices=Corridor, blank=True)
    governorate = models.CharField(max_length=48, blank=True)
    project = models.ForeignKey(RegionalProject, on_delete=models.PROTECT, null=True, blank=True)
    route = models.ForeignKey(FXRoute, on_delete=models.PROTECT, null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status, default=Status.PLANNING)
    quote = models.JSONField(default=dict)
    block_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    authorised_at = models.DateTimeField(null=True, blank=True)
    funded_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["owner", "-created_at"]), models.Index(fields=["governorate", "status"])]
        constraints = [
            models.UniqueConstraint(fields=["owner", "request_key"], name="unique_intent_request"),
            models.CheckConstraint(
                condition=Q(amount_cents__isnull=True) | Q(amount_cents__gt=0), name="intent_positive_amount",
            ),
        ]


class AgentExecution(models.Model):
    remittance = models.OneToOneField(Remittance, on_delete=models.PROTECT, related_name="execution")
    parser = models.CharField(max_length=48, blank=True)
    trace = models.JSONField(default=list)
    updated_at = models.DateTimeField(auto_now=True)


class Milestone(models.Model):
    remittance = models.ForeignKey(Remittance, on_delete=models.PROTECT, related_name="milestones")
    sequence = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=100)
    amount_millimes = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sequence"]
        constraints = [
            models.UniqueConstraint(fields=["remittance", "sequence"], name="one_step_per_escrow"),
            models.CheckConstraint(condition=Q(sequence__in=[1, 2], amount_millimes__gt=0), name="milestone_valid"),
        ]


class Evidence(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "À vérifier"
        REJECTED = "REJECTED", "Refusée"
        APPROVED = "APPROVED", "Paiement autorisé"
        RELEASED = "RELEASED", "Payée"

    id = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    milestone = models.ForeignKey(Milestone, on_delete=models.PROTECT, related_name="evidences")
    invoice_reference = models.CharField(max_length=40)
    invoice_digest = models.CharField(max_length=64)
    salt = models.CharField(max_length=64)
    commitment = models.CharField(max_length=66, unique=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    reviewer = models.ForeignKey(StakeholderUser, on_delete=models.PROTECT, null=True, blank=True)
    reason = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["milestone"], condition=Q(status__in=["PENDING", "APPROVED", "RELEASED"]),
                name="one_active_evidence_per_step",
            ),
        ]


class OnChainReceipt(models.Model):
    class Kind(models.TextChoices):
        FUND = "FUND", "Dépôt"
        RELEASE = "RELEASE", "Paiement"

    remittance = models.ForeignKey(Remittance, on_delete=models.PROTECT, related_name="receipts")
    sequence = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=10, choices=Kind)
    evidence = models.OneToOneField(Evidence, on_delete=models.PROTECT, null=True, blank=True)
    chain_id = models.PositiveIntegerField()
    contract_address = models.CharField(max_length=42)
    tx_hash = models.CharField(max_length=66)
    block_number = models.PositiveBigIntegerField()
    amount_millimes = models.PositiveBigIntegerField()
    commitment = models.CharField(max_length=66, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sequence"]
        constraints = [
            models.UniqueConstraint(fields=["remittance", "sequence", "kind"], name="one_receipt_per_operation"),
            models.UniqueConstraint(fields=["chain_id", "tx_hash"], name="one_receipt_per_tx_per_chain"),
            models.CheckConstraint(
                condition=(Q(kind="FUND", sequence=0, evidence__isnull=True) |
                           Q(kind="RELEASE", sequence__in=[1, 2], evidence__isnull=False)),
                name="receipt_matches_operation",
            ),
        ]


class OutboxEvent(models.Model):
    class Kind(models.TextChoices):
        CRITICAL = "CRITICAL", "Alerte critique"
        SETTLEMENT = "SETTLEMENT", "Reçu blockchain"
        EVIDENCE_REJECTED = "EVIDENCE_REJECTED", "Justificatif refusé"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=24, choices=Kind)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    next_attempt = models.DateTimeField(db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    delivered_at = models.DateTimeField(null=True, blank=True)


class BoundaryNotification(models.Model):
    event = models.OneToOneField(OutboxEvent, primary_key=True, on_delete=models.PROTECT)
    message = models.CharField(max_length=240)
    created_at = models.DateTimeField(auto_now_add=True)
