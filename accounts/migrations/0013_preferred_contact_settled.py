"""Settle each stored preferred contact by the rule the pages show (issue #238).

The profile page's script used to save the preferred contact as the page
loaded, so an account with one contact method and no matching preference was
written by whoever opened its profile, an Admin only looking included. The
preference is now settled when a contact column is saved (``User.save``) and
the page writes nothing, so a row stored before that is settled here once:
one method makes it that method, and a preference naming a method no longer
filled in is cleared. It prints how many rows it changed, when it changed any.

Rows touched: each account whose stored preference differs from its settled
one. Not reversed: the old values were the page's to correct, not a choice
anyone made.
"""

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

# Frozen as of this migration, not imported: a migration is a dated record, so
# the declare-once rule gives way to spelling the rule as it stood here.
CONTACT_METHODS = ("email", "phone", "discord")
PREFERENCE = "preferred_contact"


def settled(account: object) -> str:
    """The preference ``account`` holds by the rule of 2026-12-03.

    Args:
        account: A historical user.

    Returns:
        Its one filled method, its choice while that names a filled method,
        or ``""``.
    """
    filled = [
        method
        for method in CONTACT_METHODS
        if str(getattr(account, method) or "").strip()
    ]
    chosen = getattr(account, PREFERENCE)
    if len(filled) == 1:
        return filled[0]
    return chosen if chosen in filled else ""


def settle_preferred_contacts(
    apps: StateApps, schema_editor: BaseDatabaseSchemaEditor
) -> None:
    """Store each account's settled preferred contact; say how many, if any.

    Args:
        apps: The historical app registry.
        schema_editor: Unused; part of RunPython's signature.
    """
    user_model = apps.get_model("accounts", "User")
    changed = 0
    for account in user_model.objects.iterator():
        preference = settled(account)
        if preference != getattr(account, PREFERENCE):
            setattr(account, PREFERENCE, preference)
            account.save(update_fields=[PREFERENCE])
            changed += 1
    # Quiet when nothing changed, as on every test database and gate run.
    if changed:
        accounts = "account" if changed == 1 else "accounts"
        print(f"  Settled the preferred contact of {changed} {accounts}.")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0012_user_email_verification"),
    ]

    operations = [
        migrations.RunPython(settle_preferred_contacts, migrations.RunPython.noop),
    ]
