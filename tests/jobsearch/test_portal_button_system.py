"""Static contract tests for the portal button system."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = REPO_ROOT / "portal" / "templates"
STATIC = REPO_ROOT / "portal" / "static"
CSS_PATH = STATIC / "style.css"

LEGACY_CLASSES = {
    "period-btn",
    "salary-peer-btn",
    "salary-chip-btn",
    "report-copy-btn",
    "social-btn",
    "social-btn--stitch",
    "file-dropzone-btn",
    "button--danger-soft",
    "button--stitch",
    "password-toggle--stitch",
    "interview-cand-cta-primary",
    "interview-note-save",
    "outcome-filter-pill",
    "rank-filter-pill",
    "interview-tab",
}


class ButtonSystemTest(unittest.TestCase):
    def test_no_legacy_button_classes_in_templates_or_js(self):
        paths = list(TEMPLATES.glob("*.html")) + list(STATIC.glob("*.js"))
        for path in paths:
            text = path.read_text(encoding="utf-8")
            classes = set()
            for match in re.finditer(r'class="([^"]*)"', text):
                classes.update(match.group(1).split())
            found = classes & LEGACY_CLASSES
            self.assertFalse(found, f"Legacy button classes in {path.name}: {sorted(found)}")

    def test_no_legacy_button_selectors_in_css(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        for name in LEGACY_CLASSES:
            self.assertNotRegex(css, rf"\.{re.escape(name)}(?![\w-])")

    def test_every_button_uses_the_button_base_class(self):
        for path in TEMPLATES.glob("*.html"):
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"<button\b[^>]*>", text, re.S):
                tag = match.group(0)
                class_match = re.search(r'class="([^"]*)"', tag, re.S)
                self.assertIsNotNone(class_match, f"Button without class in {path.name}: {tag}")
                classes = class_match.group(1).split()
                self.assertIn("button", classes, f"Button missing base class in {path.name}: {tag}")

    def test_sizes_are_real_tokens_and_distinct(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        heights = {}
        for size in ("sm", "md", "lg"):
            match = re.search(rf"--button-height-{size}:\s*([^;]+);", css)
            self.assertIsNotNone(match, f"Missing --button-height-{size}")
            heights[size] = match.group(1).strip()
        self.assertEqual(len(set(heights.values())), 3)
        self.assertIn(".button--sm", css)
        self.assertIn("min-height: var(--button-height-sm)", css)
        self.assertIn("min-height: var(--button-height-lg)", css)

    def test_nav_toggle_uses_button_system_and_panel_left_icon(self):
        html = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        match = re.search(r"<button[^>]*data-nav-toggle[^>]*>(.*?)</button>", html, re.S)
        self.assertIsNotNone(match)
        tag = match.group(0)
        classes = re.search(r'class="([^"]*)"', tag).group(1).split()
        for expected in ("button", "button--secondary", "button--icon", "nav-toggle"):
            self.assertIn(expected, classes)
        self.assertIn('aria-controls="sidebar"', tag)
        self.assertIn('aria-expanded="false"', tag)
        self.assertIn('aria-label="Toggle sidebar"', tag)
        icon = match.group(1)
        self.assertNotIn("<span>", icon)
        self.assertRegex(icon, r'<svg[^>]*viewBox="0 0 24 24"')
        self.assertIn('stroke="currentColor"', icon)
        self.assertRegex(icon, r'<rect[^>]*rx="2"')
        self.assertIn('<path d="M9 3v18"/>', icon)

    def test_nav_toggle_state_styles_and_aria_sync(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        self.assertNotIn(".nav-toggle span", css)
        self.assertIn('.nav-toggle[aria-expanded="true"] .nav-toggle-chevron--expand', css)
        self.assertIn('.nav-toggle[aria-expanded="true"] .nav-toggle-chevron--collapse', css)
        js = (STATIC / "forms.js").read_text(encoding="utf-8")
        self.assertIn('toggle.setAttribute("aria-expanded", String(open))', js)
        self.assertIn('toggle.setAttribute("aria-expanded", String(!collapsed))', js)
        for label in ("Open sidebar", "Close sidebar", "Expand sidebar", "Collapse sidebar"):
            self.assertIn(label, js)

    def test_roles_and_specimen_are_documented(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        for selector in (
            ".button--secondary",
            ".button--ghost",
            ".button--danger",
            ".modal-dialog .button--danger",
            ".button--icon",
            ".button--fab",
            ".button.is-active",
        ):
            self.assertIn(selector, css)
        specimen = (REPO_ROOT / "docs" / "button-matrix.html").read_text(encoding="utf-8")
        for expected in ("button--sm", "button--lg", "button--secondary", "button--ghost", "button--danger", "disabled"):
            self.assertIn(expected, specimen)


if __name__ == "__main__":
    unittest.main()
