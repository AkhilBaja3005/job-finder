"""CI runs Python 3.11; developers often run 3.12+. Source that only parses on 3.12+ passes locally and fails in CI.

The usual culprit is an f-string that reuses its own quote character inside a replacement field,
for example f"{quote(x, safe="@")}". This test finds that pattern in every tracked Python file.
"""
import io
import subprocess
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def tracked_python_files():
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    return [ROOT / p for p in out.stdout.split() if (ROOT / p).is_file()]


def nested_same_quote_fstrings(source: str):
    """Line numbers where an f-string contains a string using the same quote as the f-string itself (3.12+ only syntax)."""
    hits, stack = [], []          # stack of the quote characters of the f-strings we are inside
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        name = tokenize.tok_name.get(tok.type, "")
        if name == "FSTRING_START":
            body = tok.string.lstrip("rRbBfFuU")
            quote = body[:3] if body[:3] in ('"""', "'''") else body[:1]       # the delimiter: """ or ' or "
            if stack and stack[-1] == quote:
                hits.append(tok.start[0])
            stack.append(quote)
        elif name == "FSTRING_END":
            if stack:
                stack.pop()
        elif tok.type == tokenize.STRING and stack:
            inner = tok.string.lstrip("rRbBuU")
            inner_quote = inner[:3] if inner[:3] in ('"""', "'''") else inner[:1]
            if inner_quote == stack[-1]:
                hits.append(tok.start[0])
    return hits


@pytest.mark.skipif(sys.version_info < (3, 12), reason="before 3.12 the parser already rejects this")
def test_no_fstring_reuses_its_own_quote_inside():
    bad = {}
    for path in tracked_python_files():
        try:
            lines = nested_same_quote_fstrings(path.read_text(encoding="utf-8"))
        except (tokenize.TokenError, SyntaxError, UnicodeDecodeError):
            continue
        if lines:
            bad[str(path.relative_to(ROOT))] = lines
    assert not bad, f"f-string reuses its own quote (SyntaxError on Python 3.11): {bad}"


@pytest.mark.skipif(sys.version_info < (3, 12), reason="needs the 3.12 tokenizer")
def test_the_detector_finds_the_bad_pattern_and_ignores_good_code():
    bad = 'x = f"a{quote(t, safe="@")}b"\n'
    good = 'x = f"a{quote(t, safe=\'@\')}b"\ny = "plain"\nz = f"{a}" + "b"\n'
    assert nested_same_quote_fstrings(bad) == [1]
    assert nested_same_quote_fstrings(good) == []
