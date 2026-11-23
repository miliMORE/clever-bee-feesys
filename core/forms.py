"""Registration form for the deputy console.

Saving goes through create_student. This form does not assign an admission
number or an enrolment year, and it does not write the audit row.
"""

from datetime import date
from zoneinfo import ZoneInfo

from django import forms
from django.core.exceptions import ValidationError
from django.forms.models import construct_instance
from django.utils import timezone

from core.models import ClassLevel, Student, Term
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
        self.fields['dob'].required = True
        self.fields['dob'].input_formats = ['%Y-%m-%d']
        self.fields['enrollment_class'].required = True
        self.fields['enrollment_class'].queryset = ClassLevel.objects.all()
        self.fields['enrollment_class'].empty_label = 'Choose a class'
        self.fields['enrollment_class'].error_messages.update({
            'required': 'This field is required.',
            'invalid_choice': 'Select a class from the list.',
        })
        self.fields['term_enrolled'].required = True
        self.fields['term_enrolled'].queryset = Term.objects.select_related('year')
        self.fields['term_enrolled'].empty_label = 'Choose a term'
        self.fields['term_enrolled'].error_messages.update({
            'required': 'This field is required.',
            'invalid_choice': 'Select a term from the list.',
        })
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
