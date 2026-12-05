"""The studio offers and accepts a write to another account only where the
library would.

origami-auth ranks the account being edited or deleted
(``origami_auth.views.may_manage_target``): a Game Master manages neither an
Admin nor a superuser, and an Admin does not manage a superuser. The studio
draws the profile's inputs, the role checkboxes, the address's Set button and
the users list's Delete buttons itself, and writes the address and the role
guard on its own paths, so each of those reads the same rule. Every refusal
here is the library's 403; the page renders read-only where it would come.
"""

from django.core.cache import cache

from accounts.models import User
from common.test_helpers import BaseTestCase

PROFILE_URL = "/tarmar/accounts/profile/{pk}/"
UPDATE_URL = "/tarmar/accounts/profile/{pk}/update-field/"
DELETE_URL = "/tarmar/accounts/users/{pk}/delete/"
USERS_URL = "/tarmar/accounts/users/"
#: What the profile renders on an input it will save.
AUTOSAVE_REAL_NAME = 'id="id_real_name" maxlength'
ROLE_CHECKBOX = 'id="id_is_role_admin"'
EMAIL_SET_BUTTON = 'id="email-set-button"'
UPDATE_SCRIPT_URL = "/update-field/"
READ_ONLY_NOTE_ID = 'id="profile-read-only"'
CONTACT_INPUT_IDS = ("id_real_name", "id_phone", "id_discord")


class OutrankedAccountTestCase(BaseTestCase):
    """A player, a Game Master, an Admin and a superuser to point them at."""

    def setUp(self) -> None:
        super().setUp()
        # Each write endpoint is rate limited in the shared cache.
        cache.clear()
        self.dm = self.create_dm()
        self.admin = self.create_admin()
        self.superuser = self.create_user(
            username="superuser",
            is_superuser=True,
            is_staff=True,
            is_role_admin=True,
            real_name="Kept Name",
            email="kept@example.test",
            email_verified=True,
        )
        self.player = self.create_player(phone="555-0100", email="p@example.test")

    def post_field(self, target: User, field: str, value: object) -> int:
        """Post one field to ``target``'s profile and return the status.

        Args:
            target: The account written to.
            field: The field named.
            value: The value posted.

        Returns:
            The response's status code.
        """
        response = self.client.post(
            UPDATE_URL.format(pk=target.pk),
            {"field": field, "value": value},
            content_type="application/json",
        )
        return response.status_code


class ProfileRendersWhatTheEndpointAccepts(OutrankedAccountTestCase):
    """The profile is read-only where every save from it would be refused."""

    def assert_read_only(self, target: User) -> None:
        """Assert ``target``'s profile offers the viewer nothing to save.

        Args:
            target: The profile opened.
        """
        response = self.client.get(PROFILE_URL.format(pk=target.pk))
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        for input_id in CONTACT_INPUT_IDS:
            with self.subTest(input_id=input_id):
                tag_start = page.index(f'id="{input_id}"')
                tag = page[tag_start : page.index(">", tag_start)]
                self.assertIn("readonly", tag)
                self.assertNotIn("autosave", tag)
        select_start = page.index('<select name="preferred_contact"')
        select_tag = page[select_start : page.index(">", select_start)]
        self.assertIn("disabled", select_tag)
        self.assertNotIn("autosave", select_tag)
        # No hint is drawn, so nothing describes the select (an empty
        # aria-describedby names no element).
        self.assertNotIn("aria-describedby", select_tag)
        self.assertNotContains(response, ROLE_CHECKBOX)
        self.assertNotContains(response, EMAIL_SET_BUTTON)
        self.assertNotContains(response, UPDATE_SCRIPT_URL)
        self.assertContains(response, READ_ONLY_NOTE_ID)

    def assert_editable(self, target: User) -> None:
        """Assert ``target``'s profile offers the viewer its fields to save.

        Args:
            target: The profile opened.
        """
        response = self.client.get(PROFILE_URL.format(pk=target.pk))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="autosave"')
        self.assertContains(response, UPDATE_SCRIPT_URL)
        self.assertNotContains(response, READ_ONLY_NOTE_ID)
        self.assertContains(response, 'aria-describedby="preferred-contact-rule"')

    def test_a_game_master_sees_an_admins_profile_read_only(self) -> None:
        self.login_as(self.dm)
        self.assert_read_only(self.admin)

    def test_a_game_master_sees_a_superusers_profile_read_only(self) -> None:
        self.login_as(self.dm)
        self.assert_read_only(self.superuser)

    def test_an_admin_sees_a_superusers_profile_read_only(self) -> None:
        self.login_as(self.admin)
        self.assert_read_only(self.superuser)

    def test_a_game_master_still_edits_a_players_profile(self) -> None:
        self.login_as(self.dm)
        self.assert_editable(self.player)

    def test_an_admin_still_edits_another_admin_with_roles_and_address(self) -> None:
        other_admin = self.create_admin(username="secondadmin")
        self.login_as(self.admin)
        self.assert_editable(other_admin)
        response = self.client.get(PROFILE_URL.format(pk=other_admin.pk))
        self.assertContains(response, ROLE_CHECKBOX)
        self.assertContains(response, EMAIL_SET_BUTTON)

    def test_a_superuser_edits_another_superuser(self) -> None:
        other_superuser = self.create_user(
            username="secondsuper", is_superuser=True, is_role_admin=True
        )
        self.login_as(self.superuser)
        self.assert_editable(other_superuser)

    def test_your_own_profile_stays_editable(self) -> None:
        self.login_as(self.dm)
        response = self.client.get("/tarmar/accounts/profile/")
        self.assertContains(response, 'class="autosave"')
        self.assertNotContains(response, READ_ONLY_NOTE_ID)


class StudioPathsRefuseWhatTheLibraryRefuses(OutrankedAccountTestCase):
    """The studio's own write paths answer the library's 403 for these targets."""

    def test_an_admin_cannot_set_a_superusers_address(self) -> None:
        """The studio's own address path (#954) used to skip the rank check."""
        self.login_as(self.admin)
        status = self.post_field(self.superuser, "email", "taken@example.test")
        self.assertEqual(status, 403)
        self.superuser.refresh_from_db()
        self.assertEqual(self.superuser.email, "kept@example.test")
        self.assertFalse(self.superuser.pending_email)

    def test_an_admin_cannot_change_a_superusers_roles(self) -> None:
        self.login_as(self.admin)
        self.assertEqual(self.post_field(self.superuser, "is_dm", True), 403)
        self.superuser.refresh_from_db()
        self.assertFalse(self.superuser.is_dm)

    def test_an_admin_cannot_change_a_superusers_contact_fields(self) -> None:
        self.login_as(self.admin)
        for field, value in (
            ("real_name", "Taken"),
            ("phone", "555-0199"),
            ("discord", "taker"),
            ("preferred_contact", "discord"),
        ):
            with self.subTest(field=field):
                self.assertEqual(self.post_field(self.superuser, field, value), 403)
        self.superuser.refresh_from_db()
        self.assertEqual(self.superuser.real_name, "Kept Name")
        self.assertEqual(self.superuser.discord, "")

    def test_a_game_master_is_refused_an_admins_address_with_the_ranks_403(
        self,
    ) -> None:
        self.login_as(self.dm)
        self.assertEqual(self.post_field(self.admin, "email", "x@example.test"), 403)

    def test_an_admin_still_sets_a_players_address(self) -> None:
        self.login_as(self.admin)
        self.assertEqual(self.post_field(self.player, "email", "new@example.test"), 200)


class DeleteFollowsTheLibrarysRank(OutrankedAccountTestCase):
    """The studio's delete guard asks the library's rule and audits its no."""

    def test_an_admin_cannot_delete_a_superuser_and_it_is_audited(self) -> None:
        self.login_as(self.admin)
        with self.assertLogs("origami.audit", level="INFO") as captured:
            response = self.client.post(DELETE_URL.format(pk=self.superuser.pk))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(User.objects.filter(pk=self.superuser.pk).exists())
        logged = "\n".join(captured.output)
        self.assertIn("USER_DELETE_REFUSED", logged)
        self.assertIn(self.admin.username, logged)
        self.assertIn(self.superuser.username, logged)

    def test_a_superuser_can_delete_another_superuser(self) -> None:
        other_superuser = self.create_user(username="secondsuper", is_superuser=True)
        self.login_as(self.superuser)
        response = self.client.post(DELETE_URL.format(pk=other_superuser.pk))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(pk=other_superuser.pk).exists())

    def test_the_users_list_offers_an_admin_no_delete_on_a_superuser(self) -> None:
        self.login_as(self.admin)
        response = self.client.get(USERS_URL)
        self.assertNotContains(response, DELETE_URL.format(pk=self.superuser.pk))
        self.assertContains(response, DELETE_URL.format(pk=self.player.pk))

    def test_the_users_list_offers_a_game_master_no_delete_on_a_superuser(
        self,
    ) -> None:
        self.login_as(self.dm)
        response = self.client.get(USERS_URL)
        self.assertNotContains(response, DELETE_URL.format(pk=self.superuser.pk))
        self.assertNotContains(response, DELETE_URL.format(pk=self.admin.pk))

    def test_the_users_list_offers_a_superuser_every_other_delete(self) -> None:
        self.login_as(self.superuser)
        response = self.client.get(USERS_URL)
        for account in (self.dm, self.admin, self.player):
            with self.subTest(account=account.username):
                self.assertContains(response, DELETE_URL.format(pk=account.pk))
        self.assertNotContains(response, DELETE_URL.format(pk=self.superuser.pk))
