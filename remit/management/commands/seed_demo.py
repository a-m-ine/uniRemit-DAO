from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from remit.models import Corridor, FXRoute, RegionalProject, StakeholderUser

PROJECTS = [
    ("oliviers", "Les Oliviers de Sbiba", "Kasserine", "Agriculture", "Modernisation du pressage et du stockage de l’huile d’olive.", 92, 18, 2),
    ("figuiers", "Figuiers du Centre", "Kasserine", "Agroalimentaire", "Atelier de séchage et de valorisation des figues.", 76, 25, 3),
    ("semences", "Semences de Sidi Bouzid", "Sidi Bouzid", "Agriculture", "Équipement d’une pépinière et irrigation économe.", 88, 23, 4),
    ("dattes", "Dattes de l’Oasis", "Gafsa", "Agroalimentaire", "Conditionnement de dattes et stockage mutualisé.", 81, 28, 5),
    ("ateliers", "Ateliers de Kairouan", "Kairouan", "Artisanat", "Équipement partagé pour les artisanes du gouvernorat.", 84, 26, 6),
    ("tabarka", "Tabarka Circuit Court", "Jendouba", "Agriculture", "Création d’un point de collecte pour les petites exploitations.", 79, 24, 7),
    ("grains", "Grains du Kef", "Le Kef", "Agroalimentaire", "Renforcement du stockage coopératif des céréales.", 86, 28, 8),
]
ROUTES = [
    ("fr-coop", "Corridor Coopératif", Corridor.FRANCE, "3.3750", 110, 45, 45_000_000),
    ("fr-direct", "Euro Direct", Corridor.FRANCE, "3.3740", 195, 62, 66_000_000),
    ("fr-classic", "Virement Classique", Corridor.FRANCE, "3.3690", 265, 75, 51_000_000),
    ("de-coop", "Corridor Coopératif DE", Corridor.GERMANY, "3.3730", 130, 48, 52_000_000),
    ("de-direct", "Euro Direct DE", Corridor.GERMANY, "3.3720", 190, 60, 62_000_000),
    ("it-coop", "Corridor Coopératif IT", Corridor.ITALY, "3.3760", 115, 50, 57_000_000),
    ("it-direct", "Euro Direct IT", Corridor.ITALY, "3.3730", 195, 58, 63_000_000),
]
DEMO_ACCOUNTS = {
    "diaspora": ("Amel", StakeholderUser.Role.INVESTOR, "Kasserine"),
    "audit-kasserine": ("Sami", StakeholderUser.Role.AUDITOR, "Kasserine"),
    "audit-sidi-bouzid": ("Nour", StakeholderUser.Role.AUDITOR, "Sidi Bouzid"),
    "admin-demo": ("Lina", StakeholderUser.Role.ADMIN, ""),
    "service-demo": ("Service", StakeholderUser.Role.SERVICE, ""),
}


class Command(BaseCommand):
    help = "Charge le catalogue et les comptes fictifs (mode démo seulement)."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEMO_MODE:
            raise CommandError("Le lancement du jeu de démonstration doit être explicite.")
        for code, name, region, sector, description, impact, risk, account in PROJECTS:
            RegionalProject.objects.update_or_create(code=code, defaults={
                "name": name, "governorate": region, "sector": sector, "description": description,
                "impact_score": impact, "risk_score": risk, "beneficiary_slot": account, "verified": True,
            })
        for code, name, corridor, rate, fee, spread, liquidity in ROUTES:
            FXRoute.objects.update_or_create(code=code, defaults={
                "name": name, "corridor": corridor, "mid_rate": rate, "fixed_fee_cents": fee,
                "nominal_spread_bps": spread, "nominal_liquidity": liquidity, "enabled": True,
            })
        for username, (name, role, region) in DEMO_ACCOUNTS.items():
            user, created = StakeholderUser.objects.get_or_create(username=username, defaults={
                "first_name": name, "role": role, "governorate": region, "identity_verified_at": timezone.now(),
            })
            if created:
                user.set_password("TuniRemit-Labo-2026")
                user.save(update_fields=["password"])
        self.stdout.write(self.style.SUCCESS("Catalogue et comptes de simulation chargés."))
