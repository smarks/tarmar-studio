"""Who is asked for a survival save (tarmar-studio #561): the list in
``expeditions.falls.saves_owed``, walked for a character and for a monster
through the same steps, so that the two cannot come to differ.
"""

from datetime import timedelta
from unittest import mock

from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import ProjectState
from django.test import TransactionTestCase
from django.utils import timezone

from characters import services as character_services
from characters.models import Character
from common.test_helpers import FacesRoller
from expeditions import combat, days, encounters, falls, refine, services, undo
from expeditions.figures import BODY_POOL
from expeditions.models import (
    KIND_SURVIVAL_SAVE,
    ExpeditionEvent,
    ExpeditionFigure,
)
from expeditions.seating import figure_ref
from expeditions.wording import words

from .helpers import as_the_form_sends
from .test_due_saves import SavesDueTestCase
from .test_resolve import A_HIT

#: The rule's list: what a row shows, what is done to a fighter who is dying,
#: and whether they are then asked for a save. A step is a ``step_`` method of
#: :class:`TheRuleTest`, or a day the count is set to.
RULE: tuple[tuple[str, tuple[str | int, ...], bool], ...] = (
    ("dying, one is owed", (), True),
    ("made, none is", ("save",), False),
    # What asks for another.
    ("a turn begun", ("save", "turn"), True),
    ("and made in it", ("save", "turn", "save"), False),
    ("a day reached", ("save", 1), True),
    ("and made in it", ("save", 1, "save"), False),
    ("a wound", ("save", "wound"), True),
    ("healing", ("save", "heal"), True),
    ("pools moved and come back", ("save", "heal", "return"), True),
    ("a wound healed", ("save", "wound", "return"), True),
    ("failed, revived, healed and back", ("fail", "revive", "heal", "return"), True),
    ("failed, revived, and a turn", ("fail", "revive", "turn"), True),
    # What asks for none.
    ("failed and revived", ("fail", "revive"), False),
    ("the end of combat", ("turn", "save", "end_combat"), False),
    ("the expedition's start", ("save", "long_ago"), False),
    ("its first turn", ("save", "long_ago", "turn"), True),
    ("its first day", ("save", "long_ago", 1), True),
    ("a day too many put back", (5, "save", 6, 5), False),
    ("a day too few put back", (5, "save", 4, 5), True),
    ("a day too few, undone", (5, "save", 4, "undo"), False),
    ("a day taken back", (5, "save", 4), False),
    ("the next day after a mistake", (5, "save", 6, 5, 6), True),
    ("saved on the day before, once put back to it", (5, 6, 5, "save", 6), True),
    ("far too many put back", (3, 30, 3, "save"), False),
    ("and the next day", (3, 30, 3, "save", 4), True),
    ("and saved on it", (3, 30, 3, "save", 4, "save"), False),
    ("and the day after", (3, 30, 3, "save", 4, "save", 5), True),
    ("and the day after that", (3, 30, 3, 4, 5, "save", 6), True),
    ("far too many, saved on, and put back", (3, 30, "save", 3), False),
    ("far too many undone", (3, "save", 30, "undo"), False),
    ("set to 0", (5, "save", 0), False),
    ("set to 0 in a turn already saved in", ("turn", 5, "save", 0), False),
    ("the first day after 0", (5, "save", 0, 1), True),
    ("that day, saved on it", (5, 0, 1, "save"), False),
    ("a day reached before the 0", (5, 0, 4, "save", 5), True),
    ("a day too many put back after a 0", (5, 0, 4, "save", 5, 4), False),
    ("setting to 0 undone", (5, "save", 0, "undo"), False),
    ("and the next day", (5, "save", 0, "undo", 6), True),
    ("setting to 0 undone, a day taken back", (6, 5, "save", 0, "undo", 6), True),
    ("a day undone", (5, "save", 6, "undo"), False),
    ("a day undone and then reached", (5, "save", 6, "undo", 6), True),
    ("a day set lower and undone", (5, 6, "save", 5, "undo"), False),
    ("a turn after a day, and the day put back", (5, "turn", "save", 6, 5), False),
    ("a day put back leaves the turn's", (5, "save", "turn", 6, 5), True),
    ("healing undone", ("save", "heal", "undo"), False),
    ("a wound undone", ("save", "wound", "undo"), False),
    ("two changes undone", ("save", "heal", "wound", "undo", "undo"), False),
    ("healing undone and a turn", ("save", "heal", "undo", "turn"), True),
    ("a turn begun and taken back", ("save", "turn", "undo"), False),
    ("and begun again", ("save", "turn", "undo", "turn"), True),
    ("healing undone, nobody having saved", ("heal", "undo"), True),
    (
        "a save after healing undone, and the healing",
        ("save", "heal", "save", "undo", "undo"),
        False,
    ),
    # And Undo of a save.
    ("a save undone", ("save", "undo"), True),
    ("the second of two undone", ("save", "turn", "save", "undo"), True),
)


class TheRuleTest(SavesDueTestCase):
    """Kael and the wolf, each walked through the list."""

    def setUp(self) -> None:
        super().setUp()
        self.fighter = self.kael_ref

    def record(self) -> Character | ExpeditionFigure:
        return self.kael_now() if self.fighter == self.kael_ref else self.wolf_now()

    def set_pools(self, deeper: int) -> None:
        """Set the fighter's pools by the Game Master's hand: as deep below
        nothing as they began, or so much deeper."""
        if self.fighter == self.kael_ref:
            services.set_member_pools(
                self.expedition.pk,
                self.game_master,
                self.kael.pk,
                fatigue=-self.fatigue - deeper,
            )
        else:
            encounters.set_figure_pools(
                self.expedition.pk,
                self.game_master,
                self.wolf.pk,
                body=-self.wolf.body_maximum - deeper,
            )

    def step_wound(self) -> None:
        self.set_pools(1)

    def step_heal(self) -> None:
        self.set_pools(-1)

    def step_return(self) -> None:
        self.set_pools(0)

    def step_save(self) -> None:
        self.accept(self.typed(self.showing()[self.fighter], 3))

    def step_fail(self) -> None:
        self.accept(self.typed(self.showing()[self.fighter], 18))

    def step_revive(self) -> None:
        falls.revive(self.expedition.pk, self.game_master, self.fighter)

    def step_turn(self) -> None:
        self.next_turn()

    def step_end_combat(self) -> None:
        combat.end_combat(self.expedition.pk, self.game_master)

    def step_undo(self) -> None:
        self.undo()

    def step_long_ago(self) -> None:
        """The save on record was made before the expedition was."""
        record = self.record()
        type(record).objects.filter(pk=record.pk).update(
            last_survival_save_at=self.fresh().created_at - timedelta(days=30)
        )

    def set_day(self, count: int) -> None:
        held = self.fresh()
        days.set_days(
            held.pk,
            self.game_master,
            count,
            seen_days=held.days_in_wilderness,
            seen_terrain=held.terrain,
        )

    def test_the_list_holds_for_a_character_and_for_a_monster(self) -> None:
        for which, fighter in (
            ("character", self.kael_ref),
            ("monster", self.wolf_ref),
        ):
            self.fighter = fighter
            for case, steps, asked in RULE:
                with (
                    self.subTest(fighter=which, case=case, steps=steps),
                    transaction.atomic(),
                    mock.patch.object(days, "roll_encounter_on"),
                ):
                    for step in steps:
                        if isinstance(step, int):
                            self.set_day(step)
                        else:
                            getattr(self, f"step_{step}")()
                    self.assertEqual(self.fighter in self.drawn(), asked)
                    transaction.set_rollback(True)

    def test_a_save_made_since_stands_in_the_way_of_undoing_the_pools(self) -> None:
        """Healed, saved at the new pools somewhere Undo does not reach, and
        the healing then undone: refused, and the newer save kept."""
        self.step_heal()
        character_services.roll_survival_save(
            self.kael.pk, actor=self.kael.user, roller=FacesRoller(1, 1, 1)
        )
        self.assert_the_undo_is_refused()
        self.fighter = self.wolf_ref
        self.step_heal()
        self.step_fail()
        self.step_revive()
        self.assert_the_undo_is_refused()

    def assert_the_undo_is_refused(self) -> None:
        saved = character_services.last_save_of(self.record())
        self.assertTrue(saved.pools)
        with self.assertRaises(undo.SetAside) as refused:
            self.undo()
        self.assertEqual(str(refused.exception), words().refusals.undo_changed_since)
        self.assertEqual(character_services.last_save_of(self.record()), saved)

    def refine_the_wolf(self, field: str, by: int) -> ExpeditionEvent | None:
        stats = self.wolf_now().stats
        assert stats is not None
        return refine.refine_figure(
            self.expedition.pk,
            self.game_master,
            self.wolf.pk,
            {**as_the_form_sends(stats), field: str(stats[field] + by)},
        )

    def test_a_stat_block_changed_moves_the_pools_only_by_its_pools(self) -> None:
        self.fighter = self.wolf_ref
        self.step_save()
        self.refine_the_wolf("dexterity", 1)
        self.assertNotIn(self.wolf_ref, self.drawn())
        self.refine_the_wolf(BODY_POOL, 1)
        self.assertIn(self.wolf_ref, self.drawn())
        self.undo()
        self.assertNotIn(self.wolf_ref, self.drawn())

    def test_a_block_refined_apart_from_its_pools_is_undone_past_a_save(self) -> None:
        self.fighter = self.wolf_ref
        self.refine_the_wolf("dexterity", 1)
        self.step_fail()
        self.step_revive()
        self.undo()
        self.assertEqual(self.wolf_now().stats, self.wolf.stats)
        self.assertNotIn(self.wolf_ref, self.drawn())

    def struck_then_saved_on_the_sheet(self, *faces: int) -> tuple[Character, ...]:
        """Kael, a save on record at the pools he has, is struck from standing
        to dying in one blow, and his player rolls the save it calls for. His
        record before the blow, and now."""
        kael = self.kael_now()
        kael.fatigue_damage = 0
        assert kael.condition is not None
        character_services.keep_survival_save(kael, kael.condition.pools)
        kael.save()
        self.bring_the_wolf_to(body=self.wolf.body_maximum)
        before = self.kael_now()
        # More than its damage die has on it: enough, and no death outright.
        self.act([*A_HIT, (self.fatigue + self.fatigue // 2 + 8,)])
        character_services.roll_survival_save(
            self.kael.pk, actor=self.kael.user, roller=FacesRoller(*faces)
        )
        return before, self.kael_now()

    def assert_kael_s_record_is(self, record: Character) -> None:
        now = self.kael_now()
        self.assertEqual(services.damage_columns(now), services.damage_columns(record))
        self.assertEqual(
            character_services.last_save_of(now),
            character_services.last_save_of(record),
        )
        self.assertEqual(now.is_alive, record.is_alive)

    def test_a_blow_is_undone_past_a_later_save_on_the_sheet(self) -> None:
        before, saved = self.struck_then_saved_on_the_sheet(1, 1, 1)
        self.assertNotEqual(
            character_services.last_save_of(saved),
            character_services.last_save_of(before),
        )
        self.undo()
        self.assert_kael_s_record_is(before)
        self.assertNotIn(self.kael_ref, self.drawn())

    def test_a_death_from_that_later_save_is_not_reversed(self) -> None:
        _before, dead = self.struck_then_saved_on_the_sheet(6, 6, 6)
        self.assertFalse(dead.is_alive)
        with self.assertRaises(undo.SetAside) as refused:
            self.undo()
        self.assertEqual(
            str(refused.exception), words().refusals.undo_dead.format(name="Kael")
        )
        self.assert_kael_s_record_is(dead)

    def test_a_person_s_pools_and_save_are_put_back_on_their_record(self) -> None:
        guard = self.a_person("guard")
        character = Character.objects.get(pk=guard.character_id)
        dying = -character.pools()[0]
        self.fighter = figure_ref(guard.pk)
        for fatigue in (dying, dying - 1):
            encounters.set_figure_pools(
                self.expedition.pk, self.game_master, guard.pk, fatigue=fatigue
            )
            if fatigue == dying:
                self.step_save()
        self.assertIn(self.fighter, self.drawn())
        self.undo()
        character.refresh_from_db()
        self.assertEqual(character.current_fatigue, dying)
        self.assertNotIn(self.fighter, self.drawn())

    def an_old_line(self, wounded: int, left: int) -> tuple[ExpeditionEvent, Character]:
        """A guard ``wounded`` Fatigue down, set to ``left`` down, by a line
        as lines were written before they said whose record they changed; and
        the guard's character."""
        guard = self.a_person("guard")
        assert guard.character_id is not None
        whole = Character.objects.get(pk=guard.character_id).pools()[0]
        for damage in (wounded, left):
            line = encounters.set_figure_pools(
                self.expedition.pk, self.game_master, guard.pk, fatigue=whole - damage
            )
        for key in (
            services.PAYLOAD_CHARACTER,
            services.PAYLOAD_LAST_SAVE_BEFORE,
            services.PAYLOAD_LAST_SAVE_AFTER,
        ):
            line.payload.pop(key, None)
        line.save(update_fields=["payload"])
        return line, Character.objects.get(pk=guard.character_id)

    def test_an_old_line_of_a_person_s_pools_is_undone_on_their_record(self) -> None:
        for case, left in (("healed to full", 0), ("part way", 2)):
            with self.subTest(case=case):
                line, character = self.an_old_line(4, left)
                self.assertEqual(character.fatigue_damage, left)
                self.undo()
                character.refresh_from_db()
                self.assertEqual(character.fatigue_damage, 4)
                line.refresh_from_db()
                self.assertIsNotNone(line.undone_at)
                figure = ExpeditionFigure.objects.get(character=character)
                self.assertEqual(figure.fatigue_damage, 0)

    def test_an_old_line_whose_person_cannot_be_found_is_refused(self) -> None:
        for gone in ("figure", "character"):
            for case, left in (("healed to full", 0), ("part way", 2)):
                with self.subTest(gone=gone, case=case):
                    line, character = self.an_old_line(4, left)
                    figures = ExpeditionFigure.objects.filter(character=character)
                    if gone == "figure":
                        figures.delete()
                    else:
                        figures.update(character=None)
                    with self.assertRaises(undo.SetAside) as refused:
                        self.undo()
                    self.assertEqual(
                        str(refused.exception), words().refusals.undo_nobody_named
                    )
                    character.refresh_from_db()
                    self.assertEqual(character.fatigue_damage, left)
                    line.refresh_from_db()
                    self.assertEqual((line.undone_at, line.undoable), (None, False))

    def test_an_old_line_of_a_monster_s_pools_is_undone_on_its_figure(self) -> None:
        before = self.wolf_now().body_damage
        self.fighter = self.wolf_ref
        self.step_heal()
        line = self.expedition.events.latest("sequence")
        del line.payload[services.PAYLOAD_CHARACTER]
        line.save(update_fields=["payload"])
        self.undo()
        self.assertEqual(self.wolf_now().body_damage, before)


#: The migrations either side of a figure keeping its last save.
BEFORE = "0021_first_mover_open"
KEPT_ON_THE_FIGURE = "0022_last_survival_save_of_a_figure"


class MigrationTest(TransactionTestCase):
    """Migration 0022 run on figures whose saves are in the log."""

    #: The executor needs every app's migrations, not only this test's.
    available_apps = None

    def migrate_to(self, target: str) -> ProjectState:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        state = executor.migrate([("expeditions", target)])
        executor.loader.build_graph()
        return state

    def tearDown(self) -> None:
        """Leave the database where the rest of the suite expects it."""
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_a_monster_is_given_its_newest_save_still_standing(self) -> None:
        then = self.migrate_to(BEFORE).apps
        expedition = then.get_model("expeditions", "Expedition").objects.create(
            name="Under way"
        )
        encounter = then.get_model("expeditions", "Encounter").objects.create(
            expedition=expedition
        )
        event_then = then.get_model("expeditions", "ExpeditionEvent")
        hour = timezone.now() - timedelta(hours=9)
        figures = {}
        sequence = 0
        # Each save's hour, and whether it was taken back.
        for name, saves in (
            ("saved", ((1, False), (2, False))),
            ("undone", ((1, False), (2, True))),
            ("unsaved", ()),
        ):
            figure = then.get_model("expeditions", "ExpeditionFigure").objects.create(
                expedition=expedition,
                encounter=encounter,
                species="wolf",
                display_name=name,
                stats={"fatigue_pool": 10, "body_pool": 8},
                body_damage=20,
            )
            figures[name] = figure.pk
            for hours, undone in saves:
                sequence += 1
                line = event_then.objects.create(
                    expedition=expedition,
                    sequence=sequence,
                    kind=KIND_SURVIVAL_SAVE,
                    payload={"figure_id": figure.pk, "saved": True},
                    undone_at=hour if undone else None,
                )
                event_then.objects.filter(pk=line.pk).update(
                    created_at=hour + timedelta(hours=hours)
                )

        now = self.migrate_to(KEPT_ON_THE_FIGURE).apps
        kept = {
            figure.display_name: (
                figure.last_survival_save_pools,
                figure.last_survival_save_at,
            )
            for figure in now.get_model("expeditions", "ExpeditionFigure").objects.all()
        }
        self.assertEqual(
            kept,
            {
                "saved": ("10,-12", hour + timedelta(hours=2)),
                "undone": ("10,-12", hour + timedelta(hours=1)),
                "unsaved": ("", None),
            },
        )
        # As a figure of today reads its pools.
        saved = ExpeditionFigure.objects.get(pk=figures["saved"])
        self.assertEqual(saved.pools, saved.last_survival_save_pools)
