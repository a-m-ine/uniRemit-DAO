import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from remit.events import dispatch_one


class Command(BaseCommand):
    help = "Distribue les événements de bordure à n8n."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        while True:
            close_old_connections()
            processed = dispatch_one()
            if options["once"]:
                return
            if not processed:
                time.sleep(2)
