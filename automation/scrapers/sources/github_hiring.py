
"""GitHub hiring repository scraper (BE-90)."""

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests

from automation.scrapers.base import (
    BaseScraper,
    AccessDeniedError,
    RateLimitedError,
    NetworkTimeoutError,
    SelectorNotFoundError,
)


class HiringTableParser(HTMLParser):
    """Extract rows and links from HTML tables."""

    def __init__(self):
        super().__init__()
        self.tables = []
        self.table = None
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.table = []

        elif tag == "tr" and self.table is not None:
            self.row = []

        elif tag in ("td", "th") and self.row is not None:
            self.cell = {"text": "", "links": []}

        elif tag == "a" and self.cell is not None:
            href = dict(attrs).get("href")
            if href:
                self.cell["links"].append(href)

        elif tag == "br" and self.cell is not None:
            self.cell["text"] += " "

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["text"] += data

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.cell["text"] = " ".join(
                self.cell["text"].split()
            )
            self.row.append(self.cell)
            self.cell = None

        elif tag == "tr" and self.row is not None:
            if self.row:
                self.table.append(self.row)
            self.row = None

        elif tag == "table" and self.table is not None:
            self.tables.append(self.table)
            self.table = None


class GitHubHiringScraper(BaseScraper):
    """Extract job listings from public GitHub repositories."""

    def fetch(self, url):
        """Fetch public GitHub HTML without authentication."""

        parsed = urlparse(url)

        if (
            parsed.scheme != "https"
            or parsed.netloc.lower() != "github.com"
        ):
            raise AccessDeniedError(
                "Only public HTTPS GitHub URLs are allowed."
            )

        try:
            with requests.Session() as session:
                session.trust_env = False

                response = session.get(
                    url,
                    headers={
                        "User-Agent": "GitHubHiringScraper/1.0",
                        "Accept": "text/html",
                    },
                    timeout=15,
                    allow_redirects=False,
                )

                if (
                    response.status_code == 429
                    or response.headers.get(
                        "X-RateLimit-Remaining"
                    ) == "0"
                    or (
                        response.status_code == 403
                        and "Retry-After" in response.headers
                    )
                ):
                    raise RateLimitedError(
                        "GitHub rate limit reached."
                    )

                if response.status_code in (401, 403, 404):
                    raise AccessDeniedError(
                        "Repository unavailable or access denied."
                    )

                if 300 <= response.status_code < 400:
                    raise AccessDeniedError(
                        "GitHub redirect was not followed."
                    )

                response.raise_for_status()
                return response.text

        except requests.exceptions.Timeout as exc:
            raise NetworkTimeoutError(
                "GitHub request timed out."
            ) from exc

    @staticmethod
    def extract_experience(text):
        """Convert experience text into minimum and maximum years."""

        text = text.lower().strip()

        if re.search(r"\b(fresher|freshers|no experience)\b", text):
            return 0, 0

        match = re.search(
            r"(\d+)\s*(?:-|–|—|to)\s*(\d+)", text
        )
        if match:
            return int(match.group(1)), int(match.group(2))

        match = re.search(r"(\d+)\s*\+", text)
        if match:
            return int(match.group(1)), None

        match = re.search(r"(\d+)", text)
        if match:
            years = int(match.group(1))
            return years, years

        return None, None

    def parse(self, content):
        """Parse hiring tables into standardized job records."""

        parser = HiringTableParser()
        parser.feed(content)

        results = []
        found_hiring_table = False

        aliases = {
            "organization_name": (
                "company", "organization", "organisation",
                "employer", "company name",
            ),
            "title": (
                "role", "title", "job title", "position",
                "job role",
            ),
            "description": (
                "description", "details", "job description",
            ),
            "location": (
                "location", "locations", "job location",
            ),
            "experience": (
                "experience", "experience required",
                "experience (years)",
            ),
            "application": (
                "apply", "application", "link",
                "apply link", "application link",
                "application/button",
            ),
        }

        for table in parser.tables:
            if not table:
                continue

            headers = [
                cell["text"].lower().strip()
                for cell in table[0]
            ]

            columns = {}

            for field, names in aliases.items():
                for index, header in enumerate(headers):
                    if header in names:
                        columns[field] = index
                        break

            if (
                "organization_name" not in columns
                or "title" not in columns
            ):
                continue

            found_hiring_table = True

            for row in table[1:]:

                def get_cell(field):
                    index = columns.get(field)
                    if index is not None and index < len(row):
                        return row[index]
                    return {"text": "", "links": []}

                organization = get_cell("organization_name")["text"]
                title = get_cell("title")["text"]

                if not organization or not title:
                    continue

                description = get_cell("description")["text"]
                location = get_cell("location")["text"]
                experience = get_cell("experience")["text"]

                experience_min, experience_max = (
                    self.extract_experience(experience)
                )

                links = (
                    get_cell("application")["links"]
                    or get_cell("title")["links"]
                )

                source_url = self.base_url

                if links:
                    candidate = urljoin(self.base_url, links[0])
                    if urlparse(candidate).scheme in ("http", "https"):
                        source_url = candidate

                results.append({
                    "organization_name": organization,
                    "title": title,
                    "description": description,
                    "experience_min": experience_min,
                    "experience_max": experience_max,
                    "location": location,
                    "source_url": source_url,
                    "source_name": "github_hiring",
                })

        if not found_hiring_table:
            raise SelectorNotFoundError(
                "No supported GitHub hiring table found."
            )

        return results
