"""Refining a monster's own stat block by hand (tarmar-studio #427).

The stat blocks here are this file's own or a test beast's; the one test
that reads the bestiary holds every catalog beast to a round trip and quotes
none of them.
"""

import html
import re

from bestiary.generation import catalog_queryset, varied_fields
from characters.combat import ARMOUR_TIERS, MATRIX
from characters.models import Character
from common.rolling import Roller, RollerDraws, pinned_dice
from expeditions import encounters, refine, services, undo
from expeditions.cards import figure_card_name
from expeditions.encounters import PAYLOAD_FIGURE, PAYLOAD_FIGURES, stat_labels
from expeditions.figures import (
    ARMOUR_TIER,
    ATTACK_DAMAGE,
    ATTACK_NAME,
    ATTACK_WEAPON_CLASS,
    ATTACKS,
    FATIGUE_POOL,
    NUMBER_LEASTS,
    SPECIAL_ABILITIES,
    STAT_FIELDS,
    STOPS,
    block_mark,
    stats_of,
    validate_stats,
)
from expeditions.models import (
    KIND_BEASTS_ADDED,
    KIND_FIGURE_REFINED,
    KIND_STARTED,
    ExpeditionFigure,
)
from expeditions.panels import PANEL_SAVES
from expeditions.refine import (
    ATTACK_DAMAGE_MAX_LENGTH,
    ATTACK_NAME_MAX_LENGTH,
    MAX_ATTACKS,
    NUMBER_MAXIMUM,
    SPECIAL_ABILITIES_MAX_LENGTH,
    WAS,
    attack_field,
    refined_stats,
)
from expeditions.services import (
    PAYLOAD_AFTER,
    PAYLOAD_BEFORE,
    PAYLOAD_LAST_SAVE_AFTER,
    PAYLOAD_LAST_SAVE_BEFORE,
    ExpeditionRefusal,
)
from expeditions.views import CARD_CHANGE_PANELS
from expeditions.wording import words

from .helpers import (
    NO_SAVE,
    ExpeditionTestCase,
    as_the_form_sends,
    base_of,
    line_of_a_vary,
)
from .test_encounter_views import PanelTestCase, found

A_CLASS, ANOTHER_CLASS = list(MATRIX)[:2]


def block(**changed) -> dict:
    """A stat block of this file's own: every number 7, one attack."""
    stats = {
        **dict.fromkeys(NUMBER_LEASTS, 7),
        ARMOUR_TIER: ARMOUR_TIERS[0],
        ATTACKS: [
            {ATTACK_NAME: "Bite", ATTACK_DAMAGE: "1d6+1", ATTACK_WEAPON_CLASS: A_CLASS}
        ],
        SPECIAL_ABILITIES: "Howls.",
    }
    stats.update(changed)
    return stats


def an_attack(place: int, name: str, damage: str = "", weapon_class: str = A_CLASS):
    """One attack's three boxes as the form sends them."""
    return {
        attack_field(place, ATTACK_NAME): name,
        attack_field(place, ATTACK_DAMAGE): damage,
        attack_field(place, ATTACK_WEAPON_CLASS): weapon_class,
    }


class RefinedStatsTest(ExpeditionTestCase):
    def assert_refused(self, given: dict, refusal: str, before: dict | None = None):
        with self.assertRaises(ExpeditionRefusal) as refused:
            refined_stats(before or block(), given)
        self.assertEqual(str(refused.exception), refusal)

    def test_the_block_these_tests_start_from_is_one_a_figure_may_have(self):
        validate_stats(block())
        self.assertEqual(set(block()), set(STAT_FIELDS))

    def test_nothing_sent_changes_nothing_and_shares_nothing(self):
        before = block()
        after = refined_stats(before, {})
        self.assertEqual(after, before)
        self.assertIsNot(after[ATTACKS], before[ATTACKS])
        self.assertIsNot(after[ATTACKS][0], before[ATTACKS][0])

    def test_one_number_may_be_changed_alone(self):
        after = refined_stats(block(), {STOPS: "4"})
        self.assertEqual(after, block(**{STOPS: 4}))

    def test_every_number_takes_its_least_and_its_most(self):
        for name, least in NUMBER_LEASTS.items():
            for number in (least, NUMBER_MAXIMUM):
                with self.subTest(name=name, number=number):
                    after = refined_stats(block(), {name: str(number)})
                    self.assertEqual(after[name], number)
                    validate_stats(after)

    def test_a_number_outside_its_range_or_no_whole_number_is_refused(self):
        labels = stat_labels()
        for name, least in NUMBER_LEASTS.items():
            refusal = words().refusals.refine_number.format(
                stat=labels[name], least=least, most=NUMBER_MAXIMUM
            )
            for given in (
                least - 1,
                NUMBER_MAXIMUM + 1,
                "",
                "x",
                "2.5",
                None,
                True,
                [3],
            ):
                with self.subTest(name=name, given=given):
                    self.assert_refused({name: given}, refusal)

    def test_the_armour_tier_is_one_the_rules_name(self):
        for tier in ARMOUR_TIERS:
            with self.subTest(tier=tier):
                self.assertEqual(
                    refined_stats(block(), {ARMOUR_TIER: tier})[ARMOUR_TIER], tier
                )
        for tier in ("Dragonhide", "", 3, None, [ARMOUR_TIERS[0]]):
            with self.subTest(tier=tier):
                self.assert_refused(
                    {ARMOUR_TIER: tier}, words().refusals.refine_unknown_tier
                )

    def test_an_attack_s_weapon_class_is_a_row_of_the_combat_matrix(self):
        for weapon_class in MATRIX:
            with self.subTest(weapon_class=weapon_class):
                after = refined_stats(
                    block(), an_attack(1, "Claw", "1d6", weapon_class)
                )
                self.assertEqual(after[ATTACKS][0][ATTACK_WEAPON_CLASS], weapon_class)
                validate_stats(after)
        for weapon_class in ("Sharp Things", ""):
            with self.subTest(weapon_class=weapon_class):
                self.assert_refused(
                    an_attack(1, "Claw", "1d6", weapon_class),
                    words().refusals.refine_unknown_class.format(attack="Claw"),
                )

    def test_an_attack_s_damage_may_be_prose_or_nothing(self):
        """The bestiary's own attacks carry words beyond dice, and some no
        dice at all, so the form never demands dice either."""
        for damage in ("2d6 and a venom: save or sleep", "by the hold it has", ""):
            with self.subTest(damage=damage):
                after = refined_stats(block(), an_attack(1, "Sting", damage))
                self.assertEqual(after[ATTACKS][0][ATTACK_DAMAGE], damage)
                validate_stats(after)

    def test_a_damage_with_no_name_is_refused(self):
        self.assert_refused(
            an_attack(1, "", "1d6"), words().refusals.refine_attack_name_required
        )

    def test_an_attack_emptied_of_its_name_and_damage_is_taken_off(self):
        after = refined_stats(block(), an_attack(1, "", ""))
        self.assertEqual(after[ATTACKS], [])
        validate_stats(after)

    def test_the_spare_attack_filled_in_is_added_after_the_others(self):
        given = {
            **an_attack(1, "Bite", "1d6+1"),
            **an_attack(2, "Tail", "1d4", ANOTHER_CLASS),
        }
        after = refined_stats(block(), given)
        self.assertEqual(
            [attack[ATTACK_NAME] for attack in after[ATTACKS]], ["Bite", "Tail"]
        )
        self.assertEqual(after[ATTACKS][1][ATTACK_WEAPON_CLASS], ANOTHER_CLASS)

    def test_attacks_are_read_in_the_order_of_their_places(self):
        given: dict = {}
        for place in (10, 2, 1):
            given.update(an_attack(place, f"Attack {place}"))
        self.assertTrue(MAX_ATTACKS >= 3)
        after = refined_stats(block(), given)
        self.assertEqual(
            [attack[ATTACK_NAME] for attack in after[ATTACKS]],
            ["Attack 1", "Attack 2", "Attack 10"],
        )

    def test_a_figure_has_only_so_many_attacks(self):
        given: dict = {}
        for place in range(1, MAX_ATTACKS + 1):
            given.update(an_attack(place, f"Attack {place}"))
        self.assertEqual(len(refined_stats(block(), given)[ATTACKS]), MAX_ATTACKS)
        given.update(an_attack(MAX_ATTACKS + 1, "One too many"))
        self.assert_refused(
            given, words().refusals.refine_too_many_attacks.format(maximum=MAX_ATTACKS)
        )

    def test_each_text_is_held_to_its_room(self):
        said = words().refusals
        for given, refusal in (
            (
                an_attack(1, "n" * (ATTACK_NAME_MAX_LENGTH + 1)),
                said.refine_attack_name_too_long.format(maximum=ATTACK_NAME_MAX_LENGTH),
            ),
            (
                an_attack(1, "Bite", "d" * (ATTACK_DAMAGE_MAX_LENGTH + 1)),
                said.refine_damage_too_long.format(maximum=ATTACK_DAMAGE_MAX_LENGTH),
            ),
            (
                {SPECIAL_ABILITIES: "a" * (SPECIAL_ABILITIES_MAX_LENGTH + 1)},
                said.refine_abilities_too_long.format(
                    maximum=SPECIAL_ABILITIES_MAX_LENGTH
                ),
            ),
        ):
            with self.subTest(refusal=refusal):
                self.assert_refused(given, refusal)
        full = refined_stats(
            block(),
            {
                **an_attack(
                    1, "n" * ATTACK_NAME_MAX_LENGTH, "d" * ATTACK_DAMAGE_MAX_LENGTH
                ),
                SPECIAL_ABILITIES: "a" * SPECIAL_ABILITIES_MAX_LENGTH,
            },
        )
        validate_stats(full)

    def test_a_text_sent_back_untouched_is_left_exactly_as_stored(self):
        """A box gives back its text without the space at its ends; that is
        no change, and the stored text keeps what it had."""
        before = block(
            **{
                SPECIAL_ABILITIES: " Howls. \n",
                ATTACKS: [
                    {
                        ATTACK_NAME: "Bite ",
                        ATTACK_DAMAGE: " 1d6+1",
                        ATTACK_WEAPON_CLASS: A_CLASS,
                    }
                ],
            }
        )
        self.assertEqual(refined_stats(before, as_the_form_sends(before)), before)

    def test_a_longer_text_s_line_breaks_are_stored_one_way(self):
        after = refined_stats(block(), {SPECIAL_ABILITIES: "Howls.\r\nBites.\rRuns."})
        self.assertEqual(after[SPECIAL_ABILITIES], "Howls.\nBites.\nRuns.")

    def test_what_is_not_text_is_refused_and_never_read_as_nothing_typed(self):
        """Read as an empty box, a value that is no text would clear a
        beast's special abilities, or take an attack off."""
        for given in (
            {SPECIAL_ABILITIES: ["Howls."]},
            {SPECIAL_ABILITIES: None},
            {SPECIAL_ABILITIES: 7},
            {**an_attack(1, "Bite", "1d6+1"), attack_field(1, ATTACK_NAME): ["Bite"]},
            {**an_attack(1, "Bite", "1d6+1"), attack_field(1, ATTACK_DAMAGE): None},
            {
                attack_field(1, ATTACK_NAME): None,
                attack_field(1, ATTACK_DAMAGE): None,
                attack_field(1, ATTACK_WEAPON_CLASS): A_CLASS,
            },
        ):
            with self.subTest(given=given):
                self.assert_refused(given, words().refusals.refine_not_text)

    def test_a_key_that_is_no_field_of_the_form_is_passed_over(self):
        """A body's keys are whatever its sender wrote. An attack's place is
        one or two ASCII digits; a run of digits without end, which no
        ``int`` reads, a digit of another script and a place with a sign are
        no place at all, and such a key is read as any unknown key is."""
        strange = (
            "attack_" + "9" * 5000 + "_name",
            "attack_123_name",
            "attack_\u0661_name",
            "attack_-1_name",
            "attack__name",
            "attack_1_colour",
            " attack_1_name",
        )
        for key in strange:
            with self.subTest(key=key[:24]):
                self.assertEqual(refined_stats(block(), {key: "Gore"}), block())
        self.assertEqual(
            refined_stats(block(), {**dict.fromkeys(strange, "Gore"), STOPS: "4"}),
            block(**{STOPS: 4}),
        )
        # The two-digit place the form does draw is read.
        after = refined_stats(block(), an_attack(10, "Gore", "1d8"))
        self.assertEqual([attack[ATTACK_NAME] for attack in after[ATTACKS]], ["Gore"])

    def test_every_catalog_beast_s_block_sent_back_untouched_changes_nothing(self):
        """No limit of the form refuses, and no trimming alters, a stat block
        the bestiary itself holds: whichever canon is loaded."""
        beasts = list(catalog_queryset())
        self.assertTrue(beasts)
        for beast in beasts:
            stats = stats_of(beast)
            with self.subTest(beast=beast.slug):
                self.assertEqual(refined_stats(stats, as_the_form_sends(stats)), stats)


class RefineFigureTest(ExpeditionTestCase):
    def setUp(self):
        super().setUp()
        (self.wolf,) = self.stand()
        self.before = dict(self.wolf.stats)

    def refine(self, given: dict, figure: ExpeditionFigure | None = None):
        """Save a Refine form drawn from the block as it now stands, unless
        ``given`` says which block it was drawn from."""
        target = figure or self.wolf
        target.refresh_from_db()
        drawn_from = {} if target.stats is None else {WAS: block_mark(target.stats)}
        return refine.refine_figure(
            self.expedition.pk, self.game_master, target.pk, {**drawn_from, **given}
        )

    def stored(self) -> dict:
        self.wolf.refresh_from_db()
        return self.wolf.stats

    def test_a_refinement_is_stored_and_logged_with_what_changed(self):
        stops = self.before[STOPS] + 3
        given = {STOPS: stops, **an_attack(1, "Jaws", "2d6", ANOTHER_CLASS)}
        event = self.refine(given)
        assert event is not None

        after = self.stored()
        self.assertEqual(after[STOPS], stops)
        self.assertEqual(
            after[ATTACKS],
            [
                {
                    ATTACK_NAME: "Jaws",
                    ATTACK_DAMAGE: "2d6",
                    ATTACK_WEAPON_CLASS: ANOTHER_CLASS,
                }
            ],
        )
        self.assertEqual(event.kind, KIND_FIGURE_REFINED)
        self.assertTrue(event.undoable)
        self.assertEqual(
            event.payload,
            {
                PAYLOAD_FIGURE: self.wolf.pk,
                PAYLOAD_BEFORE: self.before,
                PAYLOAD_AFTER: after,
                PAYLOAD_LAST_SAVE_BEFORE: NO_SAVE,
                PAYLOAD_LAST_SAVE_AFTER: NO_SAVE,
            },
        )
        said = words().log
        self.assertEqual(
            event.lines,
            [
                said.stat_change.format(
                    stat=stat_labels()[STOPS], before=self.before[STOPS], after=stops
                ),
                said.refined_attacks,
            ],
        )
        self.assertIn(self.wolf.display_name, event.message)

    def test_a_change_to_the_special_abilities_has_its_own_line(self):
        event = self.refine({SPECIAL_ABILITIES: "Sees in the dark."})
        assert event is not None
        self.assertEqual(event.lines, [words().log.refined_abilities])
        self.assertEqual(self.stored()[SPECIAL_ABILITIES], "Sees in the dark.")

    def test_what_the_form_already_holds_writes_nothing(self):
        kinds_before = self.kinds()
        self.assertIsNone(self.refine(as_the_form_sends(self.before)))
        self.assertIsNone(self.refine({}))
        self.assertEqual(self.stored(), self.before)
        self.assertEqual(self.kinds(), kinds_before)

    def test_what_the_figure_has_lost_stays_as_it_is(self):
        encounters.set_figure_pools(
            self.expedition.pk,
            self.game_master,
            self.wolf.pk,
            fatigue=self.wolf.fatigue_maximum - 2,
        )
        self.refine({FATIGUE_POOL: self.before[FATIGUE_POOL] + 10})
        self.wolf.refresh_from_db()
        self.assertEqual(self.wolf.fatigue_damage, 2)
        self.assertEqual(self.wolf.current_fatigue, self.before[FATIGUE_POOL] + 8)

    def test_the_bestiary_s_beast_is_untouched_and_the_next_is_varied_from_it(self):
        beast = base_of(self.wolf)
        catalog_block = stats_of(beast)
        self.refine({STOPS: self.before[STOPS] + 5, **an_attack(1, "Jaws", "2d6")})
        beast.refresh_from_db()
        self.assertEqual(stats_of(beast), catalog_block)

        with pinned_dice(3):
            added = encounters.add_beasts(
                self.expedition.pk, self.game_master, name=beast.slug, count=1
            )
        another = self.expedition.figures.get(pk=added.payload[PAYLOAD_FIGURES][0])
        from_the_catalog = varied_fields(
            beast, RollerDraws(Roller(seed=3), purpose=encounters.VARIATION_PURPOSE)
        )
        self.assertEqual(another.stats, {**catalog_block, **from_the_catalog})

    def test_a_form_drawn_before_another_change_is_refused_and_writes_nothing(self):
        """Every box is sent, so a stale form saved would put the old values
        back over whatever was changed since: it is refused, as a stale
        notes box is."""
        stale = as_the_form_sends(self.before)
        self.refine({STOPS: self.before[STOPS] + 2})
        theirs = self.stored()
        kinds_before = self.kinds()
        for change in ({}, {ARMOUR_TIER: ARMOUR_TIERS[-1]}):
            with (
                self.subTest(change=change),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                refine.refine_figure(
                    self.expedition.pk,
                    self.game_master,
                    self.wolf.pk,
                    {**stale, **change},
                )
            self.assertEqual(str(refused.exception), words().refusals.changed_elsewhere)
        self.assertEqual(self.stored(), theirs)
        self.assertEqual(self.kinds(), kinds_before)

    def test_a_form_drawn_before_a_vary_was_undone_is_refused_too(self):
        line_of_a_vary(
            self.wolf, self.game_master, {**self.before, STOPS: self.before[STOPS] + 3}
        )
        self.wolf.refresh_from_db()
        stale = as_the_form_sends(self.stored())
        offered, _why = undo.next_undo(self.expedition)
        assert offered is not None
        undo.undo(self.expedition.pk, self.game_master, offered.sequence)
        self.assertEqual(self.stored(), self.before)
        with self.assertRaises(ExpeditionRefusal):
            refine.refine_figure(
                self.expedition.pk, self.game_master, self.wolf.pk, stale
            )

    def test_a_form_that_does_not_say_which_block_it_was_drawn_from_is_refused(self):
        for given in ({STOPS: 9}, {STOPS: 9, WAS: ""}, {STOPS: 9, WAS: None}):
            with (
                self.subTest(given=given),
                self.assertRaises(ExpeditionRefusal) as refused,
            ):
                refine.refine_figure(
                    self.expedition.pk, self.game_master, self.wolf.pk, given
                )
            self.assertEqual(str(refused.exception), words().refusals.changed_elsewhere)
        self.assertEqual(self.stored(), self.before)

    def test_a_refusal_writes_nothing(self):
        kinds_before = self.kinds()
        for given in (
            {STOPS: "-1"},
            {STOPS: 3, ARMOUR_TIER: "Dragonhide"},
            {STOPS: 3, **an_attack(1, "", "1d6")},
        ):
            with self.subTest(given=given), self.assertRaises(ExpeditionRefusal):
                self.refine(given)
        self.assertEqual(self.stored(), self.before)
        self.assertEqual(self.kinds(), kinds_before)

    def test_a_person_s_numbers_are_their_sheet_s(self):
        event = encounters.add_people(
            self.expedition.pk, self.game_master, calling="guard", count=1
        )
        person = ExpeditionFigure.objects.get(
            pk=event.payload[encounters.PAYLOAD_FIGURES][0]
        )
        character_before = Character.objects.filter(pk=person.character_id).values()[0]
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.refine({"strength": 18}, person)
        self.assertEqual(
            str(refused.exception),
            words().refusals.refine_person.format(name=person.display_name),
        )
        self.assertEqual(
            Character.objects.filter(pk=person.character_id).values()[0],
            character_before,
        )

    def test_an_ended_expedition_refines_nothing(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        with self.assertRaises(ExpeditionRefusal) as refused:
            self.refine({STOPS: 9})
        self.assertEqual(str(refused.exception), words().refusals.ended)
        self.assertEqual(self.stored(), self.before)

    def test_a_figure_cleared_from_the_dashboard_is_not_found(self):
        encounters.clear_encounter(
            self.expedition.pk, self.game_master, self.wolf.encounter_id
        )
        with self.assertRaises(ExpeditionFigure.DoesNotExist):
            self.refine({STOPS: 9})


def form_fields(form: str) -> dict[str, str]:
    """What a form as drawn would post untouched: each box's value, each
    list's chosen option and each longer text."""
    fields: dict[str, str] = {}
    for box in re.findall(r"<input[^>]*>", form):
        name = re.search(r'name="([^"]*)"', box)
        value = re.search(r'value="([^"]*)"', box)
        if name is not None:
            fields[name.group(1)] = html.unescape(value.group(1)) if value else ""
    for name, options in re.findall(
        r'<select name="([^"]*)"[^>]*>(.*?)</select>', form, re.S
    ):
        values = re.findall(r'<option value="([^"]*)"( selected)?', options)
        chosen = [value for value, selected in values if selected]
        fields[name] = html.unescape(chosen[0] if chosen else values[0][0])
    for name, text in re.findall(
        r'<textarea name="([^"]*)"[^>]*>(.*?)</textarea>', form, re.S
    ):
        fields[name] = html.unescape(text)
    return fields


class RefineFormTest(PanelTestCase):
    def setUp(self):
        super().setUp()
        (self.wolf,) = self.stand()

    def form(self, content: str | None = None) -> str:
        return found(
            rf'<form[^>]*action="{re.escape(self.url("figure_refine", self.wolf.pk))}".*?</form>',
            content if content is not None else self.content(),
        )

    def stored(self) -> dict:
        self.wolf.refresh_from_db()
        return self.wolf.stats

    def test_the_form_holds_the_stat_block_as_it_stands(self):
        form = self.form()
        stats = self.wolf.stats
        for name, least in NUMBER_LEASTS.items():
            with self.subTest(box=name):
                box = found(rf'<input type="number" name="{name}"[^>]*>', form)
                self.assertIn(f'value="{stats[name]}"', box)
                self.assertIn(f'min="{least}"', box)
                self.assertIn(f'max="{NUMBER_MAXIMUM}"', box)
        tiers = found(r'<select name="armour_tier".*?</select>', form)
        self.assertEqual(
            re.findall(r'<option value="([^"]*)"', tiers), list(ARMOUR_TIERS)
        )
        classes = found(
            rf'<select name="{attack_field(1, ATTACK_WEAPON_CLASS)}".*?</select>', form
        )
        self.assertEqual(
            [
                html.unescape(value)
                for value in re.findall(r'<option value="([^"]*)"', classes)
            ],
            list(MATRIX),
        )
        self.assertEqual(form_fields(form), as_the_form_sends(stats))

    def test_what_is_typed_over_an_attack_is_told_from_another_of_its_name(self):
        """Issue #553: the page puts back what was typed over an attack and
        not sent only where the mark on its place is what it was."""

        def marks(form: str) -> list[str]:
            return re.findall(r'data-expedition-typed-for="([^"]*)"', form)

        self.wolf.stats[ATTACKS] = [
            {"name": "Claw", "damage": damage, "weapon_class": A_CLASS}
            for damage in ("1d6", "2d6")
        ]
        self.wolf.save(update_fields=["stats"])
        form = self.form()
        first, second, spare = marks(form)
        self.assertEqual(len({first, second, spare}), 3)
        # The first taken out, as another tab may: the second is in its place.
        answer = self.post_json(
            self.url("figure_refine", self.wolf.pk),
            {**form_fields(form), **an_attack(1, "", "")},
        )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(marks(self.form()), [second, spare])

    def test_the_form_sent_back_as_drawn_changes_nothing_and_says_so(self):
        response = self.post_json(
            self.url("figure_refine", self.wolf.pk), form_fields(self.form())
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer["said"], words().monsters_panel.refine_unchanged)
        # The card is drawn again and the log is not: nothing was written. The
        # survival saves are, since the card has a line that leads to them.
        self.assertEqual(set(answer["cards"]), {figure_card_name(self.wolf.pk)})
        self.assertEqual(set(answer["panels"]), {PANEL_SAVES})
        self.assertEqual(self.kinds(), [KIND_STARTED, KIND_BEASTS_ADDED])

    def test_a_refinement_answers_with_the_card_as_the_record_now_holds_it(self):
        stops = self.wolf.stats[STOPS] + 4
        given = {**form_fields(self.form()), STOPS: str(stops)}
        given.update(an_attack(len(self.wolf.stats[ATTACKS]) + 1, "Tail", "1d4"))
        response = self.post_json(self.url("figure_refine", self.wolf.pk), given)

        self.assertEqual(response.status_code, 200)
        answer = response.json()
        line = self.expedition.events.filter(kind=KIND_FIGURE_REFINED).get()
        self.assertEqual(answer["said"], line.message)
        self.assertEqual(set(answer["panels"]), set(CARD_CHANGE_PANELS))
        card = answer["cards"][figure_card_name(self.wolf.pk)]
        self.assertInHTML(f'<dd data-stat="stops">{stops}</dd>', card)
        self.assertEqual(self.stored()[STOPS], stops)
        self.assertEqual(self.stored()[ATTACKS][-1][ATTACK_NAME], "Tail")
        # The form in the answer holds the new block, with a spare attack
        # after the one just added.
        self.assertEqual(form_fields(self.form(card)), as_the_form_sends(self.stored()))

    def test_a_figure_with_every_attack_it_may_have_is_offered_no_spare(self):
        stats = dict(self.wolf.stats)
        stats[ATTACKS] = [
            {
                ATTACK_NAME: f"Attack {place}",
                ATTACK_DAMAGE: "1d6",
                ATTACK_WEAPON_CLASS: A_CLASS,
            }
            for place in range(1, MAX_ATTACKS + 1)
        ]
        self.wolf.stats = stats
        self.wolf.save()
        form = self.form()
        self.assertIn(f'name="{attack_field(MAX_ATTACKS, ATTACK_NAME)}"', form)
        self.assertNotIn(f'name="{attack_field(MAX_ATTACKS + 1, ATTACK_NAME)}"', form)

    def test_a_key_whose_place_no_number_reads_is_answered_and_not_a_fault(self):
        """It once reached ``int`` and answered 500; it is no field of the
        form, so the form beside it is read as if it were not there."""
        given = {
            **form_fields(self.form()),
            "attack_" + "9" * 5000 + "_name": "Gore",
        }
        response = self.post_json(self.url("figure_refine", self.wolf.pk), given)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["said"], words().monsters_panel.refine_unchanged
        )

    def test_a_box_sent_something_that_is_not_text_clears_nothing(self):
        before = self.stored()
        self.assertTrue(before[ATTACKS])
        given = {**form_fields(self.form()), SPECIAL_ABILITIES: None}
        given[attack_field(1, ATTACK_NAME)] = None
        given[attack_field(1, ATTACK_DAMAGE)] = None
        response = self.post_json(self.url("figure_refine", self.wolf.pk), given)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().refusals.refine_not_text)
        self.assertEqual(self.stored(), before)

    def test_a_stale_form_is_refused_and_the_card_is_left_as_it_is(self):
        drawn = form_fields(self.form())
        self.assertEqual(drawn[WAS], block_mark(self.wolf.stats))
        refine.refine_figure(
            self.expedition.pk,
            self.game_master,
            self.wolf.pk,
            {WAS: drawn[WAS], STOPS: self.wolf.stats[STOPS] + 1},
        )
        theirs = self.stored()
        response = self.post_json(self.url("figure_refine", self.wolf.pk), drawn)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().refusals.changed_elsewhere)
        self.assertEqual(self.stored(), theirs)
        # The page drawn now carries the new block's mark.
        self.assertEqual(form_fields(self.form())[WAS], block_mark(theirs))

    def test_a_refusal_is_said_in_the_configured_words(self):
        response = self.post_json(
            self.url("figure_refine", self.wolf.pk),
            {**form_fields(self.form()), ARMOUR_TIER: "Dragonhide"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().refusals.refine_unknown_tier)

    def test_a_player_refines_nothing(self):
        before = self.stored()
        self.switch_to(self.player)
        response = self.post_json(self.url("figure_refine", self.wolf.pk), {STOPS: 9})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.stored(), before)

    def test_an_ended_expedition_shows_the_block_and_no_form(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        content = self.content()
        self.assertNotIn(self.url("figure_refine", self.wolf.pk), content)
        self.assertIn(f'data-figure-id="{self.wolf.pk}"', content)
