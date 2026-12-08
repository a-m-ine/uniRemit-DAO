from datetime import timedelta
from decimal import Decimal
import uuid
from unittest.mock import patch

from django.db import connection
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from remit.domain import DomainError, make_quote, milestones_split
from remit.models import Anomaly, FXRoute, RegionalProject, Remittance, StakeholderUser
from remit.skills.darja import DarjaDialectParserSkill
from remit.skills.escrow import AccountAbstractionEscrowSkill
from remit.telemetry.detector import evaluate, rolling_zscore
from remit.telemetry.patterns import Sample
from remit.telemetry.service import ingest


@override_settings(OLLAMA_URL="", GROQ_API_KEY="")
class IntentUnitTests(SimpleTestCase):
    def test_french_darja_and_arabic(self):
        parser = DarjaDialectParserSkill()
        self.assertEqual(parser.run("500,25 € depuis Paris vers Kasserine")["amount_cents"], 50_025)
        self.assertEqual(parser.run("Nheb n7awel 500 euro men Italia l 9asrine.")["corridor"], "IT-TN")
        self.assertEqual(parser.run("أريد تحويل ٥٠٠ يورو إلى القصرين من ألمانيا")["corridor"], "DE-TN")
        self.assertEqual(parser.run("1 500 EUR à Sidi Bouzid")["amount_cents"], 150_000)

    def test_ambiguous_and_out_of_policy_amounts(self):
        for text in ("20 € ou 40 € à Kasserine", "500 € vers une région inconnue",
                     "4 500 € à Kasserine", "-200 € à Gafsa", "500 € à Gafsa ou Kasserine"):
            with self.subTest(text=text), self.assertRaises(DomainError):
                DarjaDialectParserSkill().run(text)

    @override_settings(OLLAMA_URL="http://localhost:11434")
    def test_llm_must_bind_the_quote_to_an_amount_in_the_input(self):
        text = "Mon plafond est de 2 000 €, je veux transférer 500 € à Kasserine depuis Paris."
        result = {"amount_eur": "500", "governorate": "Kasserine", "corridor": "FR-TN"}
        with patch("remit.skills.darja.llm_intent", return_value=(result, "Ollama")):
            parsed = DarjaDialectParserSkill().run(text)
        self.assertEqual(parsed["amount_cents"], 50_000)
        self.assertEqual(parsed["parser"], "Ollama")
        result["amount_eur"] = "900"
        with patch("remit.skills.darja.llm_intent", return_value=(result, "Ollama")), self.assertRaises(DomainError):
            DarjaDialectParserSkill().run(text)

    def test_money_rounding_preserves_total(self):
        quote = make_quote(50_000, 110, Decimal("3.3750"), 45)
        self.assertEqual(quote["net_millimes"], 1_676_210)
        self.assertEqual(quote["effective_fee_cents"], 335)
        self.assertEqual(milestones_split(1_676_211), (1_005_726, 670_485))


class MachineLearningTests(SimpleTestCase):
    def test_held_out_metrics_and_forecast(self):
        result = evaluate()
        self.assertEqual(result["train_size"], 1440)
        self.assertEqual(result["calibration_size"], 504)
        self.assertEqual(result["test_size"], result["tp"] + result["fp"] + result["tn"] + result["fn"])
        self.assertEqual(result["positive_cases"], result["tp"] + result["fn"])
        self.assertGreater(result["f1"], 0.60)
        self.assertGreater(result["forecast_cases"], 100)
        self.assertGreater(result["forecast_mae_bps"], 0)

    def test_rolling_zscore_uses_a_floor_and_history(self):
        self.assertIsNone(rolling_zscore(70, [50, 50]))
        self.assertEqual(rolling_zscore(70, [50] * 10), 10)


class TelemetryTests(TestCase):
    def setUp(self):
        self.route = FXRoute.objects.create(code="test", name="Test", corridor="FR-TN", mid_rate="3.4",
                                            fixed_fee_cents=100, nominal_spread_bps=45, nominal_liquidity=45_000_000)

    def test_critical_rule_and_duplicate_replay(self):
        pk = uuid.uuid4()
        at = timezone.now() - timedelta(minutes=1)
        original = Sample(spread_bps=45, liquidity_millimes=45_000_000, lag_minutes=700, unverified_draw=True)
        first, created, anomaly = ingest(pk, self.route.pk, at, original)
        self.assertTrue(created and anomaly)
        self.assertEqual(first.anomaly.severity, Anomaly.Severity.CRITICAL)
        replay, created, _ = ingest(pk, self.route.pk, at, original)
        self.assertEqual(replay.pk, first.pk)
        self.assertFalse(created)
        with self.assertRaises(DomainError):
            ingest(pk, self.route.pk, at, Sample(50, 45_000_000, 700))
        self.assertEqual(Anomaly.objects.count(), 1)


class GraphQLTests(TestCase):
    def setUp(self):
        self.actor = StakeholderUser.objects.create_user(username="graphql-owner")
        self.other = StakeholderUser.objects.create_user(username="graphql-other")
        self.client.force_login(self.actor)

    def make_rows(self, count, owner):
        for index in range(count):
            project = RegionalProject.objects.create(
                code=f"{owner.username}-{index}", name=f"Projet {index}", governorate="Kasserine",
                sector="Agri", description="Synthétique", impact_score=70, risk_score=25,
                beneficiary_slot=2, verified=True,
            )
            Remittance.objects.create(owner=owner, project=project, status=Remittance.Status.FUNDED)

    def query(self):
        body = {"query": "{ projects { code investments { status milestones { sequence } receipts { txHash } trace { step } } } }"}
        with CaptureQueriesContext(connection) as tracked:
            response = self.client.post("/graphql/", body, content_type="application/json")
        payload = response.json()
        self.assertNotIn("errors", payload)
        return payload["data"]["projects"], len(tracked.captured_queries)

    def test_graphql_loads_nested_rows_in_batches_and_scopes_user(self):
        self.make_rows(1, self.actor)
        _, first_count = self.query()
        for index in range(1, 6):
            row = RegionalProject.objects.create(
                code=f"region-{index}", name="Projet", governorate="Kasserine", sector="Agri",
                description="Synthétique", impact_score=80, risk_score=20, beneficiary_slot=2, verified=True,
            )
            Remittance.objects.create(owner=self.actor, project=row, status=Remittance.Status.FUNDED)
        self.make_rows(1, self.other)
        projects, next_count = self.query()
        self.assertEqual(sum(len(row["investments"]) for row in projects), 6)
        self.assertEqual(next_count, first_count)


class SessionRegistrationTests(TestCase):
    def test_registration_requires_csrf_and_creates_a_diaspora_session(self):
        client = Client(enforce_csrf_checks=True)
        credentials = {"username": "inscription-verif", "password": " MotUnique!2026 ", "role": "ADMIN"}
        self.assertContains(client.get("/"), 'href="/inscription/"')
        self.assertEqual(client.post("/inscription/", credentials).status_code, 403)
        client.get("/inscription/")
        cookies = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value}
        self.assertRedirects(client.post("/inscription/", credentials, **cookies), "/")
        user = StakeholderUser.objects.get(username=credentials["username"])
        self.assertEqual(user.role, StakeholderUser.Role.INVESTOR)
        self.assertEqual(client.session["_auth_user_id"], str(user.pk))
        client.logout()
        client.get("/")
        cookies = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value}
        self.assertRedirects(client.post("/session/login/", credentials, **cookies), "/")
        self.assertEqual(client.session["_auth_user_id"], str(user.pk))
        token_response = self.client.post("/api/auth/login/", credentials, content_type="application/json")
        self.assertEqual(token_response.status_code, 200)
        self.assertIn("access", token_response.json())

    def test_invalid_or_duplicate_credentials_do_not_create_an_account(self):
        payload = {"username": "identifiant-verif", "password": "MotUnique!2026"}
        invalid = self.client.post("/inscription/", {**payload, "password": "court"})
        self.assertContains(invalid, 'role="alert"', status_code=400)
        self.assertFalse(StakeholderUser.objects.filter(username=payload["username"]).exists())
        self.assertRedirects(self.client.post("/inscription/", payload), "/")
        self.client.logout()
        duplicate = self.client.post("/inscription/", payload)
        self.assertContains(duplicate, 'aria-invalid="true"', status_code=400)
        self.assertEqual(StakeholderUser.objects.filter(username=payload["username"]).count(), 1)


class CommitmentTests(SimpleTestCase):
    def test_salt_and_amount_are_bound(self):
        from types import SimpleNamespace

        skill = AccountAbstractionEscrowSkill()
        step = SimpleNamespace(remittance_id=uuid.uuid4(), sequence=1, amount_millimes=34_271)
        first = skill.prepare(step, "FAC-TEST-01")
        second = skill.prepare(step, "FAC-TEST-01")
        self.assertNotEqual(first["commitment"], second["commitment"])
        self.assertEqual(first["commitment"], skill.digest(step, first["invoice_digest"], first["salt"]))
        step.amount_millimes += 1
        self.assertNotEqual(first["commitment"], skill.digest(step, first["invoice_digest"], first["salt"]))
