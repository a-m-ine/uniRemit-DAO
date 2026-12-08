from collections import defaultdict
from typing import cast

import strawberry
import strawberry_django
from asgiref.sync import sync_to_async
from django.db.models import Count
from graphql import GraphQLError
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import TokenError
from strawberry.dataloader import DataLoader
from strawberry.django.views import AsyncGraphQLView
from strawberry.extensions import QueryDepthLimiter

from remit.models import (
    AgentExecution,
    Milestone,
    OnChainReceipt,
    RegionalProject,
    Remittance,
)
from remit.permissions import visible_remittances


def require_user(info):
    user = info.context["user"]
    if not user.is_authenticated:
        raise GraphQLError("Authentification requise.")
    return user


@strawberry_django.type(OnChainReceipt)
class ReceiptNode:
    tx_hash: strawberry.auto
    chain_id: strawberry.auto
    block_number: strawberry.auto
    commitment: strawberry.auto
    sequence: strawberry.auto


@strawberry_django.type(Milestone)
class MilestoneNode:
    sequence: strawberry.auto
    title: strawberry.auto

    @strawberry.field
    def amount_millimes(self) -> str:
        return str(self.amount_millimes)


@strawberry.type
class TraceStep:
    step: str
    summary: str
    level: str


@strawberry_django.type(Remittance)
class InvestmentNode:
    id: strawberry.auto
    governorate: strawberry.auto

    @strawberry.field
    def status(self) -> str:
        return str(self.status)

    @strawberry.field
    def amount_cents(self) -> int | None:
        return self.amount_cents

    @strawberry.field
    async def milestones(self, info: strawberry.Info) -> list[MilestoneNode]:
        return await info.context["milestones"].load(self.pk)

    @strawberry.field
    async def receipts(self, info: strawberry.Info) -> list[ReceiptNode]:
        return await info.context["receipts"].load(self.pk)

    @strawberry.field
    async def trace(self, info: strawberry.Info) -> list[TraceStep]:
        trace = await info.context["trace"].load(self.pk)
        return [TraceStep(**stage) for stage in trace]


@strawberry_django.type(RegionalProject)
class ProjectNode:
    code: strawberry.auto
    name: strawberry.auto
    governorate: strawberry.auto
    impact_score: strawberry.auto
    risk_score: strawberry.auto

    @strawberry.field
    async def investments(self, info: strawberry.Info) -> list[InvestmentNode]:
        return await info.context["investments"].load(self.pk)


@strawberry.type
class GovernorateImpact:
    name: str
    verified_projects: int
    average_project_impact: float
    funded_plans_visible: int


@strawberry.type
class Query:
    @strawberry.field
    async def projects(self, info: strawberry.Info, governorate: str | None = None) -> list[ProjectNode]:
        require_user(info)
        rows = RegionalProject.objects.filter(verified=True).order_by("governorate", "code")
        if governorate:
            rows = rows.filter(governorate=governorate)
        return [cast(ProjectNode, row) async for row in rows[:40]]

    @strawberry.field
    async def portfolio(self, info: strawberry.Info) -> list[InvestmentNode]:
        rows = visible_remittances(require_user(info)).order_by("-created_at")
        return [cast(InvestmentNode, row) async for row in rows[:40]]

    @strawberry.field
    async def impact(self, info: strawberry.Info) -> list[GovernorateImpact]:
        user = require_user(info)
        from django.db.models import Avg

        counts = {
            row["governorate"]: row["count"] async for row in visible_remittances(user)
            .filter(status__in=[Remittance.Status.FUNDED, Remittance.Status.COMPLETED])
            .values("governorate").annotate(count=Count("id"))
        }
        return [
            GovernorateImpact(name=row["governorate"], verified_projects=row["count"],
                              average_project_impact=round(row["score"], 2),
                              funded_plans_visible=counts.get(row["governorate"], 0))
            async for row in RegionalProject.objects.filter(verified=True)
            .values("governorate").annotate(count=Count("pk"), score=Avg("impact_score")).order_by("governorate")
        ]


def group(rows, keys, attr, serializer=None):
    grouped = defaultdict(list)
    for row in rows:
        grouped[getattr(row, attr)].append(serializer(row) if serializer else row)
    return [grouped[key] for key in keys]


@sync_to_async
def authenticate_jwt(header):
    jwt = JWTAuthentication()
    raw = jwt.get_raw_token(header.encode("ascii", errors="ignore"))
    if raw is None:
        return None
    try:
        return jwt.get_user(jwt.get_validated_token(raw))
    except (AuthenticationFailed, TokenError):
        return None


async def build_context(user):
    plan_ids = visible_remittances(user).values("pk")

    async def investments(keys):
        rows = [item async for item in visible_remittances(user).filter(project_id__in=keys)
                .order_by("-created_at")]
        return [items[:20] for items in group(rows, keys, "project_id")]

    async def milestones(keys):
        rows = [item async for item in Milestone.objects.filter(remittance__in=plan_ids, remittance_id__in=keys)]
        return group(rows, keys, "remittance_id")

    async def receipts(keys):
        rows = [item async for item in OnChainReceipt.objects.filter(remittance__in=plan_ids, remittance_id__in=keys)]
        return group(rows, keys, "remittance_id")

    async def trace(keys):
        rows = {
            item.remittance_id: item.trace async for item in AgentExecution.objects.filter(
                remittance__in=plan_ids, remittance_id__in=keys,
            )
        }
        return [rows.get(key, []) for key in keys]

    return {"user": user, "investments": DataLoader(load_fn=investments), "milestones": DataLoader(load_fn=milestones),
            "receipts": DataLoader(load_fn=receipts), "trace": DataLoader(load_fn=trace)}


class GraphQLGateway(AsyncGraphQLView):
    async def get_context(self, request, response):
        auth_header = request.headers.get("Authorization")
        user = await authenticate_jwt(auth_header) if auth_header else None
        if user is None:
            user = await request.auser()
        return {**await build_context(user), "request": request, "response": response}


schema = strawberry.Schema(query=Query, extensions=[QueryDepthLimiter(max_depth=8)])
