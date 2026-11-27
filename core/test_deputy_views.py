import json
import re
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import SimpleTestCase, TestCase

from core.decorators import user_role
from core.deputy_views import PAGE_SIZE
from core.forms import DUPLICATE_MESSAGE, StudentRegistrationForm, nairobi_today
from core.models import AcademicYear, AuditLog, ClassLevel, Student, Term, UserProfile
from core.services.admissions import AdmissionError, create_student
from core.services.phones import PhoneError, mask_phone, normalize_phone

User = get_user_model()


def _years_before(day, years):
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


class PhoneTests(SimpleTestCase):
    def test_normalises_accepted_shapes(self):
        cases = {
            '0700000000': '+254700000000',
            '0100000000': '+254100000000',
            '+254700000000': '+254700000000',
            '+254100000000': '+254100000000',
            '254700000000': '+254700000000',
            '254100000000': '+254100000000',
            '07 0000-0000': '+254700000000',
            '  +254 100 000 000  ': '+254100000000',
            '254-711-111-111': '+254711111111',
            '01-0000-0000': '+254100000000',
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_phone(raw), expected)

    def test_rejects_other_shapes_without_echoing_them(self):
        for raw in (
            '',
            '   ',
            None,
            '12345',
            '0800000000',
            '070000000',
            '07000000000',
            '+254800000000',
            '+2540700000000',
            'abcdefghij',
            '700000000',
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(PhoneError) as caught:
                    normalize_phone(raw)
                shown = '' if raw is None else str(raw).strip()
                if shown:
                    self.assertNotIn(shown, str(caught.exception))

    def test_mask_shows_prefix_and_last_three_digits_only(self):
        self.assertEqual(mask_phone('+254712345678'), '07xx xxx 678')
        self.assertEqual(mask_phone('0712345678'), '07xx xxx 678')
        self.assertEqual(mask_phone('0112345678'), '01xx xxx 678')
        self.assertEqual(mask_phone('07 0000 0123'), '07xx xxx 123')
        masked = mask_phone('+254712345678')
        self.assertNotIn('12345', masked)
        self.assertNotIn('7123', masked)
        self.assertEqual(mask_phone(''), '')
        self.assertEqual(mask_phone(None), '')
        self.assertEqual(mask_phone('not-a-phone'), '')


class DeputyFixture:
    def setUp(self):
        super().setUp()
        self.deputy = self._user('deputy_fake', 'DEPUTY')
        self.director = self._user('director_fake', 'DIRECTOR')
        self.head = self._user('head_fake', 'HEAD')
        self.cashier = self._user('cashier_fake', 'CASHIER')
        self.no_profile = User.objects.create_user(
            'noprof_fake', password='test-pass-not-real',
        )
        self.empty_role = User.objects.create_user(
            'emptyrole_fake', password='test-pass-not-real',
        )
        UserProfile.objects.create(user=self.empty_role, role=None)
        self.year = AcademicYear.objects.create(name='2026')
        self.term = Term.objects.create(number=1, year=self.year)
        self.grade = ClassLevel.objects.create(section='LOWER', name='Grade 1', order=1)
        self.client.force_login(self.deputy)

    def _user(self, username, role):
        user = User.objects.create_user(username, password='test-pass-not-real')
        UserProfile.objects.create(user=user, role=role)
        return user


class DeputyAccessTests(DeputyFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.student = Student.objects.create(
            admission_no='2026-0001',
            first_name='Hiddenchild',
            last_name='Fakename',
            contact1='+254700000111',
            birth_cert_no='FAKE-BC-SECRET',
            upi='FAKE-UPI-SECRET',
        )
        self.urls = [
            ('/deputy/', 'landing'),
            ('/deputy/register/', 'register'),
            ('/deputy/class-lists/', 'class_lists'),
            ('/deputy/boarders/', 'boarders'),
            (f'/deputy/students/{self.student.id}/', 'student'),
        ]

    def test_access_matrix_and_denial_audit(self):
        denied = (self.head, self.cashier, self.no_profile, self.empty_role)
        for url, path_name in self.urls:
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

    def test_denied_page_does_not_render_the_student(self):
        self.client.force_login(self.head)
        response = self.client.get(
            f'/deputy/students/{self.student.id}/', secure=True,
        )
        self.assertEqual(response.status_code, 403)
        self.assertNotContains(response, 'Hiddenchild', status_code=403)
        self.assertNotContains(response, 'FAKE-BC-SECRET', status_code=403)
        self.assertNotContains(response, '+254700000111', status_code=403)

    def test_access_denied_audit_omits_query_string_and_post_body(self):
        self.client.force_login(self.cashier)
        listed = self.client.get(
            '/deputy/class-lists/', {'class': '0700000000'}, secure=True,
        )
        self.assertEqual(listed.status_code, 403)
        log = AuditLog.objects.get(action='ACCESS_DENIED', entity_id='class_lists')
        self.assertEqual(log.entity, 'deputy')
        self.assertEqual(log.meta['path'], '/deputy/class-lists/')
        self.assertEqual(log.meta['role'], 'CASHIER')
        self.assertNotIn('0700000000', json.dumps(log.meta))

        self.client.force_login(self.head)
        before = Student.objects.count()
        posted = self.client.post('/deputy/register/', {
            'first_name': 'Secretname',
            'last_name': 'Fakename',
            'contact1': '0700000099',
            'birth_cert_no': 'FAKE-BC-POSTED',
            'upi': 'FAKE-UPI-POSTED',
        }, secure=True)
        self.assertEqual(posted.status_code, 403)
        self.assertEqual(Student.objects.count(), before)
        body_log = AuditLog.objects.filter(action='ACCESS_DENIED', actor=self.head).get()
        payload = json.dumps(body_log.meta)
        self.assertEqual(set(body_log.meta), {'role', 'path'})
        self.assertEqual(body_log.meta['path'], '/deputy/register/')
        self.assertEqual(body_log.meta['role'], 'HEAD')
        self.assertNotIn('Secretname', payload)
        self.assertNotIn('0700000099', payload)
        self.assertNotIn('FAKE-BC-POSTED', payload)
        self.assertNotIn('FAKE-UPI-POSTED', payload)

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


class DeputyRegisterTests(DeputyFixture, TestCase):
    def _payload(self, **overrides):
        data = {
            'first_name': 'Testa',
            'middle_name': '',
            'last_name': 'Fakename',
            'dob': '2018-01-15',
            'enrollment_class': str(self.grade.id),
            'boarding_status': 'DAY',
            'term_enrolled': str(self.term.id),
            'contact1': '0700000000',
            'father_name': 'Parent Fakename',
            'mother_name': '',
            'guardian_name': '',
            'guardian_relationship': '',
            'birth_cert_no': '',
            'upi': '',
            'residence': 'Fake Estate',
            'guardian_consent_recorded': 'on',
        }
        data.update(overrides)
        return data

    def _post(self, omit=(), **overrides):
        data = self._payload(**overrides)
        for key in omit:
            data.pop(key, None)
        return self.client.post('/deputy/register/', data, secure=True)

    def _existing(self, **extra):
        fields = {
            'actor': self.deputy,
            'term_enrolled': self.term,
            'first_name': 'Hiddenchild',
            'last_name': 'Notshown',
            'middle_name': 'Hiddenmiddle',
            'dob': date(2016, 5, 5),
            'enrollment_class': self.grade,
            'boarding_status': 'DAY',
            'contact1': '0711111111',
            'father_name': 'Parent Notshown',
            'residence': 'Secret Hollow',
            'upi': '',
            'birth_cert_no': '',
        }
        fields.update(extra)
        return create_student(**fields)

    def test_register_page_states_the_privacy_notice_and_hides_system_fields(self):
        response = self.client.get('/deputy/register/', secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            'We collect these details only to register your child and manage school fees. '
            'Only the deputy head and director can see them.',
        )
        self.assertContains(response, 'estate, village or town only')
        self.assertContains(
            response,
            'Parent or guardian has agreed to this data being recorded',
        )
        self.assertContains(response, 'csrfmiddlewaretoken')
        self.assertContains(response, 'Log out')
        form = response.context['form']
        for name in (
            'admission_no',
            'year_enrolled',
            'consent_date',
            'consent_recorded_by',
            'status',
            'left_on',
        ):
            self.assertNotIn(name, form.fields)
        self.assertNotContains(response, 'name="admission_no"')
        self.assertNotContains(response, 'name="year_enrolled"')

    def test_happy_path_numbers_the_student_and_flashes_only_the_number(self):
        data = self._payload(
            middle_name='Middlename',
            contact1='07 0000-0000',
            birth_cert_no='FAKE-BC-0001',
            upi='FAKE-UPI-0001',
            residence='Fake Estate',
        )
        data['admission_no'] = '1999-0001'
        data['year_enrolled'] = '1999'
        data['consent_date'] = '1999-01-01'
        data['status'] = 'ALUMNI'
        data['left_on'] = '1999-01-01'
        response = self.client.post(
            '/deputy/register/',
            data,
            secure=True,
            REMOTE_ADDR='203.0.113.9',
        )
        student = Student.objects.get()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, f'/deputy/students/{student.id}/')
        self.assertEqual(student.admission_no, '2026-0001')
        self.assertEqual(student.year_enrolled_id, self.year.id)
        self.assertEqual(student.status, 'ACTIVE')
        self.assertIsNone(student.left_on)
        self.assertEqual(student.contact1, '+254700000000')
        self.assertEqual(student.middle_name, 'Middlename')
        self.assertTrue(student.guardian_consent_recorded)
        self.assertEqual(student.consent_date, nairobi_today())
        self.assertNotEqual(student.consent_date, date(1999, 1, 1))
        self.assertEqual(student.consent_recorded_by_id, self.deputy.id)

        detail = self.client.get(response.url, secure=True)
        self.assertContains(
            detail,
            '<li class="message">Registered. Admission number 2026-0001.</li>',
        )
        self.assertContains(detail, 'Testa')
        self.assertContains(detail, 'Middlename')
        self.assertContains(detail, '+254700000000')
        self.assertNotContains(detail, '07 0000-0000')
        self.assertNotContains(detail, 'FAKE-BC-0001')
        self.assertNotContains(detail, 'FAKE-UPI-0001')
        self.assertContains(detail, 'Fake Estate')
        self.assertContains(detail, '2018-01-15')

        log = AuditLog.objects.get(action='STUDENT_CREATE')
        payload = json.dumps(log.meta)
        self.assertEqual(log.meta['admission_no'], '2026-0001')
        self.assertEqual(log.meta['ip'], '203.0.113.9')
        self.assertEqual(log.meta['role'], 'DEPUTY')
        self.assertIn('contact1', log.meta['sensitive_changed'])
        self.assertIn('dob', log.meta['sensitive_changed'])
        self.assertIn('upi', log.meta['sensitive_changed'])
        self.assertIn('birth_cert_no', log.meta['sensitive_changed'])
        self.assertNotIn('contact1', log.meta['fields'])
        for banned in (
            'Testa',
            'Fakename',
            'Middlename',
            'Parent Fakename',
            '2018-01-15',
            '+254700000000',
            '07 0000-0000',
            '0700000000',
            'FAKE-BC-0001',
            'FAKE-UPI-0001',
            'Fake Estate',
        ):
            self.assertNotIn(banned, payload)

    def test_director_can_register(self):
        self.client.force_login(self.director)
        response = self._post(first_name='Testb')
        self.assertEqual(response.status_code, 302)
        student = Student.objects.get()
        self.assertEqual(student.admission_no, '2026-0001')
        self.assertEqual(student.consent_recorded_by_id, self.director.id)

    def test_each_mandatory_field_is_required(self):
        fields = (
            'first_name',
            'last_name',
            'dob',
            'enrollment_class',
            'boarding_status',
            'term_enrolled',
            'contact1',
        )
        for name in fields:
            with self.subTest(field=name):
                response = self._post(**{name: ''})
                self.assertEqual(response.status_code, 200)
                self.assertIn(name, response.context['form'].errors)
                self.assertContains(response, 'Error:')
                self.assertFalse(Student.objects.exists())
                self.assertFalse(AuditLog.objects.filter(action='STUDENT_CREATE').exists())

    def test_missing_consent_is_rejected(self):
        response = self._post(omit=('guardian_consent_recorded',))
        self.assertEqual(response.status_code, 200)
        self.assertIn('guardian_consent_recorded', response.context['form'].errors)
        self.assertContains(response, 'Error:')
        self.assertFalse(Student.objects.exists())

    def test_future_and_out_of_range_ages_are_rejected(self):
        today = nairobi_today()
        cases = {
            'future': (
                (today + timedelta(days=1)).isoformat(),
                'future',
            ),
            'too_young': (
                (_years_before(today, 2) + timedelta(days=1)).isoformat(),
                'at least 2',
            ),
            'too_old': (
                _years_before(today, 19).isoformat(),
                '18 or younger',
            ),
        }
        for label, (dob, snippet) in cases.items():
            with self.subTest(label=label):
                response = self._post(dob=dob)
                self.assertEqual(response.status_code, 200)
                self.assertIn('dob', response.context['form'].errors)
                self.assertContains(response, 'Error:')
                self.assertContains(response, snippet)
                self.assertFalse(Student.objects.exists())

    @patch('core.forms.nairobi_today', return_value=date(2026, 11, 24))
    def test_age_boundaries_are_inclusive(self, _today):
        accepted = ('2024-11-24', '2008-11-24', '2008-11-23', '2007-11-25')
        for dob in accepted:
            with self.subTest(dob=dob, accepted=True):
                form = StudentRegistrationForm(data=self._payload(dob=dob))
                self.assertTrue(form.is_valid(), form.errors)
        rejected = {
            '2024-11-25': 'at least 2',
            '2026-11-24': 'at least 2',
            '2026-11-25': 'future',
            '2007-11-24': '18 or younger',
        }
        for dob, snippet in rejected.items():
            with self.subTest(dob=dob, accepted=False):
                form = StudentRegistrationForm(data=self._payload(dob=dob))
                self.assertFalse(form.is_valid())
                self.assertIn(snippet, form.errors['dob'][0])

    def test_no_guardian_is_rejected(self):
        response = self._post(father_name='', mother_name='', guardian_name='')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Error:')
        self.assertContains(response, 'father, mother, or guardian')
        self.assertFalse(Student.objects.exists())

    def test_guardian_without_relationship_is_rejected(self):
        response = self._post(
            father_name='',
            mother_name='',
            guardian_name='Guardian Fakename',
            guardian_relationship='',
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('guardian_relationship', response.context['form'].errors)
        self.assertContains(response, 'Error:')
        self.assertFalse(Student.objects.exists())

    def test_mother_alone_or_guardian_with_relationship_is_enough(self):
        mother = self._post(father_name='', mother_name='Mother Fakename')
        self.assertEqual(mother.status_code, 302)
        self.assertEqual(Student.objects.get().mother_name, 'Mother Fakename')
        Student.objects.all().delete()
        AuditLog.objects.all().delete()

        guardian = self._post(
            first_name='Testb',
            father_name='',
            mother_name='',
            guardian_name='Guardian Fakename',
            guardian_relationship='Aunt',
        )
        self.assertEqual(guardian.status_code, 302)
        student = Student.objects.get()
        self.assertEqual(student.guardian_name, 'Guardian Fakename')
        self.assertEqual(student.guardian_relationship, 'Aunt')
        self.assertEqual(student.father_name, '')

    def test_relationship_is_optional_when_a_parent_is_named(self):
        response = self._post(
            guardian_name='Guardian Fakename',
            guardian_relationship='',
        )
        self.assertEqual(response.status_code, 302)
        student = Student.objects.get()
        self.assertEqual(student.father_name, 'Parent Fakename')
        self.assertEqual(student.guardian_relationship, '')

    def test_bad_phone_is_rejected_without_echoing_it_in_the_error(self):
        samples = (
            '12345',
            '0999000000',
            '070000000',
            '+254800000000',
            'abcdefghij',
            '25470000000',
        )
        for sample in samples:
            with self.subTest(phone=sample):
                response = self._post(contact1=sample)
                self.assertEqual(response.status_code, 200)
                self.assertIn('contact1', response.context['form'].errors)
                message = response.context['form'].errors['contact1'][0]
                self.assertNotIn(sample, message)
                self.assertContains(response, 'Error:')
                self.assertFalse(Student.objects.exists())

    def test_class_choice_error_does_not_echo_the_posted_value(self):
        response = self._post(enrollment_class='0700000000')
        self.assertIn('enrollment_class', response.context['form'].errors)
        self.assertNotIn(
            '0700000000',
            response.context['form'].errors['enrollment_class'][0],
        )
        self.assertFalse(Student.objects.exists())

    def test_residence_is_limited_to_100_characters(self):
        too_long = self._post(residence='x' * 101)
        self.assertIn('residence', too_long.context['form'].errors)
        self.assertFalse(Student.objects.exists())
        accepted = StudentRegistrationForm(data=self._payload(residence='y' * 100))
        self.assertTrue(accepted.is_valid(), accepted.errors)
        self.assertEqual(accepted.cleaned_data['residence'], 'y' * 100)

    def test_duplicate_birth_cert_upi_and_name_are_blocked(self):
        self._existing(birth_cert_no='FAKE-BC-0001', upi='FAKE-UPI-0001')
        birth = self._post(
            first_name='Testa',
            last_name='Fakename',
            birth_cert_no='FAKE-BC-0001',
        )
        self._assert_duplicate_page(birth)
        self.assertNotIn('birth_cert_no', birth.context['form'].errors)

        lower = self._post(birth_cert_no='fake-bc-0001', first_name='Testb')
        self._assert_duplicate_page(lower)
        self.assertNotContains(lower, 'FAKE-BC-0001')

        upi = self._post(upi='FAKE-UPI-0001', first_name='Testc', birth_cert_no='')
        self._assert_duplicate_page(upi)
        self.assertNotIn('upi', upi.context['form'].errors)

        same_name = self._post(
            first_name='Hiddenchild',
            last_name='Notshown',
            dob='2016-05-05',
            birth_cert_no='',
            upi='',
            middle_name='',
        )
        self._assert_duplicate_page(same_name)
        self.assertNotContains(same_name, 'Hiddenmiddle')
        self.assertNotContains(same_name, 'Secret Hollow')
        self.assertNotContains(same_name, '0711111111')
        self.assertEqual(Student.objects.count(), 1)

    def test_blank_identifiers_are_not_treated_as_duplicates(self):
        first = self._post(first_name='Testa', birth_cert_no='', upi='')
        self.assertEqual(first.status_code, 302)
        second = self._post(first_name='Testb', birth_cert_no='', upi='')
        self.assertEqual(second.status_code, 302)
        self.assertEqual(Student.objects.count(), 2)

    def test_database_clash_shows_the_duplicate_message_only(self):
        with patch(
            'core.deputy_views.create_student',
            side_effect=IntegrityError(
                'UNIQUE constraint failed: core_student.upi FAKE-UPI-0001'
            ),
        ):
            response = self._post(upi='FAKE-UPI-0001')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, DUPLICATE_MESSAGE)
        self.assertContains(response, 'Error:')
        self.assertNotContains(response, 'UNIQUE')
        self.assertNotContains(response, 'Traceback')
        joined = ' '.join(response.context['form'].non_field_errors())
        self.assertNotIn('FAKE-UPI-0001', joined)
        self.assertFalse(Student.objects.exists())

    def test_admission_error_is_shown_as_a_form_error(self):
        with patch(
            'core.deputy_views.create_student',
            side_effect=AdmissionError('Enrolment term is required.'),
        ):
            response = self._post()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Error:')
        self.assertContains(response, 'Enrolment term is required.')
        self.assertNotContains(response, 'Traceback')
        self.assertFalse(Student.objects.exists())

    def _assert_duplicate_page(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, DUPLICATE_MESSAGE)
        self.assertContains(response, 'Error:')
        self.assertNotContains(response, '2026-0001')
        self.assertEqual(Student.objects.count(), 1)


class DeputyListTests(DeputyFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.other = ClassLevel.objects.create(section='LOWER', name='Grade 2', order=2)

    def _student(self, number, **extra):
        fields = {
            'admission_no': f'2026-{number:04d}',
            'first_name': f'Test{number:02d}',
            'middle_name': '',
            'last_name': 'Fakename',
            'enrollment_class': self.grade,
            'boarding_status': 'DAY',
            'status': 'ACTIVE',
            'contact1': '+254700000111',
            'dob': date(2014, 4, 4),
            'residence': 'Hidden Estate',
            'father_name': 'Secret Guardian',
            'birth_cert_no': '',
            'upi': '',
        }
        fields.update(extra)
        return Student.objects.create(**fields)

    def test_landing_counts_active_students_and_boarders_without_names(self):
        self._student(1, first_name='Hiddenchild', boarding_status='DAY')
        self._student(2, boarding_status='DAY')
        self._student(3, boarding_status='BOARDING')
        self._student(4, status='TRANSFERRED', boarding_status='BOARDING')
        self._student(5, status='ALUMNI', boarding_status='BOARDING')
        response = self.client.get('/deputy/', secure=True)
        self.assertContains(response, 'Active students: 3')
        self.assertContains(response, 'Boarders: 1')
        self.assertContains(response, 'Register a student')
        self.assertContains(response, 'Class lists')
        self.assertContains(response, 'Console')
        self.assertContains(response, 'csrfmiddlewaretoken')
        self.assertContains(response, 'action="/accounts/logout/"')
        self.assertNotContains(response, 'Hiddenchild')
        self.assertNotContains(response, '+254700000111')
        self.assertNotContains(response, 'Hidden Estate')

    def test_class_list_shows_only_active_students_of_that_class(self):
        shown = self._student(
            1,
            middle_name='Middlename',
            birth_cert_no='FAKE-BC-1111',
            upi='FAKE-UPI-1111',
            boarding_status='DAY',
        )
        boarding = self._student(2, boarding_status='BOARDING')
        self._student(3, status='TRANSFERRED', first_name='Transferred')
        self._student(4, status='ALUMNI', first_name='Alumnikid')
        self._student(5, enrollment_class=self.other, first_name='Otherclass')

        bare = self.client.get('/deputy/class-lists/', secure=True)
        self.assertContains(bare, 'Choose a class to see its active students.')
        self.assertNotContains(bare, 'Test01')
        self.assertNotContains(bare, '+254700000111')

        by_name = self.client.get(
            '/deputy/class-lists/', {'class': '0700000999'}, secure=True,
        )
        self.assertContains(by_name, 'Error: Choose a class from the list.')
        self.assertNotContains(by_name, 'Test01')
        self.assertNotContains(by_name, '0700000999')

        response = self.client.get(
            '/deputy/class-lists/', {'class': str(self.grade.id)}, secure=True,
        )
        self.assertContains(response, shown.admission_no)
        self.assertContains(response, 'Test01')
        self.assertContains(response, 'Middlename')
        self.assertContains(response, 'Fakename')
        self.assertContains(response, 'Grade 1')
        self.assertContains(response, 'Day')
        self.assertContains(response, 'Boarding')
        self.assertContains(response, f'href="/deputy/students/{shown.id}/"')
        self.assertContains(response, f'href="/deputy/students/{boarding.id}/"')
        self.assertContains(response, f'value="{self.grade.id}"')
        self.assertNotContains(response, 'Transferred')
        self.assertNotContains(response, 'Alumnikid')
        self.assertNotContains(response, 'Otherclass')
        self._assert_no_pii(response)

        other = self.client.get(
            '/deputy/class-lists/', {'class': str(self.other.id)}, secure=True,
        )
        self.assertContains(other, 'Otherclass')
        self.assertNotContains(other, 'Test01')

    def test_class_list_paginates_fifty_per_page(self):
        self.assertEqual(PAGE_SIZE, 50)
        for number in range(1, PAGE_SIZE + 2):
            self._student(number)
        self._student(90, enrollment_class=self.other, first_name='Otherclass')
        self._student(91, status='TRANSFERRED', first_name='Transferred')
        query = {'class': str(self.grade.id)}
        page1 = self.client.get('/deputy/class-lists/', query, secure=True)
        self.assertContains(page1, 'Test01')
        self.assertContains(page1, f'Test{PAGE_SIZE:02d}')
        self.assertNotContains(page1, f'Test{PAGE_SIZE + 1:02d}')
        self.assertContains(page1, f'?class={self.grade.id}&amp;page=2')
        self.assertContains(page1, f'Page 1 of 2')
        self.assertNotContains(page1, 'Otherclass')
        self.assertNotContains(page1, 'Transferred')
        self._assert_no_pii(page1)

        page2 = self.client.get(
            '/deputy/class-lists/', {**query, 'page': 2}, secure=True,
        )
        self.assertContains(page2, f'Test{PAGE_SIZE + 1:02d}')
        self.assertNotContains(page2, 'Test01')
        self.assertNotContains(page2, 'Otherclass')
        self.assertContains(page2, f'?class={self.grade.id}&amp;page=1')

    def test_boarders_are_active_boarding_students_grouped_by_class_order(self):
        early = ClassLevel.objects.create(section='ECDE', name='Early Class', order=1)
        zebra = ClassLevel.objects.create(section='LOWER', name='Zebra Class', order=1)
        alpha = ClassLevel.objects.create(section='LOWER', name='Alpha Class', order=2)
        first = self._student(
            1,
            first_name='Hereboard',
            enrollment_class=zebra,
            boarding_status='BOARDING',
            birth_cert_no='FAKE-BC-1111',
            upi='FAKE-UPI-1111',
        )
        second = self._student(
            2,
            first_name='Laterboard',
            enrollment_class=alpha,
            boarding_status='BOARDING',
        )
        self._student(
            3,
            first_name='Earlyboard',
            enrollment_class=early,
            boarding_status='BOARDING',
        )
        self._student(
            4,
            first_name='Noclasskid',
            enrollment_class=None,
            boarding_status='BOARDING',
        )
        self._student(5, first_name='Dayonly', boarding_status='DAY')
        self._student(
            6,
            first_name='Leftboard',
            status='TRANSFERRED',
            boarding_status='BOARDING',
        )
        self._student(
            7,
            first_name='Oldboard',
            status='ALUMNI',
            boarding_status='BOARDING',
        )
        response = self.client.get('/deputy/boarders/', secure=True)
        body = response.content.decode()
        self.assertLess(body.index('Early Class'), body.index('Zebra Class'))
        self.assertLess(body.index('Zebra Class'), body.index('Alpha Class'))
        self.assertLess(body.index('Alpha Class'), body.index('No class'))
        self.assertEqual(body.count('<h2>Zebra Class</h2>'), 1)
        self.assertContains(response, first.admission_no)
        self.assertContains(response, 'Hereboard')
        self.assertContains(response, 'Laterboard')
        self.assertContains(response, 'Earlyboard')
        self.assertContains(response, 'Noclasskid')
        self.assertContains(response, 'Boarding')
        self.assertContains(response, f'href="/deputy/students/{second.id}/"')
        self.assertNotContains(response, 'Dayonly')
        self.assertNotContains(response, 'Leftboard')
        self.assertNotContains(response, 'Oldboard')
        self._assert_no_pii(response)

    def test_boarders_paginate_fifty_per_page(self):
        for number in range(1, PAGE_SIZE + 2):
            self._student(number, boarding_status='BOARDING')
        self._student(90, first_name='Dayonly', boarding_status='DAY')
        page1 = self.client.get('/deputy/boarders/', secure=True)
        self.assertContains(page1, 'Test01')
        self.assertNotContains(page1, f'Test{PAGE_SIZE + 1:02d}')
        self.assertContains(page1, 'Page 1 of 2')
        self.assertContains(page1, 'href="?page=2"')
        self.assertNotContains(page1, 'Dayonly')
        self._assert_no_pii(page1)
        page2 = self.client.get('/deputy/boarders/', {'page': 2}, secure=True)
        self.assertContains(page2, f'Test{PAGE_SIZE + 1:02d}')
        self.assertNotContains(page2, 'Test01')
        self.assertNotContains(page2, 'Dayonly')

    def test_no_deputy_page_offers_csv_or_export(self):
        self._student(1, boarding_status='BOARDING')
        urls = [
            '/deputy/',
            '/deputy/register/',
            '/deputy/class-lists/',
            f'/deputy/class-lists/?class={self.grade.id}',
            '/deputy/boarders/',
            f'/deputy/students/{Student.objects.get().id}/',
            f'/deputy/students/{Student.objects.get().id}/edit/',
            f'/deputy/students/{Student.objects.get().id}/leave/',
        ]
        for url in urls:
            response = self.client.get(url, secure=True)
            self.assertEqual(response.status_code, 200, url)
            body = response.content.decode().lower()
            self.assertNotIn('csv', body, url)
            self.assertNotIn('export', body, url)
        refused = self._post_register_with_error()
        body = refused.content.decode().lower()
        self.assertNotIn('csv', body)
        self.assertNotIn('export', body)

    def _post_register_with_error(self):
        return self.client.post('/deputy/register/', {'first_name': ''}, secure=True)

    def _assert_no_pii(self, response):
        html = re.sub(
            r'name="csrfmiddlewaretoken" value="[^"]*"',
            'name="csrfmiddlewaretoken" value=""',
            response.content.decode(),
        )
        for marker in (
            '+254700000111',
            '0700000111',
            'FAKE-BC-1111',
            'FAKE-UPI-1111',
            '2014-04-04',
            'Hidden Estate',
            'Secret Guardian',
            'Date of birth',
            'Birth certificate',
            'UPI',
            'Residence',
            'Contact phone',
        ):
            self.assertNotIn(marker, html)
