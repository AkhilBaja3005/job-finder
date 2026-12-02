"""Pay and sponsorship parsed from job descriptions."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import job_terms  # noqa: E402


@pytest.mark.parametrize("text,want", [
    ("Salary: £45,000 - £55,000 per annum", "£45,000-£55,000 a year"),
    ("Competitive salary of £50k a year", "£50,000 a year"),
    ("£45k-£55k", "£45,000-£55,000"),
    ("$120K–150K base", "$120,000-$150,000"),
    ("We pay up to £30 per hour", "£30 an hour"),
    ("Pay: £2,500 per month", "£2,500 a month"),
    ("Founded in 1999 with 2000 staff", ""),
    ("Raised £5 million in 2020", ""),
    ("", ""),
    (None, ""),
])
def test_parse_salary(text, want):
    assert job_terms.parse_salary(text) == want


@pytest.mark.parametrize("text,want", [
    ("We cannot offer visa sponsorship.", "No sponsorship"),
    ("Unfortunately we are unable to sponsor visas", "No sponsorship"),
    ("Candidates must have the right to work in the UK", "No sponsorship"),
    ("Applicants must be eligible to work without sponsorship", "No sponsorship"),
    ("Visa sponsorship is available", "Sponsorship offered"),
    ("We are a licensed sponsor", "Sponsorship offered"),
    ("We can offer Skilled Worker visa sponsorship", "Sponsorship offered"),
    ("Great team, great snacks", ""),
    ("", ""),
])
def test_parse_sponsorship(text, want):
    assert job_terms.parse_sponsorship(text) == want


def test_enrich_keeps_existing_salary():
    job = {"salary": "£60k", "description": "Pay £30,000 a year. Visa sponsorship is available."}
    job_terms.enrich_job(job)
    assert job["salary"] == "£60k" and job["sponsorship"] == "Sponsorship offered"
    j2 = job_terms.enrich_job({"description": "Salary £30,000 a year"})
    assert j2["salary"] == "£30,000 a year" and j2["sponsorship"] == ""


def test_perks_are_not_pay():
    assert job_terms.parse_salary("📚 Learning budget of €1,200 a year for books") == ""
    assert job_terms.parse_salary("£1,000 learning budget each year. Salary £42,500 - £55,000") == "£42,500-£55,000"


@pytest.mark.parametrize("text,lo,hi,cur", [
    ("£35,000-£40,000 a year", 35000, 40000, "GBP"),
    ("£35,000 to £40,000 per annum", 35000, 40000, "GBP"),
    ("£350 a day", 91000, 91000, "GBP"),
    ("£350-£400 a day", 91000, 104000, "GBP"),
    ("£45k", 45000, 45000, "GBP"),
    ("£45k - £55k per annum", 45000, 55000, "GBP"),
    ("£35-40k", 35000, 40000, "GBP"),
    ("$120K–150K", 120000, 150000, "USD"),
    ("£20 an hour", 39000, 39000, "GBP"),
    ("£25/hr", 48750, 48750, "GBP"),
    ("£3,500 a month", 42000, 42000, "GBP"),
    ("£500 a week", 26000, 26000, "GBP"),
    ("€50,000", 50000, 50000, "EUR"),
    ("£50,000 a year", 50000, 50000, "GBP"),
])
def test_pay_yearly_converts_to_a_comparable_year(text, lo, hi, cur):
    assert job_terms.pay_yearly(text) == {"lo": lo, "hi": hi, "currency": cur}


@pytest.mark.parametrize("text", ["", None, "competitive", "Competitive salary", "negotiable", "DOE", "£12", "£40,000 or $50,000",
                                  "Founded in 1999", "TBC", "Unpaid", "5 years experience"])
def test_pay_yearly_is_empty_when_pay_is_unknown_or_ambiguous(text):
    assert job_terms.pay_yearly(text) == {}


def test_pay_tag_below_within_above_and_unknown():
    tag = lambda s, a=35000, b=45000, c="GBP": job_terms.pay_tag(s, a, b, c)  # noqa: E731
    assert tag("£25,000-£30,000 a year") == "Below"
    assert tag("£30,000-£40,000 a year") == "Within"      # overlaps the wanted range
    assert tag("£40,000 a year") == "Within"
    assert tag("£50,000-£60,000 a year") == "Above"
    assert tag("£200 a day") == "Above"
    assert tag("competitive") == ""
    assert tag("") == ""
    assert tag("$90,000 a year") == ""                     # other currency: not compared
    assert tag("$90,000 a year", c="USD") == "Above"
    assert job_terms.pay_tag("£10,000 a year") == ""        # no range set
    assert job_terms.pay_tag("£10,000 a year", 20000, None) == "Below"
    assert job_terms.pay_tag("£90,000 a year", None, 80000) == "Above"
    assert job_terms.pay_tag("£90,000 a year", "", "abc") == ""
