"""Deputy and director pages for registration and class lists.

A student is identified by admission number or uuid. Names, phones, and
UPI are not put in the path or the query string.
"""

import uuid

from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import F
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_safe
from django.contrib import messages

from core.decorators import deputy_required
from core.forms import DUPLICATE_MESSAGE, StudentRegistrationForm, nairobi_today
from core.models import ClassLevel, Student
from core.services.admissions import AdmissionError, create_student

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


@deputy_required
@require_safe
def student_detail(request, student_id):
    """Placeholder until the full student page is built. Admission number and name."""
    student = get_object_or_404(Student, pk=student_id)
    return render(request, 'deputy/student_detail.html', {'student': student})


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
