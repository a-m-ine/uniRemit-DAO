import json
from urllib.parse import quote

from asgiref.sync import async_to_sync
from django.conf import settings
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import AnyUrl

from remit.domain import DomainError


async def _request(action, name, arguments=None):
    async with streamable_http_client(settings.MCP_URL) as (incoming, outgoing, _):
        async with ClientSession(incoming, outgoing) as session:
            await session.initialize()
            if action == "resource":
                result = await session.read_resource(AnyUrl(name))
                return json.loads(result.contents[0].text)
            result = await session.call_tool(name, arguments)
            if result.isError:
                raise ValueError("Outil MCP en erreur.")
            if isinstance(result.structuredContent, dict) and "result" in result.structuredContent:
                return result.structuredContent["result"]
            return json.loads(result.content[0].text)


def request(action, name, arguments=None):
    try:
        return async_to_sync(_request)(action, name, arguments)
    except Exception as error:
        raise DomainError("Le serveur de compétences MCP est indisponible. Réessayez.", 503) from error


def get_catalog(governorate):
    return request("resource", f"tuniremit://syndicates/{quote(governorate, safe='')}")
