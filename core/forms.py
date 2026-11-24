"""Registration and edit forms for the deputy console.

Saving a new student goes through create_student. Saving changes goes
through update_student. These forms do not assign an admission number or
an enrolment year, and they do not write the audit row.
"""

from datetime import date
from zoneinfo import ZoneInfo

from django import forms
from django.core.exceptions import ValidationError
from django.forms.models import construct_instance
from django.utils import timezone

from core.models import ClassLevel, Student, Term
from core.services.admissions import leave_problems
from core.services.masking import identifier_for_role
from core.services.phones import PhoneError, normalize_phone

DUPLICATE_MESSAGE = (
    'Possible duplicate: a student with these details is already registered. '
    'Check with the office.'
)

# Passed to create_student. admission_no and year_enrolled are not here.
REGISTRATION_FIELDS = (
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
)


def nairobi_today():
    """The calendar date in Africa/Nairobi, which is the consent date."""
    return timezone.now().astimezone(ZoneInfo('Africa/Nairobi')).date()


def age_in_years(dob, today):
    """Completed years. A birthday later in the year does not count yet."""
    years = today.year - dob.year
    if (today.month, today.day) < (dob.month, dob.day):
        years -= 1
    return years


class QuietChoiceField(forms.ChoiceField):
    """Choice errors name the rule, not the value that was submitted."""

    def validate(self, value):
        if value in self.empty_values and self.required:
            raise ValidationError(self.error_messages['required'], code='required')
        if value not in self.empty_values and not self.valid_value(value):
            raise ValidationError(
                self.error_messages['invalid_choice'],
                code='invalid_choice',
            )


class QuietModelChoiceField(forms.ModelChoiceField):
    """Choice errors name the list, not the value that was submitted."""

    def to_python(self, value):
        if value in self.empty_values:
            return None
        try:
            return super().to_python(value)
        except ValidationError:
            raise ValidationError(
                self.error_messages['invalid_choice'],
                code='invalid_choice',
            ) from None


class StudentRegistrationForm(forms.ModelForm):
    """One new student. The view calls create_student with the cleaned values."""

    contact1 = forms.CharField(
        max_length=64,
        label='Contact phone',
        help_text='07 or 01, or +254. Spaces and dashes are fine.',
    )
    residence = forms.CharField(
        required=False,
        max_length=100,
        label='Residence',
        help_text='estate, village or town only',
    )
    guardian_consent_recorded = forms.BooleanField(
        required=True,
        label='Parent or guardian has agreed to this data being recorded',
    )

    class Meta:
        model = Student
        fields = [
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
            'birth_cert_no',
            'upi',
            'residence',
            'guardian_consent_recorded',
        ]
        labels = {
            'first_name': 'First name',
            'middle_name': 'Middle name',
            'last_name': 'Last name',
            'dob': 'Date of birth',
            'enrollment_class': 'Class',
            'boarding_status': 'Day or boarding',
            'term_enrolled': 'Term enrolled',
            'father_name': "Father's name",
            'mother_name': "Mother's name",
            'guardian_name': "Guardian's name",
            'guardian_relationship': 'Guardian relationship',
            'birth_cert_no': 'Birth certificate number',
            'upi': 'UPI',
        }
        widgets = {
            'dob': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
        }
        field_classes = {
            'enrollment_class': QuietModelChoiceField,
            'term_enrolled': QuietModelChoiceField,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'dob' in self.fields:
            self.fields['dob'].required = True
            self.fields['dob'].input_formats = ['%Y-%m-%d']
        if 'enrollment_class' in self.fields:
            self.fields['enrollment_class'].required = True
            self.fields['enrollment_class'].queryset = ClassLevel.objects.all()
            self.fields['enrollment_class'].empty_label = 'Choose a class'
            self.fields['enrollment_class'].error_messages.update({
                'required': 'This field is required.',
                'invalid_choice': 'Select a class from the list.',
            })
        if 'term_enrolled' in self.fields:
            self.fields['term_enrolled'].required = True
            self.fields['term_enrolled'].queryset = Term.objects.select_related('year')
            self.fields['term_enrolled'].empty_label = 'Choose a term'
            self.fields['term_enrolled'].error_messages.update({
                'required': 'This field is required.',
                'invalid_choice': 'Select a term from the list.',
            })
        if 'boarding_status' in self.fields:
            self.fields['boarding_status'].required = True
            self.fields['boarding_status'].choices = [
                ('', 'Choose day or boarding'),
                *Student.BOARDING,
            ]
            self.fields['boarding_status'].initial = ''
            self.fields['boarding_status'].error_messages.update({
                'required': 'This field is required.',
                'invalid_choice': 'Select day or boarding.',
            })

    def clean_dob(self):
        dob = self.cleaned_data.get('dob')
        if not isinstance(dob, date):
            return dob
        today = nairobi_today()
        if dob > today:
            raise ValidationError('Date of birth cannot be in the future.')
        age = age_in_years(dob, today)
        if age < 2:
            raise ValidationError('Student must be at least 2 years old.')
        if age > 18:
            raise ValidationError('Student must be 18 or younger.')
        return dob

    def clean_contact1(self):
        try:
            return normalize_phone(self.cleaned_data.get('contact1'))
        except PhoneError as exc:
            raise ValidationError(str(exc)) from exc

    def clean(self):
        cleaned = super().clean()
        # The default unique errors name the field. Callers get one message.
        self._validate_unique = False
        self._check_guardians(cleaned)
        self._check_duplicates(cleaned)
        return cleaned

    def _post_clean(self):
        """Validate the model fields without the unique-constraint text.

        Those constraints name birth certificate or UPI. The duplicate
        message above is the one the office sees.
        """
        exclude = self._get_validation_exclusions()
        try:
            self.instance = construct_instance(
                self, self.instance, self._meta.fields, self._meta.exclude,
            )
        except ValidationError as exc:
            self._update_errors(exc)
            return
        try:
            self.instance.full_clean(
                exclude=exclude,
                validate_unique=False,
                validate_constraints=False,
            )
        except ValidationError as exc:
            self._update_errors(exc)

    def registration_kwargs(self):
        """Values for create_student. No admission number and no year."""
        data = self.cleaned_data
        return {name: data[name] for name in REGISTRATION_FIELDS}

    def save(self, commit=True):
        raise RuntimeError('Register students with create_student.')

    save.alters_data = True

    def _check_guardians(self, cleaned):
        father = (cleaned.get('father_name') or '').strip()
        mother = (cleaned.get('mother_name') or '').strip()
        guardian = (cleaned.get('guardian_name') or '').strip()
        relationship = (cleaned.get('guardian_relationship') or '').strip()
        if not father and not mother and not guardian:
            self.add_error(
                'guardian_name',
                'Enter at least one of father, mother, or guardian.',
            )
            return
        if guardian and not father and not mother and not relationship:
            self.add_error(
                'guardian_relationship',
                'Enter the guardian relationship when a guardian is the only name given.',
            )

    def _check_duplicates(self, cleaned):
        if self._duplicates_existing(cleaned):
            self.add_error(None, DUPLICATE_MESSAGE)

    def _duplicates_existing(self, cleaned):
        qs = Student.objects.all()
        if getattr(self.instance, 'pk', None):
            qs = qs.exclude(pk=self.instance.pk)
        birth = (cleaned.get('birth_cert_no') or '').strip()
        upi = (cleaned.get('upi') or '').strip()
        if birth and qs.filter(birth_cert_no__iexact=birth).exists():
            return True
        if upi and qs.filter(upi__iexact=upi).exists():
            return True
        first = (cleaned.get('first_name') or '').strip()
        last = (cleaned.get('last_name') or '').strip()
        dob = cleaned.get('dob')
        if first and last and dob and qs.filter(
            first_name__iexact=first,
            last_name__iexact=last,
            dob=dob,
        ).exists():
            return True
        return False


class StudentEditForm(StudentRegistrationForm):
    """Change a student's details. Enrolment, consent, and leaving stay put.

    A deputy's birth certificate and UPI inputs start empty. The masked
    value is help text. A blank submission keeps the stored value, so the
    full value is never sent back in the page.
    """

    guardian_consent_recorded = None

    class Meta(StudentRegistrationForm.Meta):
        fields = [
            'first_name',
            'middle_name',
            'last_name',
            'dob',
            'enrollment_class',
            'boarding_status',
            'contact1',
            'father_name',
            'mother_name',
            'guardian_name',
            'guardian_relationship',
            'birth_cert_no',
            'upi',
            'residence',
        ]

    def __init__(self, *args, role=None, **kwargs):
        self.editor_role = role
        super().__init__(*args, **kwargs)
        # Taken before a later clean copies submitted values onto the instance.
        self._stored_identifiers = {
            name: (getattr(self.instance, name, '') or '')
            for name in ('birth_cert_no', 'upi')
        }
        if self.editor_role != 'DIRECTOR':
            self._blank_identifiers()

    def _blank_identifiers(self):
        for name in ('birth_cert_no', 'upi'):
            field = self.fields[name]
            masked = identifier_for_role(
                self._stored_identifiers[name],
                self.editor_role or 'DEPUTY',
            )
            # Empty initial so the rendered input does not contain the full value.
            field.initial = ''
            self.initial[name] = ''
            if masked:
                field.help_text = (
                    f'Current value {masked}. Leave blank to keep it.'
                )
            else:
                field.help_text = 'Leave blank to keep the current value.'

    def clean_birth_cert_no(self):
        return self._identifier('birth_cert_no')

    def clean_upi(self):
        return self._identifier('upi')

    def _identifier(self, name):
        value = self.cleaned_data.get(name) or ''
        if isinstance(value, str):
            value = value.strip()
        else:
            value = str(value).strip()
        if self.editor_role != 'DIRECTOR' and value == '':
            current = self._stored_identifiers.get(name, '') or ''
            if isinstance(current, str):
                return current.strip()
            return current
        return value

    def update_kwargs(self):
        """Values for update_student. Locked fields are not included."""
        return self.registration_kwargs()

    def save(self, commit=True):
        raise RuntimeError('Update students with update_student.')

    save.alters_data = True


class StudentLeaveForm(forms.Form):
    """Confirm a leave. The view calls mark_student_left. Nothing is deleted."""

    status = QuietChoiceField(
        label='Status',
        choices=[
            ('', 'Choose transferred or alumni'),
            ('TRANSFERRED', 'Transferred'),
            ('ALUMNI', 'Alumni'),
        ],
        error_messages={
            'required': 'Choose transferred or alumni.',
            'invalid_choice': 'Status must be Transferred or Alumni.',
        },
    )
    left_on = forms.DateField(
        label='Left on',
        required=True,
        input_formats=['%Y-%m-%d'],
        widget=forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'}),
        help_text=(
            'Required. Not a future date, and not before the enrolment '
            'term started when that date is known.'
        ),
        error_messages={
            'required': 'Left on is required.',
            'invalid': 'Enter a valid date.',
        },
    )

    def __init__(self, *args, student=None, **kwargs):
        self.student = student
        super().__init__(*args, **kwargs)
        self.fields['left_on'].input_formats = ['%Y-%m-%d']

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        problems = leave_problems(
            self.student,
            cleaned.get('status'),
            cleaned.get('left_on'),
        )
        for field, message in problems.items():
            if field == 'student':
                self.add_error(None, message)
            else:
                self.add_error(field, message)
        return cleaned
