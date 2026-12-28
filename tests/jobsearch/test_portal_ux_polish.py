"""Static contract tests for the 10-principle UI/UX interaction polish."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PORTAL = ROOT / "portal"
TEMPLATES = PORTAL / "templates"
STATIC = PORTAL / "static"

ALLOWED_BUTTON_CLASSES = {
    "button",
    "button--primary",
    "button--secondary",
    "button--ghost",
    "button--danger",
    "button--sm",
    "button--lg",
    "button--icon",
    "button--fab",
    "button--full",
    "button--pill",
    "button--row",
}


class PortalUxPolishTest(unittest.TestCase):
    def test_modal_templates_have_labeled_close_and_standard_button_classes(self):
        for name in ("_action_modal.html", "_pdf_preview_modal.html"):
            html = (TEMPLATES / name).read_text(encoding="utf-8")
            self.assertIn(">Close</button>", html, name)
            self.assertNotIn("button--icon button--sm", html, name)
            for match in re.finditer(r'class="([^"]*\bbutton\b[^"]*)"', html):
                classes = set(match.group(1).split())
                unknown = classes - ALLOWED_BUTTON_CLASSES
                self.assertEqual(unknown, set(), f"{name}: unexpected button class(es): {unknown}")

    def test_style_css_motion_primitives_and_reduced_motion_guards(self):
        css = (STATIC / "style.css").read_text(encoding="utf-8")
        for token in (
            "overscroll-behavior: contain",
            "backdrop-filter: blur(4px)",
            "@keyframes mask-reveal",
            "@keyframes confirm-pulse",
            "@keyframes error-shake",
            "@keyframes check-draw",
            ".icon-swap",
            "min-width: 2.5rem",
            "min-height: 2.5rem",
        ):
            self.assertIn(token, css)

        reduced_match = re.search(
            r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{(.*?)\n\}",
            css,
            re.S,
        )
        self.assertIsNotNone(reduced_match)
        reduced = reduced_match.group(1)
        for token in (
            "backdrop-filter: none",
            ".modal-dialog",
            ".is-confirmed",
            ".is-error-shake",
            ".confirm-check-path",
            ".icon-swap",
        ):
            self.assertIn(token, reduced)

    def test_shared_modal_helper_used_across_all_three_modals(self):
        forms_js = (STATIC / "forms.js").read_text(encoding="utf-8")
        self.assertIn("window.__portalModal", forms_js)
        self.assertIn("function trapFocus", forms_js)
        self.assertIn("function setOrigin", forms_js)

        for name in ("pdf-preview.js", "setup-actions.js", "activity.js"):
            js = (STATIC / name).read_text(encoding="utf-8")
            self.assertIn("trapFocus", js, name)
            self.assertIn("setOrigin", js, name)
            self.assertIn('"Escape"', js, name)

    def test_base_html_bumps_stylesheet_cache_buster(self):
        base_html = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        self.assertIn("style.css') }}?v=5", base_html)
        self.assertIn('data-toast-region', base_html)

    def test_standardized_button_system_contract(self):
        css = (STATIC / "style.css").read_text(encoding="utf-8")
        for token in (
            "--button-height-md: 2.25rem;",
            "--button-height-sm: 2rem;",
            "min-width: 110px;",
            "border-color: #fecaca;",
            "background: #dc2626;",
            ".button:disabled",
            "input[type=\"file\"]::file-selector-button",
            "vertical-align: middle;",
            "white-space: nowrap;",
        ):
            self.assertIn(token, css)

        reduced_match = re.search(
            r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{(.*?)\n\}",
            css,
            re.S,
        )
        self.assertIsNotNone(reduced_match)
        self.assertIn(
            'input[type="file"]::file-selector-button',
            reduced_match.group(1),
        )

    def test_floating_toast_contract(self):
        css = (STATIC / "style.css").read_text(encoding="utf-8")
        for token in (
            ".toast-region",
            "position: fixed;",
            ".toast--success",
            ".toast--info",
            ".toast--error",
            "@keyframes toast-in",
            "@keyframes toast-out",
        ):
            self.assertIn(token, css)

        forms_js = (STATIC / "forms.js").read_text(encoding="utf-8")
        for token in (
            "window.__portalToast",
            "data-toast-region",
            'aria-label", "Dismiss notification"',
            "data-inline-alert",
            "mouseenter",
            "focusin",
        ):
            self.assertIn(token, forms_js)

        settings_html = (TEMPLATES / "settings.html").read_text(encoding="utf-8")
        self.assertIn("data-inline-alert", settings_html)


if __name__ == "__main__":
    unittest.main()
