import os
from typing import Annotated

import django
from channels.db import database_sync_to_async
from django.apps import apps
from django.conf import settings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
if not apps.ready:
    django.setup()

from remit.domain import (  # noqa: E402
    DAILY_CAP_CENTS,
    MAX_CENTS,
    MAX_SPREAD_BPS,
    MAX_TND_MILLIMES,
    RISK_CAP,
)
from remit.models import Corridor  # noqa: E402
from remit.skills.fx import FXCorridorOptimizerSkill  # noqa: E402
from remit.skills.project import SyndicateRiskAndImpactMatcherSkill  # noqa: E402

mcp = FastMCP(
    "TuniSyndicateMCP", host=settings.MCP_HOST, port=settings.MCP_PORT, stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=settings.MCP_ALLOWED_HOSTS,
    ),
)


@mcp.resource("tuniremit://policy/settlement")
def settlement_policy() -> dict:
    """Simulated FX, risk and identity thresholds used by the agent."""
    return {
        "max_cents": MAX_CENTS, "daily_cap_cents": DAILY_CAP_CENTS, "risk_cap": RISK_CAP,
        "max_spread_bps": MAX_SPREAD_BPS, "max_net_millimes": MAX_TND_MILLIMES,
    }


@mcp.resource("tuniremit://syndicates/{governorate}")
async def syndicates(governorate: str) -> list[dict]:
    """Verified co-ops and SMEs listed for the specified governorate."""
    from urllib.parse import unquote

    return await database_sync_to_async(SyndicateRiskAndImpactMatcherSkill().catalog)(unquote(governorate))


@mcp.tool()
async def compare_fx(
    amount_cents: Annotated[int, Field(ge=2_000, le=MAX_CENTS)],
    corridor: Corridor,
    excluded: Annotated[list[str], Field(max_length=8)],
) -> list[dict]:
    """Rank recent quotes by the net dinars delivered to the regional project."""
    return await database_sync_to_async(FXCorridorOptimizerSkill().run)(amount_cents, corridor, excluded)


@mcp.tool()
async def match_syndicate(governorate: Annotated[str, Field(max_length=48)]) -> list[dict]:
    """Rank the verified catalog by the published impact/risk scoring formula."""
    return await database_sync_to_async(SyndicateRiskAndImpactMatcherSkill().run)(governorate)


@mcp.prompt()
def review_quote(governorate: str) -> str:
    return f"Présentez les frais, la liquidité et le risque du plan dans le gouvernorat {governorate}."


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
