from decimal import ROUND_DOWN, Decimal

from remit.models import Corridor

GOVERNORATES = ("Kasserine", "Sidi Bouzid", "Gafsa", "Kairouan", "Jendouba", "Le Kef")
DEFAULT_CORRIDOR = Corridor.FRANCE
MIN_CENTS = 2_000
MAX_CENTS = 300_000
DAILY_CAP_CENTS = 400_000
RISK_CAP = 45
MAX_SPREAD_BPS = 250
EXPECTED_INVOICE_LAG_MINUTES = 48 * 60
MAX_TND_MILLIMES = 11_000_000
WEI_PER_MILLIME = 10**10
QUOTE_TTL_MINUTES = 20
TELEMETRY_TTL_MINUTES = 30


class DomainError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def make_quote(amount_cents, fixed_fee_cents, mid_rate, spread_bps):
    euros = Decimal(amount_cents - fixed_fee_cents) / 100
    rate = Decimal(mid_rate) * (1 - Decimal(spread_bps) / 10_000)
    millimes = (euros * rate * 1000).quantize(Decimal("1"), rounding=ROUND_DOWN)
    effective_fee_cents = (Decimal(amount_cents) - millimes / Decimal(mid_rate) / 10).quantize(Decimal("1"))
    return {
        "amount_cents": amount_cents,
        "fixed_fee_cents": fixed_fee_cents,
        "effective_fee_cents": int(effective_fee_cents),
        "spread_bps": spread_bps,
        "mid_rate": str(mid_rate),
        "effective_rate": str(rate),
        "net_millimes": int(millimes),
    }


def milestones_split(millimes):
    first = millimes * 60 // 100
    return first, millimes - first


def invoice_fixture(project_code, sequence):
    # Identifiers from the fictional supplier register used by the academic simulation.
    return f"FAC-{project_code.upper()}-{sequence:02d}"
