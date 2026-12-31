
"""Offline unit tests for GitHub hiring scraper (BE-90)."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from automation.scrapers.base import (
    BaseScraper,
    RateLimitedError,
    AccessDeniedError,
    NetworkTimeoutError,
    SelectorNotFoundError,
)
from automation.scrapers.registry import (
    is_source_approved,
    get_scraper_class,
)
from automation.scrapers.sources.github_hiring import (
    GitHubHiringScraper,
)


@pytest.fixture
def scraper():
    return GitHubHiringScraper(
        source_id="github_hiring",
        base_url="https://github.com/example/hiring",
    )


@pytest.fixture
def sample_html():
    fixture_path = (
        Path(__file__).parent
        / "fixtures"
        / "github_hiring_sample.html"
    )
    return fixture_path.read_text(encoding="utf-8")


def test_scraper_inheritance(scraper):
    assert isinstance(scraper, BaseScraper)


def test_parse_job_count(scraper, sample_html):
    results = scraper.parse(sample_html)
    assert len(results) == 3


def test_extract_job_fields(scraper, sample_html):
    results = scraper.parse(sample_html)

    assert results[0] == {
        "organization_name": "Tech Solutions",
        "title": "Software Developer",
        "description": (
            "Develop and maintain software applications."
        ),
        "experience_min": 0,
        "experience_max": 2,
        "location": "Bengaluru",
        "source_url": "https://example.com/jobs/1",
        "source_name": "github_hiring",
    }


def test_fresher_experience(scraper, sample_html):
    results = scraper.parse(sample_html)

    assert results[1]["experience_min"] == 0
    assert results[1]["experience_max"] == 0


def test_experienced_job(scraper, sample_html):
    results = scraper.parse(sample_html)

    assert results[2]["experience_min"] == 2
    assert results[2]["experience_max"] == 4
    assert results[2]["location"] == "Remote"


def test_source_name(scraper, sample_html):
    results = scraper.parse(sample_html)

    assert all(
        job["source_name"] == "github_hiring"
        for job in results
    )


def test_registry_approval():
    assert is_source_approved("github_hiring")


def test_registry_class():
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value

    cursor.fetchall.return_value = [
        (
            "github_hiring",
            "GitHub Hiring",
            "https://github.com/example/hiring",
            True,
            "healthy",
        )
    ]

    assert get_scraper_class(
        "github_hiring", conn=conn
    ) is GitHubHiringScraper


def test_invalid_html(scraper):
    with pytest.raises(SelectorNotFoundError):
        scraper.parse("<html><body>No jobs</body></html>")


def test_fetch_success(scraper, sample_html):
    with patch("requests.Session.get") as mock_get:
        response = MagicMock()
        response.status_code = 200
        response.headers = {}
        response.text = sample_html
        mock_get.return_value = response

        assert scraper.fetch(scraper.base_url) == sample_html
        assert mock_get.call_count == 1


def test_rate_limit_error(scraper):
    with patch("requests.Session.get") as mock_get:
        response = MagicMock()
        response.status_code = 429
        response.headers = {}
        mock_get.return_value = response

        with pytest.raises(RateLimitedError):
            scraper.fetch(scraper.base_url)


def test_access_denied(scraper):
    with patch("requests.Session.get") as mock_get:
        response = MagicMock()
        response.status_code = 403
        response.headers = {}
        mock_get.return_value = response

        with pytest.raises(AccessDeniedError):
            scraper.fetch(scraper.base_url)


def test_network_timeout(scraper):
    with patch("requests.Session.get") as mock_get:
        mock_get.side_effect = requests.exceptions.Timeout

        with pytest.raises(NetworkTimeoutError):
            scraper.fetch(scraper.base_url)


def test_non_github_url(scraper):
    with patch("requests.Session.get") as mock_get:
        with pytest.raises(AccessDeniedError):
            scraper.fetch("https://example.com/jobs")

        mock_get.assert_not_called()


def test_offline_run(scraper, sample_html):
    with patch.object(scraper, "human_delay"):
        with patch.object(
            scraper, "fetch", return_value=sample_html
        ):
            results = scraper.run()

    assert len(results) == 3


def test_rate_limit_halts_scraper(scraper):
    with patch.object(scraper, "human_delay"):
        with patch.object(
            scraper, "fetch", side_effect=RateLimitedError
        ) as mock_fetch:
            assert scraper.run() == []
            assert scraper.is_rate_limited is True
            assert scraper.run() == []
            assert mock_fetch.call_count == 1
