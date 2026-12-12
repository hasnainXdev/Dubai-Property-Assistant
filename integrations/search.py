"""Web search providers used by the property search tool.

Three providers are supported.  All of them are implemented with ``httpx``
only, so no extra runtime dependency is required.

``tavily``
    Purpose built agentic search API.  Best structured results.  Needs
    ``SEARCH_TAVILY_API_KEY``.
``brave``
    Brave Search API.  Needs ``SEARCH_BRAVE_API_KEY``.
``duckduckgo``
    Keyless HTML endpoint.  Used as the fallback when no API key is present.
    It is rate limited, so it is only used when nothing else is configured.

The active provider is resolved by :class:`~config.SearchSettings`.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
from abc import ABC, abstractmethod
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from pydantic import BaseModel, ConfigDict

logger = logging.getLogger(__name__)


class SearchHit(BaseModel):
    """A raw result returned by a search provider."""

    model_config = ConfigDict(extra="forbid")

    title: str
    url: str
    source: str = ""
    snippet: str = ""
    content: str = ""

    @property
    def haystack(self) -> str:
        return " ".join(part for part in (self.title, self.snippet, self.content) if part)


class SearchProviderError(RuntimeError):
    """Raised when a provider cannot be reached or returns an unusable payload."""


class SearchProvider(ABC):
    """Common interface for every search backend."""

    name: str = "unknown"

    def __init__(self, timeout: float = 25.0, max_retries: int = 2, backoff: float = 1.5) -> None:
        self._timeout = timeout
        self._max_retries = max_retries
        self._backoff = backoff

    @abstractmethod
    async def search(self, query: str, max_results: int) -> list[SearchHit]:
        """Return up to ``max_results`` hits for ``query``."""

    async def _request_with_retry(
        self, client: httpx.AsyncClient, method: str, url: str, **kwargs: object
    ) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                response = await client.request(method, url, **kwargs)  # type: ignore[arg-type]
            except httpx.HTTPError as exc:
                last_error = exc
            else:
                if response.status_code in (429, 500, 502, 503, 504):
                    last_error = SearchProviderError(
                        f"{self.name} returned HTTP {response.status_code}"
                    )
                else:
                    return response
            if attempt < self._max_retries:
                await asyncio.sleep(self._backoff * (attempt + 1))
        raise SearchProviderError(f"{self.name} request failed: {last_error}") from last_error


class TavilyProvider(SearchProvider):
    """Tavily search API."""

    name = "tavily"
    ENDPOINT = "https://api.tavily.com/search"

    def __init__(self, api_key: str, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._api_key = api_key

    async def search(self, query: str, max_results: int) -> list[SearchHit]:
        payload = {
            "api_key": self._api_key,
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
            "include_raw_content": True,
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await self._request_with_retry(
                client, "POST", self.ENDPOINT, json=payload
            )
        if response.status_code != 200:
            raise SearchProviderError(f"tavily returned HTTP {response.status_code}")
        data = response.json()
        hits: list[SearchHit] = []
        for item in data.get("results", []) or []:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            hits.append(
                SearchHit(
                    title=str(item.get("title") or url).strip(),
                    url=url,
                    source=_domain_of(url),
                    snippet=str(item.get("content") or "").strip(),
                    content=str(item.get("raw_content") or "").strip(),
                )
            )
        return hits


class BraveProvider(SearchProvider):
    """Brave Search API."""

    name = "brave"
    ENDPOINT = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key: str, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._api_key = api_key

    async def search(self, query: str, max_results: int) -> list[SearchHit]:
        params = {"q": query, "count": min(max_results, 20)}
        headers = {
            "Accept": "application/json",
            "X-Subscription-Token": self._api_key,
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await self._request_with_retry(
                client, "GET", self.ENDPOINT, params=params, headers=headers
            )
        if response.status_code != 200:
            raise SearchProviderError(f"brave returned HTTP {response.status_code}")
        data = response.json()
        web = (data.get("web") or {}).get("results") or []
        hits: list[SearchHit] = []
        for item in web:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            hits.append(
                SearchHit(
                    title=str(item.get("title") or url).strip(),
                    url=url,
                    source=_domain_of(url),
                    snippet=str(item.get("description") or "").strip(),
                    content=str(item.get("extra_snippets") and " ".join(item["extra_snippets"]) or ""),
                )
            )
        return hits


class _DuckDuckGoParser(HTMLParser):
    """Extracts organic results from the DuckDuckGo HTML endpoint."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hits: list[SearchHit] = []
        self._current: SearchHit | None = None
        self._capture: str | None = None
        self._buffer: list[str] = []
        self._snippet_url: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key: (value or "") for key, value in attrs}
        classes = attributes.get("class", "")
        if tag == "a" and "result__a" in classes:
            href = attributes.get("href", "")
            url = _unwrap_ddg_url(href)
            if url:
                self._current = SearchHit(title="", url=url, source=_domain_of(url))
                self._capture = "title"
                self._buffer = []
        elif tag == "a" and "result__snippet" in classes:
            self._capture = "snippet"
            self._buffer = []
        elif tag in ("h2", "h3") and "result__title" in classes:
            self._capture = "title"
            self._buffer = []

    def handle_endtag(self, tag: str) -> None:
        if self._capture == "title" and tag == "a":
            if self._current is not None:
                self._current.title = " ".join("".join(self._buffer).split())
            self._capture = None
            self._buffer = []
        elif self._capture == "snippet" and tag == "a":
            if self._current is not None:
                self._current.snippet = " ".join("".join(self._buffer).split())
                self.hits.append(self._current)
                self._current = None
            self._capture = None
            self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buffer.append(data)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        return

    def error(self, message: str) -> None:  # pragma: no cover - py<3.10 compat
        return


def _unwrap_ddg_url(href: str) -> str:
    """DuckDuckGo wraps results in a redirect; recover the real target."""
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return unquote(target[0])
    return href


class DuckDuckGoProvider(SearchProvider):
    """Keyless DuckDuckGo HTML search."""

    name = "duckduckgo"
    ENDPOINTS = ("https://html.duckduckgo.com/html/", "https://lite.duckduckgo.com/lite/")

    async def search(self, query: str, max_results: int) -> list[SearchHit]:
        last_error: Exception | None = None
        for endpoint in self.ENDPOINTS:
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await self._request_with_retry(
                        client,
                        "POST",
                        endpoint,
                        data={"q": query, "kl": "ae-en"},
                        headers={
                            "User-Agent": (
                                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
                            ),
                            "Accept": "text/html",
                        },
                    )
            except SearchProviderError as exc:
                last_error = exc
                continue
            if response.status_code != 200:
                last_error = SearchProviderError(
                    f"{endpoint} returned HTTP {response.status_code}"
                )
                continue
            parser = _DuckDuckGoParser()
            parser.feed(response.text)
            hits = [hit for hit in parser.hits if hit.title and hit.url]
            if hits:
                return hits[:max_results]
            last_error = SearchProviderError(f"{endpoint} returned no parsable results")
        raise SearchProviderError(f"duckduckgo search failed: {last_error}")


def _domain_of(url: str) -> str:
    try:
        netloc = urlparse(url).netloc.lower()
    except ValueError:  # pragma: no cover
        return ""
    return netloc.removeprefix("www.")


def build_provider(settings) -> SearchProvider:  # noqa: ANN001 - avoid circular import
    """Instantiate the provider selected by configuration."""
    name = settings.configured_provider
    common = {
        "timeout": settings.timeout,
        "max_retries": settings.max_retries,
        "backoff": settings.backoff_seconds,
    }
    if name == "tavily":
        return TavilyProvider(settings.tavily_api_key, **common)
    if name == "brave":
        return BraveProvider(settings.brave_api_key, **common)
    return DuckDuckGoProvider(**common)


_PROVIDER_RE = re.compile(r"^https?://", re.IGNORECASE)
