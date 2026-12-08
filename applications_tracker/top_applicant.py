"""LinkedIn "top applicant" badge detection.

Lives in its own module so scheduled_job_scanner and linkedin_top_applicant_scanner
no longer import each other.
"""
import re

TOP_APPLICANT_PATTERNS = [
    re.compile(r"top\s+applicant", re.IGNORECASE),
    re.compile(r"in\s+(?:the\s+)?top\s+\d+%", re.IGNORECASE),
    re.compile(r"stand\s+out", re.IGNORECASE),
    re.compile(r"competitive\s+applicant", re.IGNORECASE),
]


def is_top_applicant_badge(text: str) -> bool:
    """Checks if text contains LinkedIn's top applicant / stand out signals."""
    if not text:
        return False
    return any(p.search(text) for p in TOP_APPLICANT_PATTERNS)
