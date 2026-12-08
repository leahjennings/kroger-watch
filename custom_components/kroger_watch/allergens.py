"""Allergen warnings from Kroger's product data ("Contains" only)."""

from __future__ import annotations

from .api import Product

# What a word you type also covers in Kroger's allergen names.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "dairy": ("milk", "dairy", "lactose", "casein", "whey"),
    "milk": ("milk", "dairy", "lactose", "casein", "whey"),
    "gluten": ("gluten", "wheat", "barley", "rye"),
    "wheat": ("wheat",),
    "egg": ("egg",),
    "eggs": ("egg",),
    "peanut": ("peanut",),
    "peanuts": ("peanut",),
    "tree nuts": ("tree nut", "almond", "cashew", "pecan", "walnut", "hazelnut", "pistachio"),
    "soy": ("soy", "soya"),
    "fish": ("fish",),
    "shellfish": ("shellfish", "crustacean", "shrimp", "crab", "lobster"),
    "sesame": ("sesame",),
}

UNKNOWN = "Allergens: unknown"


def parse_watch_list(value: str | None) -> list[str]:
    """'dairy, gluten' -> ['dairy', 'gluten']."""
    return [w.strip().lower() for w in (value or "").split(",") if w.strip()]


def allergen_warning(product: Product, watch: list[str]) -> str | None:
    """'⚠ Contains dairy, gluten', 'Allergens: unknown', or None.

    None means Kroger lists allergens and none you watch for are marked
    "Contains". That is not a promise the product is safe.
    """
    if not watch:
        return None
    if not product.has_allergen_data:
        return UNKNOWN
    contained = " | ".join(product.contained_allergens())
    hits = [
        word
        for word in watch
        if any(term in contained for term in SYNONYMS.get(word, (word.rstrip("s"),)))
    ]
    if not hits:
        return None
    return "⚠ Contains " + ", ".join(hits)
