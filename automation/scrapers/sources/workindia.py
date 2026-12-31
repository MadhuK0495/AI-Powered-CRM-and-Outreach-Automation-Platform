"""WorkIndia scraper (BE-64): public fresher listings, read from schema.org JobPosting JSON-LD."""

import html
import json
import re
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

from automation.scrapers.base import (
    AccessDeniedError,
    BaseScraper,
    NetworkTimeoutError,
    RateLimitedError,
    ScraperException,
    SelectorNotFoundError,
)
from automation.scrapers.normalizer import (
    normalize_experience,
    normalize_location,
    normalize_salary,
)

LISTING_PATH = "/online-fresher-jobs/"
USER_AGENT = "LeadIntelligenceBot/1.0"
TIMEOUT_SECONDS = 15
MAX_ITEMS = 200  # ingest schema limit

_JSON_LD = re.compile(
    r"<script[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S
)
_CHALLENGE = re.compile(r"g-recaptcha|h-captcha|cf-challenge|challenge-platform", re.I)


def _find_postings(node: Any) -> Iterator[dict]:
    if isinstance(node, list):
        for item in node:
            yield from _find_postings(item)
    elif isinstance(node, dict):
        if node.get("@type") == "JobPosting":
            yield node
        else:
            for value in node.values():
                yield from _find_postings(value)


def _text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(re.sub(r"<[^>]+>", " ", html.unescape(value)).split())


def _first(value: Any) -> dict:
    if isinstance(value, list):
        value = value[0] if value else None
    return value if isinstance(value, dict) else {}


def _location(job: dict) -> str:
    address = _first(_first(job.get("jobLocation")).get("address"))
    parts = [_text(address.get(k)) for k in ("addressLocality", "addressRegion")]
    raw = ", ".join(dict.fromkeys(p for p in parts if p))
    if job.get("jobLocationType") == "TELECOMMUTE":
        raw = f"{raw} remote".strip()
    return normalize_location(raw) or ""


def _salary(job: dict) -> str:
    salary = _first(job.get("baseSalary"))
    value = _first(salary.get("value"))
    low = value.get("minValue", value.get("value"))
    high = value.get("maxValue")
    if low is None:
        return ""
    raw = f"{low} - {high}" if high not in (None, low) else str(low)
    currency = salary.get("currency", "INR")
    unit = str(value.get("unitText", "")).lower()
    raw = f"{'₹' if currency == 'INR' else currency + ' '}{raw}" + (f" per {unit}" if unit else "")
    result = normalize_salary(raw)
    return result["normalized"] if result else ""


def _minimum_years(text: str) -> Optional[float]:
    """Minimum years required. Handles months, which the normalizer reads as years."""
    lowered = text.lower()
    if "month" not in lowered and not re.search(r"\d\.\d", lowered):
        parsed = normalize_experience(text)
        return parsed[0] if parsed else None

    first = re.search(r"(\d+(?:\.\d+)?)\s*\+?\s*(year|yr|month)?", lowered)
    if not first:
        return None
    # In "12-18 months" the unit follows the second number.
    unit = first.group(2) or next(iter(re.findall(r"year|yr|month", lowered[first.end():])), None)
    value = float(first.group(1))
    if unit == "month":
        return value / 12
    extra = re.match(r"s?\s*(?:and\s*|,\s*)?(\d+)\s*month", lowered[first.end():])
    return value + int(extra.group(1)) / 12 if extra else value


def _experience(job: dict) -> "tuple[str, Optional[float]]":
    """Returns (text, minimum years), keeping part years so 13 months is more than 1 year."""
    req = job.get("experienceRequirements")
    if isinstance(req, dict):
        months = req.get("monthsOfExperience")
        if isinstance(months, (int, float)):
            if months == 0:
                return "Fresher", 0
            return f"{months:g} months", months / 12
        req = req.get("description")
    text = _text(req)
    return text, _minimum_years(text)


class WorkIndiaScraper(BaseScraper):
    @property
    def listing_url(self) -> str:
        if urlparse(self.base_url).path.strip("/"):
            return self.base_url
        return urljoin(self.base_url, LISTING_PATH)

    def _get(self, url: str) -> requests.Response:
        try:
            response = requests.get(
                url, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_SECONDS
            )
        except requests.Timeout as exc:
            raise NetworkTimeoutError(str(exc)) from exc
        if response.status_code == 429:
            raise RateLimitedError(url)
        if response.status_code in (401, 403):
            raise AccessDeniedError(url)
        return response

    def _check_robots(self, url: str) -> None:
        response = self._get(urljoin(url, "/robots.txt"))
        if response.status_code == 404:
            return
        if response.status_code != 200:
            raise ScraperException(f"robots.txt unavailable ({response.status_code})")
        rules = RobotFileParser()
        rules.parse(response.text.splitlines())
        if not rules.can_fetch(USER_AGENT, url):
            raise AccessDeniedError(f"robots.txt disallows {url}")

    def fetch(self, url: str) -> str:
        target = self.listing_url
        self._check_robots(target)
        self.human_delay()
        response = self._get(target)
        response.raise_for_status()
        return response.text

    def parse(self, content: str) -> List[Dict[str, Any]]:
        postings: List[dict] = []
        for block in _JSON_LD.findall(content):
            try:
                postings.extend(_find_postings(json.loads(block, strict=False)))
            except json.JSONDecodeError:
                continue

        if not postings:
            if _CHALLENGE.search(content):
                raise AccessDeniedError("Anti-bot challenge served; not bypassing")
            raise SelectorNotFoundError("No JobPosting JSON-LD found")

        records: Dict[str, Dict[str, Any]] = {}
        usable = 0
        for job in postings:
            title = _text(job.get("title"))
            company = _text(_first(job.get("hiringOrganization")).get("name"))
            link = job.get("url")
            if not (title and company and isinstance(link, str) and link):
                continue
            url = urljoin(self.base_url, link)
            usable += 1
            experience_text, min_years = _experience(job)
            if min_years is not None and min_years > 1:
                continue
            record = {
                "company_name": company,
                "title": title,
                "description": _text(job.get("description")),
                "experience_text": experience_text,
                "salary_text": _salary(job),
                "location": _location(job),
                "opportunity_type": "job",
                "source_identifier": url.split("?")[0].rstrip("/").rsplit("/", 1)[-1],
                "source_url": url,
                "published_at": _text(job.get("datePosted")),
            }
            records[url] = {k: v for k, v in record.items() if v}

        if not usable:
            raise SelectorNotFoundError("JobPosting entries lack title, company or url")
        return list(records.values())[:MAX_ITEMS]
