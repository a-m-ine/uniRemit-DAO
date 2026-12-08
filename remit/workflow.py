"""Transactional boundaries for plans, evidence and recoverable EVM settlement."""
import hmac
from datetime import timedelta
from hashlib import sha256

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from remit.agent import advance, assess_quote, entry
from remit.chain import chain_call
from remit.domain import (
    DAILY_CAP_CENTS,
    MAX_SPREAD_BPS,
    MAX_TND_MILLIMES,
    QUOTE_TTL_MINUTES,
    RISK_CAP,
    TELEMETRY_TTL_MINUTES,
    DomainError,
    invoice_fixture,
    milestones_split,
)
from remit.events import emit
from remit.models import (
    AgentExecution,
    Anomaly,
    Evidence,
    Milestone,
    OnChainReceipt,
    OutboxEvent,
    Reading,
    Remittance,
    StakeholderUser,
)
from remit.skills.escrow import AccountAbstractionEscrowSkill

Status = Remittance.Status


def annotate(remittance, message):
    execution = AgentExecution.objects.get(remittance=remittance)
    execution.trace.append(message)
    execution.save(update_fields=["trace", "updated_at"])


def create_plan(owner, text, request_key):
    intent, _ = Remittance.objects.get_or_create(
        owner=owner, request_key=request_key, defaults={"original_intent": text},
    )
    if intent.original_intent != text:
        raise DomainError("Cette clé de répétition est déjà liée à un autre texte.")
    with transaction.atomic():
        intent = Remittance.objects.select_for_update().get(pk=intent.pk)
        if intent.status != Status.PLANNING:
            return intent
        state = advance(intent.pk, text=text)
        details = state.get("intake", {})
        intent.amount_cents = details.get("amount_cents")
        intent.corridor = details.get("corridor", "")
        intent.governorate = details.get("governorate", "")
        intent.block_reason = state.get("reason", "")
        if state["outcome"] == "proposed":
            intent.status = Status.PROPOSED
            intent.route_id = state["quote"]["route"]
            intent.project_id = state["project"]["code"]
            approved_until = timezone.now() + timedelta(minutes=QUOTE_TTL_MINUTES)
            intent.quote = {**state["quote"], "valid_until": approved_until.isoformat()}
        else:
            intent.status = Status.BLOCKED
        intent.save()
        AgentExecution.objects.update_or_create(
            remittance=intent, defaults={"parser": details.get("parser", ""), "trace": state.get("trace", [])},
        )
        return intent


def live_quote_conditions(intent):
    if not intent.route.enabled or not intent.project.verified or intent.project.risk_score > RISK_CAP:
        raise DomainError("La route ou le projet doit être réévalué.")
    reading = (Reading.objects.filter(route=intent.route).select_related("anomaly")
               .order_by("-observed_at", "-received_at").first())
    if reading is None or reading.observed_at < timezone.now() - timedelta(minutes=TELEMETRY_TTL_MINUTES):
        raise DomainError("Les données de change sont trop anciennes. Demandez un nouveau devis.")
    anomaly = getattr(reading, "anomaly", None)
    current = {**intent.quote, "severity": anomaly.severity if anomaly else "OK",
               "unverified_draw": reading.unverified_draw, "spread_bps": reading.spread_bps,
               "liquidity_millimes": reading.liquidity_millimes}
    violation = assess_quote(current, {"max_spread_bps": MAX_SPREAD_BPS, "max_net_millimes": MAX_TND_MILLIMES})
    if violation:
        raise DomainError(violation)


@transaction.atomic
def authorise_funding(remittance_id, actor):
    owner = StakeholderUser.objects.select_for_update().get(pk=actor.pk)
    intent = Remittance.objects.select_for_update().filter(pk=remittance_id, owner=owner).first()
    if intent is None:
        raise DomainError("Dossier introuvable.", 404)
    if intent.status in {Status.AUTHORISED, Status.FUNDED, Status.COMPLETED}:
        return intent
    if intent.status != Status.PROPOSED:
        raise DomainError("Ce dossier n’a pas de devis à confirmer.")
    if owner.identity_verified_at is None:
        raise DomainError("Vérifiez l’identité de simulation dans votre compte.", 403)
    now = timezone.now()
    if now > timezone.datetime.fromisoformat(intent.quote["valid_until"]):
        raise DomainError("Le devis a expiré. Lancez une nouvelle demande.")
    midnight = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    authorized = (owner.remittances.filter(
        authorised_at__gte=midnight, authorised_at__lte=now,
    ).aggregate(total=Sum("amount_cents"))["total"] or 0)
    if authorized + intent.amount_cents > DAILY_CAP_CENTS:
        raise DomainError("Le plafond journalier de simulation (4 000 €) serait dépassé.")
    live_quote_conditions(intent)
    intent.status = Status.AUTHORISED
    intent.authorised_at = now
    intent.save(update_fields=["status", "authorised_at", "updated_at"])
    return intent


@transaction.atomic
def fund(remittance_id):
    intent = Remittance.objects.select_for_update().get(pk=remittance_id)
    if intent.status in {Status.FUNDED, Status.COMPLETED}:
        return intent
    if intent.status != Status.AUTHORISED:
        raise DomainError("Le dépôt doit être autorisé par le titulaire.")
    state = advance(intent.pk, confirm=True)
    if state["outcome"] != "confirmed":
        raise DomainError("Le checkpoint agent n’a pas confirmé ce dépôt.", 503)
    first, second = milestones_split(intent.quote["net_millimes"])
    result = chain_call("fund", intent.pk, intent.project.beneficiary_slot, first, second)
    intent.status = Status.FUNDED
    intent.funded_at = timezone.now()
    intent.save(update_fields=["status", "funded_at", "updated_at"])
    for sequence, title, amount in ((1, "Commande du matériel", first), (2, "Réception et installation", second)):
        Milestone.objects.create(remittance=intent, sequence=sequence, title=title, amount_millimes=amount)
    OnChainReceipt.objects.create(remittance=intent, kind=OnChainReceipt.Kind.FUND, sequence=0, **result.fields())
    execution = intent.execution
    execution.trace = [*state["trace"], entry("Séquestre Solidity", "Dépôt exécuté sur Anvil. Deux jalons verrouillés.")]
    execution.save(update_fields=["trace", "updated_at"])
    return intent


@transaction.atomic
def submit_evidence(remittance_id, actor, sequence, reference):
    intent = Remittance.objects.select_for_update().filter(pk=remittance_id, owner=actor).first()
    if intent is None:
        raise DomainError("Dossier introuvable.", 404)
    if intent.status not in (Status.FUNDED, Status.COMPLETED):
        raise DomainError("Le séquestre doit être financé.")
    milestone = intent.milestones.filter(sequence=sequence).first()
    if milestone is None:
        raise DomainError("Jalon introuvable.", 404)
    if sequence == 2 and not intent.receipts.filter(kind=OnChainReceipt.Kind.RELEASE, sequence=1).exists():
        raise DomainError("Le premier jalon doit être libéré avant le second.")
    active = milestone.evidences.exclude(status=Evidence.Status.REJECTED).first()
    if active:
        if active.invoice_reference == reference:
            return active
        raise DomainError("Un justificatif actif est déjà associé à ce jalon.")
    proof = AccountAbstractionEscrowSkill().prepare(milestone, reference)
    evidence = milestone.evidences.create(invoice_reference=reference, **proof)
    annotate(intent, entry("Justificatif", f"Jalon {sequence} soumis à l’auditeur régional."))
    return evidence


def lock_evidence(evidence_id, auditor):
    relation = Evidence.objects.filter(pk=evidence_id, milestone__remittance__governorate=auditor.governorate)
    remittance_id = relation.values_list("milestone__remittance_id", flat=True).first()
    if remittance_id is None:
        raise DomainError("Justificatif introuvable dans ce gouvernorat.", 404)
    intent = Remittance.objects.select_for_update().get(pk=remittance_id)
    evidence = relation.select_related("milestone").get()
    return intent, evidence


@transaction.atomic
def review_evidence(evidence_id, auditor, approve):
    intent, evidence = lock_evidence(evidence_id, auditor)
    if evidence.status != Evidence.Status.PENDING:
        return evidence
    sequence = evidence.milestone.sequence
    if not approve:
        reason = "Justificatif refusé par l’auditeur régional."
    elif not hmac.compare_digest(evidence.invoice_reference, invoice_fixture(intent.project_id, sequence)):
        reason = "Justificatif absent du registre fournisseur de simulation."
    elif not verify_opening(evidence):
        reason = "Engagement cryptographique incohérent."
    else:
        reason = ""
    evidence.status = Evidence.Status.REJECTED if reason else Evidence.Status.APPROVED
    evidence.reason = reason
    evidence.reviewer = auditor
    evidence.reviewed_at = timezone.now()
    evidence.save(update_fields=["status", "reason", "reviewer", "reviewed_at"])
    annotate(intent, entry("Audit régional", reason or f"Jalon {sequence} autorisé par l’auditeur.",
                           "blocked" if reason else "ok"))
    if reason:
        emit(OutboxEvent.Kind.EVIDENCE_REJECTED, {
            "remittance_id": str(intent.pk), "milestone": sequence, "governorate": intent.governorate,
        })
    return evidence


def verify_opening(evidence):
    digest = sha256(evidence.invoice_reference.encode("utf-8")).hexdigest()
    calculated = AccountAbstractionEscrowSkill().digest(evidence.milestone, digest, evidence.salt)
    return hmac.compare_digest(evidence.invoice_digest, digest) and hmac.compare_digest(evidence.commitment, calculated)


@transaction.atomic
def settle(evidence_id, auditor):
    intent, evidence = lock_evidence(evidence_id, auditor)
    if evidence.status == Evidence.Status.RELEASED:
        return evidence
    if evidence.status != Evidence.Status.APPROVED or not verify_opening(evidence):
        raise DomainError("Un justificatif valide doit être approuvé avant paiement.")
    sequence = evidence.milestone.sequence
    result = AccountAbstractionEscrowSkill().run(evidence)
    receipt = OnChainReceipt.objects.create(
        remittance=intent, evidence=evidence, kind=OnChainReceipt.Kind.RELEASE, sequence=sequence, **result.fields(),
    )
    evidence.status = Evidence.Status.RELEASED
    evidence.save(update_fields=["status"])
    if sequence == 2:
        intent.status = Status.COMPLETED
        intent.save(update_fields=["status", "updated_at"])
    annotate(intent, entry("Paiement Solidity", f"Jalon {sequence} libéré dans le bloc {receipt.block_number}."))
    emit(OutboxEvent.Kind.SETTLEMENT, {
        "remittance_id": str(intent.pk), "milestone": sequence, "tx_hash": receipt.tx_hash,
        "chain_id": receipt.chain_id, "governorate": intent.governorate,
    })
    return evidence


@transaction.atomic
def acknowledge_anomaly(anomaly_id, auditor):
    anomaly = Anomaly.objects.select_for_update().filter(pk=anomaly_id).first()
    if anomaly is None:
        raise DomainError("Alerte introuvable.", 404)
    if anomaly.acknowledged_at is None:
        anomaly.acknowledged_by = auditor
        anomaly.acknowledged_at = timezone.now()
        anomaly.save(update_fields=["acknowledged_by", "acknowledged_at"])
    return anomaly
