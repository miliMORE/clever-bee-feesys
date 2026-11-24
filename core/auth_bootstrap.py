from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db import transaction

GROUP_RULES = {
    'DEPUTY': [
        # View only. New students are registered through the deputy console,
        # which numbers them and writes the audit log. Admin add, change,
        # and delete are closed. Leaver records are kept.
        ('core', 'student', ['view']),
        ('core', 'classlevel', ['view']),
        ('core', 'term', ['view']),
        ('core', 'academicyear', ['view']),
    ],
    'CASHIER': [
        ('core', 'payment', ['add', 'view']),
        ('core', 'student', ['view']),
        ('core', 'classlevel', ['view']),
        ('core', 'term', ['view']),
        ('core', 'academicyear', ['view']),
    ],
    'HEAD': [
        ('core', 'payment', ['add', 'change', 'view']),
        ('core', 'ledgerentry', ['view']),
        ('core', 'student', ['view']),
        ('core', 'classlevel', ['view']),
        ('core', 'term', ['view']),
        ('core', 'academicyear', ['view']),
    ],
    'DIRECTOR': 'ALL',
}

def _perm_codename(verb: str, model: str) -> str:
    return f"{verb}_{model}"

def ensure_groups_and_perms(sender, **kwargs):
    with transaction.atomic():
        groups = {}
        for name in GROUP_RULES.keys():
            g, _ = Group.objects.get_or_create(name=name)
            groups[name] = g

        core_cts = ContentType.objects.filter(app_label='core')
        all_core_perms = Permission.objects.filter(content_type__in=core_cts)
        # Audit rows are append-only, including for the director.
        audit_ct = ContentType.objects.filter(app_label='core', model='auditlog')
        director_perms = all_core_perms.exclude(
            content_type__in=audit_ct,
            codename__in=['add_auditlog', 'change_auditlog', 'delete_auditlog'],
        )
        groups['DIRECTOR'].permissions.set(director_perms)

        for grp, rules in GROUP_RULES.items():
            if grp == 'DIRECTOR' or rules == 'ALL':
                continue
            wanted = []
            for app_label, model, verbs in rules:
                ct = ContentType.objects.get(app_label=app_label, model=model)
                for v in verbs:
                    code = _perm_codename(v, model)
                    try:
                        p = Permission.objects.get(content_type=ct, codename=code)
                        wanted.append(p)
                    except Permission.DoesNotExist:
                        continue
            groups[grp].permissions.set(wanted)
