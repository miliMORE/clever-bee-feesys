import importlib

from django.apps import apps
from django.contrib import admin
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import path

from core.admin import AuditLogAdmin, StudentAdmin
from core.auth_bootstrap import ensure_groups_and_perms
from core.decorators import role_required
from core.models import AuditLog, Student, UserProfile

_staff_migration = importlib.import_module('core.migrations.0006_limit_staff_to_directors')

User = get_user_model()


def _probe(request):
    return HttpResponse('ok')


# Used only when a test points ROOT_URLCONF here. Not a deputy console page.
urlpatterns = [
    path('deputy/probe/', role_required('DEPUTY', 'DIRECTOR')(_probe)),
]


class AccessTests(TestCase):
    """Logged-in checks use HTTPS so the production SSL redirect does not swallow them."""

    def setUp(self):
        ensure_groups_and_perms(sender=None)
        self.deputy = self._user('deputy_fake', 'DEPUTY')
        self.director = self._user('director_fake', 'DIRECTOR')
        self.head = self._user('head_fake', 'HEAD')
        self.cashier = self._user('cashier_fake', 'CASHIER')

    def _user(self, username, role):
        user = User.objects.create_user(username, password='test-pass-not-real')
        UserProfile.objects.create(user=user, role=role)
        user.refresh_from_db()
        return user

    def test_only_director_and_superuser_are_staff(self):
        self.assertFalse(self.deputy.is_staff)
        self.assertFalse(self.head.is_staff)
        self.assertFalse(self.cashier.is_staff)
        self.assertTrue(self.director.is_staff)

        superuser = User.objects.create_superuser(
            'root_fake', 'root_fake@example.com', 'test-pass-not-real',
        )
        UserProfile.objects.create(user=superuser, role='CASHIER')
        superuser.refresh_from_db()
        self.assertTrue(superuser.is_superuser)
        self.assertTrue(superuser.is_staff)

        self.director.profile.role = 'HEAD'
        self.director.profile.save()
        self.director.refresh_from_db()
        self.assertFalse(self.director.is_staff)

    def test_login_redirect_follows_role_not_staff(self):
        from django.conf import settings
        self.assertEqual(settings.LOGIN_REDIRECT_URL, '/accounts/profile/')

        cases = [
            (self.deputy, '/deputy/'),
            (self.director, '/deputy/'),
            (self.head, '/'),
            (self.cashier, '/'),
        ]
        for user, target in cases:
            self.client.force_login(user)
            response = self.client.get('/accounts/profile/', secure=True)
            self.assertEqual(response.status_code, 302, user.username)
            self.assertEqual(response.url, target, user.username)
            self.client.logout()

        self.deputy.is_staff = True
        self.deputy.save(update_fields=['is_staff'])
        self.client.force_login(self.deputy)
        response = self.client.get('/accounts/profile/', secure=True)
        self.assertEqual(response.url, '/deputy/')

        self.client.force_login(self.director)
        response = self.client.get('/accounts/profile/', {'next': '/admin/'}, secure=True)
        self.assertEqual(response.url, '/admin/')
        response = self.client.get(
            '/accounts/profile/',
            {'next': 'https://evil.example/admin/'},
            secure=True,
        )
        self.assertEqual(response.url, '/deputy/')

        plain = User.objects.create_user('noprof_fake', password='test-pass-not-real')
        self.client.force_login(plain)
        response = self.client.get('/accounts/profile/', secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, '/')

        empty = User.objects.create_user('emptyrole_fake', password='test-pass-not-real')
        UserProfile.objects.create(user=empty, role=None)
        self.client.force_login(empty)
        response = self.client.get('/accounts/profile/', secure=True)
        self.assertEqual(response.url, '/')

        self.client.logout()
        anon = self.client.get('/accounts/profile/', secure=True)
        self.assertEqual(anon.status_code, 302)
        self.assertIn('/accounts/login/', anon.url)

    def test_deputy_pages_403_without_a_profile_or_role(self):
        with override_settings(ROOT_URLCONF='core.test_access'):
            anon = self.client.get('/deputy/probe/', secure=True)
            self.assertEqual(anon.status_code, 302)
            self.assertIn('/accounts/login/', anon.url)

            no_profile = User.objects.create_user('probe_noprof', password='test-pass-not-real')
            self.client.force_login(no_profile)
            denied = self.client.get('/deputy/probe/', secure=True)
            self.assertEqual(denied.status_code, 403)

            empty = User.objects.create_user('probe_empty', password='test-pass-not-real')
            UserProfile.objects.create(user=empty, role=None)
            self.client.force_login(empty)
            denied = self.client.get('/deputy/probe/', secure=True)
            self.assertEqual(denied.status_code, 403)

            for user in (self.head, self.cashier):
                self.client.force_login(user)
                denied = self.client.get('/deputy/probe/', secure=True)
                self.assertEqual(denied.status_code, 403, user.username)

            for user in (self.deputy, self.director):
                self.client.force_login(user)
                allowed = self.client.get('/deputy/probe/', secure=True)
                self.assertEqual(allowed.status_code, 200, user.username)
                self.assertEqual(allowed.content, b'ok')

    def test_deputy_cannot_add_or_change_students_in_admin(self):
        codes = set(
            Group.objects.get(name='DEPUTY').permissions.values_list('codename', flat=True)
        )
        self.assertIn('view_student', codes)
        self.assertNotIn('add_student', codes)
        self.assertNotIn('change_student', codes)
        self.assertFalse(self.deputy.has_perm('core.add_student'))
        self.assertFalse(self.deputy.has_perm('core.change_student'))

        self.client.force_login(self.deputy)
        response = self.client.get('/admin/', secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/admin/login/', response.url)

        self.deputy.is_staff = True
        self.deputy.save(update_fields=['is_staff'])
        self.client.force_login(self.deputy)
        add_page = self.client.get('/admin/core/student/add/', secure=True)
        self.assertEqual(add_page.status_code, 403)

    def test_director_group_cannot_write_audit_log(self):
        codes = set(
            Group.objects.get(name='DIRECTOR').permissions.filter(
                content_type__app_label='core',
                content_type__model='auditlog',
            ).values_list('codename', flat=True)
        )
        self.assertEqual(codes, {'view_auditlog'})

    def test_audit_log_admin_is_append_only_even_for_superuser(self):
        superuser = User.objects.create_superuser(
            'audit_root', 'audit_root@example.com', 'test-pass-not-real',
        )
        request = RequestFactory().get('/admin/core/auditlog/')
        request.user = superuser
        audit_admin = AuditLogAdmin(AuditLog, AdminSite())
        self.assertFalse(audit_admin.has_add_permission(request))
        self.assertFalse(audit_admin.has_change_permission(request))
        self.assertFalse(audit_admin.has_delete_permission(request))
        self.assertTrue(audit_admin.has_view_permission(request))
        readonly = set(audit_admin.get_readonly_fields(request))
        for name in ('actor', 'action', 'entity', 'entity_id', 'meta', 'at'):
            self.assertIn(name, readonly)

        student_admin = StudentAdmin(Student, admin.site)
        self.assertIn('year_enrolled', student_admin.readonly_fields)

        self.client.force_login(superuser)
        log = AuditLog.objects.create(
            actor=superuser,
            action='STUDENT_CREATE',
            entity='student',
            entity_id='00000000-0000-0000-0000-000000000001',
            meta={'student_id': '00000000-0000-0000-0000-000000000001', 'admission_no': '2026-0001'},
        )
        listing = self.client.get('/admin/core/auditlog/', secure=True)
        self.assertEqual(listing.status_code, 200)
        detail = self.client.get(f'/admin/core/auditlog/{log.pk}/change/', secure=True)
        self.assertEqual(detail.status_code, 200)
        add_page = self.client.get('/admin/core/auditlog/add/', secure=True)
        self.assertEqual(add_page.status_code, 403)
        tamper = self.client.post(
            f'/admin/core/auditlog/{log.pk}/change/',
            {'action': 'TAMPER'},
            secure=True,
        )
        self.assertEqual(tamper.status_code, 403)
        delete = self.client.post(
            f'/admin/core/auditlog/{log.pk}/delete/',
            {'post': 'yes'},
            secure=True,
        )
        self.assertEqual(delete.status_code, 403)
        log.refresh_from_db()
        self.assertEqual(log.action, 'STUDENT_CREATE')

    def test_staff_migration_keeps_directors_and_superusers_only(self):
        deputy = User.objects.create_user('old_deputy', password='test-pass-not-real')
        UserProfile.objects.create(user=deputy, role='DEPUTY')
        deputy.is_staff = True
        deputy.save(update_fields=['is_staff'])

        director = User.objects.create_user('old_director', password='test-pass-not-real')
        UserProfile.objects.create(user=director, role='DIRECTOR')
        director.is_staff = False
        director.save(update_fields=['is_staff'])

        superuser = User.objects.create_superuser(
            'old_root', 'old_root@example.com', 'test-pass-not-real',
        )
        UserProfile.objects.create(user=superuser, role='CASHIER')
        superuser.is_staff = True
        superuser.save(update_fields=['is_staff'])

        _staff_migration.limit_staff_to_directors_and_superusers(apps, None)

        deputy.refresh_from_db()
        director.refresh_from_db()
        superuser.refresh_from_db()
        self.assertFalse(deputy.is_staff)
        self.assertTrue(director.is_staff)
        self.assertTrue(superuser.is_staff)
