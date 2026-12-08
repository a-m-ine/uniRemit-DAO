import json

from django.core.management.base import BaseCommand

from remit.telemetry.detector import evaluate


class Command(BaseCommand):
    help = "Évalue le modèle sur un jeu chronologique synthétique tenu à l’écart."

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(evaluate(), indent=2, ensure_ascii=False))
