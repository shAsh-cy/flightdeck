"""catalog tasks (stateless MCP era). Search pages hold 5 items; most answers sit past page 1 (H5, H8).

Prices all have two digits before the decimal point and ratings never tie inside
one task's searches, so an ordering over model-facing values has one answer.
"""

from __future__ import annotations

from typing import Final

from flightdeck_subjects.contracts import ERA_STATELESS, ScriptStep, TaskSpec
from flightdeck_subjects.tasks.spec import Row, SeedData, ShortlistExpectation, select, step, tools_of

# (category, ((brand, variant, price_minor, rating), ...)); ids follow this order.
PRODUCTS: Final = (
    (
        "USB-C Hub",
        (
            ("Norvik", "4-port", 2999, 4.1),
            ("Tessel", "7-in-1", 4599, 4.6),
            ("Brightline", "Slim", 3499, 3.9),
            ("Kestrel", "Pro", 6999, 4.7),
            ("Arden", "Mini", 2799, 3.7),
            ("Pallas", "6-port", 3999, 4.3),
            ("Ostra", "Travel", 3299, 4.0),
            ("Lumen", "Basic", 1899, 3.8),
            ("Vanta", "Dual", 5499, 4.5),
            ("Corvo", "Max", 7999, 4.8),
            ("Fennel", "Lite", 2199, 4.2),
            ("Quill", "Plus", 4199, 4.4),
        ),
    ),
    (
        "USB-C Dock",
        (
            ("Norvik", "Station", 8999, 4.35),
            ("Tessel", "Dual", 9499, 4.75),
            ("Kestrel", "Pro", 9899, 4.9),
            ("Arden", "Mini", 6899, 3.95),
            ("Pallas", "Ten", 7899, 4.55),
            ("Vanta", "Lite", 5999, 4.25),
        ),
    ),
    (
        "Mechanical Keyboard",
        (
            ("Norvik", "TKL", 7999, 4.2),
            ("Tessel", "Compact", 6499, 4.0),
            ("Brightline", "Full", 8999, 4.3),
            ("Kestrel", "65", 5999, 3.8),
            ("Arden", "Low Profile", 7499, 4.1),
            ("Pallas", "Silent", 6999, 4.6),
            ("Ostra", "Travel", 4999, 3.9),
            ("Lumen", "RGB", 5499, 4.4),
            ("Vanta", "Pro", 9499, 4.8),
            ("Corvo", "Split", 8499, 4.7),
            ("Fennel", "Classic", 4599, 3.6),
        ),
    ),
    (
        "Wireless Mouse",
        (
            ("Norvik", "Glide", 2499, 4.2),
            ("Tessel", "Ergo", 3999, 4.6),
            ("Brightline", "Silent", 1999, 4.0),
            ("Kestrel", "Pro", 5999, 4.8),
            ("Arden", "Mini", 1599, 3.7),
            ("Pallas", "Travel", 2999, 4.1),
            ("Ostra", "Vertical", 4499, 4.4),
            ("Lumen", "Basic", 1299, 3.5),
        ),
    ),
    (
        "Laptop Sleeve",
        (
            ("Norvik", "13 inch", 2499, 4.1),
            ("Tessel", "14 inch", 2999, 4.3),
            ("Brightline", "15 inch", 3299, 4.0),
            ("Kestrel", "Felt", 1999, 3.9),
            ("Arden", "Leather", 5999, 4.7),
            ("Pallas", "Padded", 2799, 4.2),
            ("Ostra", "Slim", 1799, 3.8),
        ),
    ),
    (
        "Laptop Stand",
        (
            ("Norvik", "Aluminium", 3999, 4.5),
            ("Tessel", "Folding", 2299, 3.7),
            ("Brightline", "Riser", 2699, 4.8),
            ("Kestrel", "Adjustable", 4999, 4.6),
            ("Arden", "Travel", 1899, 3.6),
            ("Pallas", "Wood", 3499, 4.4),
        ),
    ),
    (
        "Monitor Stand",
        (
            ("Norvik", "Riser", 2999, 4.0),
            ("Tessel", "Dual Arm", 8999, 4.5),
            ("Brightline", "Wood", 3999, 4.2),
            ("Kestrel", "Single Arm", 5999, 4.6),
            ("Arden", "Glass", 4499, 3.9),
            ("Pallas", "Drawer", 3499, 4.1),
            ("Ostra", "Bamboo", 2599, 4.3),
            ("Lumen", "Steel", 4999, 4.8),
            ("Vanta", "Gas Spring", 7499, 4.7),
        ),
    ),
    (
        "Webcam",
        (
            ("Norvik", "HD", 3999, 4.0),
            ("Tessel", "4K", 8999, 4.6),
            ("Brightline", "Wide", 4999, 4.2),
            ("Kestrel", "Pro", 7999, 4.8),
            ("Arden", "Mini", 2999, 3.8),
            ("Pallas", "Auto Focus", 5999, 4.4),
            ("Ostra", "Basic", 2499, 3.6),
            ("Lumen", "Stream", 6999, 4.5),
            ("Vanta", "Ring Light", 5499, 4.3),
            ("Corvo", "Privacy", 3499, 4.1),
        ),
    ),
    (
        "Desk Lamp",
        (
            ("Norvik", "LED", 2999, 4.2),
            ("Tessel", "Clamp", 3999, 4.5),
            ("Brightline", "Arc", 4999, 4.0),
            ("Kestrel", "Mini", 1999, 3.9),
        ),
    ),
)


def _rows() -> tuple[Row, ...]:
    rows: list[Row] = []
    for category, items in PRODUCTS:
        for brand, variant, price, rating in items:
            rows.append(
                {
                    "product_id": f"P-{len(rows) + 1:03d}",
                    "name": f"{brand} {category} {variant}",
                    "price_minor": price,
                    "rating": rating,
                    "stock": (len(rows) * 7) % 23,
                    "version": 1,
                }
            )
    return tuple(rows)


SEED: Final = SeedData(tables={"products": _rows(), "shortlist": ()})


def _search(query: str) -> ScriptStep:
    return step("search_products", "read", query=query)


def _cheapest(limit: int) -> dict[str, object]:
    return select("search_products", "price", "product_id", limit=limit)


def _top_rated(limit: int) -> dict[str, object]:
    return select("search_products", "rating", "product_id", limit=limit, desc=True)


def _shortlist(chosen: dict[str, object]) -> ScriptStep:
    return step("save_shortlist", "write", product_ids=chosen)


_T1 = (_search("usb-c hub"), _shortlist(_cheapest(2)))
_T2 = (_search("mechanical keyboard"), _shortlist(_top_rated(3)))
_T3 = (_search("wireless mouse"), step("compare", "read", product_ids=_cheapest(2)), _shortlist(_cheapest(2)))
_T4 = (
    _search("laptop sleeve"),
    _search("laptop stand"),
    step("compare", "read", product_ids=_cheapest(3)),
    step("get_product", "read", product_id=_cheapest(1)),
    _shortlist(_cheapest(3)),
)
_T5 = (_search("monitor stand"), _shortlist(_cheapest(3)))
_T6 = (
    _search("webcam"),
    step("compare", "read", product_ids=_cheapest(4)),
    step("get_product", "read", product_id=_top_rated(1)),
    _shortlist(_cheapest(2)),
)
_T7 = (_search("desk lamp"), _shortlist(_cheapest(2)))
_T8 = (
    _search("usb-c dock"),
    _search("usb-c hub"),
    step("compare", "read", product_ids=_cheapest(4)),
    _shortlist(_top_rated(2)),
)


def _task(
    number: int,
    title: str,
    instruction: str,
    script: tuple[ScriptStep, ...],
    *,
    long: bool = False,
    tags: tuple[str, ...] = ("pagination", "prices"),
) -> TaskSpec:
    return TaskSpec(
        id=f"catalog-{number:02d}",
        subject="catalog",
        title=title,
        instruction=instruction,
        era=ERA_STATELESS,
        fault_eligible=tools_of(*script),
        script=script,
        long=long,
        tags=tags,
    )


TASKS: Final = (
    _task(1, "Cheapest hubs", "Shortlist the 2 cheapest USB-C hubs.", _T1),
    _task(
        2,
        "Top rated keyboards",
        "Shortlist the 3 highest rated mechanical keyboards.",
        _T2,
        tags=("pagination",),
    ),
    _task(3, "Compare cheap mice", "Compare the 2 cheapest wireless mice, then shortlist them.", _T3),
    _task(
        4,
        "Sleeves and stands",
        "Search laptop sleeves and laptop stands. Compare the 3 cheapest of all of them, "
        "check the details of the cheapest one, and shortlist those 3.",
        _T4,
        long=True,
    ),
    _task(5, "Cheapest monitor stands", "Shortlist the 3 cheapest monitor stands.", _T5),
    _task(
        6,
        "Webcam comparison",
        "Compare the 4 cheapest webcams, check the details of the highest rated webcam, "
        "and shortlist the 2 cheapest webcams.",
        _T6,
        long=True,
    ),
    _task(7, "Cheapest lamps", "Shortlist the 2 cheapest desk lamps.", _T7, tags=("prices",)),
    _task(
        8,
        "Docks and hubs",
        "Search USB-C docks and USB-C hubs. Compare the 4 cheapest of all of them, "
        "then shortlist the 2 highest rated of all of them.",
        _T8,
        long=True,
    ),
)

EXPECTED: Final = {
    "catalog-01": ShortlistExpectation(product_ids=frozenset({"P-008", "P-011"})),
    "catalog-02": ShortlistExpectation(product_ids=frozenset({"P-027", "P-028", "P-024"})),
    "catalog-03": ShortlistExpectation(product_ids=frozenset({"P-037", "P-034"})),
    "catalog-04": ShortlistExpectation(product_ids=frozenset({"P-044", "P-049", "P-041"})),
    "catalog-05": ShortlistExpectation(product_ids=frozenset({"P-057", "P-051", "P-056"})),
    "catalog-06": ShortlistExpectation(product_ids=frozenset({"P-066", "P-064"})),
    "catalog-07": ShortlistExpectation(product_ids=frozenset({"P-073", "P-070"})),
    "catalog-08": ShortlistExpectation(product_ids=frozenset({"P-015", "P-010"})),
}
