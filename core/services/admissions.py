"""Allocate admission numbers, register a student, save edits, and record a leave.

Numbers look like YYYY-0001. YYYY is the enrolment term's academic year.
The next number is one more than the highest existing number for that year
that matches ^YYYY-\\d{4}$. Older numbers that do not match are left alone.

SQLite treats select_for_update as a no-op. Postgres (Railway) locks the
rows. The unique admission_no column is the real guard: a clash rolls
back and the save is tried again, up to three times.
"""

import re
from datetime import date, datetime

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

# The edit form may change these. Admission, enrolment, consent, and
# leaving are refused here. Leaving is mark_student_left.
EDITABLE_FIELDS = frozenset({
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
})

LOCKED_EDIT_FIELDS = (
    'admission_no',
    'year_enrolled',
    'term_enrolled',
    'status',
    'left_on',
    'guardian_consent_recorded',
    'consent_date',
    'consent_recorded_by',
)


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


def update_student(actor, student, ip=None, **changes):
    """Save one student's edits and write STUDENT_UPDATE.

    The student row and the audit row are written in one transaction.
    Only an active student can be edited. Sensitive values are named in the
    audit row and are not copied into it. Returns True when a row was written.
    Returns False when nothing changed: the student is not saved and no audit
    row is written.
    """
    if actor is None or not getattr(actor, 'pk', None):
        raise AdmissionError('A signed-in user is required to update a student.')
    if student is None or not getattr(student, 'pk', None):
        raise AdmissionError('A saved student is required.')
    if 'class_level' in changes:
        raise AdmissionError('Use enrollment_class. Student has no class_level field.')
    locked = [name for name in LOCKED_EDIT_FIELDS if name in changes]
    if locked:
        raise AdmissionError(
            'These fields cannot be changed here: ' + ', '.join(locked)
        )
    unknown = sorted(set(changes) - EDITABLE_FIELDS)
    if unknown:
        raise AdmissionError('Unknown student field: ' + ', '.join(unknown))

    normalized = {}
    for key, value in changes.items():
        if key in TEXT_FIELDS:
            value = _text(value)
        normalized[key] = value
    if 'first_name' in normalized and not normalized['first_name']:
        raise AdmissionError('First name and last name are required.')
    if 'last_name' in normalized and not normalized['last_name']:
        raise AdmissionError('First name and last name are required.')

    with transaction.atomic():
        # The edit form may already have copied new values onto this object.
        # Compare against the stored row.
        student.refresh_from_db()
        if student.status != 'ACTIVE':
            raise AdmissionError('Only an active student can be edited.')
        plain = []
        sensitive = []
        change_map = {}
        for key, new in normalized.items():
            old = _stored(student, key)
            if _same(key, old, new):
                continue
            if key in SENSITIVE_FIELDS:
                sensitive.append(key)
                continue
            plain.append(key)
            change_map[key] = [_audit_value(key, old), _audit_value(key, new)]
        if not plain and not sensitive:
            return False
        for key, value in normalized.items():
            setattr(student, key, value)
        student.save()
        meta = {
            'student_id': str(student.id),
            'admission_no': student.admission_no,
            'role': user_role(actor),
            'changed': sorted(plain),
            'changes': {key: change_map[key] for key in sorted(change_map)},
            'sensitive_changed': sorted(sensitive),
        }
        if ip:
            meta['ip'] = str(ip)[:64]
        AuditLog.objects.create(
            actor=actor,
            action='STUDENT_UPDATE',
            entity='student',
            entity_id=str(student.id),
            meta=meta,
        )
    return True


LEAVE_STATUSES = frozenset({'TRANSFERRED', 'ALUMNI'})


def leave_problems(student, status, left_on):
    """Return field errors for a leave. Empty when the values are allowed.

    Keys are 'student', 'status', and 'left_on'. This does not lock the row
    and does not write. mark_student_left checks again inside its transaction.
    """
    problems = {}
    if (
        student is not None
        and getattr(student, 'pk', None)
        and student.status != 'ACTIVE'
    ):
        problems['student'] = 'Only an active student can be marked as left.'
    if status not in LEAVE_STATUSES:
        problems['status'] = 'Status must be Transferred or Alumni.'
    if isinstance(left_on, datetime) or not isinstance(left_on, date):
        problems['left_on'] = 'Left on is required.'
    else:
        # Imported here so this module does not depend on the form at import.
        from core.forms import nairobi_today
        if left_on > nairobi_today():
            problems['left_on'] = 'Left on cannot be in the future.'
        else:
            start = _enrolment_start(student)
            if start is not None and left_on < start:
                problems['left_on'] = (
                    'Left on cannot be before the enrolment term started.'
                )
    return problems


def mark_student_left(actor, student, status, left_on, ip=None):
    """Mark an active student as transferred or alumni.

    The student row and one STUDENT_LEAVE audit row are written in the same
    transaction. The row is not deleted. A student who is not active is
    refused, so a leave cannot be applied twice.
    """
    if actor is None or not getattr(actor, 'pk', None):
        raise AdmissionError(
            'A signed-in user is required to mark a student as left.'
        )
    if student is None or not getattr(student, 'pk', None):
        raise AdmissionError('A saved student is required.')
    _raise_leave_problems(leave_problems(student, status, left_on))
    with transaction.atomic():
        try:
            current = Student.objects.select_for_update().get(pk=student.pk)
        except Student.DoesNotExist:
            raise AdmissionError('A saved student is required.') from None
        _raise_leave_problems(leave_problems(current, status, left_on))
        before = current.status
        current.status = status
        current.left_on = left_on
        current.save(update_fields=['status', 'left_on'])
        meta = {
            'student_id': str(current.id),
            'admission_no': current.admission_no,
            'role': user_role(actor),
            'status': [before, status],
            'left_on': left_on.isoformat(),
        }
        if ip:
            meta['ip'] = str(ip)[:64]
        AuditLog.objects.create(
            actor=actor,
            action='STUDENT_LEAVE',
            entity='student',
            entity_id=str(current.id),
            meta=meta,
        )
    student.status = status
    student.left_on = left_on
    return student


def _enrolment_start(student):
    if student is None or not getattr(student, 'term_enrolled_id', None):
        return None
    term = student.term_enrolled
    if term is None:
        return None
    return term.start_date


def _raise_leave_problems(problems):
    if problems:
        raise AdmissionError(next(iter(problems.values())))


def _is_admission_collision(exc):
    return 'admission_no' in str(exc).lower()


def _text(value):
    if value is None:
        return ''
    return str(value).strip()


def _class_pk(value):
    if value is None:
        return None
    return getattr(value, 'pk', value)


def _stored(student, field):
    if field == 'enrollment_class':
        return student.enrollment_class
    return getattr(student, field)


def _same(field, old, new):
    if field == 'enrollment_class':
        old_pk = None if old is None else old.pk
        return old_pk == _class_pk(new)
    if field == 'dob':
        return old == new
    return _text(old) == _text(new)


def _audit_value(field, value):
    """JSON for a non-sensitive field. Sensitive values must not be stored."""
    if field in SENSITIVE_FIELDS:
        raise AdmissionError('Sensitive values are not written to the audit log.')
    if field == 'enrollment_class':
        return '' if value is None else str(value)
    return _text(value)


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
