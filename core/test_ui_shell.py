import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.messages import constants as message_constants
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase

from core.models import UserProfile

User = get_user_model()

BEE_FILENAMES = (
    'bee.png',
    'bee.jpg',
    'bee.svg',
    'bee-logo.png',
    'clever-bee.png',
    'cleverbee.png',
    'bee-icon',
    'unofficial-bee',
)


class UiShellTests(TestCase):
    def _user(self, username, role, is_staff=False):
        user = User.objects.create_user(username, password='test-pass-not-real')
        UserProfile.objects.create(user=user, role=role)
        if is_staff:
            user.is_staff = True
            user.save(update_fields=['is_staff'])
        return user

    def _html(self, path, user=None):
        if user is not None:
            self.client.force_login(user)
        response = self.client.get(path, secure=True)
        self.assertEqual(response.status_code, 200, path)
        return response

    def test_login_page_has_csrf_crest_and_no_demo_hint(self):
        response = self._html('/accounts/login/')
        self.assertContains(response, 'csrfmiddlewaretoken')
        self.assertContains(response, 'static/img/cba-logo.png')
        self.assertContains(response, 'Sign in')
        self.assertContains(response, 'Use your assigned school account.')
        self.assertNotContains(response, 'Demo users')
        self.assertNotContains(response, 'form-control')
        self.assertNotContains(response, 'btn btn-primary')
        self.assertNotContains(response, 'alert alert-danger')

    def test_login_error_after_bad_post_starts_with_error(self):
        response = self.client.post(
            '/accounts/login/',
            {'username': 'nope', 'password': 'wrong'},
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Error:')
        self.assertContains(response, 'Error: wrong username or password.')
        self.assertContains(response, 'icon-x-circle')
        self.assertContains(response, 'csrfmiddlewaretoken')

    def test_logged_out_page_uses_lockup(self):
        user = self._user('signed_out_fake', 'HEAD')
        self.client.force_login(user)
        response = self.client.post('/accounts/logout/', secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Signed out')
        self.assertContains(response, 'Sign in again')
        self.assertContains(response, 'static/img/cba-logo.png')
        self.assertContains(response, 'button-secondary')
        self.assertNotContains(response, 'btn btn-secondary')

    def test_head_and_cashier_home_are_placeholders(self):
        head = self._user('head_fake', 'HEAD')
        cashier = self._user('cashier_fake', 'CASHIER')
        head_page = self._html('/', head)
        self.assertContains(head_page, 'Head console')
        self.assertContains(head_page, 'This console arrives in M5.')
        self.assertContains(head_page, 'head_fake')
        self.assertContains(head_page, 'Head')
        self.assertNotContains(head_page, 'Dashboard')
        self.assertNotContains(head_page, 'Django admin')
        cashier_page = self._html('/', cashier)
        self.assertContains(cashier_page, 'Cashier console')
        self.assertContains(cashier_page, 'This console arrives in M5.')
        self.assertContains(cashier_page, 'cashier_fake')
        self.assertContains(cashier_page, 'Cashier')
        self.assertNotContains(cashier_page, 'Dashboard')
        self.assertNotContains(cashier_page, 'Django admin')

    def test_each_role_landing_renders_the_shell(self):
        cases = [
            (self._user('director_fake', 'DIRECTOR'), '/', 'Director', 'Home'),
            (self._user('deputy_fake', 'DEPUTY'), '/deputy/', 'Deputy', 'Console'),
            (self._user('head_shell', 'HEAD'), '/', 'Head', 'Home'),
            (self._user('cashier_shell', 'CASHIER'), '/', 'Cashier', 'Home'),
        ]
        for user, path, role_word, current_label in cases:
            with self.subTest(user=user.username, path=path):
                self.client.logout()
                response = self._html(path, user)
                self.assertContains(response, user.username)
                self.assertContains(response, f'class="role-badge">{role_word}</span>')
                self.assertContains(response, 'Skip to main content')
                self.assertContains(response, 'id="main"')
                self.assertContains(response, 'aria-current="page"')
                self.assertContains(response, f'>{current_label}</a>')
                self.assertContains(response, '>Menu</summary>')
                self.assertContains(response, 'static/img/cba-logo.png')
                self.assertContains(response, 'static/js/menu.js')

    def test_django_admin_nav_is_director_only_even_when_staff(self):
        director = self._user('director_admin', 'DIRECTOR')
        director_home = self._html('/', director)
        self.assertContains(director_home, 'Django admin')
        self.assertContains(director_home, 'href="/admin/"')
        director_deputy = self._html('/deputy/', director)
        self.assertContains(director_deputy, 'Django admin')
        self.assertContains(director_deputy, 'href="/admin/"')

        for role, path in (
            ('DEPUTY', '/deputy/'),
            ('HEAD', '/'),
            ('CASHIER', '/'),
        ):
            user = self._user(f'{role.lower()}_staffed', role, is_staff=True)
            user.refresh_from_db()
            self.assertTrue(user.is_staff)
            self.client.logout()
            response = self._html(path, user)
            self.assertNotContains(response, 'Django admin')
            if role != 'DIRECTOR':
                self.assertNotContains(response, 'href="/admin/"')

    def test_nav_links_are_in_html_without_js(self):
        deputy = self._user('deputy_menu', 'DEPUTY')
        response = self._html('/deputy/', deputy)
        self.assertContains(response, '>Menu</summary>')
        self.assertContains(response, 'Close menu')
        self.assertContains(response, 'href="/deputy/"')
        self.assertContains(response, 'href="/deputy/register/"')
        self.assertContains(response, 'href="/deputy/class-lists/"')
        self.assertContains(response, 'href="/deputy/boarders/"')
        html = response.content.decode()
        self.assertIn('Console', html)
        self.assertIn('Register', html)
        self.assertIn('Class lists', html)
        self.assertIn('Boarders', html)

    def test_no_page_references_bee_image_filenames(self):
        director = self._user('director_bee', 'DIRECTOR')
        deputy = self._user('deputy_bee', 'DEPUTY')
        self.client.force_login(self._user('logout_bee', 'HEAD'))
        logged_out = self.client.post('/accounts/logout/', secure=True)
        self.assertEqual(logged_out.status_code, 200)
        pages = [
            self._html('/'),
            self._html('/accounts/login/'),
            logged_out,
            self._html('/', director),
            self._html('/deputy/', deputy),
            self._html('/deputy/register/', deputy),
        ]
        for response in pages:
            html = response.content.decode()
            for name in BEE_FILENAMES:
                self.assertNotIn(name, html)

        roots = [
            Path(settings.BASE_DIR) / 'templates',
            Path(settings.BASE_DIR) / 'static',
        ]
        for root in roots:
            for path in root.rglob('*'):
                if not path.is_file():
                    continue
                if path.suffix.lower() in {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico'}:
                    continue
                text = path.read_text(encoding='utf-8')
                for name in BEE_FILENAMES:
                    self.assertNotIn(name, text, path)

    def test_palette_v2_tokens_and_no_banned_colours(self):
        banned = (
            'fbbf24',
            'eab308',
            'fde68a',
            '92400e',
            'gold',
            'amber',
            'yellow',
        )
        css_path = Path(settings.BASE_DIR) / 'static' / 'css' / 'app.css'
        css = css_path.read_text(encoding='utf-8').lower()
        self.assertIn('--ink: #151b24;', css)
        self.assertIn('--mist: #e2e8f0;', css)
        self.assertIn('--paper: #f1f5f9;', css)
        self.assertNotIn('outline: none', css)
        self.assertNotIn('outline:none', css)
        roots = (
            Path(settings.BASE_DIR) / 'templates',
            Path(settings.BASE_DIR) / 'static',
        )
        for root in roots:
            for path in root.rglob('*'):
                if not path.is_file():
                    continue
                if path.suffix.lower() not in {'.html', '.css', '.js', '.svg'}:
                    continue
                text = path.read_text(encoding='utf-8').lower()
                for word in banned:
                    self.assertNotIn(word, text, f'{word} in {path}')

    def test_director_home_has_no_dashboard_button(self):
        director = self._user('director_palette', 'DIRECTOR')
        page = self._html('/', director)
        self.assertNotContains(page, 'Dashboard')
        self.assertContains(page, 'Deputy console')
        self.assertContains(page, 'Django admin')
        self.assertContains(page, 'href="/admin/"')
        html = page.content.decode()
        self.assertNotIn('>Dashboard<', html)

    def test_flash_levels_render_word_and_icon(self):
        request = RequestFactory().get('/accounts/login/')
        request.user = AnonymousUser()
        request.session = SessionStore()
        storage = FallbackStorage(request)
        request._messages = storage
        storage.level = message_constants.DEBUG
        storage.add(message_constants.ERROR, 'The form is incomplete.')
        storage.add(message_constants.SUCCESS, 'Saved.')
        storage.add(message_constants.WARNING, 'Check the date.')
        storage.add(message_constants.INFO, 'Read this note.')
        storage.add(message_constants.DEBUG, 'Trace detail.')
        html = render_to_string('base.html', request=request)
        self.assertIn('class="message-word">Error</span>', html)
        self.assertIn('icon-x-circle', html)
        self.assertIn('The form is incomplete.', html)
        self.assertEqual(html.count('Saved'), 1)
        self.assertIn('Saved.', html)
        self.assertNotIn('class="message-word">Saved</span>', html)
        self.assertIn('icon-check', html)
        self.assertIn('class="message-word">Warning</span>', html)
        self.assertIn('icon-triangle', html)
        self.assertIn('Check the date.', html)
        self.assertIn('class="message-word">Info</span>', html)
        self.assertGreaterEqual(html.count('icon-info'), 2)
        self.assertIn('Read this note.', html)
        self.assertIn('Trace detail.', html)
        self.assertIn('message-error', html)
        self.assertIn('message-success', html)
        self.assertIn('message-warning', html)
        self.assertIn('message-info', html)

    def test_register_field_errors_use_error_word_and_aria(self):
        deputy = self._user('deputy_field_err', 'DEPUTY')
        self.client.force_login(deputy)
        response = self.client.post('/deputy/register/', {}, secure=True)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('Error:', html)
        self.assertIn('aria-invalid="true"', html)
        self.assertIn('icon-x-circle', html)
        described = re.findall(r'aria-describedby="([^"]+)"', html)
        ids = set(re.findall(r'id="([^"]+)"', html))
        matched = False
        for value in described:
            for token in value.split():
                if token in ids and token.endswith('-error'):
                    matched = True
        self.assertTrue(matched, described)

    def test_menu_panel_holds_user_role_and_logout(self):
        deputy = self._user('deputy_mobile', 'DEPUTY')
        response = self._html('/deputy/', deputy)
        html = response.content.decode()
        self.assertIn('>Menu</summary>', html)
        start = html.find('id="menu-panel"')
        end = html.find('</details>', start)
        panel = html[start:end]
        self.assertIn('deputy_mobile', panel)
        self.assertIn('class="role-badge">Deputy</span>', panel)
        self.assertIn('Log out', panel)
        self.assertIn('action="/accounts/logout/"', panel)
        self.assertIn('csrfmiddlewaretoken', panel)
