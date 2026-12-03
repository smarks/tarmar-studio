"""Settle each stored preferred contact by the rule the pages show (issue #238).

The profile page's script used to save the preferred contact as the page
loaded, so an account with one contact method and no matching preference was
written by whoever opened its profile, an Admin only looking included. The
preference is now settled when a contact column is saved (``User.save``) and
the page writes nothing, so a row stored before that is settled here once:
one method makes it that method, and a preference naming a method no longer
filled in is cleared.

Rows touched: each account whose stored preference differs from its settled
one. Not reversed: the old values were the page's to correct, not a choice
anyone made.
"""

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

from accounts.models import (
    PREFERRED_CONTACT_FIELD,
    filled_contact_methods,
    settled_preferred_contact,
)


def settle_preferred_contacts(
    apps: StateApps, schema_editor: BaseDatabaseSchemaEditor
) -> None:
    """Store each account's settled preferred contact.

    Args:
        apps: The historical app registry.
        schema_editor: Unused; part of RunPython's signature.
    """
    user_model = apps.get_model("accounts", "User")
    for account in user_model.objects.iterator():
        settled = settled_preferred_contact(
            filled_contact_methods(account), account.preferred_contact
        )
        if settled != account.preferred_contact:
            account.preferred_contact = settled
            account.save(update_fields=[PREFERRED_CONTACT_FIELD])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0012_user_email_verification"),
    ]

    operations = [
        migrations.RunPython(settle_preferred_contacts, migrations.RunPython.noop),
    ]
