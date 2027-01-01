"""Unit tests for UX P2 visual and motion polish (existing keyframes, __portalMotion, reduced motion, tokens)."""

from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


class VisualMotionPolishTests(unittest.TestCase):
    def test_existing_motion_keyframes_defined_once(self):
        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        for keyframe in (
            "@keyframes backdrop-fade",
            "@keyframes modal-expand",
            "@keyframes mask-reveal",
            "@keyframes confirm-pulse",
            "@keyframes error-shake",
            "@keyframes check-draw",
        ):
            self.assertEqual(css.count(keyframe), 1, keyframe)
        self.assertIn(".icon-swap.is-swapping", css)
        self.assertIn("filter: blur(2px);", css)

    def test_reduced_motion_covers_all_motion_and_skeleton_classes(self):
        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        reduced = css.split("@media (prefers-reduced-motion: reduce)", 1)[1].split("/* ===== Stitch Activity", 1)[0]
        for selector in (
            ".skeleton-block",
            ".modal-dialog",
            ".alert",
            ".is-confirmed",
            ".is-error-shake",
            ".confirm-check-path",
            ".icon-swap",
            ".toast",
        ):
            self.assertIn(selector, reduced, selector)

    def test_forms_js_exposes_motion_helper_and_reuses_modal_origin(self):
        js = (REPO_ROOT / "portal" / "static" / "forms.js").read_text(encoding="utf-8")
        self.assertIn("window.__portalMotion = { confirm: confirmPulse, shake: errorShake, swapIcon: swapIcon }", js)
        self.assertIn("window.__portalMotion.shake(input)", js)
        self.assertGreaterEqual(js.count("window.__portalModal.setOrigin("), 1)

    def test_typography_and_spacing_tokens_present(self):
        css = (REPO_ROOT / "portal" / "static" / "style.css").read_text(encoding="utf-8")
        for token in (
            "--space-section:",
            "--space-card:",
            "--button-height-sm:",
            "--button-height-md:",
            "--button-height-lg:",
            ".topbar-title",
            ".card-head h2",
            "color-scheme: light;",
        ):
            self.assertIn(token, css, token)


if __name__ == "__main__":
    unittest.main()
