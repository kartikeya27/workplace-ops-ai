"""A worker owns one reusable MCP session. A failed session is discarded."""
from contextlib import ExitStack, asynccontextmanager
import os
import sys
from threading import Lock
from time import monotonic

import anyio
from anyio.from_thread import start_blocking_portal
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from opentelemetry.trace import SpanKind, StatusCode

from ..expense_policy import LIMITS
from .telemetry import carrier, span

NAMES = {category: "check_" + category for category in LIMITS}


class InvalidTool(Exception):
    pass


def verify_tools(tools):
    if {tool.name for tool in tools} != set(NAMES.values()) or len(tools) != len(NAMES):
        raise InvalidTool()
    for tool in tools:
        hints = tool.annotations
        schema = tool.inputSchema
        if (not hints or hints.readOnlyHint is not True or hints.destructiveHint is not False
                or hints.openWorldHint is not False or hints.idempotentHint is not True
                or set(schema.get("required", [])) != {"amount_yen", "limit_yen"}
                or set(schema.get("properties", {})) != {"amount_yen", "limit_yen"}
                or schema["properties"]["amount_yen"].get("type") != "integer"
                or schema["properties"]["limit_yen"].get("type") != "integer"
                or not tool.outputSchema):
            raise InvalidTool()


def validate(result, category, amount, limit):
    data = result.structuredContent
    if (result.isError or not isinstance(data, dict)
            or set(data) != {"category", "limit_yen", "within_limit"}
            or data["category"] != category or type(data["limit_yen"]) is not int
            or data["limit_yen"] != limit
            or data["within_limit"] is not (amount <= limit)):
        raise InvalidTool()
    return data


@asynccontextmanager
async def session():
    # The SDK starts a fixed command with its minimal environment. No DSNs or claim fields.
    params = StdioServerParameters(command=sys.executable,
                                  args=["-m", "workplace_ops.durable.policy_server"],
                                  env={"WORKPLACE_TRACE": os.getenv("WORKPLACE_TRACE", "off")})
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        with anyio.fail_after(7):
            await client.initialize()
            catalog = await client.list_tools()
            if catalog.nextCursor:
                raise InvalidTool()
            verify_tools(catalog.tools)
        yield client


async def invoke(client, name, amount, limit, context):
    with anyio.fail_after(3):
        return await client.call_tool(name, {"amount_yen": amount, "limit_yen": limit}, meta=context)


class PolicyClient:
    def __init__(self):
        self.stack = ExitStack()
        self.client = None
        self.lock = Lock()

    def close(self):
        self.client = None
        self.stack.close()

    def check(self, category, amount, limit=None):
        limit = LIMITS[category] if limit is None and category in LIMITS else limit
        if (category not in NAMES or type(amount) is not int or not 1 <= amount <= 10_000_000
                or type(limit) is not int or not 1 <= limit <= 10_000_000):
            raise ValueError("Invalid expense policy arguments")
        name = NAMES[category]
        started = monotonic()
        evidence = {"name": name, "transport": "stdio"}
        with self.lock, span("worker", "mcp.call", kind=SpanKind.CLIENT, tool=name) as activity:
            try:
                if self.client is None:
                    self.portal = self.stack.enter_context(start_blocking_portal())
                    self.client = self.stack.enter_context(self.portal.wrap_async_context_manager(session()))
                result = self.portal.call(invoke, self.client, name, amount, limit, carrier())
                evidence.update(validate(result, category, amount, limit))
            except Exception as exc:
                # Do not log or persist an arbitrary tool reply, exception or stderr.
                activity.set_status(StatusCode.ERROR)
                evidence["error"] = "invalid_result" if isinstance(exc, InvalidTool) else "unavailable"
                try:
                    self.close()
                except Exception:
                    pass  # A broken pipe may also surface on session shutdown.
        evidence["elapsed_ms"] = round((monotonic() - started) * 1000, 2)
        return evidence
