import json
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.query import QuerySet
from django.test import TestCase

from core.models import AcademicYear, AuditLog, ClassLevel, Student, Term, UserProfile
from core.services.admissions import AdmissionError, allocate_admission_no, create_student
from core.services.masking import identifier_for_role, mask_identifier

User = get_user_model()


class AdmissionNumberTests(TestCase):
    def setUp(self):
        self.year = AcademicYear.objects.create(name='2026')
        self.other_year = AcademicYear.objects.create(name='2027')
        self.term = Term.objects.create(number=1, year=self.year)
        self.other_term = Term.objects.create(number=1, year=self.other_year)
        self.class_level = ClassLevel.objects.create(section='LOWER', name='Grade 1', order=1)
        self.actor = User.objects.create_user('deputy_fake', password='test-pass-not-real')
        UserProfile.objects.create(user=self.actor, role='DEPUTY')

    def _register(self, **extra):
        fields = {
            'actor': self.actor,
            'term_enrolled': self.term,
            'first_name': 'Testa',
            'last_name': 'Fakename',
            'enrollment_class': self.class_level,
            'boarding_status': 'DAY',
            'contact1': '0700000000',
            'father_name': 'Parent Fakename',
            'dob': date(2018, 1, 15),
        }
        fields.update(extra)
        return create_student(**fields)

    def test_first_of_year_is_0001_then_sequence_and_new_year_resets(self):
        first = self._register()
        second = self._register(first_name='Testb')
        third = self._register(first_name='Testc', term_enrolled=self.other_term)
        self.assertEqual(first.admission_no, '2026-0001')
        self.assertEqual(second.admission_no, '2026-0002')
        self.assertEqual(third.admission_no, '2027-0001')
        self.assertEqual(first.year_enrolled_id, self.year.id)
        self.assertEqual(third.year_enrolled_id, self.other_year.id)

    def test_legacy_numbers_are_ignored_and_max_matching_number_is_used(self):
        Student.objects.create(admission_no='LEGACY-9', first_name='Legacy', last_name='Fakename')
        Student.objects.create(admission_no='2026-12', first_name='Legacy', last_name='Fakename')
        Student.objects.create(admission_no='2026/0004', first_name='Legacy', last_name='Fakename')
        Student.objects.create(admission_no='2025-0099', first_name='Legacy', last_name='Fakename')
        Student.objects.create(admission_no='2026-0007', first_name='Legacy', last_name='Fakename')
        Student.objects.create(admission_no='2026-0002', first_name='Legacy', last_name='Fakename')
        with transaction.atomic():
            self.assertEqual(allocate_admission_no(2026), '2026-0008')
        student = self._register()
        self.assertEqual(student.admission_no, '2026-0008')

    def test_select_for_update_is_used_while_allocating(self):
        calls = {'n': 0}
        real = QuerySet.select_for_update

        def wrapped(qs, *args, **kwargs):
            calls['n'] += 1
            return real(qs, *args, **kwargs)

        with patch.object(QuerySet, 'select_for_update', wrapped):
            student = self._register()
        self.assertEqual(student.admission_no, '2026-0001')
        self.assertGreaterEqual(calls['n'], 1)

    def test_integrity_error_on_admission_no_is_retried(self):
        real_save = Student.save
        calls = {'n': 0}

        def collide_once(student, *args, **kwargs):
            calls['n'] += 1
            real_save(student, *args, **kwargs)
            if calls['n'] == 1:
                raise IntegrityError('UNIQUE constraint failed: core_student.admission_no')

        with patch.object(Student, 'save', collide_once):
            student = self._register()
        self.assertEqual(calls['n'], 2)
        self.assertEqual(student.admission_no, '2026-0001')
        self.assertEqual(Student.objects.filter(admission_no='2026-0001').count(), 1)
        self.assertEqual(AuditLog.objects.filter(action='STUDENT_CREATE').count(), 1)

    def test_integrity_error_gives_up_after_three_attempts(self):
        calls = {'n': 0}

        def always_collide(student, *args, **kwargs):
            calls['n'] += 1
            raise IntegrityError('UNIQUE constraint failed: core_student.admission_no')

        with patch.object(Student, 'save', always_collide):
            with self.assertRaises(AdmissionError) as caught:
                self._register()
        self.assertEqual(calls['n'], 3)
        self.assertIn('3', str(caught.exception))
        self.assertFalse(Student.objects.exists())
        self.assertFalse(AuditLog.objects.exists())

    def test_other_integrity_errors_are_not_retried_as_numbering(self):
        calls = {'n': 0}

        def upi_clash(student, *args, **kwargs):
            calls['n'] += 1
            raise IntegrityError('UNIQUE constraint failed: core_student.upi')

        with patch.object(Student, 'save', upi_clash):
            with self.assertRaises(IntegrityError):
                self._register(upi='FAKE-UPI-1')
        self.assertEqual(calls['n'], 1)

    def test_overflow_past_9999_is_a_clean_refusal(self):
        Student.objects.create(admission_no='2026-9999', first_name='Full', last_name='Fakename')
        with self.assertRaises(AdmissionError) as caught:
            self._register()
        message = str(caught.exception)
        self.assertIn('9999', message)
        self.assertIn('2026', message)
        self.assertIn('full', message.lower())
        self.assertEqual(Student.objects.count(), 1)

    def test_9998_still_allocates_9999(self):
        Student.objects.create(admission_no='2026-9998', first_name='Almost', last_name='Fakename')
        student = self._register()
        self.assertEqual(student.admission_no, '2026-9999')

    def test_year_enrolled_comes_from_the_term_and_cannot_be_typed(self):
        student = self._register()
        self.assertEqual(student.year_enrolled_id, self.term.year_id)
        other = AcademicYear.objects.create(name='2030')
        student.year_enrolled = other
        student.save()
        student.refresh_from_db()
        self.assertEqual(student.year_enrolled_id, self.year.id)
        with self.assertRaises(AdmissionError) as caught:
            self._register(year_enrolled=other)
        self.assertIn('year_enrolled', str(caught.exception))

    def test_term_is_required_and_year_name_must_be_four_digits(self):
        with self.assertRaises(AdmissionError) as missing:
            self._register(term_enrolled=None)
        self.assertIn('term', str(missing.exception).lower())

        bad_year = AcademicYear.objects.create(name='26-27')
        bad_term = Term.objects.create(number=1, year=bad_year)
        with self.assertRaises(AdmissionError) as bad:
            self._register(term_enrolled=bad_term)
        self.assertIn('4 digits', str(bad.exception))

        with self.assertRaises(ValidationError):
            AcademicYear(name='20-26').full_clean()
        AcademicYear(name='2031').full_clean()

    def test_blank_upi_and_birth_cert_can_repeat_but_values_cannot(self):
        self._register(first_name='Testa', upi='   ', birth_cert_no='  ')
        self._register(first_name='Testb', upi='', birth_cert_no='')
        self._register(first_name='Testc', upi='FAKE-UPI-100', birth_cert_no='FAKE-BC-100')
        with self.assertRaises(IntegrityError):
            self._register(first_name='Testd', upi='FAKE-UPI-100')
        with self.assertRaises(IntegrityError):
            self._register(first_name='Teste', birth_cert_no='FAKE-BC-100')
        self.assertEqual(Student.objects.filter(upi='').count(), 2)

    def test_audit_row_is_in_the_same_transaction_and_has_no_pii_values(self):
        student = self._register(
            birth_cert_no='FAKE-BC-0001',
            upi='FAKE-UPI-0001',
            residence='Fake Estate',
            ip='127.0.0.1',
        )
        log = AuditLog.objects.get(action='STUDENT_CREATE')
        self.assertEqual(log.actor_id, self.actor.id)
        self.assertEqual(log.entity, 'student')
        self.assertEqual(log.entity_id, str(student.id))
        self.assertEqual(log.meta['student_id'], str(student.id))
        self.assertEqual(log.meta['admission_no'], '2026-0001')
        self.assertEqual(log.meta['role'], 'DEPUTY')
        self.assertEqual(log.meta['ip'], '127.0.0.1')
        self.assertIn('contact1', log.meta['sensitive_changed'])
        self.assertIn('dob', log.meta['sensitive_changed'])
        self.assertIn('upi', log.meta['sensitive_changed'])
        self.assertNotIn('contact1', log.meta['fields'])
        payload = json.dumps(log.meta)
        self.assertNotIn('Testa', payload)
        self.assertNotIn('Fakename', payload)
        self.assertNotIn('0700000000', payload)
        self.assertNotIn('FAKE-BC-0001', payload)
        self.assertNotIn('FAKE-UPI-0001', payload)
        self.assertNotIn('Fake Estate', payload)
        self.assertNotIn('2018', payload)

        with patch(
            'core.services.admissions.AuditLog.objects.create',
            side_effect=RuntimeError('audit failed'),
        ):
            with self.assertRaises(RuntimeError):
                self._register(first_name='Testb')
        self.assertFalse(Student.objects.filter(first_name='Testb').exists())

    def test_consent_and_leaver_fields_are_stored(self):
        student = self._register(
            guardian_consent_recorded=True,
            consent_date=date(2026, 1, 2),
            consent_recorded_by=self.actor,
            status='ALUMNI',
            left_on=date(2026, 11, 1),
        )
        student.refresh_from_db()
        self.assertTrue(student.guardian_consent_recorded)
        self.assertEqual(student.consent_date, date(2026, 1, 2))
        self.assertEqual(student.consent_recorded_by_id, self.actor.id)
        self.assertEqual(student.status, 'ALUMNI')
        self.assertEqual(student.left_on, date(2026, 11, 1))
        self.assertTrue(Student.objects.filter(pk=student.pk).exists())

    def test_class_level_kwarg_is_refused(self):
        with self.assertRaises(AdmissionError) as caught:
            self._register(class_level=self.class_level)
        self.assertIn('enrollment_class', str(caught.exception))


class MaskIdentifierTests(TestCase):
    def test_mask_shows_last_three_characters(self):
        self.assertEqual(mask_identifier(None), '')
        self.assertEqual(mask_identifier(''), '')
        self.assertEqual(mask_identifier('AB'), 'AB')
        self.assertEqual(mask_identifier('ABC'), 'ABC')
        self.assertEqual(mask_identifier('ABCD'), '*BCD')
        self.assertEqual(mask_identifier('  FAKE-UPI-0001  '), '**********001')

    def test_director_sees_full_value_deputy_sees_mask_lists_see_nothing(self):
        value = 'FAKE-BC-0001'
        self.assertEqual(identifier_for_role(value, 'DIRECTOR'), value)
        self.assertEqual(identifier_for_role(value, 'DEPUTY'), mask_identifier(value))
        self.assertEqual(identifier_for_role(value, 'CASHIER'), mask_identifier(value))
        self.assertEqual(identifier_for_role(value, None), mask_identifier(value))
        self.assertEqual(identifier_for_role(value, 'DIRECTOR', on_list=True), '')
        self.assertEqual(identifier_for_role(value, 'DEPUTY', on_list=True), '')
