"""A Game Master can bring a character back or remove one (issue #403).

Session 29: a twin died in her fourth magic year, and the Game Master asked
the GM to "restore the two dead characters". Nothing could, so the GM built
new characters beside the dead one and the roster tangled. Spencer's rule for
the fix: the GM enforces the rules exactly for players, and a human with the
Game Master role may override them. These tests hold both halves: the two
actions do what they say, and a player's session cannot run them whatever the
model plans. Since issue #571 the characters are records; since #590 the
changes are plan actions.
"""

from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.utils import timezone

from characters.models import Character
from characters.tests.test_locking import record_locked_fetches
from common.test_helpers import BaseTestCase

from . import roster
from .engine import dm_system_prompt, system_prompt
from .models import GMSession
from .refusal_words import refusal_words
from .testing import run_actions

SURVIVE = patch("characters.skills.roll_survival_dice", return_value=(6, 6, 6, 18))
# Three years survived, then a natural 3 in the fourth: session 29's sister.
DIE_IN_YEAR_FOUR = [(6, 6, 6, 18)] * 3 + [(1, 1, 1, 3)]
FIRST_SKILL = patch("characters.skills.roll_track_position", return_value=1)


def _everyone(session: GMSession) -> dict[str, dict]:
    return {entry.identity: entry.values for entry in roster.roster(session)}


def _id(session: GMSession, name: str) -> int:
    """The id of the character named or labelled ``name``, ignoring case."""
    (character_id,) = [
        entry.character.pk
        for entry in roster.roster(session)
        if name.casefold() in (entry.character.name.casefold(), entry.label.casefold())
    ]
    return character_id


def twins_with_a_dead_sister(user) -> GMSession:
    """Session 29's roster: the brother lived, the sister died in year four."""
    session = GMSession.objects.create(user=user, name="Twins")
    with FIRST_SKILL:
        run_actions(
            session,
            {
                "action": "record_attributes",
                "new_character": {"label": "Twin Male"},
                "all": 18,
            },
            {
                "action": "record_attributes",
                "new_character": {"label": "Twin Female"},
                "all": 18,
            },
            is_game_master=True,
        )
        with SURVIVE:
            run_actions(
                session,
                {
                    "action": "play_years",
                    "character_id": _id(session, "Twin Male"),
                    "track": "underworld",
                    "years": 5,
                },
            )
        with patch(
            "characters.skills.roll_survival_dice", side_effect=DIE_IN_YEAR_FOUR
        ):
            run_actions(
                session,
                {
                    "action": "play_years",
                    "character_id": _id(session, "Twin Female"),
                    "track": "magic",
                    "years": 5,
                },
            )
    return session


class PromptTest(BaseTestCase):
    def test_only_the_game_masters_prompt_teaches_them(self):
        for phrase in ("brought back to life", "taken out of this session"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, dm_system_prompt())
                self.assertNotIn(phrase, system_prompt())


class ReviveTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.session = twins_with_a_dead_sister(self.create_admin())

    def test_a_dead_twin_comes_back_with_her_years_and_how_she_died(self):
        self.assertFalse(_everyone(self.session)["Twin Female"]["is_alive"])

        (result,) = run_actions(
            self.session,
            {
                "action": "revive_character",
                "character_id": _id(self.session, "Twin Female"),
            },
        )

        self.assertTrue(result.ran, result.error)
        sister = _everyone(self.session)["Twin Female"]
        self.assertTrue(sister["is_alive"])
        self.assertEqual(sister["death_cause"], "")
        self.assertEqual(len(sister["experience_log"][0]["years"]), 4)
        self.assertEqual(
            result.procedure["lines"],
            [
                "⚙️ Twin Female: brought back to life (had died: Failed survival check as a magic at age 20)"
            ],
        )

    def test_the_living_are_not_brought_back(self):
        (result,) = run_actions(
            self.session,
            {
                "action": "revive_character",
                "character_id": _id(self.session, "Twin Male"),
            },
        )

        self.assertFalse(result.ran)
        self.assertEqual(result.error, "is alive; there is nothing to bring back")


class RemoveTest(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.session = twins_with_a_dead_sister(self.create_admin())

    def test_removing_a_character_leaves_the_other(self):
        sister = _id(self.session, "Twin Female")
        # A chat-built character's Fatigue is rolled as it is made (#859), so
        # the fixture's sister is complete; this test pinned the older design,
        # in which she was still waiting for the roll. An incomplete
        # character is still not kept, so she is made one here.
        Character.objects.filter(pk=sister).update(fatigue_roll=None)

        (result,) = run_actions(
            self.session, {"action": "remove_character", "character_id": sister}
        )

        self.assertEqual(
            result.note, "Twin Female: removed Twin Female from this session"
        )
        self.assertEqual(set(_everyone(self.session)), {"Twin Male"})
        # She was still incomplete (no Fatigue roll), so she is not kept.
        self.assertTrue(Character.objects.get(pk=sister).is_deleted)

    def test_an_unfinished_character_is_deleted_by_the_characters_own_soft_delete(
        self,
    ):
        """The roster states no soft-delete column itself: the delete is
        ``characters.services.soft_delete_all``, as the list's bulk delete is
        (tarmar-studio #427)."""
        sister = _id(self.session, "Twin Female")
        Character.objects.filter(pk=sister).update(fatigue_roll=None)

        named: list[list[int]] = []
        real = roster.soft_delete_all

        def recorded(characters):
            # Read as the call is made: the queryset's own conditions match
            # nothing once it has done its work.
            named.append(list(characters.values_list("pk", flat=True)))
            return real(characters)

        with patch.object(roster, "soft_delete_all", side_effect=recorded):
            run_actions(
                self.session, {"action": "remove_character", "character_id": sister}
            )

        self.assertEqual(named, [[sister]])
        stored = Character.objects.get(pk=sister)
        self.assertTrue(stored.is_deleted)
        self.assertIsNotNone(stored.deleted_at)

    def test_removing_a_complete_character_only_detaches_them(self):
        brother = _id(self.session, "twin male")
        Character.objects.filter(pk=brother).update(fatigue_roll=7)

        with patch.object(
            roster, "soft_delete_all", wraps=roster.soft_delete_all
        ) as deleted:
            run_actions(
                self.session, {"action": "remove_character", "character_id": brother}
            )

        deleted.assert_not_called()
        self.assertEqual(set(_everyone(self.session)), {"Twin Female"})
        self.assertFalse(Character.objects.get(pk=brother).is_deleted)

    def test_removing_the_last_character_leaves_nobody(self):
        # A Game Master's account: the executor reads the role off the
        # account on each action (second review of #837), so a player's
        # account can no longer be handed Game Master authority by the caller.
        session = GMSession.objects.create(user=self.create_dm("kael"), name="s")
        run_actions(
            session,
            {
                "action": "record_attributes",
                "new_character": {"name": "Kael"},
                "all": 18,
            },
            is_game_master=True,
        )

        run_actions(
            session,
            {"action": "remove_character", "character_id": _id(session, "Kael")},
            is_game_master=True,
        )

        self.assertEqual(roster.roster(session), [])


class RemovingAnUnfinishedDraftTest(BaseTestCase):
    """Whether a draft is unfinished is decided on its row as it stands now
    (tarmar-studio #463)."""

    def setUp(self):
        super().setUp()
        self.owner = self.create_dm("drafter")
        self.session = GMSession.objects.create(user=self.owner, name="Drafts")
        run_actions(
            self.session,
            {
                "action": "record_attributes",
                "new_character": {"name": "Kael"},
                "all": 12,
            },
            is_game_master=True,
        )
        self.draft_id = _id(self.session, "Kael")
        Character.objects.filter(pk=self.draft_id).update(fatigue_roll=None)

    def test_a_draft_finished_since_it_was_read_is_detached_and_kept(self):
        """The executor read the draft when it was one roll short. The roll
        on its sheet lands before the removal writes: the character is
        complete now, so it is only detached, not deleted."""
        read_earlier = Character.objects.get(pk=self.draft_id)
        self.assertFalse(read_earlier.is_complete)
        Character.objects.filter(pk=self.draft_id).update(fatigue_roll=9)

        note = roster.remove(self.session, read_earlier)

        self.assertEqual(note, "removed Kael from this session")
        self.assertFalse(Character.objects.get(pk=self.draft_id).is_deleted)
        self.assertEqual(roster.roster(self.session), [])

    def test_the_note_names_the_character_by_the_name_it_has_now(self):
        read_earlier = Character.objects.get(pk=self.draft_id)
        Character.objects.filter(pk=self.draft_id).update(name="Kaela")

        note = roster.remove(self.session, read_earlier)

        self.assertEqual(note, "removed Kaela from this session")

    def test_a_draft_still_unfinished_is_deleted_as_before(self):
        read_earlier = Character.objects.get(pk=self.draft_id)

        roster.remove(self.session, read_earlier)

        self.assertTrue(Character.objects.get(pk=self.draft_id).is_deleted)

    def test_a_draft_already_deleted_keeps_the_moment_it_was_deleted(self):
        """Nothing rewrites the time of a delete that has already happened."""
        read_earlier = Character.objects.get(pk=self.draft_id)
        Character.objects.filter(pk=self.draft_id).update(
            is_deleted=True, deleted_at=timezone.now() - timedelta(days=1)
        )
        moment = Character.objects.get(pk=self.draft_id).deleted_at

        roster.remove(self.session, read_earlier)

        self.assertEqual(Character.objects.get(pk=self.draft_id).deleted_at, moment)

    def test_the_row_is_read_under_a_lock_inside_the_removal_s_transaction(self):
        """SQLite does nothing for ``SELECT ... FOR UPDATE``, so this holds
        the structure, as ``characters/tests/test_locking.py`` does."""
        outer_depth = len(connection.savepoint_ids)
        with record_locked_fetches() as locked_fetches:
            roster.remove(self.session, Character.objects.get(pk=self.draft_id))
        depths = [depth for model, depth in locked_fetches if model is Character]
        self.assertTrue(depths, "the draft was not read with select_for_update()")
        for depth in depths:
            self.assertGreater(depth, outer_depth)


class GameMasterOnlyTest(BaseTestCase):
    """The server checks the account; the conversation cannot grant it."""

    def test_a_players_session_cannot_do_either_whatever_the_model_plans(self):
        # The twins are built by a Game Master (their stated 18s are his to
        # record), and the account is then a player's. It used to be a
        # player's account handed Game Master authority for the build, which
        # the executor no longer accepts (second review of #837).
        owner = self.create_dm()
        session = twins_with_a_dead_sister(owner)
        owner.is_dm = False
        owner.save(update_fields=["is_dm"])
        before = _everyone(session)

        for action, name in (
            ("revive_character", "Twin Female"),
            ("remove_character", "Twin Male"),
        ):
            with self.subTest(action=action):
                (result,) = run_actions(
                    session, {"action": action, "character_id": _id(session, name)}
                )
                self.assertFalse(result.ran)
                self.assertEqual(
                    result.error,
                    refusal_words().policy.game_master_only,
                )

        self.assertEqual(_everyone(session), before)
        self.assertFalse(_everyone(session)["Twin Female"]["is_alive"])


class LoneLabelledCharacterPaneTest(BaseTestCase):
    """The Characters pane names a lone character by its label (issue #403)."""

    def test_the_twin_left_after_a_removal_is_named(self):
        admin = self.create_admin()
        self.login_as(admin)
        session = twins_with_a_dead_sister(admin)
        run_actions(
            session,
            {"action": "remove_character", "character_id": _id(session, "Twin Female")},
        )

        response = self.client.get(f"/tarmar/gm/?session={session.pk}")

        self.assertEqual(
            [heading for heading, _ledger, _row in response.context["panel_drafts"]],
            ["Twin Male"],
        )
        self.assertContains(response, ">Twin Male</a></h4>")
        self.assertNotContains(response, "(unnamed)")
