"""End-to-end smoke check against a running, seeded local simulation."""
import argparse
import json
import time
import uuid

import httpx


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--url", default="http://localhost:3000")
    args.add_argument("--n8n", help="Optional URL for the local n8n webhook, e.g. http://localhost:5678")
    options = args.parse_args()
    checks = []
    with httpx.Client(base_url=options.url, timeout=50) as client:
        def call(method, path, status=200, payload=None, token=None):
            response = client.request(method, path, json=payload, headers={"Authorization": f"Bearer {token}"} if token else None)
            if response.status_code != status:
                raise AssertionError(f"{method} {path}: {response.status_code} vs {status}. {response.text[:600]}")
            return response.json()

        def passed(label):
            checks.append(label)
            print(f"OK  {label}", flush=True)

        def login(username):
            return call("POST", "/api/auth/login/", payload={"username": username, "password": "TuniRemit-Labo-2026"})["access"]

        def post(path, token, payload=None, status=200):
            return call("POST", "/api/v1/" + path, status=status, payload=payload or {}, token=token)

        def get(path, token):
            return call("GET", "/api/v1/" + path, token=token)

        call("GET", "/healthz/")
        call("GET", "/api/v1/remittances/", status=401)
        username = "smoke-" + uuid.uuid4().hex[:10]
        initial = call("POST", "/api/auth/register/", status=201, payload={
            "username": username, "password": "Synthese-Test-2026!", "governorate": "Kasserine", "role": "ADMIN",
        })
        investor = call("POST", "/api/auth/refresh/", payload={"refresh": initial["refresh"]})["access"]
        profile = call("GET", "/api/auth/profile/", token=investor)
        assert profile["role"] == "INVESTOR" and not profile["identity_verified"]
        auditor = login("audit-kasserine")
        other_region = login("audit-sidi-bouzid")
        admin = login("admin-demo")
        service = login("service-demo")
        passed("JWT, inscription, renouvellement et quatre rôles")

        normal = post("simulator/", service, {"scenario": "normal", "route": "fr-coop", "seed": 73})
        assert normal["protocol"] == "gRPC" and normal["accepted"] == 7
        post("simulator/", service, {"scenario": "supplier", "route": "fr-coop", "seed": 73})
        alert = get("anomalies/?severity=CRITICAL", service)["results"][0]
        assert alert["reading"]["route"] == "fr-coop" and alert["reading"]["unverified_draw"]
        assert alert["reading"]["protocol"] == "gRPC"
        post(f"anomalies/{alert['id']}/acknowledge/", investor, status=403)
        post(f"anomalies/{alert['id']}/acknowledge/", admin)
        metrics = get("ml/metrics/", service)
        assert metrics["test_size"] == metrics["tp"] + metrics["tn"] + metrics["fp"] + metrics["fn"] == 720
        assert metrics["model"] == "Isolation Forest" and 0 < metrics["f1"] < 1
        assert metrics["forecast_cases"] > 0
        passed("gRPC binaire, alerte fournisseur, acquittement et métriques ML")

        payload = {
            "text": "Nheb n7awel 500 euro men Fransa l Kasserine.",
            "request_key": str(uuid.uuid4()),
        }
        plan = post("darja-intent/", investor, payload, status=201)
        assert plan["status"] == "PROPOSED", plan
        assert plan["route"] != "fr-coop" and plan["project"]["governorate"] == "Kasserine", plan
        assert any(step["step"] == "Replanification" for step in plan["trace"]), plan
        assert post("darja-intent/", investor, payload, status=201)["id"] == plan["id"]
        post("darja-intent/", investor, {**payload, "text": payload["text"] + " Autre."}, status=409)
        prefix = f"remittances/{plan['id']}/"
        post(prefix + "confirm/", investor, status=403)
        assert get("remittances/", service)["count"] == 0
        call("GET", "/api/v1/" + prefix, status=404, token=other_region)
        passed("Darja, FastMCP, boucle de replanification, idempotence et droits régionaux")

        sms = call("POST", "/api/auth/sms/start/", payload={}, token=investor)
        wrong = "111111" if sms["demo_sms"] == "000000" else "000000"
        call("POST", "/api/auth/sms/verify/", status=400, payload={"code": wrong}, token=investor)
        call("POST", "/api/auth/sms/verify/", payload={"code": sms["demo_sms"]}, token=investor)
        call("POST", "/api/auth/sms/verify/", status=400, payload={"code": sms["demo_sms"]}, token=investor)
        funded = post(prefix + "confirm/", investor)
        retry = post(prefix + "confirm/", investor)
        assert funded["status"] == "FUNDED" and funded["receipts"] == retry["receipts"]
        assert sum(step["amount_millimes"] for step in funded["milestones"]) == funded["quote"]["net_millimes"]
        deposit = funded["receipts"][0]
        assert deposit["chain_id"] == 31337 and get(f"receipts/{deposit['id']}/verify/", investor)["verified_on_chain"]
        passed("Code SMS à usage unique, reprise LangGraph, dépôt Anvil et reçu idempotent")

        code = funded["project"]["code"].upper()
        post(prefix + "evidence/", investor, {"sequence": 2, "invoice_reference": f"FAC-{code}-02"}, status=409)
        invalid = post(prefix + "evidence/", investor, {"sequence": 1, "invoice_reference": "FAC-INCONNUE-01"}, status=201)
        invalid_review = post(f"evidence/{invalid['id']}/review/", auditor, {"approve": True})
        assert invalid_review["status"] == "REJECTED"
        assert len(get(prefix, investor)["receipts"]) == 1
        for index in (1, 2):
            evidence = post(prefix + "evidence/", investor,
                            {"sequence": index, "invoice_reference": f"FAC-{code}-{index:02d}"}, status=201)
            post(f"evidence/{evidence['id']}/review/", other_region, {"approve": True}, status=404)
            post(f"evidence/{evidence['id']}/review/", investor, {"approve": True}, status=403)
            release = post(f"evidence/{evidence['id']}/review/", auditor, {"approve": True})
            repeated = post(f"evidence/{evidence['id']}/review/", auditor, {"approve": True})
            assert release["status"] == repeated["status"] == "RELEASED" and "salt" not in release
        finished = get(prefix, investor)
        assert finished["status"] == "COMPLETED" and len(finished["receipts"]) == 3
        for receipt in finished["receipts"][1:]:
            check = get(f"receipts/{receipt['id']}/verify/", investor)
            assert check["verified_on_chain"] and check["verified_private_opening"] and "salt" not in check
        passed("Justificatif invalide refusé, jalons ordonnés, double paiement empêché et engagements vérifiés")

        gql = call("POST", "/graphql/", token=investor, payload={
            "query": "{ projects(governorate:\"Kasserine\"){ code investments { id status trace {step} "
                     "milestones{ sequence amountMillimes } receipts { txHash blockNumber } } } "
                     "impact { name verifiedProjects fundedPlansVisible } }",
        })
        assert not gql.get("errors"), gql
        project = next(p for p in gql["data"]["projects"] if p["code"] == funded["project"]["code"])
        gql_plan = next((entry for entry in project["investments"] if entry["status"] == "COMPLETED"), None)
        assert gql_plan and len(gql_plan["milestones"]) == 2 and len(gql_plan["receipts"]) == 3
        passed("GraphQL imbriqué et données cloisonnées par rôle")

        if options.n8n:
            token = "local-demo-ingress-secret"
            delivery = httpx.post(options.n8n.rstrip("/") + "/webhook/tuniremit-intent", timeout=55,
                                  headers={"X-Tuniremit-Key": token}, json={
                "username": username, "text": "Je veux investir 60 euros en France à Kasserine.",
                "request_key": str(uuid.uuid4()),
            })
            assert delivery.status_code == 200 and delivery.json()["status"] == "PROPOSED", delivery.text
            for attempt in range(16):
                inbox = get("dashboard/", auditor)["notifications"]
                if any(item["kind"] == "SETTLEMENT" for item in inbox):
                    break
                time.sleep(2)
            else:
                raise AssertionError("n8n n’a pas remis la notification de paiement.")
            passed("n8n entrant et sortant, boîte d’audit alimentée")

    output = {"checks": checks, "plan_id": plan["id"], "receipts": finished["receipts"], "ml": metrics}
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
