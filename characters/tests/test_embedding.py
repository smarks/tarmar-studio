"""The character sheet with the embed flag, framed in the dashboard (#427).

The flag lets this site's own pages frame the sheet and leaves out the site's
header; without it the sheet refuses to be framed as every page does. It
changes nothing about who may open the sheet or what they may do on it, but
for the way out: no link back to the list, and a delete answered by a page
the panel may frame.
"""

from django.conf import settings
from django.test import override_settings
from django.urls import reverse
from django.utils.html import escape

from characters.embedding import (
    EMBED_PARAMETER,
    EMBED_VALUE,
    embedded_sheet_address,
    with_embed_flag,
)
from characters.refusal_words import refusal_words
from common.framing import FRAME_ANCESTORS, FRAME_SOURCES
from common.test_helpers import BaseTestCase, create_character
from common.tests.test_csp import ENFORCED_HEADER as ENFORCED
from common.tests.test_csp import REPORT_ONLY_HEADER as REPORT_ONLY
from common.tests.test_csp import directives

EMBEDDED_BODY = 'class="embedded-page"'
GUEST_SCRIPT = "js/expedition-edit-panel.js"
FRAME_OPTIONS = "X-Frame-Options"
BACK_TO_THE_LIST = "Back to Characters"


class EmbeddedSheetTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm(username="framing-gm")
        self.owner = self.create_player(username="framing-owner")
        self.stranger = self.create_player(username="framing-stranger")
        self.character = create_character(self.owner, name="Ysolde")
        self.plain = reverse("characters:edit", args=[self.character.pk])
        self.embedded = embedded_sheet_address(self.character.pk)

    def test_the_embedded_address_is_the_sheet_with_the_flag(self):
        self.assertEqual(self.embedded, f"{self.plain}?{EMBED_PARAMETER}={EMBED_VALUE}")

    def test_without_the_flag_the_sheet_refuses_to_be_framed(self):
        self.login_as(self.game_master)
        response = self.client.get(self.plain)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response[FRAME_OPTIONS], "DENY")
        self.assertEqual(directives(response[ENFORCED])[FRAME_ANCESTORS], ["'none'"])
        content = response.content.decode()
        self.assertNotIn(EMBEDDED_BODY, content)
        self.assertNotIn(GUEST_SCRIPT, content)

    def test_another_value_of_the_flag_is_no_flag(self):
        self.login_as(self.game_master)
        response = self.client.get(f"{self.plain}?{EMBED_PARAMETER}=yes")
        self.assertEqual(response[FRAME_OPTIONS], "DENY")
        self.assertEqual(directives(response[ENFORCED])[FRAME_ANCESTORS], ["'none'"])
        self.assertNotIn(EMBEDDED_BODY, response.content.decode())

    def test_with_the_flag_only_this_site_may_frame_it(self):
        self.login_as(self.game_master)
        response = self.client.get(self.embedded)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response[FRAME_OPTIONS], "SAMEORIGIN")
        policy = directives(response[ENFORCED])
        self.assertEqual(policy[FRAME_ANCESTORS], ["'self'"])
        # Every other directive is the site's own: the sheet frames nothing,
        # and its scripts still need the nonce.
        self.assertEqual(policy[FRAME_SOURCES], ["'none'"])
        self.assertTrue(
            any(source.startswith("'nonce-") for source in policy["script-src"])
        )
        self.assertNotIn(REPORT_ONLY, response)

    def test_with_the_flag_the_page_drops_the_site_s_frame_and_talks_to_the_panel(
        self,
    ):
        self.login_as(self.game_master)
        content = self.client.get(self.embedded).content.decode()
        self.assertIn(EMBEDDED_BODY, content)
        self.assertIn(GUEST_SCRIPT, content)
        self.assertIn(f'data-character-id="{self.character.pk}"', content)

    def test_the_flag_opens_no_sheet_the_reader_could_not_open_without_it(self):
        self.login_as(self.stranger)
        self.assertEqual(self.client.get(self.plain).status_code, 404)
        self.assertEqual(self.client.get(self.embedded).status_code, 404)

    def test_the_flag_grants_no_edit_to_a_reader(self):
        """A public character is read by anybody; with the flag a stranger
        still gets the read-only sheet."""
        self.character.is_public = True
        self.character.save(update_fields=["is_public"])
        self.login_as(self.stranger)
        plain = self.client.get(self.plain)
        embedded = self.client.get(self.embedded)
        self.assertFalse(plain.context["can_edit"])
        self.assertFalse(embedded.context["can_edit"])

    def test_signed_out_the_flag_still_sends_to_sign_in(self):
        response = self.client.get(self.embedded)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_with_the_policy_reported_only_the_flag_changes_that_header(self):
        """CSP_ENFORCED=false sends the policy as Report-Only: the flag then
        changes that header and does not start enforcing one."""
        policy = settings.CONTENT_SECURITY_POLICY
        with override_settings(SECURE_CSP=None, SECURE_CSP_REPORT_ONLY=policy):
            self.login_as(self.game_master)
            response = self.client.get(self.embedded)
        self.assertNotIn(ENFORCED, response)
        self.assertEqual(directives(response[REPORT_ONLY])[FRAME_ANCESTORS], ["'self'"])
        self.assertEqual(response[FRAME_OPTIONS], "SAMEORIGIN")


class EmbeddedWayOutTest(BaseTestCase):
    """The way off the framed sheet: no link back to the list (the panel's
    Close is the way back), and a delete that stays in the panel."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm(username="way-out-gm")
        self.owner = self.create_player(username="way-out-owner")
        self.stranger = self.create_player(username="way-out-stranger")
        self.character = create_character(self.owner, name="Ysolde")
        self.plain = reverse("characters:edit", args=[self.character.pk])
        self.delete = reverse("characters:delete", args=[self.character.pk])
        self.embedded_delete = with_embed_flag(self.delete)
        self.login_as(self.game_master)

    def test_the_sheet_alone_links_back_to_the_list_and_deletes_to_it(self):
        content = self.client.get(self.plain).content.decode()
        self.assertIn(BACK_TO_THE_LIST, content)
        self.assertIn(f'action="{self.delete}" class="inline-form"', content)

    def test_framed_it_has_no_link_back_and_its_delete_stays_in_the_panel(self):
        content = self.client.get(
            embedded_sheet_address(self.character.pk)
        ).content.decode()
        self.assertNotIn(BACK_TO_THE_LIST, content)
        self.assertIn(
            f'action="{escape(self.embedded_delete)}" target="_self"', content
        )

    def test_a_delete_from_the_panel_answers_with_a_page_the_panel_may_frame(self):
        response = self.client.post(self.embedded_delete)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response[FRAME_OPTIONS], "SAMEORIGIN")
        self.assertEqual(directives(response[ENFORCED])[FRAME_ANCESTORS], ["'self'"])
        content = response.content.decode()
        self.assertIn(EMBEDDED_BODY, content)
        self.assertIn(
            escape(refusal_words().sheet.deleted_in_panel.format(name="Ysolde")),
            content,
        )
        # Not the sheet: the panel closes on seeing a page without its mark.
        self.assertNotIn(GUEST_SCRIPT, content)
        self.character.refresh_from_db()
        self.assertTrue(self.character.is_deleted)

    def test_a_delete_from_the_sheet_alone_still_goes_to_the_list(self):
        response = self.client.post(self.delete)
        self.assertRedirects(
            response, reverse("characters:list"), fetch_redirect_response=False
        )
        self.character.refresh_from_db()
        self.assertTrue(self.character.is_deleted)

    def test_the_flag_lets_no_one_delete_who_could_not_without_it(self):
        self.switch_to(self.stranger)
        self.assertEqual(self.client.post(self.embedded_delete).status_code, 403)
        self.character.refresh_from_db()
        self.assertFalse(self.character.is_deleted)
