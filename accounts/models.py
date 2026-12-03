from collections.abc import Collection, Iterable
from typing import Any

from django.db import models
from origami_auth.base import AbstractOrigamiUser

from common.helpers import column_length

# Field names that code outside the model writes or lists, each spelled once.
# The role names are origami-auth's columns (``origami_auth.views.ROLE_FIELDS``
# holds them as a set, and a test holds the two together); the order here is
# the one the admin's list and pages show them in.
ROLE_ADMIN_FIELD = "is_role_admin"
ROLE_FIELDS = (ROLE_ADMIN_FIELD, "is_dm", "is_player")
#: The flag password reset reads (issue #931).
EMAIL_VERIFIED_FIELD = "email_verified"
#: The address waiting to replace the one on file, and when its link went.
PENDING_EMAIL_FIELDS = ("pending_email", "pending_email_sent_at")
#: Which contact method the account holder would rather be reached by.
PREFERRED_CONTACT_FIELD = "preferred_contact"
#: The contact methods a preference can name. Each choice's value is the name
#: of the column that holds that method (``email``, ``phone``, ``discord``).
CONTACT_METHOD_FIELDS = tuple(
    method for method, _label in AbstractOrigamiUser.CONTACT_CHOICES
)
#: The columns whose writes can change which preference is allowed.
PREFERENCE_SETTLING_FIELDS = frozenset(
    {*CONTACT_METHOD_FIELDS, PREFERRED_CONTACT_FIELD}
)


def filled_contact_methods(account: object) -> list[str]:
    """The contact methods ``account`` has filled in, in the choices' order.

    A blank or all-space value is not a way to reach anyone.

    Args:
        account: A user, or a migration's historical user.

    Returns:
        The method names, each one of :data:`CONTACT_METHOD_FIELDS`.
    """
    return [
        method
        for method in CONTACT_METHOD_FIELDS
        if str(getattr(account, method) or "").strip()
    ]


def settled_preferred_contact(filled: Collection[str], chosen: str) -> str:
    """The preferred contact an account with ``filled`` methods holds.

    The rule the profile and sign-up pages show (``preferred_contact.js``):
    with one method there is nothing to choose, so it is that one; with more,
    the holder's choice stands while it names one of them; otherwise none.

    Args:
        filled: The methods filled in (:func:`filled_contact_methods`).
        chosen: The preference as posted or stored.

    Returns:
        A method from ``filled``, or ``""``.
    """
    if len(filled) == 1:
        return next(iter(filled))
    return chosen if chosen in filled else ""


class User(AbstractOrigamiUser):
    """Tarmar-studio's user, re-parented onto the shared abstract base.

    Every field, validator, role, and the ``can_manage_users`` property now live
    on :class:`origami_auth.base.AbstractOrigamiUser`; they are inherited verbatim,
    so this re-parenting is migration-neutral (``makemigrations --check`` reports
    no change against the live ``accounts_user`` table). ``CONTACT_CHOICES`` is
    inherited as a class attribute, so ``User.CONTACT_CHOICES`` still resolves for
    the templatetags and forms that reference it.

    The three email-confirmation fields are this site's own (issue #931). Since
    password reset (#929) the address on an account is a recovery credential,
    so it has to be proved before the reset form will mail it, and a new one
    waits in ``pending_email`` until the link sent to it is opened
    (``accounts.email_change``). They live here, on the concrete model, rather
    than in ``origami-auth``: this site owns ``accounts.User`` and its
    migrations, and the library's profile endpoint is already wrapped here.

    Attributes:
        email_verified: True once the holder of ``email`` has opened a
            confirmation link sent to it. Password reset mails only a verified
            address. False by default, so an address set by any path that does
            not prove it (registration, the shell, Django's admin) is not a
            recovery route until it is proved.
        pending_email: An address asked for but not yet confirmed; empty when
            no change is waiting.
        pending_email_sent_at: When the confirmation link for
            ``pending_email`` was sent. Part of the link's signature, so a
            newer request makes every older link useless.
    """

    # db_default as well as default: during a blue/green deploy the colour
    # still serving the previous release inserts users without these columns
    # (issue #575).
    email_verified = models.BooleanField(default=False, db_default=False)
    # The address it is waiting to become, so the email column's own length
    # (issue #943), not a second copy of it.
    pending_email = models.EmailField(
        max_length=column_length(AbstractOrigamiUser, "email"),
        blank=True,
        default="",
        db_default="",
    )
    pending_email_sent_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save, settling the preferred contact when a contact column is written.

        The preference is stored settled (:func:`settled_preferred_contact`)
        by whichever path writes a contact method or the preference itself:
        registration, the profile's field saves, Django's admin, the email
        confirmation and an Admin setting an address. The profile page then
        has nothing to correct when it is opened, so viewing an account
        writes nothing to it (issue #238); its script used to save the
        choice on load. A save naming only other columns (a sign-in's
        ``last_login``) leaves the preference alone.

        Args:
            *args: Passed to Django's ``save``.
            **kwargs: Passed to Django's ``save``; ``update_fields`` gains the
                preference when settling changes it.
        """
        named: Iterable[str] | None = kwargs.get("update_fields")
        update_fields = None if named is None else set(named)
        if update_fields is not None:
            kwargs["update_fields"] = update_fields
        if update_fields is None or update_fields & PREFERENCE_SETTLING_FIELDS:
            settled = settled_preferred_contact(
                filled_contact_methods(self), self.preferred_contact
            )
            if settled != self.preferred_contact:
                self.preferred_contact = settled
                if update_fields is not None:
                    update_fields.add(PREFERRED_CONTACT_FIELD)
        super().save(*args, **kwargs)

    # Plain Meta (not inheriting AbstractOrigamiUser.Meta) to match this app's
    # existing recorded migration state exactly — inheriting would add explicit
    # verbose_name options and produce a spurious AlterModelOptions migration.
    class Meta:
        db_table = "accounts_user"
