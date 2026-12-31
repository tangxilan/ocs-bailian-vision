"""Regression checks for the static web UI (no browser or Node required)."""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

WEB = Path(__file__).resolve().parents[1] / "web"


class UiMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.tabs = []
        self.labels = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if "data-tab" in attrs:
            self.tabs.append(attrs["data-tab"])
        if tag == "label" and "for" in attrs:
            self.labels.append(attrs["for"])


class WebUiTests(unittest.TestCase):
    def setUp(self):
        self.markup = UiMarkup()
        self.markup.feed((WEB / "index.html").read_text(encoding="utf-8"))

    def test_unique_ids_and_shared_course_controls(self):
        counts = Counter(self.markup.ids)
        self.assertEqual([key for key, count in counts.items() if count > 1], [])
        for key in ("courseSettingsCard", "subjectCheckGrid", "revAutoSaveEnabled",
                    "revAutoSaveAll", "autoSaveExistingBtn", "reclassifyExistingBtn",
                    "gotoReviewSubjectsBtn", "reviewCourseSettingsBtn"):
            self.assertEqual(counts[key], 1)

    def test_navigation_and_label_targets(self):
        self.assertEqual(set(self.markup.tabs),
                         {"monitor", "bank", "review", "bailian", "ocs", "playground"})
        for tab in self.markup.tabs:
            self.assertIn(f"tab-{tab}", self.markup.ids)
        for target in self.markup.labels:
            self.assertIn(target, self.markup.ids)

    def test_static_javascript_targets(self):
        script = (WEB / "app.js").read_text(encoding="utf-8")
        rendered_ids = set(re.findall(r'\bid="([A-Za-z][A-Za-z0-9_-]*)"', script))
        direct_ids = set(re.findall(r'\$\("([A-Za-z][A-Za-z0-9_-]*)"\)', script))
        self.assertEqual(direct_ids - set(self.markup.ids) - rendered_ids, set())

    def test_theme_text_contrast(self):
        css = (WEB / "style.css").read_text(encoding="utf-8")
        roots = re.findall(r':root(?:\[data-theme="dark"\])?\s*\{([^}]+)\}', css)
        self.assertGreaterEqual(len(roots), 2)

        def luminance(value):
            rgb = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
                      for v in rgb]
            return sum(v * w for v, w in zip(linear, (.2126, .7152, .0722)))

        pairs = [
            ("text", "bg"), ("text", "bg-card"), ("text-muted", "bg-card"),
            ("text-muted", "bg-input"), ("text-muted", "bg-elev"),
            ("on-primary", "primary"), ("accent", "accent-soft"),
            ("success", "success-soft"), ("warning", "warning-soft"),
            ("danger", "danger-soft"), ("group", "group-soft"),
        ]
        for root in roots[:2]:
            tokens = dict(re.findall(r'--([\w-]+):\s*(#[a-fA-F0-9]{6});', root))
            for foreground, background in pairs:
                with self.subTest(foreground=foreground, background=background):
                    low, high = sorted(luminance(tokens[key]) for key in (foreground, background))
                    self.assertGreaterEqual((high + .05) / (low + .05), 4.5)


if __name__ == "__main__":
    unittest.main()
