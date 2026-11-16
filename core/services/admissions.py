"""Allocate admission numbers and register a student.

Numbers look like YYYY-0001. YYYY is the enrolment term's academic year.
The next number is one more than the highest existing number for that year
that matches ^YYYY-\\d{4}$. Older numbers that do not match are left alone.

SQLite treats select_for_update as a no-op. Postgres (Railway) locks the
rows. The unique admission_no column is the real guard: a clash rolls
back and the save is tried again, up to three times.
"""

import re

from django.db import IntegrityError, transaction

from core.decorators import user_role
from core.models import ACADEMIC_YEAR_NAME_RE, AuditLog, Student

MAX_SEQUENCE = 9999
MAX_ATTEMPTS = 3
ADMISSION_RE = re.compile(r'^(?P<year>\d{4})-(?P<seq>\d{4})$')

# Values for these fields must not be copied into the audit log.
SENSITIVE_FIELDS = frozenset({
    'dob',
    'birth_cert_no',
    'upi',
    'contact1',
    'residence',
})

TEXT_FIELDS = frozenset({
    'first_name',
    'middle_name',
    'last_name',
    'birth_cert_no',
    'upi',
    'father_name',
    'mother_name',
    'guardian_name',
    'guardian_relationship',
    'contact1',
    'residence',
    'boarding_status',
    'status',
})

ALLOWED_FIELDS = frozenset({
    'first_name',
    'middle_name',
    'last_name',
    'dob',
    'birth_cert_no',
    'upi',
    'father_name',
    'mother_name',
    'guardian_name',
    'guardian_relationship',
    'contact1',
    'residence',
    'enrollment_class',
    'boarding_status',
    'status',
    'guardian_consent_recorded',
    'consent_date',
    'consent_recorded_by',
    'left_on',
})

BLANK_TEXT_FIELDS = frozenset({
    'middle_name',
    'birth_cert_no',
    'upi',
    'father_name',
    'mother_name',
    'guardian_name',
    'guardian_relationship',
    'contact1',
    'residence',
})


class AdmissionError(Exception):
    """The student was not registered. The message is safe to show."""


def allocate_admission_no(year):
    """Return the next YYYY-#### for this year.

    Call this inside transaction.atomic(), then save the student in that
    same transaction. A concurrent save can still clash; the caller retries.
    """
    year_text = f'{int(year):04d}'
    if re.fullmatch(r'\d{4}', year_text) is None:
        raise AdmissionError('Admission year must be exactly 4 digits.')

    prefix = f'{year_text}-'
    # Lock matching rows on Postgres. On SQLite this adds no FOR UPDATE clause.
    locked = (
        Student.objects.select_for_update()
        .filter(admission_no__startswith=prefix)
        .order_by('admission_no')
        .values_list('admission_no', flat=True)
    )
    max_seq = 0
    for admission_no in locked:
        match = ADMISSION_RE.fullmatch(admission_no)
        if match is None or match.group('year') != year_text:
            continue
        max_seq = max(max_seq, int(match.group('seq')))
    if max_seq >= MAX_SEQUENCE:
        raise AdmissionError(
            f'Admission numbers for {year_text} are full '
            f'(last number is {year_text}-9999).'
        )
    return f'{year_text}-{max_seq + 1:04d}'


def create_student(*, actor, term_enrolled, ip=None, **fields):
    """Register one student, number them, and write the audit row.

    year_enrolled and admission_no are assigned here. Passing either in
    is refused. The audit row is written in the same transaction as the
    student, and it stores field names only for sensitive values.
    """
    if actor is None or not getattr(actor, 'pk', None):
        raise AdmissionError('A signed-in user is required to register a student.')
    if 'year_enrolled' in fields:
        raise AdmissionError(
            'year_enrolled is set from the enrolment term and cannot be entered.'
        )
    if 'admission_no' in fields:
        raise AdmissionError('admission_no is assigned by the system and cannot be entered.')
    if 'class_level' in fields:
        raise AdmissionError('Use enrollment_class. Student has no class_level field.')
    unknown = sorted(set(fields) - ALLOWED_FIELDS)
    if unknown:
        raise AdmissionError('Unknown student field: ' + ', '.join(unknown))
    if term_enrolled is None:
        raise AdmissionError('Enrolment term is required.')

    year_name = getattr(getattr(term_enrolled, 'year', None), 'name', '') or ''
    if re.fullmatch(ACADEMIC_YEAR_NAME_RE, year_name) is None:
        raise AdmissionError('Academic year name must be exactly 4 digits.')
    year = int(year_name)

    cleaned = {}
    for key, value in fields.items():
        if key in TEXT_FIELDS and isinstance(value, str):
            value = value.strip()
        cleaned[key] = value
    for key in BLANK_TEXT_FIELDS:
        if cleaned.get(key) is None:
            cleaned[key] = ''
    first_name = cleaned.get('first_name') or ''
    last_name = cleaned.get('last_name') or ''
    if not first_name or not last_name:
        raise AdmissionError('First name and last name are required.')

    last_collision = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with transaction.atomic():
                admission_no = allocate_admission_no(year)
                student = Student(
                    admission_no=admission_no,
                    term_enrolled=term_enrolled,
                    year_enrolled=term_enrolled.year,
                    **cleaned,
                )
                student.save()
                AuditLog.objects.create(
                    actor=actor,
                    action='STUDENT_CREATE',
                    entity='student',
                    entity_id=str(student.id),
                    meta=_audit_meta(student, actor, cleaned, ip),
                )
                return student
        except IntegrityError as exc:
            last_collision = exc
            if not _is_admission_collision(exc):
                raise
            if attempt == MAX_ATTEMPTS:
                break
    raise AdmissionError(
        'Could not allocate a unique admission number after 3 attempts.'
    ) from last_collision


def _is_admission_collision(exc):
    return 'admission_no' in str(exc).lower()


def _is_set(value):
    if value is None:
        return False
    if isinstance(value, str) and value.strip() == '':
        return False
    return True


def _audit_meta(student, actor, cleaned, ip):
    plain = ['admission_no', 'term_enrolled', 'year_enrolled']
    sensitive = []
    for key, value in cleaned.items():
        if key in SENSITIVE_FIELDS:
            if _is_set(value):
                sensitive.append(key)
            continue
        if _is_set(value):
            plain.append(key)
    meta = {
        'student_id': str(student.id),
        'admission_no': student.admission_no,
        'role': user_role(actor),
        'fields': sorted(set(plain)),
        'sensitive_changed': sorted(set(sensitive)),
    }
    if ip:
        meta['ip'] = str(ip)[:64]
    return meta
