"""3D scene and page motion on the home page (static/js/scene3d.js, motion.js).

The browser part is checked by hand and in the preview; these tests pin what
must hold without JavaScript, with reduced motion and under the CSP.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

STATIC = Path(settings.BASE_DIR) / "static"


class SceneTests(TestCase):
    def test_home_has_the_3d_scene_and_keeps_the_illustration_without_webgl(self):
        html = self.client.get(reverse("landing")).content.decode()
        # Hidden until WebGL starts; the static phone stays for everyone else.
        self.assertRegex(html, r'<figure class="scene3d" data-scene3d hidden>')
        self.assertIn("data-scene-fallback", html)
        self.assertIn('class="phone-outline"', html)
        canvas = re.search(r"<canvas[^>]*>", html).group(0)
        self.assertIn('role="img"', canvas)
        self.assertIn("aria-label=\"Трёхмерная схема", canvas)
        # Labels and the spoken line are decoration: the canvas label says it all.
        self.assertIn('class="scene3d-labels" aria-hidden="true"', html)
        self.assertIn('class="scene3d-speech" aria-hidden="true"', html)
        for control in ["data-scene-left", "data-scene-right", "data-scene-toggle"]:
            button = re.search(r"<button[^>]*" + control + r"[^>]*>", html).group(0)
            self.assertIn('type="button"', button)
        self.assertIn('aria-label="Повернуть сцену влево"', html)
        self.assertIn('<script src="/static/js/scene3d.js" defer></script>', html)

    def test_scene_script_loads_only_on_the_home_page(self):
        html = self.client.get(reverse("community:index")).content.decode()
        self.assertNotIn("scene3d.js", html)
        self.assertIn('<script src="/static/js/motion.js" defer></script>', html)

    def test_home_sections_reveal_and_feature_cards_tilt(self):
        html = self.client.get(reverse("landing")).content.decode()
        self.assertEqual(html.count('class="panel feature-card" data-reveal data-tilt'), 6)
        self.assertEqual(html.count('<article class="step-card" data-reveal>'), 4)
        self.assertGreaterEqual(html.count("data-reveal-group"), 3)

    def test_scripts_use_no_eval_html_injection_or_remote_code(self):
        for name in ["scene3d.js", "motion.js"]:
            source = (STATIC / "js" / name).read_text(encoding="utf-8")
            for banned in ["eval(", "new Function", "innerHTML", "outerHTML", "document.write", "http://", "https://"]:
                self.assertNotIn(banned, source, f"{name}: {banned}")
            self.assertIn('dataset.motion === "reduce"', source, name)


class ReducedMotionCssTests(TestCase):
    css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")

    def test_reduced_motion_and_print_show_every_block_still(self):
        for selector in ["[data-motion=reduce] [data-reveal]", "@media(prefers-reduced-motion:reduce){[data-reveal]",
                         "@media print{[data-reveal]"]:
            self.assertIn(selector, self.css)
        self.assertIn("[data-motion=reduce] [data-tilt],[data-motion=reduce] [data-tilt] .feature-symbol{transform:none!important}", self.css)

    def test_blocks_are_hidden_only_after_the_script_marks_the_page(self):
        css = re.sub(r"/\*.*?\*/", "", self.css, flags=re.S)
        hidden = re.findall(r"([^{}]*)\{[^}]*opacity:0[;}]", css)
        reveal = [rule.strip() for rule in hidden if "data-reveal" in rule]
        self.assertTrue(reveal)
        self.assertTrue(all(rule.startswith(".reveal-ready") for rule in reveal), reveal)
