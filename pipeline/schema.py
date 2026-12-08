"""Relationship taxonomy and the JSON schemas the models must follow."""
from __future__ import annotations

from .config import COMPANIES

# type -> (category, description shown to the model and in the UI legend)
TYPES: dict[str, tuple[str, str]] = {
    # Financing: money, credit or equity value moves from `from` to `to`.
    "equity_investment": ("financing", "`from` buys equity in `to` (funding round, strategic stake, SPV/JV equity contribution)."),
    "debt_financing": ("financing", "`from` lends to or arranges/provides debt for `to` (loans, GPU-backed facilities, bonds bought, project finance)."),
    "vendor_financing": ("financing", "`from` is a supplier that extends credit, a guarantee, a capacity backstop or a buy-back commitment that supports `to`'s purchases."),
    "equity_grant": ("financing", "`from` issues warrants, shares or other equity consideration to `to` as part of a commercial deal."),
    "compute_commitment": ("financing", "`from` makes a binding or multi-year commitment to buy cloud/compute capacity from `to` (stated $ value, GW, or contract term)."),
    "hardware_commitment": ("financing", "`from` commits to buy chips, systems or equipment from `to` (stated $ value, units, GW, or multi-year agreement)."),
    "infrastructure_lease": ("financing", "`from` leases data-center space, power or sites from `to`, or contracts power from `to`."),
    "acquisition": ("financing", "`from` acquires `to` or a business/asset of `to`."),
    # Non-financing: a relationship with no disclosed committed money.
    "customer": ("relationship", "`from` uses `to`'s products or cloud, with no commitment, amount or term disclosed."),
    "partnership": ("relationship", "Technical, product, research or go-to-market collaboration with no money flow disclosed."),
}
FINANCING_TYPES = [t for t, (c, _) in TYPES.items() if c == "financing"]

QUALIFIERS = ["exact", "up_to", "approximately", "cumulative", "per_year", "not_disclosed"]
STATUSES = ["announced", "completed", "expanded", "referenced", "terminated"]

COMPANY_KEYS = [c.key for c in COMPANIES]


def _nullable(t: str) -> dict:
    return {"anyOf": [{"type": t}, {"type": "null"}]}


EXTRACT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["relationships"],
    "properties": {
        "relationships": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["from_company", "to_company", "type", "amount_usd", "amount_qualifier",
                             "capacity_gw", "recipient_valuation_usd", "announced_date", "status",
                             "deal_name", "quote", "confidence"],
                "properties": {
                    "from_company": {"type": "string", "enum": COMPANY_KEYS},
                    "to_company": {"type": "string", "enum": COMPANY_KEYS},
                    "type": {"type": "string", "enum": list(TYPES)},
                    "amount_usd": _nullable("number"),
                    "amount_qualifier": {"type": "string", "enum": QUALIFIERS},
                    "capacity_gw": _nullable("number"),
                    "recipient_valuation_usd": _nullable("number"),
                    "announced_date": _nullable("string"),
                    "status": {"type": "string", "enum": STATUSES},
                    "deal_name": {"type": "string"},
                    "quote": {"type": "string"},
                    "confidence": {"type": "number"},
                },
            },
        }
    },
}

SCREEN_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["relevant", "reason"],
    "properties": {
        "relevant": {"type": "boolean"},
        "reason": {"type": "string"},
    },
}

RESOLVE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["deals"],
    "properties": {
        "deals": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["member_ids", "canonical_id", "name", "summary"],
                "properties": {
                    "member_ids": {"type": "array", "items": {"type": "string"}},
                    "canonical_id": {"type": "string"},
                    "name": {"type": "string"},
                    "summary": {"type": "string"},
                },
            },
        }
    },
}


def type_guide() -> str:
    return "\n".join(f"- {t} [{cat}]: {desc}" for t, (cat, desc) in TYPES.items())


def company_guide() -> str:
    return "\n".join(f"- {c.key}: {c.name}" + (f" (also: {', '.join(c.aliases)})" if c.aliases else "")
                     for c in COMPANIES)
