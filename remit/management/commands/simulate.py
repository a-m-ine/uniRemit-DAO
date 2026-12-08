import json

from django.core.management.base import BaseCommand, CommandError

from remit.telemetry.simulator import SCENARIOS, stream


class Command(BaseCommand):
    help = "Injecte par gRPC des lectures déterministes et des scénarios d’anomalie."

    def add_arguments(self, parser):
        parser.add_argument("--hours", type=int, default=1)
        parser.add_argument("--seed", type=int, default=73)
        parser.add_argument("--scenario", choices=SCENARIOS)
        parser.add_argument("--route")
        parser.add_argument("--bootstrap", action="store_true")

    def handle(self, *args, **options):
        if not 1 <= options["hours"] <= 144:
            raise CommandError("Plage valide : 1 à 144 heures.")
        if options["bootstrap"] and options["scenario"]:
            raise CommandError("Le chargement de l’historique utilise des lectures normales.")
        result = stream(hours=options["hours"], seed=options["seed"], scenario=options["scenario"],
                        route_code=options["route"], scheduled=options["bootstrap"])
        self.stdout.write(json.dumps({"acceptées": result.accepted_count, "doublons": result.duplicate_count,
                                      "anomalies": result.anomaly_count}, ensure_ascii=False))
