"""A hung smoke test must not hold a release for hours (Mac x86_64 hung once)."""
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "build_desktop_apps.yml"


def test_every_smoke_test_step_has_a_timeout():
    data = yaml.safe_load(WF.read_text(encoding="utf-8"))
    smoke = [(job, step) for job, spec in data["jobs"].items() for step in spec.get("steps", [])
             if "Smoke test" in str(step.get("name", ""))]
    assert len(smoke) >= 2
    for job, step in smoke:
        assert 0 < step.get("timeout-minutes", 0) <= 15, f"{job}: smoke test has no sensible timeout"
