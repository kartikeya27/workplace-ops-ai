"""A stdio-only MCP server with no database, model, approval or payment operations."""
from typing import Annotated, Literal

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations
from opentelemetry.trace import SpanKind
from pydantic import BaseModel, ConfigDict, Field

from ..expense_policy import LIMITS
from .telemetry import span

server = FastMCP("Expense policies", log_level="ERROR")
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
Yen = Annotated[int, Field(strict=True, ge=1, le=10_000_000)]


class Assessment(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    category: Literal["travel", "software", "supplies"]
    limit_yen: int
    within_limit: bool


def assess(category, amount_yen, limit_yen, ctx):
    meta = ctx.request_context.meta
    header = getattr(meta, "traceparent", None)
    parent = {"traceparent": header} if isinstance(header, str) else {}
    with span("policies", "policy.check", parent=parent, kind=SpanKind.SERVER,
              category=category) as activity:
        limit = limit_yen
        activity.set_attribute("within_limit", amount_yen <= limit)
        return Assessment(category=category, limit_yen=limit, within_limit=amount_yen <= limit)


@server.tool(annotations=READ)
def check_travel(amount_yen: Yen, limit_yen: Yen, ctx: Context) -> Assessment:
    """Compare a travel expense to the fictional travel limit in whole yen."""
    return assess("travel", amount_yen, limit_yen, ctx)


@server.tool(annotations=READ)
def check_software(amount_yen: Yen, limit_yen: Yen, ctx: Context) -> Assessment:
    """Compare a software expense to the fictional license limit in whole yen."""
    return assess("software", amount_yen, limit_yen, ctx)


@server.tool(annotations=READ)
def check_supplies(amount_yen: Yen, limit_yen: Yen, ctx: Context) -> Assessment:
    """Compare office supplies to the fictional supplies limit in whole yen."""
    return assess("supplies", amount_yen, limit_yen, ctx)


if __name__ == "__main__":
    server.run(transport="stdio")
