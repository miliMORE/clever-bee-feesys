import json
from datetime import date
from unittest.mock import patch

from django.db import IntegrityError
from django.test import TestCase

from core.decorators import user_role
from core.forms import DUPLICATE_MESSAGE
from core.models import AuditLog, ClassLevel, Student
from core.services.admissions import AdmissionError, update_student
from core.services.masking import identifier_for_role
from core.test_deputy_views import DeputyFixture

BIRTH = 'FAKE-BC-SECRET'
UPI = 'FAKE-UPI-SECRET'
PHONE = '+254700000000'


def _mask(value, role='DEPUTY'):
    return identifier_for_role(value, role)


class DetailFixture(DeputyFixture):
    def setUp(self):
        super().setUp()
        self.student = self._student()

    def _student(self, **extra):
        fields = {
            'admission_no': '2026-0001',
            'first_name': 'Testa',
            'middle_name': 'Middlename',
            'last_name': 'Fakename',
            'dob': date(2018, 1, 15),
            'birth_cert_no': BIRTH,
            'upi': UPI,
            'father_name': 'Parent Fakename',
            'mother_name': 'Mother Fakename',
            'guardian_name': 'Guardian Fakename',
            'guardian_relationship': 'Aunt',
            'contact1': PHONE,
            'residence': 'Fake Estate',
            'year_enrolled': self.year,
            'term_enrolled': self.term,
            'enrollment_class': self.grade,
            'boarding_status': 'DAY',
            'status': 'ACTIVE',
            'guardian_consent_recorded': True,
            'consent_date': date(2026, 1, 2),
            'consent_recorded_by': self.deputy,
            'left_on': None,
        }
        fields.update(extra)
        return Student.objects.create(**fields)

    def _detail(self, student=None):
        student = student or self.student
        return f'/deputy/students/{student.id}/'

    def _edit(self, student=None):
        student = student or self.student
        return f'/deputy/students/{student.id}/edit/'

    def _data(self, student=None, *, reveal=False, **overrides):
        student = student or self.student
        data = {
            'first_name': student.first_name,
            'middle_name': student.middle_name,
            'last_name': student.last_name,
            'dob': student.dob.isoformat(),
            'enrollment_class': str(student.enrollment_class_id),
            'boarding_status': student.boarding_status,
            'contact1': student.contact1,
            'father_name': student.father_name,
            'mother_name': student.mother_name,
            'guardian_name': student.guardian_name,
            'guardian_relationship': student.guardian_relationship,
            'birth_cert_no': student.birth_cert_no if reveal else '',
            'upi': student.upi if reveal else '',
            'residence': student.residence,
        }
        data.update(overrides)
        return data

    def _assert_denied(self, user, url, path_name):
        self.client.force_login(user)
        before = set(
            AuditLog.objects.filter(action='ACCESS_DENIED').values_list('pk', flat=True)
        )
        response = self.client.get(url, secure=True)
        self.assertEqual(response.status_code, 403, (user.username, url))
        created = AuditLog.objects.filter(action='ACCESS_DENIED').exclude(pk__in=before)
        self.assertEqual(created.count(), 1, (user.username, url))
        log = created.get()
        self.assertEqual(log.actor_id, user.id)
        self.assertEqual(log.entity, 'deputy')
        self.assertEqual(log.entity_id, path_name)
        self.assertEqual(log.meta['path'], url)
        self.assertEqual(log.meta['role'], user_role(user))
        self.assertEqual(set(log.meta), {'role', 'path'})
        self.assertNotIn(BIRTH, json.dumps(log.meta))
        self.assertNotIn(UPI, json.dumps(log.meta))
        self.assertNotIn(PHONE, json.dumps(log.meta))


class DeputyDetailAccessTests(DetailFixture, TestCase):
    def test_access_matrix_for_detail_and_edit(self):
        urls = (
            (self._detail(), 'student'),
            (self._edit(), 'student_edit'),
        )
        denied = (self.head, self.cashier, self.no_profile, self.empty_role)
        for url, path_name in urls:
            self.client.logout()
            before = AuditLog.objects.count()
            anon = self.client.get(url, secure=True)
            self.assertEqual(anon.status_code, 302, url)
            self.assertIn('/accounts/login/', anon.url)
            self.assertEqual(AuditLog.objects.count(), before, url)

            for user in denied:
                self._assert_denied(user, url, path_name)

            for user in (self.deputy, self.director):
                self.client.force_login(user)
                before_denied = AuditLog.objects.filter(action='ACCESS_DENIED').count()
                ok = self.client.get(url, secure=True)
                self.assertEqual(ok.status_code, 200, (user.username, url))
                self.assertEqual(
                    AuditLog.objects.filter(action='ACCESS_DENIED').count(),
                    before_denied,
                )

    def test_denied_pages_and_posts_do_not_reveal_or_change_the_student(self):
        self.client.force_login(self.head)
        detail = self.client.get(self._detail(), secure=True)
        edit = self.client.get(self._edit(), secure=True)
        self.assertEqual(detail.status_code, 403)
        self.assertEqual(edit.status_code, 403)
        for response in (detail, edit):
            self.assertNotContains(response, 'Testa', status_code=403)
            self.assertNotContains(response, BIRTH, status_code=403)
            self.assertNotContains(response, PHONE, status_code=403)

        before = Student.objects.get(pk=self.student.pk)
        posted = self.client.post(self._edit(), {
            'first_name': 'Stolenname',
            'last_name': 'Fakename',
            'contact1': '0700000099',
            'birth_cert_no': 'FAKE-BC-POSTED',
            'upi': 'FAKE-UPI-POSTED',
            'residence': 'Secret Hollow',
            'admission_no': '1999-9999',
        }, secure=True)
        self.assertEqual(posted.status_code, 403)
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, before.first_name)
        self.assertEqual(self.student.admission_no, before.admission_no)
        self.assertEqual(self.student.birth_cert_no, BIRTH)
        logs = AuditLog.objects.filter(action='ACCESS_DENIED', actor=self.head)
        self.assertTrue(logs.filter(entity_id='student_edit').exists())
        for log in logs:
            payload = json.dumps(log.meta)
            self.assertEqual(set(log.meta), {'role', 'path'})
            self.assertNotIn('Stolenname', payload)
            self.assertNotIn('0700000099', payload)
            self.assertNotIn('FAKE-BC-POSTED', payload)
            self.assertNotIn('Secret Hollow', payload)
            self.assertNotIn('1999-9999', payload)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_UPDATE').exists())


class DeputyDetailMaskTests(DetailFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.student.status = 'TRANSFERRED'
        self.student.left_on = date(2026, 3, 4)
        self.student.save(update_fields=['status', 'left_on'])

    def _make_active(self):
        self.student.status = 'ACTIVE'
        self.student.left_on = None
        self.student.save(update_fields=['status', 'left_on'])

    def test_deputy_sees_masks_phone_and_private_fields_on_detail_only(self):
        detail = self.client.get(self._detail(), secure=True)
        self.assertEqual(detail.status_code, 200)
        self._assert_detail_fields(detail)
        self.assertContains(detail, f'<dd>{_mask(BIRTH)}</dd>')
        self.assertContains(detail, f'<dd>{_mask(UPI)}</dd>')
        self.assertNotContains(detail, BIRTH)
        self.assertNotContains(detail, UPI)
        self.assertContains(
            detail,
            'This student has left. The record is kept and is not edited here.',
        )
        self.assertNotContains(detail, 'Edit student')
        self.assertNotContains(detail, 'Mark as left')

        blocked = self.client.get(self._edit(), secure=True)
        self.assertEqual(blocked.status_code, 302)
        self.assertEqual(blocked.url, self._detail())
        followed = self.client.get(blocked.url, secure=True)
        self.assertContains(followed, 'message-info')
        self.assertGreaterEqual(
            followed.content.decode().count(
                'This student has left. The record is kept and is not edited here.'
            ),
            2,
        )

        self._make_active()
        active = self.client.get(self._detail(), secure=True)
        self.assertContains(active, f'href="{self._edit()}"')
        self.assertContains(active, 'Mark as left')

        edit = self.client.get(self._edit(), secure=True)
        self.assertEqual(edit.status_code, 200)
        body = edit.content.decode()
        self.assertNotIn(BIRTH, body)
        self.assertNotIn(UPI, body)
        self.assertIn(
            f'Current value {_mask(BIRTH)}. Leave blank to keep it.',
            body,
        )
        self.assertIn(
            f'Current value {_mask(UPI)}. Leave blank to keep it.',
            body,
        )
        self.assertNotIn('name="admission_no"', body)
        self.assertNotIn('name="year_enrolled"', body)
        self.assertNotIn('name="term_enrolled"', body)
        self.assertNotIn('name="status"', body)
        self.assertNotIn('name="left_on"', body)
        self.assertNotIn('name="guardian_consent_recorded"', body)
        self.assertNotIn('name="consent_date"', body)
        self.assertNotIn('name="consent_recorded_by"', body)
        self.assertIn('csrfmiddlewaretoken', body)
        form = edit.context['form']
        for name in (
            'admission_no',
            'year_enrolled',
            'term_enrolled',
            'status',
            'left_on',
            'guardian_consent_recorded',
            'consent_date',
            'consent_recorded_by',
        ):
            self.assertNotIn(name, form.fields)
        self.assertEqual(form['birth_cert_no'].value(), '')
        self.assertEqual(form['upi'].value(), '')

    def test_director_sees_full_identifiers_on_detail_and_edit(self):
        self.client.force_login(self.director)
        detail = self.client.get(self._detail(), secure=True)
        self._assert_detail_fields(detail)
        self.assertContains(detail, f'<dd>{BIRTH}</dd>')
        self.assertContains(detail, f'<dd>{UPI}</dd>')
        self.assertNotContains(detail, 'Edit student')
        self.assertNotContains(detail, 'Mark as left')

        self._make_active()
        edit = self.client.get(self._edit(), secure=True)
        self.assertContains(edit, f'value="{BIRTH}"')
        self.assertContains(edit, f'value="{UPI}"')
        self.assertNotContains(edit, 'Leave blank to keep it.')

    def test_validation_error_does_not_put_the_stored_identifier_back(self):
        self._make_active()
        response = self.client.post(
            self._edit(),
            self._data(contact1='12345', birth_cert_no='', upi=''),
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Error:')
        self.assertNotIn('12345', response.context['form'].errors['contact1'][0])
        self.assertNotContains(response, BIRTH)
        self.assertNotContains(response, UPI)
        self.assertIn('contact1', response.context['form'].errors)
        self.student.refresh_from_db()
        self.assertEqual(self.student.birth_cert_no, BIRTH)
        self.assertEqual(self.student.contact1, PHONE)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_UPDATE').exists())

    def _assert_detail_fields(self, response):
        self.assertContains(response, '2026-0001')
        self.assertContains(response, 'Testa')
        self.assertContains(response, 'Middlename')
        self.assertContains(response, 'Fakename')
        self.assertContains(response, '2018-01-15')
        self.assertContains(response, 'Parent Fakename')
        self.assertContains(response, 'Mother Fakename')
        self.assertContains(response, 'Guardian Fakename')
        self.assertContains(response, 'Aunt')
        self.assertContains(response, f'<dd>{PHONE}</dd>')
        self.assertContains(response, 'Fake Estate')
        self.assertContains(response, '2026 T1')
        self.assertContains(response, 'Lower Primary - Grade 1')
        self.assertContains(response, 'Day')
        self.assertContains(response, 'Transferred')
        self.assertContains(response, '2026-03-04')
        self.assertContains(response, 'Yes, 2026-01-02, deputy_fake')


class DeputyEditTests(DetailFixture, TestCase):
    def test_edit_happy_path_audits_without_sensitive_values(self):
        other = ClassLevel.objects.create(section='LOWER', name='Grade 2', order=2)
        response = self.client.post(
            self._edit(),
            self._data(
                first_name='Renamed',
                father_name='Other Parent',
                enrollment_class=str(other.id),
                boarding_status='BOARDING',
                contact1='0711111111',
                dob='2017-06-01',
                residence='Other Estate',
                birth_cert_no='',
                upi='',
            ),
            secure=True,
            REMOTE_ADDR='203.0.113.15',
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self._detail())
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, 'Renamed')
        self.assertEqual(self.student.father_name, 'Other Parent')
        self.assertEqual(self.student.enrollment_class_id, other.id)
        self.assertEqual(self.student.boarding_status, 'BOARDING')
        self.assertEqual(self.student.contact1, '+254711111111')
        self.assertEqual(self.student.dob, date(2017, 6, 1))
        self.assertEqual(self.student.residence, 'Other Estate')
        self.assertEqual(self.student.birth_cert_no, BIRTH)
        self.assertEqual(self.student.upi, UPI)
        self.assertEqual(self.student.admission_no, '2026-0001')

        detail = self.client.get(response.url, secure=True)
        self.assertContains(detail, 'Saved.')
        self.assertEqual(detail.content.decode().count('Saved'), 1)
        self.assertContains(detail, 'icon-check')
        self.assertContains(detail, f'<dd>{_mask(BIRTH)}</dd>')
        self.assertNotContains(detail, BIRTH)
        self.assertNotContains(detail, UPI)

        log = AuditLog.objects.get(action='STUDENT_UPDATE')
        self.assertEqual(log.actor_id, self.deputy.id)
        self.assertEqual(log.entity, 'student')
        self.assertEqual(log.entity_id, str(self.student.id))
        self.assertEqual(log.meta['student_id'], str(self.student.id))
        self.assertEqual(log.meta['admission_no'], '2026-0001')
        self.assertEqual(log.meta['role'], 'DEPUTY')
        self.assertEqual(log.meta['ip'], '203.0.113.15')
        self.assertEqual(
            log.meta['changed'],
            ['boarding_status', 'enrollment_class', 'father_name', 'first_name'],
        )
        self.assertEqual(log.meta['changes']['first_name'], ['Testa', 'Renamed'])
        self.assertEqual(
            log.meta['changes']['father_name'],
            ['Parent Fakename', 'Other Parent'],
        )
        self.assertEqual(
            log.meta['changes']['enrollment_class'],
            ['Lower Primary - Grade 1', 'Lower Primary - Grade 2'],
        )
        self.assertEqual(log.meta['changes']['boarding_status'], ['DAY', 'BOARDING'])
        self.assertEqual(
            log.meta['sensitive_changed'],
            ['contact1', 'dob', 'residence'],
        )
        self.assertNotIn('birth_cert_no', log.meta['sensitive_changed'])
        self.assertNotIn('upi', log.meta['sensitive_changed'])
        payload = json.dumps(log.meta)
        for banned in (
            'Other Estate',
            'Fake Estate',
            '+254711111111',
            '+254700000000',
            '0711111111',
            '2017-06-01',
            '2018-01-15',
            BIRTH,
            UPI,
            'SECRET',
        ):
            self.assertNotIn(banned, payload)

    def test_deputy_blank_birth_cert_and_upi_keep_the_old_values(self):
        response = self.client.post(
            self._edit(),
            self._data(last_name='Newname', birth_cert_no='   ', upi=''),
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.last_name, 'Newname')
        self.assertEqual(self.student.birth_cert_no, BIRTH)
        self.assertEqual(self.student.upi, UPI)
        log = AuditLog.objects.get(action='STUDENT_UPDATE')
        self.assertEqual(log.meta['changes']['last_name'], ['Fakename', 'Newname'])
        self.assertNotIn('birth_cert_no', log.meta['sensitive_changed'])
        self.assertNotIn('upi', log.meta['sensitive_changed'])
        payload = json.dumps(log.meta)
        self.assertNotIn(BIRTH, payload)
        self.assertNotIn(UPI, payload)

        typed = self.client.post(
            self._edit(),
            self._data(
                student=self.student,
                birth_cert_no='FAKE-BC-NEW',
                upi='',
            ),
            secure=True,
        )
        self.assertEqual(typed.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.birth_cert_no, 'FAKE-BC-NEW')
        self.assertEqual(self.student.upi, UPI)
        replaced = AuditLog.objects.filter(action='STUDENT_UPDATE').latest('at')
        self.assertIn('birth_cert_no', replaced.meta['sensitive_changed'])
        self.assertNotIn('FAKE-BC-NEW', json.dumps(replaced.meta))
        self.assertNotIn(BIRTH, json.dumps(replaced.meta))

    def test_duplicate_check_excludes_the_student_itself(self):
        self.client.force_login(self.director)
        kept = self.client.post(
            self._edit(),
            self._data(reveal=True, residence='Other Estate'),
            secure=True,
        )
        self.assertEqual(kept.status_code, 302, kept.content)
        self.student.refresh_from_db()
        self.assertEqual(self.student.residence, 'Other Estate')
        self.assertEqual(self.student.birth_cert_no, BIRTH)
        self.assertEqual(self.student.upi, UPI)
        self.assertEqual(self.student.first_name, 'Testa')
        self.assertEqual(self.student.dob, date(2018, 1, 15))

        self._student(
            admission_no='2026-0002',
            first_name='Otherchild',
            birth_cert_no='FAKE-BC-TAKEN',
            upi='FAKE-UPI-TAKEN',
        )
        clash = self.client.post(
            self._edit(),
            self._data(
                reveal=True,
                birth_cert_no='FAKE-BC-TAKEN',
                residence='Other Estate',
            ),
            secure=True,
        )
        self.assertEqual(clash.status_code, 200)
        self.assertContains(clash, DUPLICATE_MESSAGE)
        self.assertContains(clash, 'Error:')
        self.student.refresh_from_db()
        self.assertEqual(self.student.birth_cert_no, BIRTH)
        self.assertEqual(Student.objects.filter(birth_cert_no='FAKE-BC-TAKEN').count(), 1)

    def test_admission_no_cannot_be_changed_by_post_tampering(self):
        other_year_id = self.year.id
        response = self.client.post(
            self._edit(),
            self._data(
                first_name='Renamed',
                admission_no='1999-9999',
                year_enrolled=str(other_year_id),
                term_enrolled='1999-9999',
                status='ALUMNI',
                left_on='1999-01-01',
                guardian_consent_recorded='',
                consent_date='1999-01-01',
                consent_recorded_by=str(self.director.id),
            ),
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, 'Renamed')
        self.assertEqual(self.student.admission_no, '2026-0001')
        self.assertEqual(self.student.year_enrolled_id, self.year.id)
        self.assertEqual(self.student.term_enrolled_id, self.term.id)
        self.assertEqual(self.student.status, 'ACTIVE')
        self.assertIsNone(self.student.left_on)
        self.assertTrue(self.student.guardian_consent_recorded)
        self.assertEqual(self.student.consent_date, date(2026, 1, 2))
        self.assertEqual(self.student.consent_recorded_by_id, self.deputy.id)
        log = AuditLog.objects.get(action='STUDENT_UPDATE')
        self.assertNotIn('1999-9999', json.dumps(log.meta))
        self.assertNotIn('admission_no', log.meta['changed'])

        with self.assertRaises(AdmissionError):
            update_student(
                self.deputy,
                self.student,
                admission_no='1999-9999',
                first_name='Hacked',
            )
        self.student.refresh_from_db()
        self.assertEqual(self.student.admission_no, '2026-0001')
        self.assertEqual(self.student.first_name, 'Renamed')

    def test_no_change_post_writes_no_audit_row(self):
        response = self.client.post(self._edit(), self._data(), secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self._detail())
        detail = self.client.get(response.url, secure=True)
        self.assertContains(detail, 'No changes.')
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_UPDATE').exists())
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, 'Testa')
        self.assertEqual(self.student.birth_cert_no, BIRTH)
        self.assertEqual(self.student.contact1, PHONE)

        self.client.force_login(self.director)
        again = self.client.post(
            self._edit(),
            self._data(reveal=True),
            secure=True,
        )
        self.assertEqual(again.status_code, 302)
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_UPDATE').exists())
        followed = self.client.get(again.url, secure=True)
        self.assertContains(followed, 'No changes.')

    def test_edit_reuses_age_and_guardian_rules(self):
        future = self.client.post(
            self._edit(),
            self._data(dob='2099-01-01'),
            secure=True,
        )
        self.assertEqual(future.status_code, 200)
        self.assertContains(future, 'Error:')
        self.assertContains(future, 'future')
        self.assertNotContains(future, BIRTH)

        missing = self.client.post(
            self._edit(),
            self._data(father_name='', mother_name='', guardian_name=''),
            secure=True,
        )
        self.assertEqual(missing.status_code, 200)
        self.assertContains(missing, 'father, mother, or guardian')
        self.student.refresh_from_db()
        self.assertEqual(self.student.father_name, 'Parent Fakename')
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_UPDATE').exists())

    def test_database_clash_shows_the_duplicate_message_only(self):
        with patch(
            'core.deputy_views.update_student',
            side_effect=IntegrityError(
                'UNIQUE constraint failed: core_student.upi FAKE-UPI-SECRET'
            ),
        ):
            response = self.client.post(
                self._edit(),
                self._data(first_name='Renamed'),
                secure=True,
            )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, DUPLICATE_MESSAGE)
        self.assertContains(response, 'Error:')
        self.assertNotContains(response, 'UNIQUE')
        self.assertNotContains(response, 'Traceback')
        self.assertNotContains(response, UPI)
        self.assertNotContains(response, BIRTH)
        joined = ' '.join(response.context['form'].non_field_errors())
        self.assertNotIn(UPI, joined)
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, 'Testa')

    def test_update_rolls_back_when_the_audit_row_fails(self):
        with patch(
            'core.services.admissions.AuditLog.objects.create',
            side_effect=RuntimeError('audit failed'),
        ):
            with self.assertRaises(RuntimeError):
                update_student(
                    self.deputy,
                    self.student,
                    first_name='Renamed',
                    residence='Other Estate',
                )
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, 'Testa')
        self.assertEqual(self.student.residence, 'Fake Estate')
        self.assertFalse(AuditLog.objects.filter(action='STUDENT_UPDATE').exists())
