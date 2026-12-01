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
