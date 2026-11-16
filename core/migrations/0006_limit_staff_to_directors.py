from django.db import migrations


def limit_staff_to_directors_and_superusers(apps, schema_editor):
    """Staff is only a director, or someone who is already a superuser.

    Existing deputies, heads, and cashiers were forced to is_staff=True.
    That opened Django admin beside the deputy console.
    """
    User = apps.get_model('auth', 'User')
    UserProfile = apps.get_model('core', 'UserProfile')
    director_ids = UserProfile.objects.filter(role='DIRECTOR').values('user_id')
    User.objects.filter(is_superuser=False).exclude(pk__in=director_ids).update(is_staff=False)
    User.objects.filter(pk__in=director_ids).update(is_staff=True)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0005_student_consent_and_year_rule'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.RunPython(
            limit_staff_to_directors_and_superusers,
            migrations.RunPython.noop,
        ),
    ]
