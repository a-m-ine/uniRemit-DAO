from django.core.management.base import BaseCommand

from remit.chain import deploy


class Command(BaseCommand):
    help = "Déploie le contrat Solidity sur Anvil et enregistre son adresse."

    def handle(self, *args, **options):
        result = deploy()
        self.stdout.write(self.style.SUCCESS(f"Contrat {result['address']} sur Anvil {result['chain_id']}"))
