"""Property search tool.

The tool performs a real web search through the configured provider and turns
the retrieved pages into structured listings.  Fields that are not present in
the source text stay empty and are reported as unverified, so the model cannot
present an invented price or bedroom count as fact.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from langchain_core.tools import BaseTool, tool

from agent.schemas import PropertySearchCriteria, SearchPurpose
from config import Settings
from integrations.listing_extractor import (
    build_listing,
    deduplicate,
    matches_criteria,
)
from integrations.search import SearchProvider, SearchProviderError, build_provider

logger = logging.getLogger(__name__)

_LISTING_FIELDS = (
    "title",
    "location",
    "property_type",
    "bedrooms",
    "price",
    "currency",
    "availability",
)


def build_query(criteria: PropertySearchCriteria) -> str:
    """Turn the criteria into a search query."""
    parts: list[str] = []
    purpose = criteria.purpose.value
    if purpose in (SearchPurpose.SALE.value, SearchPurpose.RENT.value):
        parts.append("for " + purpose)
    if criteria.property_type.strip():
        parts.append(criteria.property_type.strip())
    if criteria.bedrooms is not None:
        if criteria.bedrooms == 0:
            parts.append("studio")
        else:
            parts.append(f"{criteria.bedrooms} bedroom")
    if criteria.location.strip():
        parts.append(criteria.location.strip())
    parts.append("property")
    if criteria.additional_requirements.strip():
        parts.append(criteria.additional_requirements.strip())
    return " ".join(part for part in parts if part).strip()


class PropertySearchTool:
    """Callable wrapper so the tool can be constructed per request."""

    def __init__(
        self,
        settings: Settings,
        provider: SearchProvider | None = None,
        progress: Any = None,
        store: Any = None,
        customer_id: str = "",
    ) -> None:
        self._settings = settings
        self._provider = provider or build_provider(settings.search)
        self._progress = progress
        self._store = store
        self._customer_id = customer_id

    async def run(
        self,
        location: str = "",
        property_type: str = "",
        bedrooms: int | None = None,
        min_price: float | None = None,
        max_price: float | None = None,
        currency: str = "",
        purpose: str = "",
        additional_requirements: str = "",
    ) -> str:
        search_settings = self._settings.search
        try:
            criteria = PropertySearchCriteria(
                location=location or "",
                property_type=property_type or "",
                bedrooms=bedrooms,
                min_price=min_price,
                max_price=max_price,
                currency=currency or search_settings.default_currency,
                purpose=_parse_purpose(purpose),
                additional_requirements=additional_requirements or "",
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the model as a tool error
            return json.dumps({"error": f"Invalid search criteria: {exc}"})

        if not criteria.is_actionable:
            return json.dumps(
                {
                    "error": "No usable search criteria were provided.",
                    "needed": ["location", "property_type", "bedrooms or price range"],
                }
            )

        query = build_query(criteria)
        if self._progress is not None:
            await self._progress.report("🔍 Searching Dubai property listings...")

        try:
            hits = await self._provider.search(query, search_settings.max_results)
        except SearchProviderError as exc:
            logger.warning("Property search failed: %s", exc)
            return json.dumps(
                {
                    "error": "The property search could not be completed.",
                    "detail": str(exc),
                    "found_count": 0,
                    "listings": [],
                }
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected property search failure")
            return json.dumps(
                {
                    "error": "The property search could not be completed.",
                    "detail": str(exc),
                    "found_count": 0,
                    "listings": [],
                }
            )

        listings = [
            build_listing(hit, criteria, search_settings.supported_areas) for hit in hits
        ]
        listings = deduplicate(listings)
        listings = [listing for listing in listings if matches_criteria(
            listing, criteria, search_settings.supported_areas
        )]
        listings = listings[: search_settings.max_results]

        payload: dict[str, Any] = {
            "query": query,
            "provider": self._provider.name,
            "raw_result_count": len(hits),
            "found_count": len(listings),
            "listings": [self._serialise(listing) for listing in listings],
            "notes": [
                "Only the fields listed in verified_fields were present in the source page.",
                "Availability is only stated when the source page states it.",
                "Listing details change, so confirm price and availability with the agent before the customer acts on them.",
            ],
        }
        if not listings:
            payload["notes"].append(
                "No listing matched the criteria. Suggest widening the area, the budget or the property type."
            )

        self._remember(listings, query)
        return json.dumps(payload, ensure_ascii=False)

    def _remember(self, listings: list[Any], query: str) -> None:
        """Store the results so a later turn can refer to them by position."""
        if self._store is None or not self._customer_id:
            return
        try:
            self._store.set_context(
                self._customer_id,
                "last_search",
                {
                    "query": query,
                    "listings": [
                        {
                            "title": listing.title,
                            "url": listing.url,
                            "location": listing.location,
                            "price": listing.price,
                            "currency": listing.currency,
                            "bedrooms": listing.bedrooms,
                            "source": listing.source,
                        }
                        for listing in listings
                    ],
                },
            )
        except Exception:  # noqa: BLE001 - remembering must never break a search
            logger.debug("Could not persist search context", exc_info=True)

    @staticmethod
    def _serialise(listing) -> dict[str, Any]:
        data = listing.model_dump()
        data["unverified_fields"] = [
            field for field in _LISTING_FIELDS if field not in listing.verified_fields
        ]
        return data


def _parse_purpose(value: str) -> SearchPurpose:
    normalised = (value or "").strip().lower()
    if normalised in ("sale", "buy", "buying", "for sale", "purchase"):
        return SearchPurpose.SALE
    if normalised in ("rent", "rental", "leasing", "for rent", "lease"):
        return SearchPurpose.RENT
    return SearchPurpose.UNKNOWN


def build_property_search_tool(
    settings: Settings,
    provider: SearchProvider | None = None,
    progress: Any = None,
    store: Any = None,
    customer_id: str = "",
) -> BaseTool:
    """Create the LangChain tool for the model."""
    wrapper = PropertySearchTool(
        settings, provider=provider, progress=progress, store=store, customer_id=customer_id
    )

    @tool
    async def search_properties(
        location: str = "",
        property_type: str = "",
        bedrooms: int | None = None,
        min_price: float | None = None,
        max_price: float | None = None,
        currency: str = "",
        purpose: str = "",
        additional_requirements: str = "",
    ) -> str:
        """Search the public web for real property listings.

        Use this whenever a customer asks for properties, apartments, villas or
        listings to buy or rent. Only report fields that the search result
        actually contains.

        Args:
            location: Area or community, for example "Dubai Marina".
            property_type: apartment, villa, townhouse, studio, penthouse...
            bedrooms: Number of bedrooms, 0 for a studio, omit if unknown.
            min_price: Lowest acceptable price.
            max_price: Highest acceptable price.
            currency: 3 letter currency code, AED by default.
            purpose: "sale" or "rent".
            additional_requirements: Anything else the customer asked for.
        """
        return await wrapper.run(
            location=location,
            property_type=property_type,
            bedrooms=bedrooms,
            min_price=min_price,
            max_price=max_price,
            currency=currency,
            purpose=purpose,
            additional_requirements=additional_requirements,
        )

    return search_properties
