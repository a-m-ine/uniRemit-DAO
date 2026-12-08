"""Typed cyclic LangGraph orchestration with persistent human approval interrupts."""
from contextlib import contextmanager
from operator import add
from typing import Annotated, TypedDict

from django.conf import settings
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from remit.domain import DomainError
from remit.mcp_client import get_catalog, request
from remit.skills.darja import DarjaDialectParserSkill


class AgentState(TypedDict, total=False):
    text: str
    intake: dict
    policy: dict
    project: dict | None
    quote: dict | None
    routes_considered: int
    excluded: list[str]
    outcome: str
    reason: str
    trace: Annotated[list[dict], add]


def entry(name, summary, level="ok"):
    return {"step": name, "summary": summary, "level": level}


def intake(state):
    try:
        parsed = DarjaDialectParserSkill().run(state["text"])
    except DomainError as error:
        return {"outcome": "blocked", "reason": str(error), "trace": [entry("Intention", str(error), "blocked")]}
    return {"intake": parsed, "trace": [
        entry("Intention", f"{parsed['governorate']} · {parsed['corridor']} · {parsed['parser']}"),
    ]}


def catalog(state):
    region = state["intake"]["governorate"]
    projects = get_catalog(region)
    policy = request("resource", "tuniremit://policy/settlement")
    choices = request("tool", "match_syndicate", {"governorate": region})
    selected = choices[0] if choices else None
    summary = (
        f"{selected['name']} · impact {selected['impact_score']}/100 · risque {selected['risk_score']}/100"
        if selected else f"{len(projects)} projet(s) vérifié(s), aucun sous le seuil de risque"
    )
    return {
        "policy": policy, "project": selected, "excluded": [], "trace": [
            entry("Catalogue MCP", summary, "ok" if selected else "blocked"),
        ],
    }


def compare(state):
    intent = state["intake"]
    quotes = request("tool", "compare_fx", {
        "amount_cents": intent["amount_cents"], "corridor": intent["corridor"], "excluded": state["excluded"],
    })
    candidate = quotes[0] if quotes else None
    summary = (
        f"{len(quotes)} route(s) · {candidate['route_name']} · spread {candidate['spread_bps'] / 100:.2f} %"
        if candidate else "Aucun devis récent disponible"
    )
    return {"quote": candidate, "routes_considered": len(quotes), "trace": [
        entry("Comparaison FX", summary, "ok" if candidate else "warning"),
    ]}


def assess_quote(quote, policy):
    if quote["severity"] == "CRITICAL" or quote["unverified_draw"]:
        return "Alerte critique sur la route de change."
    if quote["spread_bps"] > policy["max_spread_bps"]:
        return "Spread supérieur à la limite du corridor."
    if not 0 < quote["net_millimes"] <= policy["max_net_millimes"]:
        return "Montant net hors plafond du contrat."
    if quote["net_millimes"] > quote["liquidity_millimes"]:
        return "Réserve de liquidité insuffisante."
    return ""


def policy_gate(state):
    quote = state["quote"]
    if state["project"] is None:
        return {"outcome": "blocked", "reason": "Aucun projet compatible dans ce gouvernorat."}
    if quote is None:
        return {"outcome": "blocked", "reason": "Aucune route de change éligible avec une lecture récente."}
    rejected = assess_quote(quote, state["policy"])
    if rejected:
        return {"outcome": "retry", "reason": rejected, "trace": [
            entry("Contrôle du devis", rejected, "warning"),
        ]}
    return {"outcome": "proposed", "reason": "", "trace": [
        entry("Contrôle du devis", "Liquidité, spread, risque et plafond vérifiés. Dépôt soumis à validation."),
    ]}


def replan(state):
    code = state["quote"]["route"]
    return {"excluded": [*state["excluded"], code], "trace": [
        entry("Replanification", f"Route {code} écartée. Recherche d’un devis de remplacement.", "warning"),
    ]}


def awaiting_owner(state):
    if interrupt({"action": "confirm_escrow", "quote": state["quote"]}) is not True:
        return {"outcome": "blocked", "reason": "Dépôt décliné."}
    return {"outcome": "confirmed", "trace": [
        entry("Autorisation", "Dépôt validé par le titulaire et le contrôle d’identité de simulation."),
    ]}


def build_graph():
    flow = StateGraph(AgentState)
    for node in (intake, catalog, compare, policy_gate, replan, awaiting_owner):
        flow.add_node(node.__name__, node)
    flow.add_edge(START, "intake")
    flow.add_conditional_edges("intake", lambda state: "blocked" if state.get("outcome") == "blocked" else "parsed",
                               {"parsed": "catalog", "blocked": END})
    flow.add_edge("catalog", "compare")
    flow.add_edge("compare", "policy_gate")
    flow.add_conditional_edges("policy_gate", lambda state: state["outcome"],
                               {"proposed": "awaiting_owner", "retry": "replan", "blocked": END})
    flow.add_edge("replan", "compare")
    flow.add_edge("awaiting_owner", END)
    return flow


@contextmanager
def checkpointer():
    if settings.POSTGRES_DSN:
        from langgraph.checkpoint.postgres import PostgresSaver

        with PostgresSaver.from_conn_string(settings.POSTGRES_DSN) as saver:
            yield saver
    else:
        with SqliteSaver.from_conn_string(str(settings.DATA_DIR / "checkpoints.sqlite3")) as saver:
            yield saver


def advance(thread_id, text=None, confirm=False):
    config = {"configurable": {"thread_id": str(thread_id)}, "recursion_limit": 45}
    with checkpointer() as saver:
        graph = build_graph().compile(checkpointer=saver)
        state = graph.get_state(config)
        if confirm:
            if state.next == ("awaiting_owner",):
                return graph.invoke(Command(resume=True), config)
            if state.values.get("outcome") == "confirmed":
                return state.values
            raise DomainError("Aucun plan en attente d’autorisation.", 409)
        if not state.values:
            return graph.invoke({"text": text, "trace": []}, config)
        if state.next and state.next != ("awaiting_owner",):
            return graph.invoke(None, config)
        return state.values
