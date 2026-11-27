import inspect
import json
from datetime import date
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import RequestFactory, TestCase

from core import admin as core_admin
from core import deputy_urls, deputy_views, views
from core.admin import StudentAdmin
from core.auth_bootstrap import ensure_groups_and_perms
from core.decorators import user_role
from core.models import AuditLog, Student
from core.services.admissions import AdmissionError, mark_student_left, update_student
from core.test_deputy_detail import BIRTH, PHONE, UPI, DetailFixture

User = get_user_model()


class LeaverFixture(DetailFixture):
    def setUp(self):
        super().setUp()
        self.term.start_date = date(2026, 1, 5)
        self.term.save(update_fields=['start_date'])
        self.today = date(2026, 11, 24)
        patcher = patch('core.forms.nairobi_today', return_value=self.today)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _leave(self, student=None):
        student = student or self.student
        return f'/deputy/students/{student.id}/leave/'

    def _post_leave(self, student=None, **overrides):
        student = student or self.student
        data = {
            'status': 'TRANSFERRED',
            'left_on': self.today.isoformat(),
        }
        data.update(overrides)
        return self.client.post(
            self._leave(student),
            data,
            secure=True,
            REMOTE_ADDR='203.0.113.24',
        )

    def _other(self, admission_no, first_name, **extra):
        fields = {
            'admission_no': admission_no,
            'first_name': first_name,
            'birth_cert_no': f'FAKE-BC-{admission_no}',
            'upi': f'FAKE-UPI-{admission_no}',
        }
        fields.update(extra)
        return self._student(**fields)


class DeputyLeaverAccessTests(LeaverFixture, TestCase):
    def test_access_matrix_for_leave(self):
        url = self._leave()
        self.client.logout()
        before = AuditLog.objects.count()
        anon = self.client.get(url, secure=True)
        self.assertEqual(anon.status_code, 302)
        self.assertIn('/accounts/login/', anon.url)
        self.assertEqual(AuditLog.objects.count(), before)

        for user in (self.head, self.cashier, self.no_profile, self.empty_role):
            self._assert_denied(user, url, 'student_leave')

        for user in (self.deputy, self.director):
            self.client.force_login(user)
            before_denied = AuditLog.objects.filter(action='ACCESS_DENIED').count()
            ok = self.client.get(url, secure=True)
            self.assertEqual(ok.status_code, 200, user.username)
            self.assertEqual(
                AuditLog.objects.filter(action='ACCESS_DENIED').count(),
                before_denied,
            )

        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'ACTIVE')
        self.assertIsNone(self.student.left_on)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_LEAVE').exists())

    def test_denied_post_does_not_change_the_student(self):
        self.client.logout()
        anon = self.client.post(self._leave(), {
            'status': 'ALUMNI',
            'left_on': self.today.isoformat(),
            'first_name': 'Stolenname',
        }, secure=True)
        self.assertEqual(anon.status_code, 302)
        self.assertIn('/accounts/login/', anon.url)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_LEAVE').exists())

        self.client.force_login(self.head)
        posted = self.client.post(self._leave(), {
            'status': 'ALUMNI',
            'left_on': self.today.isoformat(),
            'first_name': 'Stolenname',
            'contact1': '0700000099',
            'birth_cert_no': 'FAKE-BC-POSTED',
        }, secure=True)
        self.assertEqual(posted.status_code, 403)
        self.assertNotContains(posted, 'Testa', status_code=403)
        self.assertNotContains(posted, BIRTH, status_code=403)
        self.assertNotContains(posted, PHONE, status_code=403)
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'ACTIVE')
        self.assertIsNone(self.student.left_on)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_LEAVE').exists())
        log = AuditLog.objects.get(
            action='ACCESS_DENIED',
            actor=self.head,
            entity_id='student_leave',
        )
        payload = json.dumps(log.meta)
        self.assertEqual(set(log.meta), {'role', 'path'})
        self.assertEqual(log.meta['path'], self._leave())
        self.assertNotIn('Stolenname', payload)
        self.assertNotIn('0700000099', payload)
        self.assertNotIn('FAKE-BC-POSTED', payload)
        self.assertNotIn(self.today.isoformat(), payload)


class DeputyLeaverFlowTests(LeaverFixture, TestCase):
    def test_happy_path_transferred_and_alumni(self):
        alumni = self._other('2026-0002', 'Testb')
        cases = (
            ('TRANSFERRED', 'Transferred', self.deputy, self.student),
            ('ALUMNI', 'Alumni', self.director, alumni),
        )
        for status, label, user, student in cases:
            with self.subTest(status=status):
                self.client.force_login(user)
                confirm = self.client.get(self._leave(student), secure=True)
                self.assertEqual(confirm.status_code, 200)
                self.assertContains(confirm, student.admission_no)
                self.assertContains(confirm, student.first_name)
                self.assertContains(confirm, 'csrfmiddlewaretoken')
                self.assertContains(confirm, 'name="status"')
                self.assertContains(confirm, 'name="left_on"')
                self.assertContains(confirm, '>Mark as left<')
                self.assertNotContains(confirm, 'value="ACTIVE"')
                self.assertNotContains(confirm, student.birth_cert_no)
                self.assertNotContains(confirm, student.upi)
                self.assertNotContains(confirm, PHONE)
                self.assertFalse(
                    AuditLog.objects.filter(
                        action='STUDENT_LEAVE',
                        entity_id=str(student.id),
                    ).exists()
                )

                response = self._post_leave(student, status=status)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.url, self._detail(student))
                detail = self.client.get(response.url, secure=True)
                self.assertEqual(detail.status_code, 200)
                self.assertContains(
                    detail,
                    'Marked as left. The record is kept.',
                )
                self.assertContains(detail, label)
                self.assertContains(detail, self.today.isoformat())
                self.assertContains(
                    detail,
                    'This student has left. The record is kept and is not edited here.',
                )
                self.assertNotContains(detail, '>Edit student<')
                self.assertNotContains(detail, '>Mark as left<')
                self.assertNotContains(detail, 'Reinstate')

                student.refresh_from_db()
                self.assertEqual(student.status, status)
                self.assertEqual(student.left_on, self.today)
                self.assertTrue(Student.objects.filter(pk=student.pk).exists())

                log = AuditLog.objects.get(
                    action='STUDENT_LEAVE',
                    entity_id=str(student.id),
                )
                self.assertEqual(log.actor_id, user.id)
                self.assertEqual(log.entity, 'student')
                self.assertEqual(log.meta['student_id'], str(student.id))
                self.assertEqual(log.meta['admission_no'], student.admission_no)
                self.assertEqual(log.meta['role'], user_role(user))
                self.assertEqual(log.meta['status'], ['ACTIVE', status])
                self.assertEqual(log.meta['left_on'], self.today.isoformat())
                self.assertEqual(log.meta['ip'], '203.0.113.24')
                payload = json.dumps(log.meta)
                self.assertNotIn(student.birth_cert_no, payload)
                self.assertNotIn(student.upi, payload)
                self.assertNotIn(PHONE, payload)
                self.assertNotIn(UPI, payload)
                self.assertNotIn(BIRTH, payload)
                self.assertNotIn('Fake Estate', payload)
                self.assertNotIn('Parent Fakename', payload)
                self.assertNotIn(student.first_name, payload)

    def test_future_left_on_is_rejected(self):
        response = self._post_leave(left_on='2099-01-01')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Error:')
        self.assertContains(response, 'Left on cannot be in the future.')
        self.assertNotIn('2099-01-01', response.context['form'].errors['left_on'][0])
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'ACTIVE')
        self.assertIsNone(self.student.left_on)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_LEAVE').exists())

        with self.assertRaises(AdmissionError) as caught:
            mark_student_left(
                self.deputy,
                self.student,
                'TRANSFERRED',
                date(2099, 1, 1),
            )
        self.assertEqual(str(caught.exception), 'Left on cannot be in the future.')
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'ACTIVE')

    def test_left_on_before_the_enrolment_term_is_rejected(self):
        response = self._post_leave(left_on='2026-01-04')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Error:')
        self.assertContains(
            response,
            'Left on cannot be before the enrolment term started.',
        )
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'ACTIVE')
        self.assertIsNone(self.student.left_on)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_LEAVE').exists())

        boundary = self._post_leave(left_on='2026-01-05')
        self.assertEqual(boundary.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'TRANSFERRED')
        self.assertEqual(self.student.left_on, date(2026, 1, 5))

    def test_left_on_is_allowed_when_the_term_start_is_unknown(self):
        self.term.start_date = None
        self.term.save(update_fields=['start_date'])
        early = self._post_leave(left_on='2020-06-01')
        self.assertEqual(early.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'TRANSFERRED')
        self.assertEqual(self.student.left_on, date(2020, 6, 1))

        no_term = self._other(
            '2026-0003',
            'Noterm',
            term_enrolled=None,
            year_enrolled=None,
        )
        response = self._post_leave(no_term, status='ALUMNI', left_on='2020-06-01')
        self.assertEqual(response.status_code, 302)
        no_term.refresh_from_db()
        self.assertEqual(no_term.status, 'ALUMNI')
        self.assertEqual(no_term.left_on, date(2020, 6, 1))
        self.assertIsNone(no_term.term_enrolled_id)

    def test_active_status_is_rejected_as_a_leave_choice(self):
        response = self._post_leave(status='ACTIVE')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Error:')
        self.assertContains(response, 'Status must be Transferred or Alumni.')
        self.assertNotIn('ACTIVE', response.context['form'].errors['status'][0])
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'ACTIVE')
        self.assertIsNone(self.student.left_on)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_LEAVE').exists())

        with self.assertRaises(AdmissionError) as caught:
            mark_student_left(self.deputy, self.student, 'ACTIVE', self.today)
        self.assertEqual(
            str(caught.exception),
            'Status must be Transferred or Alumni.',
        )
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'ACTIVE')
        self.assertIsNone(self.student.left_on)

    def test_already_left_student_cannot_be_left_again(self):
        first = self._post_leave(status='TRANSFERRED', left_on='2026-06-01')
        self.assertEqual(first.status_code, 302)
        again = self._post_leave(status='ALUMNI', left_on='2026-07-01')
        self.assertEqual(again.status_code, 200)
        self.assertContains(again, 'This student has already left. The record is kept.')
        self.assertNotContains(again, 'name="left_on"')
        self.assertNotContains(again, 'name="status"')
        self.assertNotContains(again, 'Reinstate')
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'TRANSFERRED')
        self.assertEqual(self.student.left_on, date(2026, 6, 1))
        self.assertEqual(AuditLog.objects.filter(action='STUDENT_LEAVE').count(), 1)

        with self.assertRaises(AdmissionError) as caught:
            mark_student_left(
                self.director,
                self.student,
                'ALUMNI',
                date(2026, 7, 1),
            )
        self.assertEqual(
            str(caught.exception),
            'Only an active student can be marked as left.',
        )
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'TRANSFERRED')
        self.assertEqual(self.student.left_on, date(2026, 6, 1))
        self.assertEqual(AuditLog.objects.filter(action='STUDENT_LEAVE').count(), 1)
        self.assertTrue(Student.objects.filter(pk=self.student.pk).exists())

    def test_leaver_is_hidden_from_lists_and_detail_remains(self):
        self.student.boarding_status = 'BOARDING'
        self.student.save(update_fields=['boarding_status'])
        stay = self._other(
            '2026-0002',
            'Staykid',
            birth_cert_no='',
            upi='',
            boarding_status='BOARDING',
        )
        response = self._post_leave()
        self.assertEqual(response.status_code, 302)

        listed = self.client.get(
            '/deputy/class-lists/',
            {'class': str(self.grade.id)},
            secure=True,
        )
        self.assertContains(listed, 'Staykid')
        self.assertContains(listed, stay.admission_no)
        self.assertNotContains(listed, 'Testa')
        self.assertNotContains(listed, self.student.admission_no)

        boarders = self.client.get('/deputy/boarders/', secure=True)
        self.assertContains(boarders, 'Staykid')
        self.assertNotContains(boarders, 'Testa')
        self.assertNotContains(boarders, self.student.admission_no)

        detail = self.client.get(self._detail(), secure=True)
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Transferred')
        self.assertContains(detail, self.today.isoformat())
        self.assertContains(detail, self.student.admission_no)
        self.assertContains(detail, 'Testa')
        self.assertNotContains(detail, '>Edit student<')
        self.assertNotContains(detail, '>Mark as left<')
        self.assertTrue(Student.objects.filter(pk=self.student.pk).exists())
        self.assertTrue(Student.objects.filter(pk=stay.pk, status='ACTIVE').exists())

    def test_edit_is_blocked_for_a_leaver(self):
        self.assertEqual(self._post_leave().status_code, 302)
        edit = self.client.get(self._edit(), secure=True)
        self.assertEqual(edit.status_code, 302)
        self.assertEqual(edit.url, self._detail())
        followed = self.client.get(edit.url, secure=True)
        self.assertContains(followed, 'message-info')
        self.assertGreaterEqual(
            followed.content.decode().count(
                'This student has left. The record is kept and is not edited here.'
            ),
            2,
        )

        posted = self.client.post(self._edit(), {
            'first_name': 'Renamed',
            'last_name': 'Fakename',
            'contact1': '0711111111',
            'birth_cert_no': 'FAKE-BC-NEW',
        }, secure=True)
        self.assertEqual(posted.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, 'Testa')
        self.assertEqual(self.student.birth_cert_no, BIRTH)
        self.assertEqual(self.student.contact1, PHONE)
        self.assertEqual(self.student.status, 'TRANSFERRED')
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_UPDATE').exists())

        with self.assertRaises(AdmissionError) as caught:
            update_student(self.deputy, self.student, first_name='Renamed')
        self.assertEqual(str(caught.exception), 'Only an active student can be edited.')
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, 'Testa')

    def test_leave_rolls_back_when_the_audit_row_fails(self):
        with patch(
            'core.services.admissions.AuditLog.objects.create',
            side_effect=RuntimeError('audit failed'),
        ):
            with self.assertRaises(RuntimeError):
                mark_student_left(
                    self.deputy,
                    self.student,
                    'ALUMNI',
                    self.today,
                    ip='203.0.113.24',
                )
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'ACTIVE')
        self.assertIsNone(self.student.left_on)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_LEAVE').exists())
        self.assertTrue(Student.objects.filter(pk=self.student.pk).exists())


class DeputyLeaverDeleteTests(LeaverFixture, TestCase):
    def test_no_delete_path(self):
        ensure_groups_and_perms(sender=None)
        deputy = User.objects.get(pk=self.deputy.pk)
        codes = set(
            Group.objects.get(name='DEPUTY').permissions.values_list(
                'codename', flat=True,
            )
        )
        self.assertIn('view_student', codes)
        self.assertNotIn('delete_student', codes)
        self.assertNotIn('add_student', codes)
        self.assertNotIn('change_student', codes)
        self.assertFalse(deputy.has_perm('core.delete_student'))

        for pattern in deputy_urls.urlpatterns:
            self.assertNotIn('delete', str(pattern.pattern))
        for module in (deputy_views, views, core_admin):
            self.assertNotIn('.delete(', inspect.getsource(module))

        self.client.force_login(self.deputy)
        for suffix in ('delete', 'reinstate'):
            for method in ('get', 'post'):
                response = getattr(self.client, method)(
                    f'/deputy/students/{self.student.id}/{suffix}/',
                    secure=True,
                )
                self.assertEqual(response.status_code, 404, (method, suffix))
        self.assertTrue(Student.objects.filter(pk=self.student.pk).exists())

        student_admin = admin.site._registry[Student]
        self.assertIsInstance(student_admin, StudentAdmin)
        request = RequestFactory().get('/admin/core/student/')
        superuser = User.objects.create_superuser(
            'leaver_root', 'leaver_root@example.com', 'test-pass-not-real',
        )
        for user in (deputy, self.director, superuser):
            request.user = user
            self.assertFalse(
                student_admin.has_delete_permission(request, self.student),
                user.username,
            )
            self.assertNotIn('delete_selected', student_admin.get_actions(request))

        self.client.force_login(superuser)
        change = self.client.get(
            f'/admin/core/student/{self.student.pk}/change/',
            secure=True,
        )
        self.assertEqual(change.status_code, 200)
        self.assertNotContains(change, 'class="deletelink"')
        self.assertNotContains(
            change,
            f'/admin/core/student/{self.student.pk}/delete/',
        )
        deleted = self.client.post(
            f'/admin/core/student/{self.student.pk}/delete/',
            {'post': 'yes'},
            secure=True,
        )
        self.assertEqual(deleted.status_code, 403)
        self.assertTrue(Student.objects.filter(pk=self.student.pk).exists())
        self.assertEqual(Student.objects.get(pk=self.student.pk).status, 'ACTIVE')

        self.client.force_login(self.director)
        director_delete = self.client.post(
            f'/admin/core/student/{self.student.pk}/delete/',
            {'post': 'yes'},
            secure=True,
        )
        self.assertEqual(director_delete.status_code, 403)

        deputy.is_staff = True
        deputy.save(update_fields=['is_staff'])
        self.client.force_login(deputy)
        deputy_delete = self.client.post(
            f'/admin/core/student/{self.student.pk}/delete/',
            {'post': 'yes'},
            secure=True,
        )
        self.assertEqual(deputy_delete.status_code, 403)
        self.student.refresh_from_db()
        self.assertEqual(self.student.status, 'ACTIVE')
        self.assertEqual(Student.objects.filter(pk=self.student.pk).count(), 1)
