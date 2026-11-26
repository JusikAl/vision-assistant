"""Opt-in, repeatable before/after UI audit in an isolated PostgreSQL test database."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import statistics
import time
from unittest import skipUnless
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from accounts.models import User
from community.models import Comment, Post
from feedback.models import BugReport, FeatureRequest
from reports.importer import import_report
from tools.browser_capture import BrowserCapture
from .tz17_helpers import json_file, role, schema2


@skipUnless(os.getenv("NAVISENSE_TZ18_PHASE") in {"before", "after"}, "Opt-in TZ18 browser audit")
@override_settings(DEBUG=True, SECURE_SSL_REDIRECT=False, SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False)
class RedesignBrowserTests(StaticLiveServerTestCase):
    def wait_for(self, browser, expression, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if browser.evaluate(expression):
                return
            time.sleep(.1)
        self.fail("Browser condition timed out: " + expression)

    def test_repeatable_audit(self):
        phase = os.environ["NAVISENSE_TZ18_PHASE"]
        user = User.objects.create_superuser(username="qa-navisense", email="qa@example.test", password=secrets.token_urlsafe(24))
        role(user, "Developer")
        report = import_report(json_file(), user)
        for index in range(24):
            data = schema2(f"qa-{index}", frames=200+index, tested_at=f"2026-11-{20+index%5:02d}T10:00:00+05:00")
            data["device"]["model"] = ["QA Phone A", "QA Phone B", "QA Phone C"][index%3]
            import_report(json_file(data), user)
        for index in range(24):
            post = Post.objects.create(author=user, title=f"Проверка интерфейса: обсуждение {index+1}", body="Запись из изолированной базы QA. Здесь участники могут делиться опытом и обсуждать доступность NaviSense.", category="announcements" if index == 0 else "accessibility", is_pinned=index == 0)
            for number in range(3):
                Comment.objects.create(post=post, author=user, body=f"Комментарий QA {number+1}")
        post = Post.objects.filter(category="accessibility").first()
        feature = FeatureRequest.objects.create(author=user, title="Проверка страницы предложений", description="Запись из изолированной базы QA.")
        bug = BugReport.objects.create(author=user, title="Проверка формы обратной связи", description="Приватная запись из изолированной базы QA.")
        self.client.force_login(user, backend="django.contrib.auth.backends.ModelBackend")
        routes = {"home":"/", "community":"/community/", "overview":"/analytics/", "yolo":"/analytics/yolo/", "devices":"/analytics/devices/", "sessions":"/analytics/sessions/", "import":"/reports/import/", "bugs":"/bugs/", "bug-form":"/bugs/create/", "features":"/features/", "profile":"/profile/", "beta":"/beta/", "download":"/download/", "releases":"/releases/", "login":"/accounts/login/", "register":"/accounts/register/", "post":f"/community/posts/{post.pk}/", "feature":f"/features/{feature.pk}/", "bug":f"/bugs/{bug.pk}/", "report":f"/reports/{report.pk}/"}
        output = settings.BASE_DIR / "docs" / "screenshots" / "tz18" / phase
        output.mkdir(parents=True, exist_ok=True)
        measurements = {}
        for name in ["home", "community", "overview", "devices", "sessions", "profile"]:
            path = routes[name]
            for _ in range(2):
                self.assertEqual(self.client.get(path).status_code, 200)
            timings, counts, sql_times = [], [], []
            for _ in range(7):
                with CaptureQueriesContext(connection) as queries:
                    start = time.perf_counter()
                    response = self.client.get(path)
                    timings.append((time.perf_counter()-start)*1000)
                counts.append(len(queries))
                sql_times.append(sum(float(q["time"])*1000 for q in queries))
            measurements[name] = {"median_ms":round(statistics.median(timings),2), "queries":int(statistics.median(counts)), "sql_ms":round(statistics.median(sql_times),2), "html_bytes":len(response.content)}
        assets = {}
        for name in ["css/app.css", "js/app.js", "js/analytics.js", "js/preferences.js", "vendor/chart.umd.min.js"]:
            data = (settings.BASE_DIR / "static" / name).read_bytes()
            import gzip
            assets[name] = {"bytes":len(data), "gzip_bytes":len(gzip.compress(data)), "sha256":hashlib.sha256(data).hexdigest()}
        browser = BrowserCapture(settings.BASE_DIR, self.live_server_url, self.client.cookies[settings.SESSION_COOKIE_NAME].value, "tz18-" + phase + "-" + secrets.token_hex(4))
        browser.output = output
        checks = {"phase":phase, "dataset":"Isolated QA database: 24 posts with 3 comments each, 24 synthetic schema 2 reports + 1 real schema 1 fixture. No working database seeding.", "measurements":measurements, "assets":assets}
        try:
            for name in ["home", "community", "overview", "yolo", "devices", "sessions", "import", "bug-form", "features", "profile", "beta", "download", "post"]:
                browser.navigate(routes[name])
                if name in {"overview","yolo","devices"}:
                    self.wait_for(browser, "typeof Chart !== 'undefined' && Object.keys(Chart.instances).length > 0")
                browser.screenshot(name)
            browser.viewport(390,844)
            for name in ["home", "community", "overview", "import"]:
                browser.screenshot("mobile-" + name, routes[name])
            if phase == "after":
                self.check_redesign(browser, routes, checks)
        finally:
            browser.close()
        (output / "checks.json").write_text(json.dumps(checks,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

    def check_redesign(self, browser, routes, checks):
        browser.viewport(1440,1000)
        browser.navigate(routes["overview"])
        self.wait_for(browser,"Object.keys(Chart.instances).length === document.querySelectorAll('canvas').length && Object.keys(Chart.instances).length>0")
        browser.evaluate("window.__documentMarker='same-document'; document.querySelector('details').open=true; document.getElementById('id_app').value='missing'; document.querySelector('form[hx-get] button').click(); true")
        self.wait_for(browser,"location.search.includes('app=missing') && document.querySelectorAll('canvas').length===0")
        browser.evaluate("document.getElementById('id_app').value='';document.querySelector('form[hx-get] button').click();true")
        self.wait_for(browser,"location.search.includes('app=&') && Object.keys(Chart.instances).length===document.querySelectorAll('canvas').length && Object.keys(Chart.instances).length>0")
        self.assertTrue(browser.evaluate("window.__documentMarker==='same-document'"))
        browser.evaluate("history.back();true")
        self.wait_for(browser,"location.search.includes('app=missing') && document.querySelectorAll('canvas').length===0 && document.querySelector('.site-header')!==null")
        self.assertEqual(browser.evaluate("document.getElementById('id_app').value"),"missing")
        browser.evaluate("history.forward();true")
        self.wait_for(browser,"!location.search.includes('app=missing') && document.querySelector('.site-header')!==null && document.querySelectorAll('canvas').length>0")
        checks["filter_url_back_forward_and_chart_lifecycle"] = True
        browser.evaluate("document.querySelector('[data-open-preferences]').focus();document.querySelector('[data-open-preferences]').click();true")
        self.assertTrue(browser.evaluate("document.getElementById('accessibility-dialog').open"))
        browser.evaluate("document.getElementById('preference-theme').value='dark';document.getElementById('preference-theme').dispatchEvent(new Event('change',{bubbles:true}));true")
        self.assertEqual(browser.evaluate("document.documentElement.dataset.bsTheme"),"dark")
        browser.evaluate("document.getElementById('preference-contrast').checked=true;document.getElementById('preference-contrast').dispatchEvent(new Event('change',{bubbles:true}));true")
        self.assertEqual(browser.evaluate("document.documentElement.dataset.contrast"),"high")
        # Escape closes the native dialog and returns focus to its opener.
        browser.call("Input.dispatchKeyEvent",{"type":"keyDown","key":"Escape","code":"Escape","windowsVirtualKeyCode":27})
        browser.call("Input.dispatchKeyEvent",{"type":"keyUp","key":"Escape","code":"Escape","windowsVirtualKeyCode":27})
        self.wait_for(browser,"!document.getElementById('accessibility-dialog').open")
        self.assertTrue(browser.evaluate("document.activeElement.matches('[data-open-preferences]')"))
        browser.screenshot("dark-overview")
        browser.navigate(routes["community"])
        self.assertEqual(browser.evaluate("document.documentElement.dataset.bsTheme"),"dark")
        checks["preferences_persist_and_dialog_focus_returns"] = True
        checks["contrast"] = {}
        for theme in ["light","dark"]:
            browser.evaluate("NaviPreferences.set({theme:"+json.dumps(theme)+",contrast:false,text:'100'});true")
            ratios=browser.evaluate("""(() => {
              const luma=c=>{const rgb=c.match(/[0-9.]+/g).slice(0,3).map(v=>Number(v)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);return .2126*rgb[0]+.7152*rgb[1]+.0722*rgb[2];};
              const contrast=(a,b)=>{const x=luma(a),y=luma(b);return Math.round((Math.max(x,y)+.05)/(Math.min(x,y)+.05)*100)/100;};
              const body=getComputedStyle(document.body),panel=getComputedStyle(document.querySelector('.panel')), muted=getComputedStyle(document.querySelector('.data-note')), button=getComputedStyle(document.querySelector('.btn-primary')),input=getComputedStyle(document.getElementById('feed-q'));
              return {body:contrast(body.color,body.backgroundColor),muted:contrast(muted.color,panel.backgroundColor),primary:contrast(button.color,button.backgroundColor),input_boundary:contrast(input.borderTopColor,input.backgroundColor)};
            })()""")
            for name, ratio in ratios.items():
                self.assertGreaterEqual(ratio,3 if name=="input_boundary" else 4.5,(theme,name,ratio))
            checks["contrast"][theme]=ratios
        browser.evaluate("NaviPreferences.reset();true")
        checks["responsive"] = {}
        pages=["home","community","overview","yolo","devices","sessions","import","bug-form","features","profile","beta","download"]
        for width in [320,360,390,430,768,1024,1280,1440,1920]:
            browser.viewport(width,1000)
            checks["responsive"][str(width)]={}
            for name in pages:
                browser.navigate(routes[name])
                if name in {"overview","yolo","devices"}:
                    self.wait_for(browser,"typeof Chart!=='undefined' && document.querySelector('script[data-chart-library]')!==null")
                result=browser.evaluate("({overflow:document.documentElement.scrollWidth>innerWidth+1,labels:Array.from(document.querySelectorAll('input:not([type=hidden]),select,textarea')).filter(e=>!e.labels?.length&&!e.getAttribute('aria-label')).length,duplicateIds:Array.from(document.querySelectorAll('[id]')).map(e=>e.id).filter((id,i,all)=>all.indexOf(id)!==i),primaryLibraries:Array.from(document.scripts).filter(s=>s.src.includes('chart.umd')||s.src.includes('bootstrap.bundle')).length})")
                self.assertFalse(result["overflow"],(width,name,"horizontal overflow"))
                self.assertEqual(result["labels"],0,(width,name,"unlabelled field"))
                self.assertEqual(result["duplicateIds"],[],(width,name,"duplicate IDs"))
                self.assertEqual(result["primaryLibraries"],2 if name in {"overview","yolo","devices"} else 1)
                checks["responsive"][str(width)][name]="passed"
            if width==320:
                browser.screenshot("mobile-320-home",routes["home"])
                browser.screenshot("mobile-320-community",routes["community"])
        browser.viewport(320,900)
        browser.navigate(routes["community"])
        browser.evaluate("NaviPreferences.set({text:'200',contrast:true,motion:true});true")
        self.assertTrue(browser.evaluate("document.documentElement.scrollWidth<=innerWidth+1"),"200% text overflow")
        browser.screenshot("text-200-high-contrast")
        checks["text_200_high_contrast_reduced_motion"] = True
        browser.evaluate("NaviPreferences.reset();true")
        # Forced colors, system dark theme and system reduced motion are independent of local preference.
        browser.call("Emulation.setEmulatedMedia",{"features":[{"name":"prefers-color-scheme","value":"dark"},{"name":"prefers-reduced-motion","value":"reduce"},{"name":"forced-colors","value":"active"}]})
        self.wait_for(browser,"document.documentElement.dataset.bsTheme==='dark' && document.documentElement.dataset.motion==='reduce'")
        self.assertTrue(browser.evaluate("matchMedia('(forced-colors: active)').matches"))
        checks["system_color_motion_forced_colors"] = True
        browser.call("Emulation.setEmulatedMedia",{"features":[]})
        browser.viewport(390,844)
        browser.navigate(routes["overview"])
        browser.evaluate("document.querySelector('.mobile-sidebar-toggle').click();true")
        self.wait_for(browser,"document.getElementById('developer-sidebar').classList.contains('show')")
        browser.call("Input.dispatchKeyEvent",{"type":"keyDown","key":"Escape","code":"Escape","windowsVirtualKeyCode":27})
        browser.call("Input.dispatchKeyEvent",{"type":"keyUp","key":"Escape","code":"Escape","windowsVirtualKeyCode":27})
        self.wait_for(browser,"!document.getElementById('developer-sidebar').classList.contains('show')")
        checks["mobile_developer_menu_keyboard"] = True
        browser.navigate(routes["post"])
        browser.evaluate("document.querySelector('[data-reply]').click();true")
        self.assertTrue(browser.evaluate("document.getElementById('id_parent').value!=='' && document.activeElement===document.getElementById('id_body')"))
        checks["reply_button_focus_and_parent"] = True
        # Exercise ordinary HTML registration/login/logout and each account menu.
        browser.viewport(1280,900)
        browser.call("Network.deleteCookies",{"name":settings.SESSION_COOKIE_NAME,"url":self.live_server_url})
        browser.navigate(routes["home"])
        self.assertTrue(browser.evaluate("document.querySelector('a[href=\"/accounts/login/\"]')!==null"))
        browser.screenshot("guest-home")
        browser.screenshot("login",routes["login"])
        browser.screenshot("register",routes["register"])
        password=secrets.token_urlsafe(24)
        browser.evaluate("document.getElementById('id_username').value='qa-new-member';document.getElementById('id_email').value='qa-new-member@example.test';document.getElementById('id_password1').value="+json.dumps(password)+";document.getElementById('id_password2').value="+json.dumps(password)+";document.querySelector('.auth-panel form button').click();true")
        self.wait_for(browser,"location.pathname==='/dashboard/' && document.readyState==='complete'")
        self.assertTrue(User.objects.filter(username="qa-new-member").exists())
        browser.evaluate("document.querySelector('form[action=\"/accounts/logout/\"] button').click();true")
        self.wait_for(browser,"location.pathname==='/' && document.readyState==='complete'")
        browser.navigate(routes["login"])
        browser.evaluate("document.getElementById('id_username').value='qa-new-member@example.test';document.getElementById('id_password').value="+json.dumps(password)+";document.querySelector('.auth-panel form button').click();true")
        self.wait_for(browser,"location.pathname==='/dashboard/' && document.readyState==='complete'")
        checks["registration_login_logout_html_fallback"] = True
        checks["role_menus"] = {}
        for group in ["User","Tester","Developer","Admin"]:
            account=User.objects.create_user(username="qa-role-"+group.lower(),email="qa-role-"+group.lower()+"@example.test")
            role(account,group)
            if group=="Admin":
                account.is_staff=True;account.save()
            self.client.force_login(account,backend="django.contrib.auth.backends.ModelBackend")
            browser.call("Network.setCookie",{"name":settings.SESSION_COOKIE_NAME,"value":self.client.cookies[settings.SESSION_COOKIE_NAME].value,"url":self.live_server_url,"httpOnly":True})
            browser.navigate(routes["profile"])
            menu=browser.evaluate("document.querySelector('.user-menu').textContent")
            self.assertEqual("Панель разработчика" in menu,group in {"Developer","Admin"})
            self.assertEqual("Импорт отчёта" in menu,group in {"Tester","Developer","Admin"})
            self.assertEqual("Администрирование" in menu,group=="Admin")
            checks["role_menus"][group]="passed"
