import json

import pytest

from automation.scrapers import registry
from automation.scrapers.base import AccessDeniedError, SelectorNotFoundError
from automation.scrapers.sources.workindia import WorkIndiaScraper, _experience


def scraper():
    return WorkIndiaScraper("workindia", "https://www.workindia.in")


def page(*jobs):
    return f'<script type="application/ld+json">{json.dumps({"@graph": list(jobs)})}</script>'


def job(**extra):
    return {
        "@type": "JobPosting",
        "title": "Data Entry Operator",
        "url": "/jobs/abc-123/",
        "hiringOrganization": {"name": "Acme"},
        "jobLocation": {"address": {"addressLocality": "pune"}},
        "baseSalary": {"currency": "INR", "value": {"minValue": 12000, "maxValue": 15000, "unitText": "MONTH"}},
        "experienceRequirements": {"monthsOfExperience": 6},
        **extra,
    }


def test_registered():
    assert registry._SCRAPER_CLASS_MAP["workindia"] is WorkIndiaScraper


def test_parse_matches_ingest_schema():
    [record] = scraper().parse(page(job()))
    assert {"company_name", "title", "source_identifier", "source_url"} <= record.keys()
    assert record["source_identifier"] == "abc-123"
    assert record["source_url"] == "https://www.workindia.in/jobs/abc-123/"
    assert record["location"] == "Pune"
    assert record["salary_text"] == "₹12000 - 15000 per month"
    assert record["experience_text"] == "6 months"
    assert all(isinstance(v, str) for v in record.values())

@pytest.mark.parametrize(
    "experience_text, expected_years",
    [
        ("6 months", 0),
        ("18 months", 1),
        ("24 months", 2),
        ("1 year", 1),
        ("2 years", 2),
    ],
)
def test_experience_text_months_and_years(experience_text, expected_years):
    result = _experience(job(experienceRequirements=experience_text))

    assert result == (experience_text, expected_years)

def test_skips_senior_and_duplicates():
    senior = job(url="/jobs/x/", experienceRequirements="3 - 5 years")
    assert len(scraper().parse(page(job(), job(), senior))) == 1


def test_captcha_is_not_bypassed():
    with pytest.raises(AccessDeniedError):
        scraper().parse('<div class="g-recaptcha"></div>')


def test_missing_data_raises():
    with pytest.raises(SelectorNotFoundError):
        scraper().parse("<html></html>")
