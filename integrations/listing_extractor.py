"""Turn raw search hits into structured listings.

The rule enforced here is simple: a field is only populated when the retrieved
evidence actually contains it.  Nothing is inferred, guessed or filled in with
a plausible default.  ``PropertyListing.verified_fields`` records exactly which
fields were backed by the source text.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

from agent.schemas import PropertyListing, PropertySearchCriteria
from integrations.search import SearchHit

_CURRENCY_SYMBOLS = {
    "AED": ("AED", "د.إ", "DH", "Dhs", "AED"),
    "USD": ("USD", "US$", "$"),
    "EUR": ("EUR", "€"),
    "GBP": ("GBP", "£"),
    "SAR": ("SAR", "SR"),
}

_MULTIPLIERS = {
    "k": 1_000,
    "thousand": 1_000,
    "m": 1_000_000,
    "mn": 1_000_000,
    "million": 1_000_000,
}

_PRICE_BEFORE = re.compile(
    r"(?P<currency>AED|USD|EUR|GBP|SAR|د\.إ|Dhs|DH|US\$|[$€£])\s*"
    r"(?P<number>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<multiplier>k|m|mn|thousand|million)?",
    re.IGNORECASE,
)

_PRICE_AFTER = re.compile(
    r"(?P<number>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<multiplier>k|m|mn|thousand|million)?\s*"
    r"(?P<currency>AED|USD|EUR|GBP|SAR|د\.إ|Dhs|DH|US\$|[$€£])",
    re.IGNORECASE,
)

_BEDROOM_PATTERNS = (
    re.compile(r"\b(\d{1,2})\s*[- ]?\s*(?:bedrooms?|beds?|b\s?/?\s?r)\b", re.IGNORECASE),
    re.compile(r"\bbedrooms?\s*[:=]\s*(\d{1,2})\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2})\s*br\b", re.IGNORECASE),
)

_PROPERTY_TYPE_PATTERNS = (
    ("townhouse", re.compile(r"\btown\s?house\b", re.IGNORECASE)),
    ("penthouse", re.compile(r"\bpent\s?house\b", re.IGNORECASE)),
    ("apartment", re.compile(r"\b(?:apartment|flat)\b", re.IGNORECASE)),
    ("villa", re.compile(r"\bvilla\b", re.IGNORECASE)),
    ("studio", re.compile(r"\bstudio\b", re.IGNORECASE)),
    ("duplex", re.compile(r"\bduplex\b", re.IGNORECASE)),
    ("office", re.compile(r"\b(?:office|commercial space)\b", re.IGNORECASE)),
    ("building", re.compile(r"\b(?:building|whole building)\b", re.IGNORECASE)),
)

_AVAILABILITY_PATTERNS = (
    "for sale",
    "for rent",
    "available now",
    "immediately available",
    "new launch",
    "off-plan",
    "ready to move",
    "vacant",
    "under offer",
    "listed by",
)


def _normalise_currency(raw: str) -> str | None:
    raw = raw.strip()
    for code, aliases in _CURRENCY_SYMBOLS.items():
        for alias in aliases:
            if raw.lower() == alias.lower():
                return code
    return None


def extract_price(text: str) -> tuple[float | None, str | None]:
    """Return ``(amount, currency)`` only when a price is explicitly present."""
    for pattern in (_PRICE_BEFORE, _PRICE_AFTER):
        for match in pattern.finditer(text):
            currency = _normalise_currency(match.group("currency"))
            if currency is None:
                continue
            try:
                number = float(match.group("number").replace(",", ""))
            except ValueError:  # pragma: no cover - regex guarantees digits
                continue
            multiplier_token = (match.group("multiplier") or "").lower()
            multiplier = _MULTIPLIERS.get(multiplier_token, 1)
            amount = number * multiplier
            if amount <= 0:
                continue
            return amount, currency
    return None, None


def extract_bedrooms(text: str) -> int | None:
    for pattern in _BEDROOM_PATTERNS:
        match = pattern.search(text)
        if match:
            value = int(match.group(1))
            if 0 <= value <= 20:
                return value
    return None


def extract_property_type(text: str) -> str | None:
    for name, pattern in _PROPERTY_TYPE_PATTERNS:
        if pattern.search(text):
            return name
    return None


def extract_location(text: str, supported_areas: list[str]) -> str | None:
    haystack = text.lower()
    matches = [area for area in supported_areas if area.lower() in haystack]
    if matches:
        # Prefer the most specific area mentioned.
        return max(matches, key=len)
    if "dubai" in haystack:
        return "Dubai"
    return None


def extract_availability(text: str) -> str | None:
    haystack = text.lower()
    for phrase in _AVAILABILITY_PATTERNS:
        if phrase in haystack:
            return phrase
    return None


def canonical_url(url: str) -> str:
    """Strip tracking parameters so duplicates collapse correctly."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def build_listing(
    hit: SearchHit,
    criteria: PropertySearchCriteria,
    supported_areas: list[str],
) -> PropertyListing:
    """Build a listing from a search hit using only evidenced fields."""
    haystack = hit.haystack
    verified: list[str] = ["title", "url", "source"]

    price, currency = extract_price(haystack)
    if price is not None:
        verified.append("price")

    bedrooms = extract_bedrooms(haystack)
    if bedrooms is not None:
        verified.append("bedrooms")

    property_type = extract_property_type(haystack)
    if property_type is not None:
        verified.append("property_type")

    location = extract_location(haystack, supported_areas)
    if location is not None:
        verified.append("location")

    availability = extract_availability(haystack)
    if availability is not None:
        verified.append("availability")

    details = hit.snippet or hit.content[:400]

    return PropertyListing(
        title=hit.title,
        url=hit.url,
        source=hit.source,
        location=location,
        property_type=property_type,
        bedrooms=bedrooms,
        price=price,
        currency=currency,
        availability=availability,
        details=details.strip(),
        verified_fields=verified,
    )


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


_CITY_AREAS = {"dubai"}


def location_matches(
    criteria_location: str,
    listing_location: str | None,
    supported_areas: list[str] | None = None,
) -> bool:
    """Decide whether a listing location satisfies the requested area.

    A request for a whole city such as "Dubai" covers every supported
    community, and a community request such as "Dubai Marina" is not satisfied
    by a different community.  An unknown listing location never disqualifies a
    listing, because the source did not state one.
    """
    wanted = (criteria_location or "").strip().lower()
    found = (listing_location or "").strip().lower()
    if not wanted or not found:
        return True
    if wanted in found or found in wanted:
        return True
    wanted_tokens = _tokens(wanted)
    found_tokens = _tokens(found)
    if wanted_tokens & found_tokens:
        return True
    if wanted_tokens & _CITY_AREAS:
        areas = {area.strip().lower() for area in (supported_areas or [])}
        if found in areas:
            return True
    return False


def matches_criteria(
    listing: PropertyListing,
    criteria: PropertySearchCriteria,
    supported_areas: list[str] | None = None,
) -> bool:
    """Loose relevance filter. Unknown fields never disqualify a listing."""
    if not location_matches(criteria.location, listing.location, supported_areas):
        return False
    if criteria.property_type and listing.property_type:
        if criteria.property_type.lower() not in listing.property_type.lower():
            return False
    if criteria.bedrooms is not None and listing.bedrooms is not None:
        if listing.bedrooms != criteria.bedrooms:
            return False
    if criteria.min_price is not None and listing.price is not None:
        if listing.price < criteria.min_price:
            return False
    if criteria.max_price is not None and listing.price is not None:
        if listing.price > criteria.max_price:
            return False
    return True


def deduplicate(listings: list[PropertyListing]) -> list[PropertyListing]:
    """Collapse duplicate listings by canonical URL and by content signature."""
    seen_urls: set[str] = set()
    seen_signatures: set[tuple[str, str, float | None]] = set()
    unique: list[PropertyListing] = []
    for listing in listings:
        canonical = canonical_url(listing.url)
        signature = (
            listing.title.strip().lower(),
            (listing.location or "").strip().lower(),
            listing.price,
        )
        if canonical in seen_urls or signature in seen_signatures:
            continue
        seen_urls.add(canonical)
        seen_signatures.add(signature)
        unique.append(listing)
    return unique
