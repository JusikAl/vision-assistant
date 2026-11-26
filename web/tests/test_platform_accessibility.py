from django.urls import reverse
from .helpers import PlatformTestCase
from .tz17_helpers import role


class PlatformMarkupTests(PlatformTestCase):
    def test_new_pages_have_semantic_main_and_skip_link_with_local_scripts(self):
        role(self.user, "Developer")
        for name in ["analytics", "yolo_analytics", "device_analytics", "reports:index", "reports:import", "community:index", "community:create", "feedback:bugs", "feedback:features", "beta", "releases:index"]:
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, name)
            self.assertContains(response, 'href="#main"')
            self.assertContains(response, '<main id="main"')
            self.assertContains(response, '<h1>')
            self.assertContains(response, '/static/vendor/chart.umd.min.js')
            self.assertNotContains(response, 'src="https://cdn')

    def test_charts_have_text_alternatives_and_dynamic_results_live_region(self):
        role(self.user, "Developer")
        response = self.client.get(reverse("analytics"))
        self.assertContains(response, "Текстовая альтернатива графика", count=8)
        self.assertContains(response, 'id="analytics-results" aria-live="polite" tabindex="-1"')
        self.assertContains(response, 'scope="col"')
        self.assertContains(response, "Нет данных")
