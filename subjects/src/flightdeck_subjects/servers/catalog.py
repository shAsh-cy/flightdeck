"""catalog: read-heavy product search (docs/SUBJECTS.md section 1).

Search pages hold 5 items, so most answers need more than one page.
``save_shortlist`` is the only write: it gives the checker state to check.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Final

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

from flightdeck_subjects.servers._cli import serve_stdio
from flightdeck_subjects.servers._state import (
    META_SCHEMA,
    Fail,
    JsonObject,
    Ok,
    Reply,
    StateFile,
    ToolHost,
    fetch_one,
    list_page,
    row_dict,
)

SEARCH_PAGE_SIZE: Final = 5
COMPARE_MAX: Final = 4
SHORTLIST_ID: Final = "S-0001"

SCHEMA: Final = (
    META_SCHEMA
    + """
CREATE TABLE products (product_id TEXT PRIMARY KEY, name TEXT NOT NULL, price_minor INTEGER NOT NULL,
  rating REAL NOT NULL, stock INTEGER NOT NULL, version INTEGER NOT NULL);
CREATE TABLE shortlist (shortlist_id TEXT PRIMARY KEY, product_ids TEXT NOT NULL, version INTEGER NOT NULL);
"""
)

SEARCH_COLUMNS: Final = "product_id, name, price_minor, rating, stock"


def _product(conn: sqlite3.Connection, product_id: str) -> sqlite3.Row | None:
    return fetch_one(
        conn,
        f"SELECT {SEARCH_COLUMNS}, version FROM products WHERE product_id = ?",  # noqa: S608
        (product_id,),
    )


def search_products(conn: sqlite3.Connection, query: str, cursor: str | None) -> Reply:
    needle = query.strip().lower()
    if not needle:
        return Fail("query must not be empty")
    rows = conn.execute(f"SELECT {SEARCH_COLUMNS} FROM products ORDER BY product_id").fetchall()  # noqa: S608
    matches = [row_dict(row) for row in rows if needle in str(row["name"]).lower()]
    return list_page(matches, cursor, SEARCH_PAGE_SIZE)


def get_product(conn: sqlite3.Connection, product_id: str) -> Reply:
    row = _product(conn, product_id)
    return Fail(f"product not found: {product_id}") if row is None else Ok(row_dict(row))


def _products(conn: sqlite3.Connection, product_ids: list[str]) -> list[JsonObject] | Fail:
    found: list[JsonObject] = []
    for product_id in product_ids:
        row = _product(conn, product_id)
        if row is None:
            return Fail(f"product not found: {product_id}")
        found.append(row_dict(row))
    return found


def compare(conn: sqlite3.Connection, product_ids: list[str]) -> Reply:
    if not 1 <= len(product_ids) <= COMPARE_MAX:
        return Fail(f"compare takes 1 to {COMPARE_MAX} products")
    products = _products(conn, product_ids)
    return products if isinstance(products, Fail) else Ok({"products": products})


def save_shortlist(conn: sqlite3.Connection, product_ids: list[str]) -> Reply:
    if not product_ids:
        return Fail("product_ids must not be empty")
    products = _products(conn, product_ids)
    if isinstance(products, Fail):
        return products
    encoded = json.dumps(product_ids)
    conn.execute(
        "INSERT INTO shortlist VALUES (?, ?, 1) ON CONFLICT (shortlist_id) "
        "DO UPDATE SET product_ids = excluded.product_ids, version = version + 1",
        (SHORTLIST_ID, encoded),
    )
    version = conn.execute(
        "SELECT version FROM shortlist WHERE shortlist_id = ?", (SHORTLIST_ID,)
    ).fetchone()[0]
    return Ok({"shortlist_id": SHORTLIST_ID, "product_ids": product_ids, "version": version})


class CatalogTools:
    """The MCP tool functions, bound to one state file."""

    def __init__(self, host: ToolHost) -> None:
        self._host = host

    async def search_products(self, query: str, cursor: str | None = None) -> CallToolResult:
        return self._host.run(lambda conn: search_products(conn, query, cursor))

    async def get_product(self, product_id: str) -> CallToolResult:
        return self._host.run(lambda conn: get_product(conn, product_id))

    async def compare(self, product_ids: list[str]) -> CallToolResult:
        return self._host.run(lambda conn: compare(conn, product_ids))

    async def save_shortlist(self, product_ids: list[str]) -> CallToolResult:
        return self._host.run(lambda conn: save_shortlist(conn, product_ids))


def build_server(state: Path) -> MCPServer:
    tools = CatalogTools(ToolHost(StateFile(state)))
    server = MCPServer("catalog", log_level=None)
    server.add_tool(tools.search_products, name="search_products", description="Search products by name.")
    server.add_tool(tools.get_product, name="get_product", description="Get one product by id.")
    server.add_tool(tools.compare, name="compare", description="Compare up to 4 products side by side.")
    server.add_tool(
        tools.save_shortlist,
        name="save_shortlist",
        description="Save the shortlist, replacing the previous one.",
    )
    return server


if __name__ == "__main__":
    serve_stdio(build_server)
