"""The sign-up and login pages say why they ask and why the visitor is there.

Issue #203: the register form asked for a real name, an email, a phone number
and a Discord name, all optional, and said nothing about what any was for or
who would see it. Each now carries a line saying both, read from
``config/accounts-pages.toml`` (``settings.ACCOUNTS_PAGES_WORDING``); a
player's own profile, which asks for the same fields, shows the same lines.

Issue #204: a visitor sent to the login page by a members-only page was not
told the page needs an account, and the Register link dropped ``next``. The
login page now says so when ``next`` came from such a page, and both doors
carry ``next`` on to the other.

The shipped wording is Spencer's to edit, so these tests pin none of it: they
run under fixed words in which each line is its own table and key.
"""

import re
from dataclasses import fields
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils.http import urlencode
from origami_auth.views import PROFILE_FIELDS

from accounts.models import PENDING_EMAIL_FIELDS, User
from accounts.wording import AccountsPagesWording, RegisterWords, load_pages_wording
from common.templatetags.sign_in import SIGN_IN_CHOSEN_PARAMETER, SIGN_IN_CHOSEN_VALUE
from common.test_helpers import BaseTestCase
from common.tests.refusal_scan import FORM_ERROR_CALL, literal_refusals
from common.wording import fixed_wording

ROOT = Path(settings.BASE_DIR)
FIXED_WORDS = fixed_wording(AccountsPagesWording)

#: Run under words in which each line is its own table and key.
with_fixed_words = override_settings(ACCOUNTS_PAGES_WORDING=FIXED_WORDS)

#: The lines above the optional fields, which explain no single field.
ABOVE_THE_FIELDS = {"optional_intro", "who_sees"}

#: The fields each line explains, in the order the pages show them.
EXPLAINED_FIELDS = [
    word_field.name
    for word_field in fields(RegisterWords)
    if word_field.name not in ABOVE_THE_FIELDS
]

#: A page that needs an account, and so sends a visitor to log in.
MEMBERS_ONLY_PAGE = reverse("profile")
NOTICE_ID = 'id="members-only-notice"'
REGISTER_PASSWORD = "brand-new-password-1"
#: The label that promised texts the site never sends (#203).
OLD_PHONE_LABEL = "Phone (SMS)"


def help_line(field_name: str) -> str:
    """The fixed line for ``field_name`` as a page renders it."""
    text = getattr(FIXED_WORDS.register, field_name)
    return f'<span class="field-hint" id="id_{field_name}-help">{text}</span>'


def described_by(field_name: str) -> str:
    """The input's reference to that line."""
    return f"id_{field_name}-help"


def with_query(url_name: str, **query: str) -> str:
    """``url_name``'s path with ``query``, encoded as the pages encode it."""
    return f"{reverse(url_name)}?{urlencode(query)}"


class ShippedPagesWordingTest(SimpleTestCase):
    def test_the_shipped_file_loads_and_settings_hold_the_named_file(self) -> None:
        load_pages_wording(ROOT / "config" / "accounts-pages.toml")
        self.assertEqual(
            load_pages_wording(settings.ACCOUNTS_PAGES_WORDING_FILE),
            settings.ACCOUNTS_PAGES_WORDING,
        )

    def test_every_optional_profile_field_has_a_line(self) -> None:
        self.assertEqual(set(EXPLAINED_FIELDS), set(PROFILE_FIELDS))


#: The fields the pages promise only Admins and Game Masters see: the five
#: the account library lists, and the address waiting to replace the email
#: on file with the time its link went (an email in all but name), each from
#: the one list that names it.
CONTACT_FIELDS = "|".join(sorted({*PROFILE_FIELDS, *PENDING_EMAIL_FIELDS}))

#: Each shape a read of a contact field takes. A quoted name covers
#: ``getattr(user, "email")`` and ``.values("real_name")``. A lookup covers a
#: field reached across a relation, with or without a comparison after it:
#: ``F("player__real_name")``, ``player__email=`` and
#: ``player__real_name__icontains=``. A filter name covers a field named
#: first in a keyword, so a search cannot leak a name or an address letter by
#: letter: ``filter(email=x)``, ``filter(email__iexact=x)``,
#: ``Q(email__icontains=q)``; ``==`` is a comparison, not a keyword.
QUOTED_FIELD = re.compile(rf"[\"']({CONTACT_FIELDS})[\"']")
LOOKUP_FIELD = re.compile(rf"__({CONTACT_FIELDS})(?=__|\b)")
FILTER_NAME = re.compile(rf"(?:\b|__)({CONTACT_FIELDS})(?:__\w+)?\s*=(?!=)")
#: An attribute read; group 1 is the receiver's name, group 2 a ``)`` or
#: ``]`` that stands before the dot (``owner().email``, ``players[0].discord``),
#: whose receiver cannot be named and so is always flagged.
ATTRIBUTE_FIELD = re.compile(rf"(\w*)([)\]]?)\.({CONTACT_FIELDS})\b")
#: A name that reaches a contact field without spelling it: Django's pointer
#: to the email column, and the account library's and this site's lists of
#: the fields. Code outside accounts/ has no reason to hold any of them.
INDIRECT_FIELD = re.compile(
    r"\b(EMAIL_FIELD|get_email_field_name|PROFILE_FIELDS|PENDING_EMAIL_FIELDS)\b"
)
#: A whole account written out at once, every field with it. ``serialize``
#: is matched bare, so ``serializers.serialize``, an aliased module's
#: ``dumpers.serialize`` and an imported ``serialize`` are all caught.
WHOLE_OBJECT_DUMP = re.compile(
    r"\bmodel_to_dict\s*\(|\bserialize\s*\(|\bvars\s*\(|\.__dict__\b"
)
#: Every column of a queryset at once: ``values()`` or ``values_list()`` with
#: no field named. Counted only on a line that also reaches a manager
#: (``objects.``), so a dict's own ``.values()`` stays quiet.
EVERY_COLUMN = re.compile(r"\.values(_list)?\s*\(\s*\)")
MANAGER = "objects."
#: Receivers whose attributes of these names are not an account's data: a
#: form and its cleaned data, the pages' wording, settings and the text limits.
NOT_AN_ACCOUNT = frozenset(
    {
        "form",
        "cleaned_data",
        "contact_help",
        "settings",
        "account_text_limits",
        "ACCOUNT_TEXT_LIMITS",
    }
)


#: Whole-object dumps outside accounts/ that hold no account, each allowed
#: by its file and its exact line (so another dump in the same file still
#: fails), with the reason it is safe.
ALLOWED_DUMPS = {
    (
        "gm/hand_records.py",
        'return model_to_dict(entity, fields=["kind", *ENTITY_FIELDS])',
    ): "a Game Master scene entity, not an account, and only the listed fields",
    (
        "gm/hand_records.py",
        'return model_to_dict(thread, fields=["text", "resolved", "resolution"])',
    ): "a story thread, not an account, and only the listed fields",
    (
        "characters/models.py",
        "self.__dict__.pop(attribute, None)",
    ): "a character dropping its own cached values after a save; it reads nothing",
    (
        "expeditions/kept.py",
        "kept = serializers.serialize(ROW_FORMAT, rows)",
    ): (
        "an expedition's figures, seats and pairings, and a place in its "
        "party, none of which has a column of an account's: a place names who "
        "added it by key (expeditions/tests/test_kept.py holds it to those four)"
    ),
}


def contact_field_reads(text: str) -> list[tuple[int, str]]:
    """Every line of ``text`` that reads a contact field or dumps a whole object.

    A regular-expression guard: it catches how a read is spelled, not where
    data flows, one line at a time. It cannot see a field name built at run
    time (``getattr(user, f"{prefix}mail")``, a name passed in from
    elsewhere), an expression split across lines, a value an accounts/
    helper returns to its caller, an aliased ``model_to_dict``, a
    ``ModelSerializer`` whose ``fields`` are ``"__all__"``, ``copy``,
    ``pickle`` or ``__getstate__`` of an account, a related manager's
    ``values()`` with no field named (``user.seats.values()``, which has no
    ``objects.`` on its line), raw SQL naming a column (``.raw(...)``,
    ``cursor.execute(...)``), or an account rendered whole, as
    ``{{ seat.player }}`` renders ``str(user)``. The last is held by
    :class:`AnAccountPrintsOnlyItsUsernameTest` instead; the rest are the
    reviewer's to catch.

    Args:
        text: A template's or a module's source.

    Returns:
        ``(line number, stripped line)`` for each line that does, in order.
    """
    hits = []
    for number, line in enumerate(text.splitlines(), start=1):
        attribute_read = any(
            closing_bracket or receiver not in NOT_AN_ACCOUNT
            for receiver, closing_bracket, _field in ATTRIBUTE_FIELD.findall(line)
        )
        every_column = MANAGER in line and EVERY_COLUMN.search(line)
        if (
            attribute_read
            or every_column
            or QUOTED_FIELD.search(line)
            or LOOKUP_FIELD.search(line)
            or FILTER_NAME.search(line)
            or INDIRECT_FIELD.search(line)
            or WHOLE_OBJECT_DUMP.search(line)
        ):
            hits.append((number, line.strip()))
    return hits


class TheGuardCanFailTest(SimpleTestCase):
    """The guard below catches every shape a read can take (a guard that cannot
    fail proves nothing), and passes what is not an account's data."""

    READS = (
        "address = user.email",
        'address = getattr(user, "email")',
        "rows = User.objects.values('username', 'real_name')",
        'phones = Seat.objects.values_list("user__phone")',
        "seats = Seat.objects.filter(player__email=address)",
        'names = Seat.objects.annotate(name=F("player__real_name"))',
        "address = session.owner().email",
        "handle = players[0].discord",
        "payload = model_to_dict(user)",
        'payload = serializers.serialize("json", users)',
        "payload = vars(user)",
        "payload = user.__dict__",
        "choice = account.preferred_contact",
        # The address waiting to replace the email on file.
        "address = user.pending_email",
        "seats = Seat.objects.filter(player__pending_email=address)",
        # Names that reach a field without spelling it.
        "address = getattr(user, User.EMAIL_FIELD)",
        "address = getattr(user, user.get_email_field_name())",
        "data = {name: getattr(user, name) for name in PROFILE_FIELDS}",
        "data = {name: getattr(user, name) for name in PENDING_EMAIL_FIELDS}",
        # Dumps however the call is spelled.
        'payload = serialize("json", users)',
        'payload = dumpers.serialize("json", users)',
        "payload = model_to_dict (user)",
        "payload = json.dumps(vars (user))",
        # Every column of a queryset.
        "rows = list(User.objects.values())",
        "rows = User.objects.values_list()",
        "rows = User.objects.filter(pk=pk).values( )",
        # Filters, which a search could use to leak a field letter by letter.
        "found = User.objects.filter(email__iexact=address)",
        "taken = User.objects.filter(email=address).exists()",
        "matches = User.objects.filter(Q(email__icontains=query))",
        "local = User.objects.filter(phone__startswith='+1')",
        "seats = Seat.objects.filter(player__real_name__icontains=query)",
    )
    NOT_READS = (
        "address = form.email",
        # A dict's own values, with no manager on the line.
        "totals = sum(scores.values())",
        "pairs = list(mapping.values())",
        "payload = deserialize(blob)",
        'address = form.cleaned_data["new_email"]',
        "limit = account_text_limits.phone",
        "line = contact_help.discord",
        "host = settings.EMAIL_HOST",
        "name = user.username",
        "words = 'an email to the Game Master'",
        # A field whose name only begins like a contact field's, and a
        # comparison rather than a keyword.
        "confirmed = User.objects.filter(email_verified=True)",
        "if email == expected:",
    )

    def test_every_shape_of_a_read_is_caught(self) -> None:
        for line in self.READS:
            with self.subTest(line=line):
                self.assertTrue(contact_field_reads(line), line)

    def test_what_is_not_an_accounts_data_passes(self) -> None:
        for line in self.NOT_READS:
            with self.subTest(line=line):
                self.assertEqual(contact_field_reads(line), [], line)


class TheLinesStayTrueTest(SimpleTestCase):
    """Only the pages the lines name show the contact fields (#203).

    The pages tell a player their real name, email, phone and Discord are
    seen only by them and the site's Admins and Game Masters. That holds while
    only these templates read those fields off an account: the sign-up page
    (the visitor's own entries), the profile (the holder's own, or an Admin's
    or Game Master's view) and the users list (Admins and Game Masters), with
    the email-change and reset pages, which show the holder's own address,
    and the preferred-contact partial the first two include.
    A template added to this list must keep the lines true.
    """

    ALLOWED = {
        "accounts/templates/accounts/register.html",
        "accounts/templates/accounts/profile.html",
        "accounts/templates/accounts/users_list.html",
        "accounts/templates/accounts/email_change.html",
        "accounts/templates/accounts/password_reset_form.html",
        # Included by the sign-up page and the profile only.
        "accounts/templates/accounts/partials/contact_select.html",
    }

    def test_only_the_named_pages_read_the_contact_fields(self) -> None:
        # Every template, whatever its extension: an email body (.txt) reads
        # an account as surely as a page does.
        readers = set()
        for template in ROOT.glob("**/templates/**/*"):
            if ".venv" in template.parts or "node_modules" in template.parts:
                continue
            if not template.is_file():
                continue
            if contact_field_reads(template.read_text(encoding="utf-8")):
                readers.add(template.relative_to(ROOT).as_posix())
        self.assertLessEqual(readers, self.ALLOWED)


class AnAccountPrintsOnlyItsUsernameTest(BaseTestCase):
    """An account rendered whole shows its username and nothing else (#203).

    A page outside accounts/ that names a player prints the account itself
    (``{{ seat.player }}``) or its full name, which the guard cannot read as
    a contact field. That is safe only while ``str(user)`` is the username
    and ``get_full_name()`` is built from Django's first and last names,
    never the real name the pages promise to keep to Admins and Game Masters.
    """

    def test_str_is_the_username_and_the_full_name_is_not_the_real_name(
        self,
    ) -> None:
        player = self.create_user(
            username="lanternwright", real_name="Invented Realname"
        )

        self.assertEqual(str(player), player.username)
        self.assertNotIn(player.real_name, player.get_full_name())


class NoCodeOutsideAccountsReadsTheContactFieldsTest(SimpleTestCase):
    """The same promise, held over Python outside the accounts app (#203).

    A view, an export or a Game Master prompt that started reading a player's
    real name, email, phone, Discord or preferred contact, or writing out a
    whole account, would show it to someone the pages say never sees it. The
    accounts app, Django's admin for it included, is where those fields
    belong; tests only set them up.
    """

    def test_no_python_outside_accounts_reads_the_contact_fields(self) -> None:
        readers = []
        for module in ROOT.glob("**/*.py"):
            relative = module.relative_to(ROOT)
            if relative.parts[0] in {".venv", "node_modules", "accounts"}:
                continue
            if "tests" in relative.parts or module.name.startswith("test_"):
                continue
            path = relative.as_posix()
            readers.extend(
                f"{path}:{number}: {line}"
                for number, line in contact_field_reads(
                    module.read_text(encoding="utf-8")
                )
                if (path, line) not in ALLOWED_DUMPS
            )
        self.assertEqual(readers, [])

    def test_every_allowed_dump_is_still_there(self) -> None:
        """An allowance whose line has gone is stale and must be removed."""
        for path, line in ALLOWED_DUMPS:
            with self.subTest(path=path):
                source = (ROOT / path).read_text(encoding="utf-8")
                self.assertIn(line, [text.strip() for text in source.splitlines()])


@with_fixed_words
class RegisterPageExplainsEachFieldTest(BaseTestCase):
    def test_each_optional_field_says_what_it_is_for(self) -> None:
        response = self.client.get(reverse("register"))

        self.assertContains(response, FIXED_WORDS.register.optional_intro)
        self.assertContains(response, FIXED_WORDS.register.who_sees)
        for field_name in EXPLAINED_FIELDS:
            with self.subTest(field=field_name):
                self.assertContains(response, help_line(field_name), html=True)
                self.assertContains(response, described_by(field_name))

    def test_the_phone_label_promises_no_texts(self) -> None:
        response = self.client.get(reverse("register"))

        self.assertNotContains(response, OLD_PHONE_LABEL)


@with_fixed_words
class ProfileExplainsEachFieldTest(BaseTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.player = self.create_user(username="lamplighter")

    def test_your_own_profile_says_what_each_field_is_for(self) -> None:
        self.login_as(self.player)

        response = self.client.get(reverse("profile"))

        self.assertContains(response, FIXED_WORDS.register.who_sees)
        for field_name in EXPLAINED_FIELDS:
            with self.subTest(field=field_name):
                self.assertContains(response, help_line(field_name), html=True)
        self.assertNotContains(response, OLD_PHONE_LABEL)

    def test_another_accounts_profile_does_not_speak_to_its_viewer(self) -> None:
        """The lines say "only you ... see these"; an Admin is not that "you"."""
        admin = self.create_user(username="keeper", is_role_admin=True)
        self.login_as(admin)

        response = self.client.get(reverse("user_profile", args=[self.player.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, FIXED_WORDS.register.who_sees)
        for field_name in EXPLAINED_FIELDS:
            with self.subTest(field=field_name):
                self.assertNotContains(response, described_by(field_name))
                self.assertNotContains(
                    response, getattr(FIXED_WORDS.register, field_name)
                )


@with_fixed_words
class LoginSaysWhyTheVisitorIsHereTest(BaseTestCase):
    def test_a_members_only_page_sends_the_visitor_to_a_page_that_says_so(
        self,
    ) -> None:
        response = self.client.get(MEMBERS_ONLY_PAGE, follow=True)

        self.assertEqual(response.request["PATH_INFO"], reverse("login"))
        self.assertContains(response, FIXED_WORDS.login.members_only)
        self.assertContains(response, with_query("register", next=MEMBERS_ONLY_PAGE))

    def test_the_plain_login_page_says_nothing_of_the_kind(self) -> None:
        response = self.client.get(reverse("login"))

        self.assertNotContains(response, NOTICE_ID)
        self.assertContains(response, f'href="{reverse("register")}"')

    def test_a_chosen_sign_in_is_not_told_the_page_needs_an_account(self) -> None:
        """The arena's "Sign in" links come from public pages (#204)."""
        query = {
            "next": "/tarmar/battles/",
            SIGN_IN_CHOSEN_PARAMETER: SIGN_IN_CHOSEN_VALUE,
        }

        response = self.client.get(with_query("login", **query))

        self.assertNotContains(response, NOTICE_ID)
        self.assertContains(response, with_query("register", next="/tarmar/battles/"))

    def test_a_next_off_the_site_is_neither_announced_nor_carried(self) -> None:
        for destination in ("https://elsewhere.test/", "//elsewhere.test/"):
            with self.subTest(next=destination):
                response = self.client.get(with_query("login", next=destination))

                self.assertNotContains(response, NOTICE_ID)
                self.assertNotContains(response, "elsewhere.test")


class RegisteringCarriesNextTest(BaseTestCase):
    def test_the_register_page_links_back_to_login_with_next(self) -> None:
        """Picking Login here is a chosen sign-in: nothing more to explain."""
        response = self.client.get(with_query("register", next=MEMBERS_ONLY_PAGE))

        login_link = with_query(
            "login",
            next=MEMBERS_ONLY_PAGE,
            **{SIGN_IN_CHOSEN_PARAMETER: SIGN_IN_CHOSEN_VALUE},
        )
        self.assertContains(response, login_link.replace("&", "&amp;"))
        followed = self.client.get(login_link)
        self.assertNotContains(followed, NOTICE_ID)

    def test_the_plain_register_page_links_to_the_plain_login_page(self) -> None:
        response = self.client.get(reverse("register"))

        self.assertContains(response, f'href="{reverse("login")}" id="login-link"')

    def test_registering_from_a_members_only_link_lands_on_that_page(self) -> None:
        response = self.client.post(
            with_query("register", next=MEMBERS_ONLY_PAGE),
            {
                "username": "newcomer",
                "password1": REGISTER_PASSWORD,
                "password2": REGISTER_PASSWORD,
            },
        )

        self.assertRedirects(response, MEMBERS_ONLY_PAGE)
        self.assertTrue(User.objects.filter(username="newcomer").exists())


#: The account modules whose refusals tarmar-studio #246 moved into the
#: configuration, and the calls in each that hand a visitor words.
ACCOUNT_REFUSING_CALLS: dict[str, set[str]] = {
    "accounts/views.py": {"_json_error", "too_many_attempts", FORM_ERROR_CALL},
    "accounts/forms.py": {FORM_ERROR_CALL},
}

#: ``too_many_attempts``'s cache key names the counter it reads, not words.
ACCOUNT_STRUCTURE_KEYWORDS = frozenset({"counter_key"})

#: The management commands that refused a missing account in the one sentence,
#: each typing it for itself before #246.
NO_SUCH_ACCOUNT_COMMANDS = (
    "accounts/management/commands/password_reset_link.py",
    "accounts/management/commands/set_email_verified.py",
)


class AccountWordsAreConfigurationTest(SimpleTestCase):
    """tarmar-studio #246: the account pages' refusals and the words several
    pages share are read from the configuration, not typed into the code."""

    def test_the_account_views_refuse_in_configured_words(self) -> None:
        for module, calls in ACCOUNT_REFUSING_CALLS.items():
            with self.subTest(module=module):
                self.assertEqual(
                    literal_refusals(
                        ROOT / module,
                        calls,
                        structure_keywords=ACCOUNT_STRUCTURE_KEYWORDS,
                    ),
                    [],
                )

    def test_the_commands_read_the_missing_account_sentence(self) -> None:
        shipped = settings.ACCOUNTS_PAGES_WORDING.commands.no_such_account
        typed = shipped.split("{", 1)[0]
        for module in NO_SUCH_ACCOUNT_COMMANDS:
            with self.subTest(module=module):
                source = (ROOT / module).read_text(encoding="utf-8")
                self.assertIn("pages_words().commands.no_such_account", source)
                self.assertNotIn(typed, source)


@with_fixed_words
class SharedAccountWordsFollowTheConfigurationTest(BaseTestCase):
    """The email change and confirmation pages, and the profile's link to the
    first, show the configured words (tarmar-studio #246)."""

    def setUp(self) -> None:
        super().setUp()
        self.account = self.create_user("words-holder")
        self.login_as(self.account)

    def test_the_email_change_page_and_its_link_read_the_configuration(
        self,
    ) -> None:
        change = self.client.get(reverse("email_change"))
        self.assertContains(change, "<h1>email_change.title</h1>", html=True)
        self.assertContains(change, "links.back_to_profile")
        profile = self.client.get(reverse("profile"))
        self.assertContains(profile, "email_change.title")

    def test_a_spent_confirmation_link_offers_a_new_one_in_configured_words(
        self,
    ) -> None:
        response = self.client.get(
            reverse("email_confirm", kwargs={"uidb64": "spent", "token": "spent"})
        )
        self.assertContains(response, "links.ask_for_new_link")

    def test_a_visitor_is_sent_to_log_in_for_a_new_link_in_configured_words(
        self,
    ) -> None:
        self.client.logout()
        response = self.client.get(
            reverse("email_confirm", kwargs={"uidb64": "spent", "token": "spent"})
        )
        # One configured sentence, the link in its place (#246 review).
        self.assertContains(
            response,
            "links.log_in_to_ask_for_new_link "
            f'<a href="{reverse("login")}">links.log_in</a>',
        )

    def test_the_sign_up_and_reset_pages_link_to_login_in_configured_words(
        self,
    ) -> None:
        """Every account page that links to Login names it as the
        configuration does, each line one configured sentence with its links
        in their places, so the words around a link can be reworded (#246
        and its review). A fixed sentence lists its names in order: the
        links come after its key, the first name first."""
        self.client.logout()
        login = reverse("login")
        register = self.client.get(reverse("register"))
        self.assertContains(
            register,
            "links.already_have_an_account "
            f'<a href="{login}" id="login-link">links.log_in</a>',
        )
        complete = self.client.get(reverse("password_reset_complete"))
        self.assertContains(complete, f'<a href="{login}">links.log_in</a>', html=True)
        sent = self.client.get(reverse("password_reset_done"))
        self.assertContains(
            sent,
            "password_reset.another_address_or_log_in "
            f'<a href="{login}">links.back_to_log_in links.log_in</a> '
            f'<a href="{reverse("password_reset")}">'
            "password_reset.try_another_address</a>",
        )
        asking = self.client.get(reverse("password_reset"))
        self.assertContains(
            asking,
            "password_reset.remembered_it "
            f'<a href="{login}">Links.back_to_log_in links.log_in</a>',
        )
