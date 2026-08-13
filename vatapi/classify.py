"""Assign a platform and spend category to each bank transaction.

Deliberately conservative: a merchant that matches no rule stays
`unclassified` rather than being guessed into or out of the food total. The
report surfaces those so the rules in config/merchants.yaml can be extended,
which beats silently mis-stating spend in either direction.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

import yaml

from .normalize import BankTxn

# Payment-gateway prefixes that ride along with the merchant name.
_GATEWAY_PREFIX_RE = re.compile(r"^(?:RAZ|PAYU|PYTM|BILLDESK|CCA)\*+", re.IGNORECASE)
_LEGAL_SUFFIX_RE = re.compile(
    r"\b(private limited|pvt\.? ?ltd\.?|limited|ltd\.?|llp|inc\.?)\b\.?$", re.IGNORECASE
)

_DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "merchants.yaml"

FOOD_CATEGORIES = {"delivery", "quick_commerce", "dine_out", "direct_restaurant", "alcohol"}


class Classifier:
    def __init__(self, config_path: Path | str | None = None):
        path = Path(config_path) if config_path else _DEFAULT_CONFIG
        with open(path, "r", encoding="utf-8") as fh:
            cfg = yaml.safe_load(fh) or {}
        self.platforms = cfg.get("platforms", []) or []
        self.direct_keywords = [k.lower() for k in cfg.get("direct_restaurant_keywords", []) or []]
        self.alcohol_keywords = [k.lower() for k in cfg.get("alcohol_keywords", []) or []]
        self.non_food_keywords = [k.lower() for k in cfg.get("non_food_keywords", []) or []]

    def classify(self, txn: BankTxn) -> BankTxn:
        # Account-to-account transfers are tagged at parse time.
        if txn.category == "transfer":
            return txn

        vpa = (txn.vpa or "").lower()
        name = (txn.merchant_raw or "").lower()

        for rule in self.platforms:
            if _substring(vpa, rule.get("vpa_patterns")) or _substring(
                name, rule.get("name_patterns")
            ):
                txn.platform = rule["name"]
                txn.category = rule["category"]
                # One platform reaches the bank under many names -- "SWIGGY",
                # "Swiggy Ltd", "RAZ*SWIGGY", "Swiggy Diners". Collapsing them
                # to one display name keeps the leaderboard meaningful.
                txn.merchant_display = rule.get("display", rule["name"])
                return txn

        txn.merchant_display = tidy_name(txn.merchant_raw)

        if _word(name, self.non_food_keywords):
            txn.category = "non_food"
            return txn
        if _word(name, self.alcohol_keywords):
            txn.category = "alcohol"
            return txn
        if _word(name, self.direct_keywords):
            txn.category = "direct_restaurant"
            return txn

        txn.category = "unclassified"
        return txn

    def classify_all(self, txns: Iterable[BankTxn]) -> list[BankTxn]:
        return [self.classify(t) for t in txns]


def _substring(haystack: str, needles: list[str] | None) -> bool:
    """Loose match, for VPAs and platform names where fragments are meaningful."""
    if not haystack or not needles:
        return False
    return any(n.lower() in haystack for n in needles)


def _word(haystack: str, needles: list[str] | None) -> bool:
    """Whole-word match, for the keyword heuristics.

    Substring matching misfires badly here: a bare "bar" matched BARBERCO
    STUDIO -- a barber -- and booked a haircut as a restaurant meal.
    """
    if not haystack or not needles:
        return False
    return any(
        re.search(rf"\b{re.escape(n.lower())}\b", haystack) for n in needles
    )


def tidy_name(raw: str | None) -> str:
    """Human-readable merchant name: drop gateway prefixes and legal suffixes."""
    if not raw:
        return "Unknown"
    name = _GATEWAY_PREFIX_RE.sub("", raw).strip()
    name = _LEGAL_SUFFIX_RE.sub("", name).strip(" .,-")
    name = " ".join(name.split())
    if not name:
        return raw.strip() or "Unknown"
    # Bank alerts shout; title-case anything fully uppercase so the leaderboard
    # is readable, but leave mixed-case names as the merchant wrote them.
    if name.isupper() and len(name) > 3:
        name = name.title()
    return name
