"""Deputy and director pages for registration, lists, and one student.

A student is identified by admission number or uuid. Names, phones, and
UPI are not put in the path or the query string. Birth certificate and
UPI on the detail page go through identifier_for_role. A deputy's edit
form does not prefill those two values. Leaving keeps the row.
"""

import uuid

from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import F
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_safe
from django.contrib import messages

from core.decorators import deputy_required, role_required, user_role
from core.forms import (
    DUPLICATE_MESSAGE,
    StudentEditForm,
    StudentLeaveForm,
    StudentRegistrationForm,
    nairobi_today,
)
from core.models import ClassLevel, Student
from core.services.admissions import (
    AdmissionError,
    create_student,
    mark_student_left,
    update_student,
)
from core.services.masking import identifier_for_role

PAGE_SIZE = 50
_CHOOSE_CLASS = 'Choose a class from the list.'


@deputy_required
@require_safe
def landing(request):
    active = Student.objects.filter(status='ACTIVE')
    return render(request, 'deputy/landing.html', {
        'active_count': active.count(),
        'boarder_count': active.filter(boarding_status='BOARDING').count(),
    })


@deputy_required
@require_http_methods(['GET', 'HEAD', 'POST'])
def register_student(request):
    if request.method == 'POST':
        form = StudentRegistrationForm(request.POST)
        if form.is_valid():
            try:
                student = create_student(
                    actor=request.user,
                    term_enrolled=form.cleaned_data['term_enrolled'],
                    ip=request.META.get('REMOTE_ADDR'),
                    guardian_consent_recorded=True,
                    consent_date=nairobi_today(),
                    consent_recorded_by=request.user,
                    **form.registration_kwargs(),
                )
            except AdmissionError as exc:
                form.add_error(None, str(exc))
            except IntegrityError:
                form.add_error(None, DUPLICATE_MESSAGE)
            else:
                messages.success(
                    request,
                    f'Registered. Admission number {student.admission_no}.',
                )
                return redirect('deputy:student', student_id=student.id)
    else:
        form = StudentRegistrationForm()
    return render(request, 'deputy/register.html', {'form': form})


@deputy_required
@require_safe
def class_lists(request):
    selected, choice_error = _class_from_request(request)
    page = None
    if selected is not None:
        students = (
            Student.objects.filter(status='ACTIVE', enrollment_class=selected)
            .select_related('enrollment_class')
            .order_by('last_name', 'first_name', 'middle_name', 'admission_no')
        )
        page = Paginator(students, PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'deputy/class_lists.html', {
        'classes': ClassLevel.objects.all(),
        'selected': selected,
        'choice_error': choice_error,
        'page_obj': page,
    })


@deputy_required
@require_safe
def boarders(request):
    students = (
        Student.objects.filter(status='ACTIVE', boarding_status='BOARDING')
        .select_related('enrollment_class')
        .order_by(
            F('enrollment_class__section').asc(nulls_last=True),
            F('enrollment_class__order').asc(nulls_last=True),
            F('enrollment_class__name').asc(nulls_last=True),
            F('enrollment_class__id').asc(nulls_last=True),
            'last_name',
            'first_name',
            'admission_no',
        )
    )
    page = Paginator(students, PAGE_SIZE).get_page(request.GET.get('page'))
    return render(request, 'deputy/boarders.html', {'page_obj': page})


@role_required('DEPUTY', 'DIRECTOR', audit_denied='deputy')
@require_safe
def student_detail(request, student_id):
    """One student. Birth certificate and UPI are already masked for the role."""
    student = get_object_or_404(_student_queryset(), pk=student_id)
    role = user_role(request.user)
    return render(request, 'deputy/student_detail.html', {
        'student': student,
        'birth_cert_display': identifier_for_role(student.birth_cert_no, role),
        'upi_display': identifier_for_role(student.upi, role),
    })


@role_required('DEPUTY', 'DIRECTOR', audit_denied='deputy')
@require_http_methods(['GET', 'HEAD', 'POST'])
def edit_student(request, student_id):
    """Edit an active student. Admission, enrolment, consent, and leaving are not here."""
    student = get_object_or_404(_student_queryset(), pk=student_id)
    if student.status != 'ACTIVE':
        messages.info(
            request,
            'This student has left. The record is kept and is not edited here.',
        )
        return redirect('deputy:student', student_id=student.id)
    role = user_role(request.user)
    if request.method == 'POST':
        form = StudentEditForm(request.POST, instance=student, role=role)
        if form.is_valid():
            try:
                saved = update_student(
                    actor=request.user,
                    student=student,
                    ip=request.META.get('REMOTE_ADDR'),
                    **form.update_kwargs(),
                )
            except AdmissionError as exc:
                form.add_error(None, str(exc))
            except IntegrityError:
                form.add_error(None, DUPLICATE_MESSAGE)
            else:
                if saved:
                    messages.success(request, 'Saved.')
                else:
                    messages.info(request, 'No changes.')
                return redirect('deputy:student', student_id=student.id)
    else:
        form = StudentEditForm(instance=student, role=role)
    return render(request, 'deputy/student_edit.html', {
        'form': form,
        'student': student,
    })


@role_required('DEPUTY', 'DIRECTOR', audit_denied='deputy')
@require_http_methods(['GET', 'HEAD', 'POST'])
def leave_student(request, student_id):
    """Confirm, then mark an active student as transferred or alumni.

    GET is the confirm page. POST writes the leave. The row stays.
    A student who has already left cannot be left again.
    """
    student = get_object_or_404(_student_queryset(), pk=student_id)
    if student.status != 'ACTIVE':
        return render(request, 'deputy/student_leave.html', {
            'student': student,
            'form': None,
        })
    if request.method == 'POST':
        form = StudentLeaveForm(request.POST, student=student)
        if form.is_valid():
            try:
                mark_student_left(
                    request.user,
                    student,
                    form.cleaned_data['status'],
                    form.cleaned_data['left_on'],
                    ip=request.META.get('REMOTE_ADDR'),
                )
            except AdmissionError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, 'Marked as left. The record is kept.')
                return redirect('deputy:student', student_id=student.id)
    else:
        form = StudentLeaveForm(student=student)
    return render(request, 'deputy/student_leave.html', {
        'student': student,
        'form': form,
    })


def _student_queryset():
    return Student.objects.select_related(
        'enrollment_class',
        'year_enrolled',
        'term_enrolled',
        'term_enrolled__year',
        'consent_recorded_by',
    )


def _class_from_request(request):
    """A ClassLevel chosen by uuid. The raw query value is never shown."""
    raw = (request.GET.get('class') or '').strip()
    if not raw:
        return None, ''
    try:
        key = uuid.UUID(raw)
    except ValueError:
        return None, _CHOOSE_CLASS
    level = ClassLevel.objects.filter(pk=key).first()
    if level is None:
        return None, _CHOOSE_CLASS
    return level, ''
