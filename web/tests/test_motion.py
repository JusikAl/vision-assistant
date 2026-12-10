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

    def test_walk_demo_controls_and_hud(self):
        html = self.client.get(reverse("landing")).content.decode()
        # The walk starts from a real button (keyboard), not only a click on the canvas.
        for control in ["data-scene-walk", "data-scene-next", "data-scene-exit", "data-scene-sound",
                        "data-scene-replay", "data-scene-close"]:
            button = re.search(r"<button[^>]*" + control + r"[^>]*>", html).group(0)
            self.assertIn('type="button"', button)
        # The phone screen is decoration; the canvas label and a polite live region speak for it.
        self.assertIn('data-scene-hud hidden aria-hidden="true"', html)
        self.assertIn('aria-live="polite" data-scene-live', html)
        self.assertRegex(html, r'data-scene-sound aria-pressed="false" hidden')
        self.assertRegex(html, r'data-scene-summary hidden')
        self.assertIn("люк", re.search(r"<canvas[^>]*>", html).group(0))

    def test_walk_sound_starts_from_the_click_and_speaks_like_the_app(self):
        source = (STATIC / "js" / "scene3d.js").read_text(encoding="utf-8")
        # Audio is synthesised (no files, CSP 'self') and created only inside startWalk -> audioStart.
        self.assertEqual(source.count("new AudioCtx()"), 1)
        start = source[source.index("function startWalk()"):source.index("function nextStep()")]
        self.assertIn("audioStart();", start)
        self.assertNotIn(".mp3", source)
        self.assertIn("speechSynthesis.cancel()", source)
        self.assertIn("const STEPS", source)
        # The app's own words and vibration patterns (safety_service.dart, haptic_alert_service.dart).
        self.assertIn('manhole: ["люк", 3], stairs: ["лестница", 3], cone: ["дорожный конус", 2]', source)
        self.assertIn("danger: [0, 90, 60, 90, 60, 90, 60, 90, 60, 90], center: [0, 450]", source)
        self.assertIn('announce("Обнаружение запущено")', source)

    def test_walk_scene_has_people_live_screen_tracks_and_route_pins(self):
        source = (STATIC / "js" / "scene3d.js").read_text(encoding="utf-8")
        for piece in ["function drawHuman(", "function drawDog(", "function drawBike(",  # people, dog, cyclist
                      "function renderScreen()", "gl.framebufferTexture2D",  # the phone screen shows the lens view
                      "const CONFIRM = ", '"is-candidate"', "scene3d-box-conf",  # candidate -> confirmed tracks
                      "function lens(s, t = -1, aim = null)",  # hand-held camera
                      "function trafficSound(", "function drawLights(",  # traffic sound, evening light
                      "function drawRoute("]:  # route with pins at the warnings
            self.assertIn(piece, source)
        # Image quality: sun shadow map, post-processing (bloom, FXAA, focus, grade) and a fallback for slow devices.
        for piece in ["function shadowPass(", "const DEPTH_FRAGMENT", "function finishFrame(", "const COMPOSITE_FRAGMENT",
                      "vec4 fxaa(", "function watchSpeed(", "WEBGL_depth_texture"]:
            self.assertIn(piece, source)
        self.assertNotIn("__sceneDebug", source)
        # The walker stops at each warning (brake as long as the 450 ms vibration), listens, then walks on.
        for piece in ["function stopPoints(", "const BRAKE = .45, LISTEN = ", "const speedAt = "]:
            self.assertIn(piece, source)
        # A warning is only spoken for a confirmed track, like the app's track confirmation.
        self.assertIn("ranked.top && ranked.top.confirmed ? ranked.top : null", source)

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
            # The 3D scene is the page's demonstration: it follows only the site's own switch,
            # the rest of the page also follows the system setting.
            self.assertIn('dataset.motionChoice === "reduce"' if name == "scene3d.js" else 'dataset.motion === "reduce"', source, name)

    def test_site_switch_is_kept_apart_from_the_system_setting(self):
        source = (STATIC / "js" / "preferences.js").read_text(encoding="utf-8")
        self.assertIn('root.dataset.motionChoice = values.motion ? "reduce" : "normal";', source)
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        self.assertIn("[data-motion-choice=reduce] .scene3d-speech{display:none}", css)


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
