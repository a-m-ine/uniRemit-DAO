from django.core.management.base import BaseCommand

from remit.agent import checkpointer


class Command(BaseCommand):
    help = "Prépare les tables de persistance LangGraph."

    def handle(self, *args, **options):
        with checkpointer() as saver:
            saver.setup()
