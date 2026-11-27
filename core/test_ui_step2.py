import re
from datetime import date

from django.test import TestCase

from core.models import ClassLevel, Student
from core.services.masking import identifier_for_role
from core.test_deputy_views import DeputyFixture

BIRTH = 'FAKE-BC-SECRET'
UPI = 'FAKE-UPI-SECRET'
PHONE = '+254700000000'

LIST_COLUMNS = (
    'Admission number',
    'Name',
    'Class',
    'Day or boarding',
)

DETAIL_LABELS = (
    'Admission number',
    'First name',
    'Middle name',
    'Last name',
    'Date of birth',
    'Birth certificate number',
    'UPI',
    "Father's name",
    "Mother's name",
    "Guardian's name",
    'Guardian relationship',
    'Contact phone',
    'Residence',
    'Year enrolled',
    'Term enrolled',
    'Class',
    'Day or boarding',
    'Status',
    'Left on',
    'Consent',
)

REGISTER_NAMES = (
    'first_name',
    'middle_name',
    'last_name',
    'dob',
    'enrollment_class',
    'boarding_status',
    'term_enrolled',
    'contact1',
    'father_name',
    'mother_name',
    'guardian_name',
    'guardian_relationship',
    'residence',
    'birth_cert_no',
    'upi',
    'guardian_consent_recorded',
)

REGISTER_HEADINGS = (
    'Child',
    'Enrolment',
    'Family and contact',
    'Optional identifiers',
    'Consent',
)

PRIVACY_SENTENCE = (
    'We collect these details only to register your child and manage school fees. '
    'Only the deputy head and director can see them.'
)

OPTIONAL_HELP = 'Optional. Only fill these in if the school needs them.'


def _tables(html):
    return re.findall(r'<table\b[^>]*>(.*?)</table>', html, re.S)


def _headers(table):
    found = re.findall(r'<th\b[^>]*>(.*?)</th>', table, re.S)
    return [re.sub(r'<[^>]+>', '', cell).strip() for cell in found]


def _input_tag(html, name):
    match = re.search(
        rf'<(?:input|select|textarea)\b[^>]*name="{re.escape(name)}"[^>]*>',
        html,
    )
    return None if match is None else match.group(0)


class DeputyUiStep2Tests(DeputyFixture, TestCase):
    def _student(self, number, **extra):
        fields = {
            'admission_no': f'2026-{number:04d}',
            'first_name': f'Kid{number:02d}',
            'middle_name': '',
            'last_name': 'Fakename',
            'enrollment_class': self.grade,
            'boarding_status': 'DAY',
            'status': 'ACTIVE',
            'contact1': '+254799988877',
            'dob': date(2014, 4, 4),
            'residence': 'Hidden Estate',
            'father_name': 'Secret Guardian',
            'guardian_name': 'Hidden Guardian',
            'birth_cert_no': f'FAKE-BC-{number:04d}',
            'upi': f'FAKE-UPI-{number:04d}',
        }
        fields.update(extra)
        return Student.objects.create(**fields)

    def _class_list(self, level=None):
        level = self.grade if level is None else level
        return self.client.get(
            '/deputy/class-lists/',
            {'class': str(level.id)},
            secure=True,
        )

    def test_p1_list_columns_and_no_extra_values(self):
        shown = self._student(1, middle_name='Middlename', boarding_status='DAY')
        boarder = self._student(2, boarding_status='BOARDING', contact1='+254711100022')
        self._student(3, status='TRANSFERRED', first_name='Gonexfer')
        self._student(4, status='ALUMNI', first_name='Gonealum')

        pages = (
            self._class_list(),
            self.client.get('/deputy/boarders/', secure=True),
        )
        for response in pages:
            self.assertEqual(response.status_code, 200)
            html = response.content.decode()
            tables = _tables(html)
            self.assertGreaterEqual(len(tables), 1)
            for table in tables:
                self.assertEqual(tuple(_headers(table)), LIST_COLUMNS)
            for marker in (
                shown.contact1,
                boarder.contact1,
                '2014-04-04',
                shown.birth_cert_no,
                shown.upi,
                boarder.birth_cert_no,
                boarder.upi,
                'Secret Guardian',
                'Hidden Guardian',
                'Hidden Estate',
                'Gonexfer',
                'Gonealum',
                'badge-active',
                'badge-transferred',
                'badge-alumni',
                '>Active<',
                '>Transferred<',
                '>Alumni<',
            ):
                self.assertNotIn(marker, html, marker)

    def test_p1_table_scroll_region_keeps_the_admission_link(self):
        day = self._student(1)
        boarder = self._student(2, boarding_status='BOARDING')
        pages = (
            (self._class_list(), 'Class list', day),
            (self.client.get('/deputy/boarders/', secure=True), 'Boarders', boarder),
        )
        for response, label, student in pages:
            html = response.content.decode()
            self.assertIn('class="table-wrap"', html)
            self.assertIn('tabindex="0"', html)
            self.assertIn('role="region"', html)
            self.assertIn(f'aria-label="{label}"', html)
            self.assertIn(
                f'href="/deputy/students/{student.id}/">{student.admission_no}</a>',
                html,
            )

    def test_p2_badges_style_only_values_already_shown(self):
        day = self._student(1, boarding_status='DAY')
        boarder = self._student(2, boarding_status='BOARDING')
        transferred = self._student(
            3,
            status='TRANSFERRED',
            boarding_status='BOARDING',
            first_name='Gonexfer',
        )
        alumni = self._student(
            4,
            status='ALUMNI',
            boarding_status='DAY',
            first_name='Gonealum',
        )

        class_list = self._class_list().content.decode()
        boarders = self.client.get('/deputy/boarders/', secure=True).content.decode()
        for html in (class_list, boarders):
            self.assertNotIn('badge-active', html)
            self.assertNotIn('badge-transferred', html)
            self.assertNotIn('badge-alumni', html)
            self.assertNotIn(transferred.admission_no, html)
            self.assertNotIn(alumni.admission_no, html)
            self.assertNotIn('Gonexfer', html)
            self.assertNotIn('Gonealum', html)

        self.assertIn('badge-day', class_list)
        self.assertIn('icon-sun', class_list)
        self.assertIn('>Day<', class_list)
        self.assertIn('badge-boarding', class_list)
        self.assertIn('icon-house', class_list)
        self.assertIn('>Boarding<', class_list)
        self.assertIn(day.admission_no, class_list)
        self.assertIn(boarder.admission_no, class_list)

        self.assertIn(boarder.admission_no, boarders)
        self.assertNotIn(day.admission_no, boarders)
        self.assertIn('badge-boarding', boarders)
        self.assertIn('>Boarding<', boarders)
        self.assertNotIn('badge-day', boarders)

        active_detail = self.client.get(
            f'/deputy/students/{day.id}/', secure=True,
        ).content.decode()
        self.assertIn('badge-active', active_detail)
        self.assertIn('icon-check', active_detail)
        self.assertIn('>Active<', active_detail)
        self.assertIn('badge-day', active_detail)
        self.assertIn('>Day<', active_detail)

        transferred_detail = self.client.get(
            f'/deputy/students/{transferred.id}/', secure=True,
        ).content.decode()
        self.assertIn('badge-transferred', transferred_detail)
        self.assertIn('icon-arrow', transferred_detail)
        self.assertIn('>Transferred<', transferred_detail)
        self.assertNotIn('badge-active', transferred_detail)

        alumni_detail = self.client.get(
            f'/deputy/students/{alumni.id}/', secure=True,
        ).content.decode()
        self.assertIn('badge-alumni', alumni_detail)
        self.assertIn('icon-mortarboard', alumni_detail)
        self.assertIn('>Alumni<', alumni_detail)
        self.assertIn('badge-day', alumni_detail)

    def test_p3_register_sections_notice_and_consent(self):
        response = self.client.get('/deputy/register/', secure=True)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        form = response.context['form']

        cursor = 0
        for heading in REGISTER_HEADINGS:
            found = html.index(f'<legend>{heading}</legend>', cursor)
            self.assertGreater(found, cursor - 1)
            cursor = found + 1
        self.assertEqual(
            tuple(re.findall(r'<legend>([^<]+)</legend>', html)),
            REGISTER_HEADINGS,
        )

        self.assertIn('Privacy notice', html)
        self.assertIn('icon-info', html)
        self.assertIn(PRIVACY_SENTENCE, html)
        self.assertIn(OPTIONAL_HELP, html)
        self.assertIn('Give at least one of the father, mother, or guardian.', html)

        submit_at = html.index('>Register student<')
        self.assertLess(html.index('Privacy notice'), submit_at)
        self.assertLess(html.index(PRIVACY_SENTENCE), submit_at)
        self.assertLess(html.index('name="guardian_consent_recorded"'), submit_at)

        consent = _input_tag(html, 'guardian_consent_recorded')
        self.assertIsNotNone(consent)
        self.assertIn('type="checkbox"', consent)
        self.assertNotIn('checked', consent)

        for name in ('birth_cert_no', 'upi'):
            tag = _input_tag(html, name)
            self.assertIsNotNone(tag)
            self.assertNotIn('required', tag)
            self.assertFalse(form.fields[name].required)
        self.assertTrue(form.fields['guardian_consent_recorded'].required)

        form_html = re.search(
            r'<form method="post" action="/deputy/register/"[^>]*>.*?</form>',
            html,
            re.S,
        ).group(0)
        names = [
            name for name in re.findall(r'name="([^"]+)"', form_html)
            if name != 'csrfmiddlewaretoken'
        ]
        self.assertEqual(tuple(names), REGISTER_NAMES)
        self.assertEqual(set(names), set(form.fields))

    def test_p4_edit_keeps_masking_and_phone(self):
        student = Student.objects.create(
            admission_no='2026-0001',
            first_name='Testa',
            middle_name='Middlename',
            last_name='Fakename',
            dob=date(2018, 1, 15),
            birth_cert_no=BIRTH,
            upi=UPI,
            contact1=PHONE,
            father_name='Parent Fakename',
            enrollment_class=self.grade,
            boarding_status='DAY',
            status='ACTIVE',
            residence='Fake Estate',
        )
        edit = self.client.get(f'/deputy/students/{student.id}/edit/', secure=True)
        self.assertEqual(edit.status_code, 200)
        body = edit.content.decode()
        self.assertNotIn(BIRTH, body)
        self.assertNotIn(UPI, body)
        for name in ('birth_cert_no', 'upi'):
            tag = _input_tag(body, name)
            self.assertIsNotNone(tag)
            self.assertNotIn('value="', tag)
        phone = _input_tag(body, 'contact1')
        self.assertIn(f'value="{PHONE}"', phone)
        self.assertIn('07 or 01, or +254. Spaces and dashes are fine.', body)
        self.assertIn(
            f'Current value {identifier_for_role(BIRTH, "DEPUTY")}. Leave blank to keep it.',
            body,
        )
        self.assertIn(
            f'Current value {identifier_for_role(UPI, "DEPUTY")}. Leave blank to keep it.',
            body,
        )
        self.assertIn(OPTIONAL_HELP, body)
        self.assertEqual(
            tuple(re.findall(r'<legend>([^<]+)</legend>', body)),
            ('Child', 'Enrolment', 'Family and contact', 'Optional identifiers'),
        )
        self.assertNotIn('name="guardian_consent_recorded"', body)
        self.assertNotIn('name="term_enrolled"', body)

        self.client.force_login(self.director)
        director = self.client.get(f'/deputy/students/{student.id}/edit/', secure=True)
        director_body = director.content.decode()
        self.assertIn(f'value="{BIRTH}"', _input_tag(director_body, 'birth_cert_no'))
        self.assertIn(f'value="{UPI}"', _input_tag(director_body, 'upi'))
        self.assertIn(f'value="{PHONE}"', _input_tag(director_body, 'contact1'))
        self.assertNotIn('Leave blank to keep it.', director_body)

    def test_p5_empty_states_and_register_flash_have_no_names(self):
        parked = self._student(1, first_name='Parkedkid', boarding_status='DAY')
        empty = ClassLevel.objects.create(section='LOWER', name='Empty Class', order=9)
        self._student(
            2,
            first_name='Leaverhidden',
            enrollment_class=empty,
            status='TRANSFERRED',
            boarding_status='BOARDING',
        )

        bare = self.client.get('/deputy/class-lists/', secure=True)
        self.assertContains(bare, 'Choose a class to see its active students.')
        self.assertNotContains(bare, 'Register a student')
        self.assertNotContains(bare, 'Parkedkid')

        empty_class = self._class_list(empty)
        empty_html = empty_class.content.decode()
        self.assertContains(empty_class, 'No active students in this class.')
        self.assertIn('href="/deputy/register/"', empty_html)
        self.assertIn('>Register a student</a>', empty_html)
        self.assertNotIn('Parkedkid', empty_html)
        self.assertNotIn('Leaverhidden', empty_html)
        self.assertNotIn(parked.contact1, empty_html)
        self.assertNotIn('2014-04-04', empty_html)

        boarders = self.client.get('/deputy/boarders/', secure=True)
        boarders_html = boarders.content.decode()
        self.assertContains(boarders, 'No active boarders.')
        self.assertIn('>Register a student</a>', boarders_html)
        self.assertNotIn('Parkedkid', boarders_html)
        self.assertNotIn('Leaverhidden', boarders_html)
        self.assertNotIn(parked.birth_cert_no, boarders_html)

        response = self.client.post('/deputy/register/', {
            'first_name': 'Testa',
            'middle_name': 'Middlename',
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
            'birth_cert_no': 'FAKE-BC-FLASH',
            'upi': 'FAKE-UPI-FLASH',
            'residence': 'Flash Estate',
            'guardian_consent_recorded': 'on',
        }, secure=True)
        self.assertEqual(response.status_code, 302)
        student = Student.objects.get(first_name='Testa')
        detail = self.client.get(response.url, secure=True)
        flash = re.search(r'<ul class="messages">(.*?)</ul>', detail.content.decode(), re.S)
        self.assertIsNotNone(flash)
        block = flash.group(1)
        self.assertIn(f'Registered. Admission number {student.admission_no}.', block)
        for marker in (
            'Testa',
            'Middlename',
            'Fakename',
            'Parent Fakename',
            'FAKE-BC-FLASH',
            'FAKE-UPI-FLASH',
            'Flash Estate',
            '+254700000000',
            '0700000000',
            '2018-01-15',
        ):
            self.assertNotIn(marker, block)

    def test_p6_detail_labels_and_masked_identifiers(self):
        student = Student.objects.create(
            admission_no='2026-0001',
            first_name='Testa',
            middle_name='Middlename',
            last_name='Fakename',
            dob=date(2018, 1, 15),
            birth_cert_no=BIRTH,
            upi=UPI,
            father_name='Parent Fakename',
            mother_name='Mother Fakename',
            guardian_name='Guardian Fakename',
            guardian_relationship='Aunt',
            contact1=PHONE,
            residence='Fake Estate',
            year_enrolled=self.year,
            term_enrolled=self.term,
            enrollment_class=self.grade,
            boarding_status='DAY',
            status='TRANSFERRED',
            guardian_consent_recorded=True,
            consent_date=date(2026, 1, 2),
            consent_recorded_by=self.deputy,
            left_on=date(2026, 3, 4),
        )
        detail = self.client.get(f'/deputy/students/{student.id}/', secure=True)
        html = detail.content.decode()
        self.assertEqual(
            tuple(re.findall(r'<dt>([^<]*)</dt>', html)),
            DETAIL_LABELS,
        )
        self.assertIn(f'<dd>{identifier_for_role(BIRTH, "DEPUTY")}</dd>', html)
        self.assertIn(f'<dd>{identifier_for_role(UPI, "DEPUTY")}</dd>', html)
        self.assertNotIn(BIRTH, html)
        self.assertNotIn(UPI, html)
        self.assertIn(f'<dd>{PHONE}</dd>', html)
        self.assertIn('badge-transferred', html)
        self.assertIn('>Transferred<', html)
        self.assertIn('>Day<', html)

        self.client.force_login(self.director)
        director = self.client.get(f'/deputy/students/{student.id}/', secure=True)
        director_html = director.content.decode()
        self.assertIn(f'<dd>{BIRTH}</dd>', director_html)
        self.assertIn(f'<dd>{UPI}</dd>', director_html)
        self.assertEqual(
            tuple(re.findall(r'<dt>([^<]*)</dt>', director_html)),
            DETAIL_LABELS,
        )

    def test_landing_tiles_show_the_same_counts(self):
        self._student(1, first_name='Hiddenchild', boarding_status='DAY')
        self._student(2, boarding_status='DAY')
        self._student(3, boarding_status='BOARDING')
        self._student(4, status='TRANSFERRED', boarding_status='BOARDING')
        self._student(5, status='ALUMNI', boarding_status='BOARDING')
        response = self.client.get('/deputy/', secure=True)
        html = response.content.decode()
        self.assertContains(response, 'Active students: 3')
        self.assertContains(response, 'Boarders: 1')
        self.assertEqual(
            re.findall(r'class="tile-number"[^>]*>(\d+)<', html),
            ['3', '1'],
        )
        self.assertIn('icon-users', html)
        self.assertIn('icon-house', html)
        self.assertIn('href="/deputy/register/"', html)
        self.assertIn('href="/deputy/class-lists/"', html)
        self.assertIn('href="/deputy/boarders/"', html)
        self.assertNotIn('Hiddenchild', html)
        self.assertNotIn('+254799988877', html)
        self.assertNotIn('FAKE-BC-0001', html)
