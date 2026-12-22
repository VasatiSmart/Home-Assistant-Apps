#!/usr/bin/env python3
"""Regression checks for per-tag and per-person reminder token colors."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "keepup_reminder/app/gui/style.css").read_text(encoding="utf-8")
JS = (ROOT / "keepup_reminder/app/gui/script.js").read_text(encoding="utf-8")


def test_tag_and_person_colors_are_not_overridden_by_theme():
    # No token selector may use !important for background/border; that would
    # defeat the per-entity inline styles in renderReminder.
    rules = re.findall(r"([^{}]*reminder-flag[^{}]*)\{([^{}]*)\}", CSS)
    token_rules = [body for _, body in rules]
    assert token_rules
    assert not any(
        re.search(r"(?:background(?:-color)?|border)\s*:[^;]*!important", body, re.I)
        for body in token_rules
    )

    assert 'style="background:${tagColor};border:1.5px solid ${tagColor};"' in JS
    assert 'style="background:${personColor};border:2px solid ${personColor};"' in JS


def main():
    test_tag_and_person_colors_are_not_overridden_by_theme()
    print("OK")


if __name__ == "__main__":
    main()
