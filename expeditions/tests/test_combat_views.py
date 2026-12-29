"""The combat panel on the page and its endpoints (tarmar-studio #427)."""

import re
import time
from collections import Counter
from collections.abc import Mapping
from typing import Any
from unittest import mock

from django.utils.html import escape
from tarmar_engine import hexes

from characters import services as character_services
from characters.constants import MAX_DEATH_CAUSE_LENGTH
from characters.models import Character
from common.rolling import Roller
from common.signed_numbers import signed
from common.test_helpers import create_character, main_of
from expeditions import action_due, combat, encounters, services, views, workbench
from expeditions import days as day_count
from expeditions.cards import encounter_title_name
from expeditions.combat import figure_ref, member_ref, read_exchange
from expeditions.combat_views import (
    ACTION_PANELS,
    ARRANGED_PANELS,
    UNDO_PANELS,
)
from expeditions.events import LOG_LINES_SHOWN, last_sequence
from expeditions.log_entries import entry_of, heading_of
from expeditions.models import (
    ARC_FRONT,
    ARC_REAR,
    ARCS,
    KIND_TURN,
    MAX_RANGE_HEXES,
    ActionDue,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
    Workbench,
)
from expeditions.panels import PANEL_PARTY, PANEL_SAVES, TURN_PANELS
from expeditions.saves_waiting import WAITING_PLACES
from expeditions.seating import DEFENDING, NOBODY, PRONE
from expeditions.undo import offer
from expeditions.views import (
    CARD_CHANGE_PANELS,
    DAYS_SEEN,
    DAYS_SEEN_TERRAIN,
    PANEL_COMBAT,
    PANEL_LOG,
    dashboard_context,
)
from expeditions.wording import words
from expeditions.workbench import RESPONSE_NONE
from parties.models import PartyMembership

from .helpers import (
    ON_THE_CARD,
    action_form,
    as_sent,
    begin_next_turn,
    boxes_in_use,
    pair,
    press_undo,
    set_stance,
    stopped_by_the_dead,
    survival_save_showing,
    without_colour,
)
from .test_combat import TableTestCase
from .test_encounter_views import found
from .test_refine import form_fields
from .test_resolve import Named


class CombatPanelTestCase(TableTestCase):
    def setUp(self):
        super().setUp()
        self.login_as(self.game_master)
        self.kael_ref = member_ref(self.kael.pk)
        self.wolf_ref = figure_ref(self.wolf.pk)

    def content(self) -> str:
        return main_of(self.client.get(self.url("dashboard")).content.decode())

    def panel(self, content: str | None = None) -> str:
        return found(
            r'<div data-expedition-panel="combat".*?(?=<section class="expedition-panel expedition-log-panel")',
            content if content is not None else self.content(),
        )

    def bench(self, panel: str | None = None) -> str:
        """The workbench as the combat panel draws it."""
        return found(
            r'<section class="expedition-workbench".*?</section>',
            panel if panel is not None else self.panel(),
        )

    def form(self, bench: str) -> dict[str, str]:
        """The fields the workbench's form sends, as drawn: of each set of
        radio buttons, only the one checked, as a browser sends it."""
        form = found(r'<form[^>]*id="expedition-workbench-form".*?</form>', bench)
        return form_fields(
            re.sub(r'<input(?=[^>]*type="radio")(?![^>]*\bchecked\b)[^>]*>', "", form)
        )

    def card(self, ref: str, panel: str | None = None) -> str:
        """One fighter's card on the combat panel, by their reference."""
        return found(
            rf'<li class="expedition-fighter[^"]*" data-fighter="{ref}">.*?</li>',
            panel if panel is not None else self.panel(),
        )

    def entry(self, pairing: Pairing, panel: str) -> str:
        """One pairing on the list of who is set against whom."""
        return found(
            rf'<li class="expedition-pairing" data-pairing-id="{pairing.pk}".*?</li>\s*(?=<li class="expedition-pairing"|</ul>)',
            panel,
        )

    def select(self, pairing: Pairing):
        """Press a pairing's Select, as the page just drawn would."""
        self.expedition.refresh_from_db()
        return self.post_json(
            self.url("workbench_choose"),
            {
                "seen": workbench.reading(self.expedition, self.game_master).mark,
                "pairing": str(pairing.pk),
            },
        )

    def resolve_form(self, bench: str) -> dict[str, str]:
        """The fields Resolve sends, as the workbench draws them."""
        return form_fields(
            found(r'<form[^>]*action="[^"]*/workbench/resolve/".*?</form>', bench)
        )

    def choose(self, bench: str, **chosen: str) -> str:
        """Post one choice from the workbench as drawn: the workbench as the
        panel then draws it."""
        response = self.post_json(
            self.url("workbench_choose"), {**self.form(bench), **chosen}
        )
        self.assertEqual(response.status_code, 200, response.content)
        return self.bench(response.json()["panels"][PANEL_COMBAT])

    def priced(self, pairing: Pairing) -> str:
        """Select a pairing and choose the attack its line prices: the
        workbench as the panel then draws it."""
        self.assertEqual(self.select(pairing).status_code, 200)
        letter = read_exchange(self.fresh(pairing)).priced_letter
        response = self.post_json(
            self.url("workbench_choose"), {**self.form(self.bench()), "letter": letter}
        )
        self.assertEqual(response.status_code, 200)
        return self.bench(response.json()["panels"][PANEL_COMBAT])


class ThePanelTest(CombatPanelTestCase):
    def test_every_fighter_has_a_card_under_their_name(self):
        panel = self.panel()
        for ref, name in (
            (self.kael_ref, "Kael"),
            (member_ref(self.mira.pk), "Mira"),
            (self.wolf_ref, self.wolf.display_name),
        ):
            with self.subTest(fighter=name):
                self.assertIn(
                    f'<strong class="expedition-fighter-name">{escape(name)}</strong>',
                    self.card(ref, panel),
                )
        said = words().combat_panel
        self.assertIn(escape(said.none), panel)
        self.assertIn(escape(said.turn_before_first), panel)
        # The note names the buttons by their configured words (#519).
        self.assertIn(
            escape(
                said.no_dice_note.format(
                    roll=words().roll.roll_button,
                    accept=words().action_panel.accept_button,
                )
            ),
            panel,
        )
        # Nobody has acted: End turn is what ends the turn, and Next turn is
        # nowhere on the page (#583).
        self.assertIn(f'action="{self.url("end_turn")}"', panel)
        self.assertNotIn(f'action="{self.url("next_turn")}"', panel)

    def test_a_card_shows_the_fighter_as_the_engine_would_seat_them(self):
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=3)
        card = self.card(self.kael_ref)
        party = words().party_panel
        self.assertIn(
            escape(
                party.pool_reading.format(
                    pool=party.fatigue, current=self.fatigue - 3, maximum=self.fatigue
                )
            ),
            card,
        )
        self.assertIn(escape(party.in_hand.format(weapon="Broadsword")), card)
        # What anybody does is chosen on the workbench (issue #597).
        self.assertNotRegex(card, "<(form|button|input|select)")

    def test_a_fighter_who_cannot_be_seated_is_said_to_be_and_has_no_control(self):
        unfinished = create_character(self.player, name="Half Made", fatigue_roll=None)
        PartyMembership.objects.create(party=self.party, character=unfinished)
        card = self.card(member_ref(unfinished.pk))
        self.assertNotIn("<form", card)
        self.assertIn(
            escape(words().refusals.not_seated.format(name="Half Made")), card
        )

    def test_one_out_of_the_fight_is_said_to_be(self):
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=self.fatigue)
        card = self.card(self.kael_ref)
        self.assertIn(escape(words().combat_panel.unconscious), card)
        self.assertNotRegex(card, "<(form|button|input|select)")

    def test_each_pairing_is_listed_with_select_and_part(self):
        pairing = self.kael_at_the_wolf()
        entry = self.entry(pairing, self.panel())
        self.assertIn(
            escape(
                words().combat_panel.pair_title.format(
                    attacker="Kael", target=self.wolf.display_name
                )
            ),
            entry,
        )
        select = found(
            rf'<form[^>]*action="{re.escape(self.url("workbench_choose"))}".*?</form>',
            entry,
        )
        self.assertEqual(form_fields(select)["pairing"], str(pairing.pk))
        self.assertEqual(
            form_fields(select)["seen"],
            workbench.reading(self.expedition, self.game_master).mark,
        )
        self.assertIn(f'action="{self.url("unpair", pairing.pk)}"', entry)
        # Both may be pressed, and no reason is given.
        self.assertNotIn("disabled", entry)
        self.assertNotIn("why-not", entry)

    def test_a_pairing_selected_shows_its_facts_and_its_line_on_the_workbench(self):
        pairing = self.kael_at_the_wolf(arc=ARC_REAR, modifier=2)
        bench = self.priced(pairing)
        exchange = read_exchange(self.fresh(pairing))
        line = found(r'<span id="expedition-workbench-line"[^>]*>.*?</span>', bench)
        self.assertIn(f'data-face="{exchange.face}"', line)
        self.assertIn(f'data-target-number="{exchange.target_number}"', line)
        self.assertIn(f'data-bonus="{exchange.bonus}"', line)
        priced = self.the_priced(exchange)
        self.assertIn(f">{escape(priced.details)}<", line)
        fields = self.form(bench)
        self.assertEqual(
            (fields["actor"], fields["target"]), (self.kael_ref, self.wolf_ref)
        )
        self.assertEqual(
            (fields["arc"], fields["range"], fields["modifier"]), (ARC_REAR, "", "2")
        )
        self.assertEqual(
            re.findall(
                r'<option value="([^"]*)"',
                found(r'<select name="arc".*?</select>', bench),
            ),
            list(ARCS),
        )
        self.assertIn(f'max="{MAX_RANGE_HEXES}"', bench)
        self.assertIn(f'max="{combat.MAX_SITUATIONAL}"', bench)
        self.assertIn(f'min="-{combat.MAX_SITUATIONAL}"', bench)
        # Every option the workbench can take, and none it cannot (#518).
        self.expedition.refresh_from_db()
        read = workbench.reading(self.expedition, self.game_master)
        listed = [*read.shown_options, *read.shown_calls]
        self.assertEqual(bench.count("data-option="), len(listed))
        self.assertLess(len(listed), len(read.options))
        # The pair chosen, that is said in place of its Select.
        entry = self.entry(pairing, self.panel())
        self.assertIn(escape(words().workbench.pairing_chosen), entry)
        self.assertNotIn('data-focus-key="select-', entry)

    def test_with_no_number_the_workbench_prices_nothing_and_keeps_the_range(self):
        pairing = self.kael_at_the_wolf(range_hexes=6)
        # Down, Kael has no attack by any name.
        Seat.objects.filter(member=self.kael).update(table_state={PRONE: True})
        self.assertTrue(read_exchange(self.fresh(pairing)).why_not)
        self.assertEqual(self.select(pairing).status_code, 200)
        bench = self.bench()
        self.assertNotIn("expedition-workbench-line", bench)
        self.assertEqual(self.form(bench)["range"], "6")

    def test_each_choice_of_arc_says_what_the_rules_add_from_there(self):
        self.assertEqual(
            self.select(self.kael_at_the_wolf(arc="side")).status_code, 200
        )
        bench = self.bench()
        for arc, label in combat.arc_choices():
            chosen = " selected" if arc == "side" else ""
            with self.subTest(arc=arc):
                self.assertIn(
                    f'<option value="{arc}"{chosen}>{escape(label)}</option>', bench
                )
                self.assertIn(signed(hexes.arc_to_hit_bonus(arc)), label)

    def test_the_workbench_breaks_the_bonus_out_under_the_attack_chosen(self):
        pairing = self.kael_at_the_wolf(arc="side", modifier=2)
        bench = self.priced(pairing)
        exchange = read_exchange(self.fresh(pairing))
        side = hexes.arc_to_hit_bonus("side")
        self.assertIn(
            f'data-position-bonus="{side}" data-priced-arc="side">'
            f"{escape(exchange.breakdown)}</span>",
            bench,
        )
        said = words().combat_panel
        self.assertIn(f"{signed(side)} {said.from_side}", exchange.breakdown)

    def test_a_target_that_is_down_is_offered_no_choice_of_arc(self):
        pairing = self.pairing(
            self.seat(member=self.kael),
            self.seat(figure=self.wolf, prone=True),
            arc="side",
        )
        exchange = read_exchange(pairing)
        self.assertTrue(exchange.arc_moot)
        self.assertEqual(self.select(pairing).status_code, 200)
        bench = self.bench()
        self.assertNotIn('<select name="arc"', bench)
        self.assertIn(
            f'id="expedition-workbench-arc-moot">{escape(exchange.arc_moot)}<', bench
        )
        # The form as drawn still carries the arc that was set, so the
        # range and the modifier can be changed without losing it.
        fields = self.form(bench)
        self.assertEqual(fields["arc"], "side")
        sent = {**fields, "modifier": "3"}
        self.assertEqual(
            self.post_json(self.url("workbench_choose"), sent).status_code, 200
        )
        draft = Workbench.objects.get(
            expedition=self.expedition, game_master=self.game_master
        )
        self.assertEqual((draft.arc, draft.modifier), ("side", 3))

    def test_an_ended_expedition_shows_the_table_and_no_control(self):
        pairing = self.pairing(self.seat(figure=self.wolf), self.seat(member=self.kael))
        self.choose(self.priced(pairing), response=RESPONSE_NONE)
        live = self.panel()
        for there in (
            self.url("action_accept"),
            self.url("workbench_choose"),
            self.url("end_combat"),
        ):
            with self.subTest(there=there):
                self.assertIn(there, live)
        services.end_expedition(self.expedition.pk, self.game_master)
        panel = self.panel()
        self.assertIn(
            escape(
                words().combat_panel.pair_title.format(
                    attacker=self.wolf.display_name, target="Kael"
                )
            ),
            panel,
        )
        self.assertIn(escape(words().combat_panel.ended), panel)
        # (The one button left is the panel's own "put this refusal away".)
        for gone in ("<form", 'type="submit"', "/workbench/", "/combat/end/"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, panel)

    def test_no_box_of_the_panel_is_refilled_by_the_browser(self):
        self.choose(self.priced(self.kael_at_the_wolf()), response=RESPONSE_NONE)
        boxes = re.findall(r'<input type="number"[^>]*>|<select[^>]*>', self.panel())
        # The box of each of the three fighters' roll for initiative; the
        # workbench's Select actor and Select target, its arc, range and
        # modifier; and in the Action Resolution panel the box of each roll
        # the dice thrown ask for (a natural 20 has its confirming roll, a
        # natural 1 its fumble's) and those of the two points lost.
        self.expedition.refresh_from_db()
        thrown = action_due.reading(
            self.expedition, workbench.reading(self.expedition, self.game_master)
        )
        assert thrown is not None
        rolls = len(thrown.rows) + len(thrown.unneeded)
        self.assertEqual(len(boxes), 3 + 5 + rolls + 2)
        for box in boxes:
            with self.subTest(box=box):
                self.assertIn('autocomplete="off"', box)


class SelectAndPartEndpointsTest(CombatPanelTestCase):
    def test_select_chooses_the_two_and_answers_with_the_panel(self):
        pairing = self.kael_at_the_wolf()
        kinds_before = self.kinds()
        response = self.select(pairing)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        fields = self.form(self.bench(answer["panels"][PANEL_COMBAT]))
        self.assertEqual(
            (fields["actor"], fields["target"]), (self.kael_ref, self.wolf_ref)
        )
        self.assertEqual(self.kinds(), kinds_before)

    def test_select_takes_the_pair_s_facts_and_lets_the_option_go(self):
        pairing = self.kael_at_the_wolf(arc=ARC_REAR, range_hexes=3, modifier=-1)
        mira_s = self.pairing(self.seat(member=self.mira), self.seat(figure=self.wolf))
        self.priced(mira_s)
        self.assertEqual(self.select(pairing).status_code, 200)
        draft = Workbench.objects.get(
            expedition=self.expedition, game_master=self.game_master
        )
        self.assertEqual(
            (draft.actor, draft.target, draft.letter, draft.response),
            (self.kael_ref, self.wolf_ref, "", ""),
        )
        self.assertEqual(
            (draft.arc, draft.range_hexes, draft.modifier), (ARC_REAR, 3, -1)
        )

    def test_the_panel_in_an_answer_is_the_panel_the_page_draws(self):
        answer = self.select(self.kael_at_the_wolf()).json()

        def lines(markup):
            # The token against forged posts is masked anew each time.
            markup = re.sub(r'(?<=name="csrfmiddlewaretoken" value=")\w+', "", markup)
            return [line.strip() for line in markup.splitlines() if line.strip()]

        page = lines(self.client.get(self.url("dashboard")).content.decode())
        drawn = lines(answer["panels"][PANEL_COMBAT])
        self.assertTrue(drawn)
        self.assertTrue(all(line in page for line in drawn))

    def test_a_pairing_the_page_should_not_have_shown_draws_the_panel_again(self):
        pairing = self.kael_at_the_wolf()
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        (theirs,) = self.stand(expedition=other)
        elsewhere = pair(other.pk, self.kael_ref, figure_ref(theirs.pk))
        seen = workbench.reading(self.expedition, self.game_master).mark
        for given in (elsewhere.pk, 999_999, 10**30, "x", "", None, [pairing.pk]):
            with self.subTest(pairing=given):
                response = self.post_json(
                    self.url("workbench_choose"), {"seen": seen, "pairing": given}
                )
                self.assert_refused(
                    response, words().refusals.workbench_moved_on, ARRANGED_PANELS
                )
        self.assertFalse(
            Workbench.objects.filter(
                expedition=self.expedition, actor=self.kael_ref
            ).exists()
        )

    def test_select_of_a_pair_that_cannot_fight_is_refused_saying_why(self):
        pairing = self.kael_at_the_wolf()
        self.assertEqual(self.select(pairing).status_code, 200)
        response = self.select(pairing)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().workbench.pairing_chosen)
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=self.fatigue)
        entry = self.entry(pairing, self.panel())
        found = re.search(r'id="expedition-pairing-\d+-select-why-not">(.*?)<', entry)
        assert found is not None
        why_not = found.group(1)
        response = self.select(pairing)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(escape(response.json()["error"]), why_not)

    def test_a_fact_a_pairing_may_not_have_is_refused_in_words(self):
        self.assertEqual(self.select(self.kael_at_the_wolf()).status_code, 200)
        drawn = self.form(self.bench())
        refusals = words().refusals
        out_of_band = refusals.modifier_out_of_range.format(
            lowest=signed(-combat.MAX_SITUATIONAL),
            highest=signed(combat.MAX_SITUATIONAL),
        )
        long_run = "9" * 5000
        for body, refusal in (
            ({"arc": "above"}, refusals.unknown_arc),
            (
                {"range": "0"},
                refusals.range_out_of_range.format(maximum=MAX_RANGE_HEXES),
            ),
            (
                {"range": long_run},
                refusals.range_out_of_range.format(maximum=MAX_RANGE_HEXES),
            ),
            ({"modifier": "99"}, out_of_band),
            ({"modifier": long_run}, out_of_band),
            ({"modifier": ["1"]}, out_of_band),
            ({"modifier": True}, out_of_band),
        ):
            with self.subTest(body=str(body)[:40]):
                response = self.post_json(
                    self.url("workbench_choose"), {**drawn, **body}
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        draft = Workbench.objects.get(
            expedition=self.expedition, game_master=self.game_master
        )
        self.assertEqual(
            (draft.arc, draft.range_hexes, draft.modifier), (ARC_FRONT, None, 0)
        )

    def test_an_empty_modifier_is_none_at_all(self):
        self.assertEqual(self.select(self.kael_at_the_wolf()).status_code, 200)
        url = self.url("workbench_choose")
        drawn = self.form(self.bench())
        self.assertEqual(
            self.post_json(url, {**drawn, "modifier": "3"}).status_code, 200
        )
        draft = Workbench.objects.get(
            expedition=self.expedition, game_master=self.game_master
        )
        self.assertEqual(draft.modifier, 3)
        drawn = self.form(self.bench())
        self.assertEqual(
            self.post_json(url, {**drawn, "modifier": ""}).status_code, 200
        )
        draft.refresh_from_db()
        self.assertEqual(draft.modifier, 0)

    def test_a_pairing_is_parted_and_one_that_is_not_here_is_a_404(self):
        pairing = self.kael_at_the_wolf()
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        (theirs,) = self.stand(expedition=other)
        elsewhere = pair(other.pk, self.kael_ref, figure_ref(theirs.pk))
        for pairing_id in (elsewhere.pk, 999_999, 10**30):
            with self.subTest(pairing=pairing_id):
                response = self.post_json(
                    self.url("unpair", pairing_id), self.in_its_turn()
                )
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json()["error"], words().refusals.not_found)
        self.assertTrue(Pairing.objects.filter(pk=elsewhere.pk).exists())

        response = self.post_json(self.url("unpair", pairing.pk), self.in_its_turn())
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        self.assertEqual(answer["said"], "")
        self.assertFalse(Pairing.objects.filter(pk=pairing.pk).exists())
        self.assertNotIn(
            f'data-pairing-id="{pairing.pk}"', answer["panels"][PANEL_COMBAT]
        )

    def test_a_body_that_is_not_json_is_refused(self):
        pairing = self.kael_at_the_wolf()
        for url in (
            self.url("workbench_choose"),
            self.url("action_accept"),
        ):
            with self.subTest(url=url):
                response = self.client.post(
                    url, "attacker=x", content_type="application/json"
                )
                self.assertEqual(response.status_code, 400)
        self.assertTrue(Pairing.objects.filter(pk=pairing.pk).exists())
        self.assertFalse(Workbench.objects.exists())

    def test_an_ended_expedition_s_table_is_changed_no_more(self):
        pairing = self.kael_at_the_wolf()
        seen = workbench.reading(self.expedition, self.game_master).mark
        services.end_expedition(self.expedition.pk, self.game_master)
        for url, body in (
            (self.url("workbench_choose"), {"seen": seen, "pairing": str(pairing.pk)}),
            (self.url("unpair", pairing.pk), {}),
            (self.url("next_turn"), {"turn": "0"}),
        ):
            with self.subTest(url=url):
                response = self.post_json(url, body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], words().refusals.ended)
        self.assertEqual(Pairing.objects.count(), 1)
        self.assertEqual(Seat.objects.exclude(table_state={}).count(), 0)


class NextTurnEndpointTest(CombatPanelTestCase):
    def test_the_next_turn_answers_with_the_panel_and_the_line(self):
        set_stance(self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True)
        response = self.post_next_turn("0")
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        line = self.expedition.events.get(kind=KIND_TURN)
        # The party and the monsters too: their save buttons say the turn.
        self.assertEqual(tuple(answer["panels"]), TURN_PANELS)
        self.assertEqual(answer["said"], line.message)
        panel = answer["panels"][PANEL_COMBAT]
        self.assertIn('data-turn="1"', panel)
        self.assertNotIn("expedition-chip", panel)


class TheTableFollowsTheRecordsTest(CombatPanelTestCase):
    def test_a_wound_set_on_a_member_s_card_is_on_the_combat_panel_in_the_same_answer(
        self,
    ):
        """The panel's cards and lines are read from the records, so every
        change to a fighter draws it again: left alone it would say what was
        true a moment ago."""
        pairing = self.kael_at_the_wolf()
        before = read_exchange(pairing)
        self.priced(pairing)
        response = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": "1"}
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), CARD_CHANGE_PANELS)
        after = read_exchange(self.fresh(pairing))
        self.assertNotEqual(after.bonus, before.bonus)
        line = found(
            r'<span[^>]*id="expedition-workbench-line"[^>]*>',
            self.bench(answer["panels"][PANEL_COMBAT]),
        )
        self.assertIn(f'data-bonus="{after.bonus}"', line)
        party = words().party_panel
        self.assertIn(
            escape(
                party.pool_reading.format(
                    pool=party.fatigue, current=1, maximum=self.fatigue
                )
            ),
            answer["panels"][PANEL_COMBAT],
        )

    def test_a_monster_s_card_and_the_roster_and_the_encounters_take_it_with_them(self):
        self.kael_at_the_wolf()
        cases = (
            (self.url("figure_pools", self.wolf.pk), {"fatigue": "2"}),
            (self.url("beasts_add"), {"beast": self.wolf.species, "count": 1}),
            (self.url("party_remove", self.mira.pk), {}),
            (self.url("figure_remove", self.wolf.pk), {}),
        )
        for url, body in cases:
            with self.subTest(url=url):
                response = self.post_json(url, body)
                self.assertEqual(response.status_code, 200)
                self.assertIn(PANEL_COMBAT, response.json()["panels"])
        # The wolf removed, its pairing is gone from the panel drawn with it.
        self.assertNotIn("data-pairing-id", response.json()["panels"][PANEL_COMBAT])

    def test_a_change_that_touches_no_fighter_leaves_the_panel_alone(self):
        for url, body in (
            (
                self.url("days"),
                {
                    "step": 1,
                    DAYS_SEEN: self.shown_days(),
                    DAYS_SEEN_TERRAIN: self.shown_terrain(),
                },
            ),
            (
                self.url("update_field"),
                {"field": "notes", "value": "a note", "was": ""},
            ),
        ):
            with self.subTest(url=url):
                response = self.post_json(url, body)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(PANEL_COMBAT, response.json().get("panels", {}))


class ResolvingEndpointsTest(CombatPanelTestCase):
    def setUp(self):
        super().setUp()
        self.at_kael = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.at_wolf = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)

    def test_the_panel_offers_end_combat_and_asks_first(self):
        panel = self.panel()
        said = words().combat_panel
        self.assertIn(f'action="{self.url("end_combat")}"', panel)
        self.assertIn(escape(said.end_combat_confirm), panel)

    def test_resolving_answers_with_every_panel_a_blow_may_touch(self):
        bench = self.choose(self.priced(self.at_kael), response=RESPONSE_NONE)
        response = self.post_json(
            self.url("action_accept"), form_fields(boxes_in_use(action_form(bench)))
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        line = self.expedition.events.filter(kind="action").get()
        self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
        # The log draws the line as its summary with the detail under it, and
        # the page's live status says the same (expeditions.log_entries, #521).
        entry = entry_of(line)
        self.assertEqual(answer["said"], entry.heading)
        self.assertNotEqual(entry.heading, line.message)
        self.assertTrue(entry.details)
        for drawn in (entry.heading, *(detail.text for detail in entry.details)):
            self.assertIn(escape(drawn), without_colour(answer["panels"][PANEL_LOG]))
        # The party panel is the record's: whatever the dice came to.
        kael = Character.objects.get(pk=self.kael.pk)
        party = words().party_panel
        self.assertIn(
            f"{kael.current_fatigue}/{self.fatigue}", answer["panels"]["party"]
        )
        self.assertIn(
            escape(
                party.pool_reading.format(
                    pool=party.fatigue,
                    current=kael.current_fatigue,
                    maximum=self.fatigue,
                )
            ),
            answer["panels"][PANEL_COMBAT],
        )

    def test_an_action_of_the_actor_s_own_is_resolved_with_nobody_the_target(self):
        """Defend is aimed at nobody: chosen with Nobody the target, Accept
        takes it with no die and no pairing, and the page drawn after shows
        the stance and the line above the choices, the workbench moved on to
        the next actor (issue #520)."""
        bench = self.choose(self.bench(), actor=self.wolf_ref)
        bench = self.choose(bench, target=NOBODY)
        bench = self.choose(bench, letter="k")
        # No die to come: Accept alone, and it is on (#581, #594).
        form = action_form(bench)
        (accept,) = re.findall(r"<button type=\"submit\"[^>]*>", form)
        self.assertIn('id="expedition-action-accept"', accept)
        self.assertNotIn(" disabled", accept)
        self.assertNotIn('type="number"', form)
        response = self.post_json(self.url("action_accept"), form_fields(form))
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        line = self.expedition.events.filter(kind="action").get()
        self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
        # Said by the heading the log draws it with (#521).
        self.assertEqual(answer["said"], entry_of(line).heading)
        self.assertIsNone(line.payload["pairing_id"])
        self.assertEqual(line.payload["rolls"], [])
        self.assertEqual(
            Seat.objects.get(figure=self.wolf).table_state, {DEFENDING: True}
        )
        panel = answer["panels"][PANEL_COMBAT]
        self.assertIn(escape(words().combat_panel.defending), panel)
        drawn = self.bench(panel)
        last = 'id="expedition-workbench-last-blow"'
        self.assertIn(last, drawn)
        self.assertIn(
            escape(
                words().workbench.last_own_heading.format(actor=self.wolf.display_name)
            ),
            drawn,
        )
        self.assertNotIn('class="expedition-workbench-loss"', drawn)
        self.assertNotEqual(
            workbench.reading(self.expedition, self.game_master).actor, self.wolf_ref
        )
        # The whole page draws after it, as a reload would.
        self.assertIn(last, self.bench())

    def test_a_body_that_is_not_json_is_refused_and_nothing_is_rolled(self):
        response = self.client.post(
            self.url("action_accept"),
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.expedition.events.filter(kind="action").count(), 0)

    def test_a_press_on_a_control_that_is_gone_is_told_to_reload(self):
        """A page left open since before the Action Resolution panel replaced
        the dice box, or the workbench the buttons on a fighter's card:
        answered in words at each address it posts to, with no panel its
        script could not run, and nothing is changed."""
        addresses = {
            name: self.url(name)
            for name in (
                "before_state",
                "before_stance",
                "before_ready",
                "before_roll",
                "before_resolve",
                "before_damage",
            )
        }
        addresses["before_start_over"] = self.url("before_start_over", self.at_kael.pk)
        lines = self.expedition.events.count()
        for name, address in addresses.items():
            with self.subTest(address=name):
                response = self.post_json(address, {"seen": "x", "stated": "10"})
                self.assertEqual(response.status_code, 400)
                answer = response.json()
                self.assertEqual(answer["error"], words().refusals.page_from_before)
                self.assertNotIn("panels", answer)
        self.assertEqual(self.expedition.events.count(), lines)
        self.assertEqual(Pairing.objects.count(), 2)

    def test_ending_combat_with_no_fight_at_the_table_changes_and_logs_nothing(self):
        Seat.objects.all().delete()
        lines_before = self.expedition.events.count()
        response = self.post_json(self.url("end_combat"), self.in_its_turn())
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer["said"], words().combat_panel.no_combat_to_end)
        self.assertEqual(tuple(answer["panels"]), TURN_PANELS)
        self.assertEqual(self.expedition.events.count(), lines_before)

    def test_ending_combat_answers_with_the_table_cleared(self):
        response = self.post_json(self.url("end_combat"), self.in_its_turn())
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
        self.assertEqual(answer["said"], words().log.combat_ended_before_first)
        self.assertNotIn("data-pairing-id", answer["panels"][PANEL_COMBAT])
        self.assertEqual(Pairing.objects.count(), 0)


class UndoEndpointTest(CombatPanelTestCase):
    def log(self) -> str:
        return found(
            r'<div data-expedition-panel="log"[^>]*>.*?</section>', self.content()
        )

    def test_the_log_says_what_undo_would_take_back_before_it_is_pressed(self):
        event = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        log = self.log()
        self.assertIn(f'action="{self.url("undo")}"', log)
        self.assertIn(escape(words().log.undo_would.format(line=event.message)), log)

    def test_undo_is_one_press_for_a_line_that_stood_nothing(self):
        day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        form = found(r'<form[^>]*class="expedition-undo".*?</form>', self.log())
        self.assertNotIn("data-expedition-confirm", form)

    def test_undo_asks_first_for_a_line_that_stood_figures(self):
        """The newest line that can be undone is the wolf's arrival."""
        offered = offer(self.expedition)
        assert offered.event is not None
        self.assertEqual(offered.event.kind, "beasts_added")
        self.assertTrue(offered.question)
        form = found(r'<form[^>]*class="expedition-undo".*?</form>', self.log())
        self.assertIn(f'data-expedition-confirm="{escape(offered.question)}"', form)
        self.assertIn(
            f'data-expedition-confirm-label="{escape(words().log.undo_button)}"', form
        )
        # The answer to a change draws the log again, the question with it:
        # here a day added, and taken back.
        event = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        answer = self.post_json(self.url("undo"), {"sequence": event.sequence}).json()
        self.assertIn(
            f'data-expedition-confirm="{escape(offered.question)}"',
            answer["panels"][PANEL_LOG],
        )

    def test_an_undo_answers_with_every_panel_and_marks_the_line_undone(self):
        event = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        # The form as drawn names the line it would take back.
        form = found(r'<form[^>]*class="expedition-undo".*?</form>', self.log())
        self.assertEqual(form_fields(form), {"sequence": str(event.sequence)})
        response = self.post_json(self.url("undo"), form_fields(form))
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), UNDO_PANELS)
        self.assertEqual(answer["said"], words().log.undone.format(line=event.message))
        log = answer["panels"][PANEL_LOG]
        undone = found(
            rf'<li class="expedition-log-entry expedition-log-undone"[^>]*data-event-sequence="{event.sequence}".*?</li>',
            log,
        )
        self.assertIn(escape(words().log.undone_mark), undone)
        self.assertIn('id="expedition-days-count"', answer["panels"]["days"])

    def test_the_undo_form_names_the_last_entry_and_not_a_line_that_reports(self):
        """The newest line may be a report (here an undo's own), which is no
        step of Undo's. The form's hidden number is the last entry's: sent the
        newest line's instead, nothing is undone."""
        offered = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        newest = press_undo(self.expedition.pk, self.game_master)
        form = found(r'<form[^>]*class="expedition-undo".*?</form>', self.log())
        self.assertEqual(form_fields(form), {"sequence": str(offered.sequence)})
        self.assert_refused(
            self.post_json(self.url("undo"), {"sequence": newest.sequence}),
            words().refusals.undo_moved_on.format(line=offered.message),
            UNDO_PANELS,
        )
        self.assertEqual(
            self.post_json(self.url("undo"), form_fields(form)).status_code, 200
        )
        offered.refresh_from_db()
        self.assertIsNotNone(offered.undone_at)

    def test_with_nothing_to_undo_there_is_no_button_and_a_post_is_refused(self):
        self.nothing_to_undo()
        log = self.log()
        self.assertNotIn(self.url("undo"), log)
        self.assertNotIn("expedition-undo-stopped", log)
        response = self.post_json(self.url("undo"), {"sequence": "1"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().refusals.undo_nothing)

    def test_an_undo_from_a_page_the_log_has_left_behind_is_refused(self):
        stale = found(r'<form[^>]*class="expedition-undo".*?</form>', self.log())
        newer = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        refusal = words().refusals.undo_moved_on.format(line=newer.message)
        for body, why in (
            (form_fields(stale), refusal),
            ({"sequence": ""}, refusal),
            ({"sequence": "x"}, refusal),
            # A run of digits too long to be any line's number.
            ({"sequence": "9" * 5000}, refusal),
            ({"sequence": "-" + "9" * 5000}, refusal),
            ({}, words().refusals.nothing_seen),
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("undo"), body)
                answer = self.assert_refused(
                    response, why, None if why != refusal else UNDO_PANELS
                )
                if "panels" in answer:
                    # Drawn again, the form names the line Undo takes now.
                    self.assertIn(
                        f'name="sequence" value="{newer.sequence}"',
                        answer["panels"][PANEL_LOG],
                    )
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.days_in_wilderness, 1)

    def test_next_turn_from_a_page_the_turn_has_left_behind_is_refused(self):
        form = found(r'<form[^>]*/combat/end-turn/".*?</form>', self.panel())
        drawn = form_fields(re.sub(r"<noscript>.*?</noscript>", "", form))
        self.assertEqual(
            drawn,
            {"turn": "0", "without": workbench.turn_standing(self.expedition).mark},
        )
        self.assertEqual(self.post_json(self.url("end_turn"), drawn).status_code, 200)
        refusal = words().refusals.turn_moved_on.format(turn=1)
        for body, why in (
            (drawn, refusal),
            ({"turn": ""}, refusal),
            ({"turn": "soon"}, refusal),
            ({"turn": "9" * 5000}, refusal),
            # No turn named at all: said as that, not as a turn moved on.
            ({}, words().refusals.nothing_seen),
        ):
            for url in ("next_turn", "end_turn"):
                with self.subTest(url=url, body=body):
                    response = self.post_json(self.url(url), body)
                    answer = self.assert_refused(
                        response, why, None if why != refusal else TURN_PANELS
                    )
                    if "panels" in answer:
                        # Drawn again, the button begins the turn after this one.
                        self.assertIn(
                            'name="turn" value="1"', answer["panels"][PANEL_COMBAT]
                        )
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.turn, 1)

    def test_a_press_from_a_page_of_another_turn_is_refused(self):
        """End combat, Unpair, and a death marked or taken back, on the table's
        cards and on the party's: each says which turn its page was drawn in."""
        pairing = self.kael_at_the_wolf()
        guard = self.a_person("guard")
        for dead in (guard.character_id, self.mira.pk):
            Character.objects.filter(pk=dead).update(is_alive=False)
        ref = figure_ref(guard.pk)
        page, forms = self.content(), {}
        for name, args, body in (
            ("end_combat", (), {}),
            ("unpair", (pairing.pk,), {}),
            ("fighter_mark_dead", (), {"fighter": self.wolf_ref, "cause": ""}),
            ("fighter_revive", (), {"fighter": ref}),
            ("member_mark_dead", (self.kael.pk,), {"cause": ""}),
            ("member_revive", (self.mira.pk,), {}),
        ):
            url = self.url(name, *args)
            drawn = [
                fields
                for form in re.findall(rf'<form[^>]*"{url}".*?</form>', page, re.S)
                if (fields := form_fields(form)).get("fighter") == body.get("fighter")
            ]
            self.assertEqual(drawn, [{"turn": "0", **body}], name)
            forms[url] = drawn[0] | ({"cause": "a fall"} if "cause" in body else {})
        begin_next_turn(self.expedition.pk, self.game_master, 0)
        lines = self.kinds()
        refusals = words().refusals
        moved_on = refusals.pressed_in_another_turn.format(turn=1)
        for url, sent in forms.items():
            unsaid = {name: value for name, value in sent.items() if name != "turn"}
            for body, why, redraw in (
                (sent, moved_on, TURN_PANELS),
                ({**sent, "turn": "soon"}, moved_on, TURN_PANELS),
                (unsaid, refusals.nothing_seen, None),
            ):
                with self.subTest(url=url, body=body):
                    self.assert_refused(self.post_json(url, body), why, redraw)
        self.assertEqual(self.kinds(), lines)
        self.assertTrue(Pairing.objects.filter(pk=pairing.pk).exists())
        # Drawn again they are taken, End combat last.
        for url, sent in reversed(forms.items()):
            with self.subTest(url=url):
                response = self.post_json(url, {**sent, "turn": "1"})
                self.assertEqual(response.status_code, 200, response.content)

    def assert_one_marked(self, log: str, event: Any, kind: str) -> str:
        """The one entry the list marks for Undo, as ``next`` or ``stopped``."""
        marked = re.findall(
            r'<li class="[^"]*expedition-log-(?:next|stopped)[^"]*".*?</li>'
            r"(?=\s*(?:<li class=|</ol>))",
            log,
            re.S,
        )
        self.assertEqual(len(marked), 1)
        self.assertIn(f"expedition-log-{kind}", marked[0])
        self.assertIn(f'data-event-sequence="{event.sequence}"', marked[0])
        self.assertIn('id="expedition-log-undo-entry" tabindex="-1"', marked[0])
        return marked[0]

    def test_the_entry_undo_takes_back_is_marked_in_the_log(self):
        """In words too, and again in the answer to every change; the link to it
        is there when it is not the newest line."""
        said = words().log
        first = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        log = self.log()
        self.assertIn(
            f"({said.undo_next_mark})", self.assert_one_marked(log, first, "next")
        )
        self.assertNotIn(said.undo_show, log)
        second = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        self.assert_one_marked(self.log(), second, "next")
        answer = self.post_json(self.url("undo"), {"sequence": second.sequence}).json()
        log = answer["panels"][PANEL_LOG]
        self.assert_one_marked(log, first, "next")
        self.assertIn(
            f'<a href="#expedition-log-undo-entry" class="expedition-undo-show">'
            f"{said.undo_show}</a>",
            log,
        )

    def test_the_entry_undo_is_stopped_at_carries_the_stop_and_the_reason(self):
        death = services.mark_member_dead(
            self.expedition.pk, self.game_master, self.kael.pk, "a fall"
        )
        said = words().log
        log = self.log()
        marked = self.assert_one_marked(log, death, "stopped")
        self.assertIn(f"({said.undo_stopped_mark})", marked)
        # Right under the reason, which is not said twice.
        reason = escape(stopped_by_the_dead("Kael"))
        self.assertNotIn(reason, marked)
        self.assertEqual(log.count(reason), 1)
        self.assertNotIn(said.undo_next_mark, marked)
        self.assertNotIn(said.undo_show, log)
        # Under newer lines it has the reason too, and there is a link to it.
        day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        press_undo(self.expedition.pk, self.game_master)
        log = self.log()
        self.assertIn(reason, self.assert_one_marked(log, death, "stopped"))
        self.assertEqual(log.count(reason), 2)
        self.assertIn(said.undo_show, log)

    def test_an_entry_pushed_off_the_list_is_drawn_after_it(self):
        """By newer lines that are all reports: the last of the list, once."""
        entry = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        said = words().log
        for lines, older in ((LOG_LINES_SHOWN - 1, False), (1, True)):
            newest = last_sequence(self.expedition)
            ExpeditionEvent.objects.bulk_create(
                ExpeditionEvent(
                    expedition=self.expedition,
                    sequence=newest + number,
                    kind="undone",
                    message=f"line {newest + number}",
                )
                for number in range(1, lines + 1)
            )
            with self.subTest(older=older):
                log = self.log()
                marked = self.assert_one_marked(log, entry, "next")
                self.assertEqual(escape(said.undo_older) in marked, older)
                self.assertTrue(log.split("</ol>")[0].rstrip().endswith(marked))
                self.assertEqual(log.count("<li class="), LOG_LINES_SHOWN + older)
                self.assertIn(said.undo_show, log)

    def test_stopped_at_a_death_the_log_says_so_and_revive_lets_it_go_on(self):
        pools = services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=3
        )
        death = services.mark_member_dead(
            self.expedition.pk, self.game_master, self.kael.pk, "a fall"
        )
        log = self.log()
        self.assertNotIn(self.url("undo"), log)
        said = words()
        why_not = stopped_by_the_dead("Kael")
        self.assertIn(
            escape(said.log.undo_cannot.format(line=heading_of(death), reason=why_not)),
            found(r'<p[^>]*id="expedition-undo-stopped".*?</p>', log),
        )
        self.assert_refused(
            self.post_json(self.url("undo"), {"sequence": death.sequence}), why_not
        )
        services.revive_member(self.expedition.pk, self.game_master, self.kael.pk)
        log = self.log()
        self.assertNotIn("expedition-undo-stopped", log)
        form = found(r'<form[^>]*class="expedition-undo".*?</form>', log)
        self.assertEqual(form_fields(form), {"sequence": str(pools.sequence)})

    def test_an_ended_expedition_offers_no_undo(self):
        day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        services.end_expedition(self.expedition.pk, self.game_master)
        log = self.log()
        self.assertNotIn(self.url("undo"), log)
        for mark in ("expedition-log-undo-entry", "expedition-undo-stopped"):
            self.assertNotIn(mark, log)


class ActionDiceEndpointTest(CombatPanelTestCase):
    """The numbers of the Action Resolution panel as the page sends them:
    what a box typed in is for, the guard against a stale page, and who and
    when it is refused. What the dice do is the service's own tests'
    (test_action_due)."""

    def setUp(self):
        super().setUp()
        self.mine = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        # What the site throws for each roll is no number a test here types.
        thrown = mock.patch("common.rolling.random.randint", return_value=2)
        thrown.start()
        self.addCleanup(thrown.stop)

    def chosen(self) -> str:
        return self.choose(self.priced(self.mine), response=RESPONSE_NONE)

    def sent(self, bench: str) -> dict[str, str]:
        """The fields a press sends, as drawn."""
        return form_fields(boxes_in_use(action_form(bench)))

    def change(self, fields: Mapping[str, object]):
        return self.post_json(self.url("action_change"), fields)

    def answered(self, response: Any) -> str:
        self.assertEqual(response.status_code, 200, response.content)
        return self.bench(response.json()["panels"][PANEL_COMBAT])

    def the_hit(self) -> str:
        face = read_exchange(self.fresh(self.mine)).face
        assert face is not None and 2 < face < 20
        return str(face)

    def test_each_box_is_named_by_its_row_and_says_what_its_dice_can_show(self):
        form = action_form(self.chosen())
        said = words().action_panel
        title = found(r'<strong id="expedition-action-1-attack-1-title">[^<]*', form)
        self.assertIn(said.attack_title, title)
        box = found(r'<input type="number" name="total:1-attack-1"[^>]*>', form)
        self.assertIn('aria-labelledby="expedition-action-1-attack-1-title"', box)
        self.assertIn('min="1" max="20"', box)
        cannot = said.cannot_show.format(dice="1d20", minimum=1, maximum=20)
        self.assertIn(f'data-action-wrong="{escape(cannot)}"', form)

    def typed_for(self, bench: str, within: str) -> str:
        """What is typed in the first box after ``within`` is for."""
        after = bench[bench.index(within) :]
        return found(r'(?<=data-expedition-typed-for=")[^"]*', after)

    def test_what_is_typed_is_for_the_turn_the_pair_and_the_throw(self):
        """Issue #553: the page puts back what was typed and not sent only
        where these are what they were. A number typed over a roll is for
        that throw of it: Roll puts its own in its place. Points are for all
        the dice as they stand."""
        choices, attack = 'id="expedition-workbench-form"', 'name="slot"'
        damage, points = 'value="1-damage-1"', "expedition-action-points"
        bench = self.chosen()
        turn = self.fresh(self.mine).expedition.turn
        pair_mark = f"{turn},{self.kael_ref},{self.wolf_ref}"
        self.assertEqual(self.typed_for(bench, choices), pair_mark)
        hits = self.answered(
            self.change({**self.sent(bench), "total:1-attack-1": self.the_hit()})
        )
        # A number typed: the die is the same throw, and other points.
        self.assertEqual(self.typed_for(bench, attack), self.typed_for(hits, attack))
        again = self.answered(
            self.post_json(
                self.url("action_roll"), {**self.sent(hits), "slot": "1-damage-1"}
            )
        )
        self.assertEqual(self.typed_for(again, choices), pair_mark)
        self.assertEqual(self.typed_for(again, attack), self.typed_for(hits, attack))
        for part in (damage, points):
            with self.subTest(part=part):
                self.assertNotEqual(
                    self.typed_for(again, part), self.typed_for(hits, part)
                )
        # Points typed leave what is typed beside them for the same dice.
        set_by_hand = self.answered(self.change({**self.sent(again), "fatigue": "9"}))
        self.assertEqual(
            self.typed_for(set_by_hand, points), self.typed_for(again, points)
        )

    def test_a_press_from_a_page_the_dice_have_left_behind_is_refused(self):
        bench = self.chosen()
        stale = self.sent(bench)
        now = self.sent(
            self.answered(self.change({**stale, "total:1-attack-1": self.the_hit()}))
        )
        said = words().action_panel
        before = ActionDue.objects.values("rolls", "revision").get()
        for body, refusal in (
            (stale, said.moved_on),
            ({**now, "key": "another"}, said.moved_on),
            ({**now, "revision": "9" * 5000}, said.moved_on),
            ({**now, "revision": "one"}, said.moved_on),
            ({**now, "result": stale["result"]}, said.result_moved_on),
            ({**now, "seen": "another"}, words().refusals.workbench_moved_on),
        ):
            for name in ("action_change", "action_roll", "action_accept"):
                with self.subTest(name=name, refusal=refusal):
                    response = self.post_json(self.url(name), {**body, "slot": ""})
                    self.assertEqual(response.status_code, 409)
                    answer = response.json()
                    self.assertEqual(answer["error"], refusal)
                    self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
                    self.assertEqual(
                        self.sent(self.bench(answer["panels"][PANEL_COMBAT])), now
                    )
        # A page that says nothing of what it showed changes nothing either.
        for missing in ("seen", "key", "revision", "result"):
            body = {key: value for key, value in now.items() if key != missing}
            with self.subTest(missing=missing):
                response = self.change({**body, "total:1-attack-1": "3"})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"], words().refusals.nothing_seen
                )
        self.assertEqual(ActionDue.objects.values("rolls", "revision").get(), before)
        self.assertFalse(self.expedition.events.filter(kind="action").exists())

    def test_a_roll_that_does_not_say_which_is_never_taken_for_reroll(self):
        fields = self.sent(self.chosen())
        before = ActionDue.objects.values("rolls").get()
        response = self.post_json(self.url("action_roll"), fields)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().refusals.nothing_seen)
        self.assertEqual(ActionDue.objects.values("rolls").get(), before)

    def test_a_body_that_is_not_json_changes_nothing(self):
        self.chosen()
        before = ActionDue.objects.values("rolls").get()
        for name in ("action_change", "action_roll", "action_accept"):
            with self.subTest(name=name):
                response = self.client.post(
                    self.url(name), data="not json", content_type="application/json"
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(ActionDue.objects.values("rolls").get(), before)

    def test_an_ended_expedition_takes_no_dice(self):
        fields = self.sent(self.chosen())
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertNotIn("expedition-action", self.panel())
        for name in ("action_change", "action_roll", "action_throw", "action_accept"):
            with self.subTest(name=name):
                response = self.post_json(self.url(name), {**fields, "slot": ""})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], words().refusals.ended)

    def take_a_stance(self, stance: str) -> str:
        """The wolf's stance taken meanwhile; the bench then drawn, its dice
        asked for as the page's script asks."""
        set_stance(self.expedition.pk, self.game_master, self.wolf_ref, stance, True)
        return self.answered(
            self.post_json(self.url("action_throw"), self.sent(self.bench()))
        )

    def test_a_stance_that_is_the_choice_wanting_throws_the_dice(self):
        bench = self.priced(self.mine)
        self.assertIn(" data-action-waiting>", bench)
        self.assertFalse(ActionDue.objects.exists())
        bench = self.take_a_stance(DEFENDING)
        self.assertNotIn("data-action-waiting", bench)
        self.assertEqual(self.sent(bench)["total:1-attack-1"], "2")

    def test_dice_asked_for_from_a_page_left_behind_are_not_thrown(self):
        """Roll the dice, pressed on a page of the turn before or before a
        choice: the panels are drawn again and no die is thrown."""
        before = self.sent(self.priced(self.mine))
        set_stance(self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True)
        for moves_on in (None, lambda: self.post_next_turn("0")):
            if moves_on:
                before = self.sent(self.bench())
                self.assertEqual(moves_on().status_code, 200)
            ActionDue.objects.all().delete()
            with self.subTest(turn=moves_on is not None):
                self.assert_refused(
                    self.post_json(self.url("action_throw"), before),
                    words().refusals.workbench_moved_on,
                    ACTION_PANELS,
                )
                self.assertFalse(ActionDue.objects.exists())

    def test_an_accept_is_refused_once_a_stance_changed_the_table(self):
        shown = self.sent(self.chosen())
        self.take_a_stance(DEFENDING)
        response = self.post_json(self.url("action_accept"), shown)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], words().refusals.workbench_moved_on)
        self.assertFalse(self.expedition.events.filter(kind="action").exists())

    def test_a_player_rolls_and_accepts_nothing(self):
        self.switch_to(self.player)
        for name in ("action_change", "action_roll", "action_throw", "action_accept"):
            with self.subTest(name=name):
                self.assertEqual(
                    self.post_json(self.url(name), {"slot": ""}).status_code, 403
                )


class TheSavesInEveryAnswerTest(CombatPanelTestCase):
    """Whatever a press did, its answer carries the survival saves as they now
    are, the lines that lead to them, and who owes one that its page was not
    showing (#561)."""

    def setUp(self) -> None:
        super().setUp()
        self.at_kael = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)
        self.fatigue = self.kael.pools()[0]

    def dying(self, character: Character) -> None:
        """Bring somebody low enough to owe a save, with no press."""
        Character.objects.filter(pk=character.pk).update(
            fatigue_damage=character.pools()[0] * 2
        )

    def assert_newly_due(self, response: Any, ref: str, name: str) -> dict[str, Any]:
        """An answer that says somebody newly owes a save, and nobody else."""
        answer = response.json()
        self.assertEqual(response.status_code, 200, answer)
        self.assertIn(
            f'id="expedition-saves-rolls-{ref}"', answer["panels"][PANEL_SAVES]
        )
        said = words().roll
        self.assertEqual(answer["saves_due"], said.saves_newly_due.format(names=name))
        for place in WAITING_PLACES:
            self.assertIn(
                escape(said.saves_waiting_link.format(names=name)),
                answer["saves_waiting"][place],
            )
        self.assertIn(f'#expedition-saves-rolls-{ref}"', answer["saves_waiting"][ref])
        # A person's heading is drawn with their card, and names no save.
        headings = {
            encounter_title_name(encounter.pk)
            for encounter in self.expedition.encounters.all()
        }
        for name, card in answer.get("cards", {}).items():
            if name not in headings:
                self.assertIn(f'#expedition-saves-rolls-{ref}"', card)
        return answer

    def shown_on(self, markup: str) -> str:
        """Which saves a page or a panel shows, as its script sends it back."""
        return found(r'(?<=data-saves-shown=")[^"]+', markup)

    def undo_newest(self) -> Any:
        newest = self.expedition.events.order_by("-sequence").first()
        assert newest is not None
        return self.post_json(self.url("undo"), {"sequence": newest.sequence})

    def test_an_answer_says_when_it_was_read(self) -> None:
        """Before anything in it was, so an answer with a later one has all
        that this one's change did; a refusal and a rename say so too."""
        first = self.post_next_turn("0").json()
        refused = self.post_next_turn("0")
        self.assertEqual(refused.status_code, 409)
        renamed = self.post_json(
            self.url("update_field"),
            {"field": "name", "value": "Down", "was": self.expedition.name},
        ).json()
        seen = []
        with mock.patch.object(
            views,
            "dashboard_context",
            side_effect=lambda *asked: (
                seen.append(time.time_ns() // 1000) or dashboard_context(*asked)
            ),
        ):
            last = self.post_next_turn("1").json()
        read = [
            answer[views.READ_AT] for answer in (first, refused.json(), renamed, last)
        ]
        self.assertEqual(read, sorted(set(read)))
        self.assertLessEqual(read[-1], seen[0])

    def test_undo(self) -> None:
        self.dying(self.kael)
        services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=1
        )
        self.assertEqual(self.saves_shown(), {})
        self.assert_newly_due(self.undo_newest(), self.kael_ref, "Kael")

    def test_revive(self) -> None:
        with self.subTest(who="a member"):
            self.dying(self.kael)
            services.mark_member_dead(
                self.expedition.pk, self.game_master, self.kael.pk, "a fall"
            )
            self.assertEqual(self.saves_shown(), {})
            answer = self.assert_newly_due(
                self.post_json(
                    self.url("member_revive", self.kael.pk), self.in_its_turn()
                ),
                self.kael_ref,
                "Kael",
            )
            self.assertTrue(answer["cards"])
            services.set_member_pools(
                self.expedition.pk, self.game_master, self.kael.pk, fatigue=1
            )
        with self.subTest(who="a monster"):
            ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
                body_damage=self.wolf.body_maximum * 2, is_dead=True
            )
            self.assertEqual(self.saves_shown(), {})
            self.assert_newly_due(
                self.post_json(
                    self.url("fighter_revive"), self.in_its_turn(fighter=self.wolf_ref)
                ),
                self.wolf_ref,
                self.wolf.display_name,
            )

    def test_a_blow_resolved_on_the_workbench(self) -> None:
        """A bite that takes far more than all Kael has, in one."""
        stats = self.wolf.stats
        stats["attacks"][0]["damage"] = "10d6"
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(stats=stats)
        with mock.patch.object(Roller, "roll", autospec=True) as rolled:
            # Every die the most it can show: a hit, and all its damage.
            rolled.side_effect = lambda roller, specification, **asked: Named(
                (int(re.split(r"[d+-]", specification)[1]),)
            ).roll(specification, **asked)
            bench = self.choose(self.priced(self.at_kael), response=RESPONSE_NONE)
            response = self.post_json(
                self.url("action_accept"), form_fields(boxes_in_use(action_form(bench)))
            )
        self.assert_newly_due(response, self.kael_ref, "Kael")

    def test_a_figure_s_pools(self) -> None:
        person = self.a_person("guard")
        assert person.character is not None
        for figure, body in (
            (self.wolf, {"body": -self.wolf.body_maximum}),
            (person, {"fatigue": -person.character.pools()[0]}),
        ):
            with self.subTest(figure=figure.display_name):
                pools = self.url("figure_pools", figure.pk)
                answer = self.assert_newly_due(
                    self.post_json(pools, body),
                    figure_ref(figure.pk),
                    figure.display_name,
                )
                self.assertTrue(answer["cards"])
                healed = self.post_json(pools, {"body": 1, "fatigue": 1}).json()
                self.assertEqual(healed["saves_due"], "")
                self.assertNotIn("data-roll-set", healed["panels"][PANEL_SAVES])
                self.assertFalse("".join(healed["saves_waiting"].values()).strip())

    def test_adding_somebody_already_dying(self) -> None:
        tarn = create_character(self.player, name="Tarn")
        self.dying(tarn)
        answer = self.assert_newly_due(
            self.post_json(self.url("party_add"), {"character_id": tarn.pk}),
            member_ref(tarn.pk),
            "Tarn",
        )
        self.assertIn(
            f'data-expedition-saves-waiting="{member_ref(tarn.pk)}"',
            answer["panels"][PANEL_PARTY],
        )

    def test_a_sheet_saved_in_the_edit_panel(self) -> None:
        self.dying(self.kael)
        self.assert_newly_due(
            self.post_json(self.url("member_sheet_changed", self.kael.pk), {}),
            self.kael_ref,
            "Kael",
        )

    def test_who_is_new_is_whoever_the_page_was_not_showing(self) -> None:
        """Whatever made a save due: another tab threw the wolf's before this
        page's press, and it is said all the same; one the page has had is
        not said again, unless a wound makes it another save."""
        self.dying(self.kael)
        shown = self.shown_on(self.content())
        services.set_member_pools(
            self.expedition.pk, self.game_master, self.mira.pk, fatigue=1
        )
        turn = {"turn": "0", views.SAVES_SHOWN: shown}

        encounters.set_figure_pools(
            self.expedition.pk,
            self.game_master,
            self.wolf.pk,
            body=-self.wolf.body_maximum,
        )
        self.content()
        stale = self.post_json(self.url("next_turn"), {**turn, "turn": "7"})
        self.assertEqual(stale.status_code, 409)
        said = words().roll.saves_newly_due
        self.assertEqual(
            stale.json()["saves_due"], said.format(names=self.wolf.display_name)
        )
        shown = self.shown_on(stale.json()["panels"][PANEL_SAVES])
        for fatigue, new in ((-self.fatigue, ""), (-self.fatigue - 1, "Kael")):
            answer = self.post_json(
                self.url("member_pools", self.kael.pk),
                {"fatigue": fatigue, views.SAVES_SHOWN: shown},
            ).json()
            self.assertEqual(answer["saves_due"], said.format(names=new) if new else "")

    def test_a_person_in_the_party_too_has_their_one_save_named_on_both_cards(
        self,
    ) -> None:
        person = self.a_person("guard")
        assert person.character is not None
        services.add_member(self.expedition.pk, self.game_master, person.character.pk)
        self.dying(person.character)
        content = self.content()
        self.assertEqual(len(self.saves_shown()), 1)
        (row,) = self.saves_shown()
        for ref in (member_ref(person.character.pk), figure_ref(person.pk)):
            line = found(
                rf'<div data-expedition-saves-waiting="{ref}">.*?</div>', content
            )
            self.assertIn(f'href="#expedition-saves-rolls-{row}"', line)

    def test_no_two_things_on_the_page_share_a_focus_key_or_an_id(self) -> None:
        """The script finds what had the keyboard by its key, and takes the
        first that has it."""
        self.a_person("guard")
        self.choose(self.priced(self.at_kael), response=RESPONSE_NONE)
        self.dying(self.kael)
        for turn in ("0", None):
            if turn is not None:
                self.post_next_turn(turn)
                self.assertTrue(self.initiative_shown())
            else:
                self.roll_initiative_as_shown()
            content = self.content()
            self.assertIn("data-roll-set", content)
            for mark in (r'\bdata-focus-key="([^"]*)"', r'\sid="([^"]*)"'):
                with self.subTest(turn=turn, mark=mark):
                    held = Counter(re.findall(mark, content))
                    self.assertEqual(
                        {k for k, count in held.items() if count > 1}, set()
                    )


class TheFallenOnThePageTest(CombatPanelTestCase):
    """Who has fallen, the save they owe and the Game Master's word on a
    death, on the cards."""

    def setUp(self):
        super().setUp()
        self.at_kael = pair(self.expedition.pk, self.wolf_ref, self.kael_ref)

    def the_wolf_dying(self) -> None:
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            body_damage=self.wolf.body_maximum * 2
        )

    def figure_card(self, figure_id: int, content: str | None = None) -> str:
        """A figure's card in the monsters panel: from where it opens to the
        next figure's, the combat panel, or the end of what was drawn."""
        markup = content if content is not None else self.content()
        start = markup.index(f'data-figure-id="{figure_id}"')
        ends = [
            found_at
            for mark in ("data-figure-id=", 'data-expedition-panel="combat"')
            if (found_at := markup.find(mark, start + 1)) != -1
        ]
        return markup[start : min(ends, default=len(markup))]

    def monsters_card(self, content: str | None = None) -> str:
        """The wolf's card in the monsters panel."""
        return self.figure_card(self.wolf.pk, content)

    def kael_dying(self) -> None:
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.kael.pools()[0] * 2
        )

    def as_drawn(self, ref: str) -> dict[str, object]:
        """What a save's Accept sends from a page just drawn, its box as it
        was drawn."""
        return as_sent(self.saves_shown()[ref])

    def made(self):
        """Every die a made save: all ones."""
        rolled = mock.patch.object(Roller, "roll", autospec=True)
        patched = rolled.start()
        self.addCleanup(rolled.stop)
        patched.side_effect = lambda roller, specification, **asked: Named((1,)).roll(
            specification, **asked
        )

    def saves(self) -> int:
        return self.expedition.events.filter(kind="survival_save").count()

    def test_a_second_press_of_accept_as_first_drawn_makes_no_second_save(self):
        """Each save can kill with no way back. Accept pressed twice from a
        page as first drawn makes one: the second press is refused, and every
        panel it could touch is drawn again."""
        self.made()
        self.the_wolf_dying()
        accept = self.url("fighter_save")
        drawn = self.as_drawn(self.wolf_ref)
        self.assertEqual(self.post_json(accept, drawn).status_code, 200)
        answer = self.assert_refused(
            self.post_json(accept, drawn), words().roll.moved_on, TURN_PANELS
        )
        self.assertNotIn("data-roll-set", answer["panels"][PANEL_SAVES])
        # A page that says nothing of what it showed makes none either.
        for body in ({}, {"fighter": self.wolf_ref}, {"total": "3"}):
            with self.subTest(body=body):
                self.assert_refused(
                    self.post_json(accept, body), words().refusals.nothing_seen
                )
        self.assertEqual(self.saves(), 1)

    def test_next_turn_draws_every_save_owed_as_it_can_be_accepted(self):
        """A monster's, a person's and a member's: each accepted from the
        answer to Next turn as that answer drew it."""
        # The guard is generated on real dice, before every die is named.
        guard = self.a_person("guard")
        self.made()
        self.the_wolf_dying()
        self.kael_dying()
        character = Character.objects.get(pk=guard.character_id)
        Character.objects.filter(pk=character.pk).update(
            fatigue_damage=character.pools()[0] * 2
        )
        answer = self.post_next_turn("0").json()
        self.assertEqual(tuple(answer["panels"]), TURN_PANELS)
        forms = self.save_forms(answer["panels"][PANEL_SAVES])
        self.assertEqual(len(forms), 3)
        for body in forms:
            with self.subTest(body=body):
                self.assertEqual(
                    self.post_json(self.url("fighter_save"), body).status_code, 200
                )
        self.assertEqual(self.saves(), 3)

    def test_a_new_turn_asks_for_its_own_save(self):
        self.made()
        self.the_wolf_dying()
        accept = self.url("fighter_save")
        self.post_json(accept, self.as_drawn(self.wolf_ref))
        self.assertEqual(self.saves_shown(), {})
        self.post_next_turn("0")
        drawn = self.as_drawn(self.wolf_ref)
        self.post_next_turn("1")
        # The page drawn before that turn began is stale.
        self.assert_refused(
            self.post_json(accept, drawn), words().roll.moved_on, TURN_PANELS
        )
        self.assertEqual(
            self.post_json(accept, self.as_drawn(self.wolf_ref)).status_code, 200
        )
        self.assertEqual(self.saves(), 2)

    def test_a_failed_save_is_where_the_log_says_undo_is_stopped(self):
        said = words()
        self.the_wolf_dying()
        with mock.patch.object(Roller, "roll", autospec=True) as rolled:
            rolled.side_effect = lambda roller, specification, **asked: Named(
                (6,)
            ).roll(specification, **asked)
            answer = self.post_json(
                self.url("fighter_save"), self.as_drawn(self.wolf_ref)
            ).json()
        failed = self.expedition.events.get(kind="survival_save")
        log = answer["panels"][PANEL_LOG]
        self.assertNotIn('class="expedition-undo"', log)
        self.assertIn(
            escape(
                said.log.undo_cannot.format(
                    line=failed.message,
                    reason=stopped_by_the_dead(self.wolf.display_name, ON_THE_CARD),
                )
            ),
            found(r'<p[^>]*id="expedition-undo-stopped".*?</p>', log),
        )

    def test_a_made_save_is_offered_as_any_line_is(self):
        self.made()
        self.the_wolf_dying()
        answer = self.post_json(
            self.url("fighter_save"), self.as_drawn(self.wolf_ref)
        ).json()
        log = answer["panels"][PANEL_LOG]
        self.assertNotIn("expedition-undo-stopped", log)
        made = self.expedition.events.get(kind="survival_save")
        self.assertIn(escape(words().log.undo_would.format(line=made.message)), log)

    def test_a_monster_s_cause_of_death_is_held_to_the_length_a_record_holds(self):
        """The same limit and the same sentence as a member's, which is the
        character record's own: one constant, one statement of it."""
        too_long = "x" * (MAX_DEATH_CAUSE_LENGTH + 1)
        guard = self.a_person("guard")
        refusal = character_services.death_cause_refusal(too_long)
        self.assertTrue(refusal)
        for fighter in (self.wolf_ref, figure_ref(guard.pk), self.kael_ref):
            with self.subTest(fighter=fighter):
                self.assert_refused(
                    self.post_json(
                        self.url("fighter_mark_dead"),
                        self.in_its_turn(fighter=fighter, cause=too_long),
                    ),
                    refusal,
                )
        self.assertFalse(ExpeditionFigure.objects.get(pk=self.wolf.pk).is_dead)
        self.assertEqual(self.expedition.events.filter(kind="death").count(), 0)
        # At the limit it is taken, spaces around it not counted.
        at_the_limit = "y" * MAX_DEATH_CAUSE_LENGTH
        response = self.post_json(
            self.url("fighter_mark_dead"),
            self.in_its_turn(fighter=self.wolf_ref, cause=f"  {at_the_limit}  "),
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(at_the_limit, response.json()["said"])
        # The box on the card says the same limit.
        self.assertIn(
            f'maxlength="{MAX_DEATH_CAUSE_LENGTH}"',
            found(
                r'<form[^>]*/combat/mark-dead/".*?</form>',
                self.figure_card(guard.pk),
            ),
        )

    def save_forms(self, markup: str) -> list[dict]:
        """What each save's Accept sends, as drawn; Accept all's own form,
        which gathers them, holds nothing."""
        forms = re.findall(r'<form[^>]*/combat/save/".*?</form>', markup, re.S)
        return [fields for form in forms if (fields := form_fields(form))]

    def test_standing_nobody_is_said_to_owe_a_save_and_the_card_offers_mark_dead(self):
        content = self.content()
        self.assertNotIn("/combat/save/", content)
        card = self.monsters_card(content)
        self.assertNotIn("expedition-figure-fallen", card)
        dead = found(r'<form[^>]*/combat/mark-dead/".*?</form>', card)
        self.assertEqual(
            form_fields(dead), self.in_its_turn(fighter=self.wolf_ref, cause="")
        )
        self.assertIn("required", dead)
        self.assertNotIn("/combat/revive/", card)

    def test_one_deep_below_nothing_is_shown_its_save_over_the_page(self):
        """Once, over the three parts, and not on its cards, which say how it
        is; its death would be marked and said before Accept is pressed."""
        said = words()
        self.the_wolf_dying()
        with survival_save_showing(6, 6, 6):
            content = self.content()
        shown = found(
            r'<div class="expedition-zone" id="expedition-saves".*?'
            r'(?=<div class="expedition-grid">)',
            content,
        )
        self.assertEqual(self.save_forms(content), self.save_forms(shown))
        self.assertEqual(self.save_forms(shown), [self.as_drawn(self.wolf_ref)])
        self.assertIn(" data-roll-grave ", shown)
        name = self.wolf.display_name
        self.assertIn(escape(said.roll.save_failed.format(name=name)), shown)
        self.assertIn(
            f'<span class="expedition-member-state expedition-figure-fallen">{escape(said.combat_panel.unconscious)}</span>',
            self.monsters_card(content),
        )

    def test_the_save_answers_with_every_panel_it_may_touch_and_its_line(self):
        self.the_wolf_dying()
        with mock.patch.object(Roller, "roll", autospec=True) as rolled:
            rolled.side_effect = lambda roller, specification, **asked: Named(
                (1,)
            ).roll(specification, **asked)
            response = self.post_json(
                self.url("fighter_save"), self.as_drawn(self.wolf_ref)
            )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
        line = self.expedition.events.get(kind="survival_save")
        self.assertEqual(answer["said"], line.message)
        for under in line.lines:
            self.assertIn(escape(under), without_colour(answer["panels"][PANEL_LOG]))
        self.assertFalse(ExpeditionFigure.objects.get(pk=self.wolf.pk).is_dead)

    def test_a_save_failed_draws_the_dead_with_revive_and_no_way_to_pair_them(self):
        said = words()
        self.the_wolf_dying()
        with mock.patch.object(Roller, "roll", autospec=True) as rolled:
            rolled.side_effect = lambda roller, specification, **asked: Named(
                (6,)
            ).roll(specification, **asked)
            answer = self.post_json(
                self.url("fighter_save"), self.as_drawn(self.wolf_ref)
            ).json()
        self.assertTrue(ExpeditionFigure.objects.get(pk=self.wolf.pk).is_dead)
        card = self.card(self.wolf_ref, answer["panels"][PANEL_COMBAT])
        # Dead: no save owed, and the workbench does not offer them as an
        # actor, the turn's order saying why, while Kael can still be chosen.
        self.assertIn(escape(said.combat_panel.dead), card)
        bench = self.bench(answer["panels"][PANEL_COMBAT])
        self.assertNotIn(f'<option value="{self.wolf_ref}"', bench)
        self.assertIn(f'<option value="{self.kael_ref}"', bench)
        row = found(
            rf'<li data-initiative-ref="{self.wolf_ref}".*?</li>',
            answer["panels"][PANEL_COMBAT],
        )
        self.assertIn('data-turn-mark="cannot"', row)
        self.assertEqual(self.save_forms(answer["panels"][PANEL_SAVES]), [])
        monsters = self.monsters_card(answer["panels"]["monsters"])
        self.assertIn(escape(said.combat_panel.dead), monsters)
        revive = found(r'<form[^>]*/combat/revive/".*?</form>', monsters)
        self.assertEqual(form_fields(revive), self.in_its_turn(fighter=self.wolf_ref))
        self.assertIn(
            escape(said.party_panel.revive_confirm.format(name=self.wolf.display_name)),
            revive,
        )
        self.assertNotIn("/combat/mark-dead/", monsters)

    def test_mark_dead_and_revive_answer_with_their_lines(self):
        dead = self.post_json(
            self.url("fighter_mark_dead"),
            self.in_its_turn(fighter=self.wolf_ref, cause="the rockfall"),
        )
        self.assertEqual(dead.status_code, 200)
        self.assertEqual(tuple(dead.json()["panels"]), ACTION_PANELS)
        self.assertIn("the rockfall", dead.json()["said"])
        self.assertTrue(ExpeditionFigure.objects.get(pk=self.wolf.pk).is_dead)
        back = self.post_json(
            self.url("fighter_revive"), self.in_its_turn(fighter=self.wolf_ref)
        )
        self.assertEqual(back.status_code, 200)
        self.assertEqual(tuple(back.json()["panels"]), ACTION_PANELS)
        self.assertFalse(ExpeditionFigure.objects.get(pk=self.wolf.pk).is_dead)

    def test_a_person_s_card_offers_the_same_and_their_record_takes_it(self):
        guard = self.a_person("guard")
        ref = figure_ref(guard.pk)
        card = self.figure_card(guard.pk)
        dead = found(r'<form[^>]*/combat/mark-dead/".*?</form>', card)
        self.assertEqual(form_fields(dead)["fighter"], ref)
        response = self.post_json(
            self.url("fighter_mark_dead"),
            self.in_its_turn(fighter=ref, cause="an arrow"),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Character.objects.get(pk=guard.character_id).is_alive)

    def test_each_refusal_is_said_in_words(self):
        refusals = words().refusals
        name = self.wolf.display_name
        for url, body, refusal in (
            ("fighter_save", {}, refusals.nothing_seen),
            ("fighter_save", {"rolls": []}, refusals.no_saves_owed),
            ("fighter_mark_dead", {"fighter": self.wolf_ref}, refusals.cause_required),
            (
                "fighter_mark_dead",
                {"fighter": self.wolf_ref, "cause": "  "},
                refusals.cause_required,
            ),
            (
                "fighter_mark_dead",
                {"fighter": "nobody", "cause": "x"},
                refusals.unknown_fighter,
            ),
            (
                "fighter_revive",
                {"fighter": self.wolf_ref},
                refusals.not_dead.format(name=name),
            ),
            ("fighter_revive", {}, refusals.unknown_fighter),
        ):
            with self.subTest(url=url, body=body):
                response = self.post_json(self.url(url), self.in_its_turn(**body))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        for url in (
            "fighter_save",
            "fighter_mark_dead",
            "fighter_revive",
            "next_turn",
            "end_turn",
            "undo",
        ):
            bad = self.client.post(
                self.url(url), data="not json", content_type="application/json"
            )
            self.assertEqual(bad.status_code, 400)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.turn, 0)
        self.assertEqual(self.expedition.events.filter(kind="survival_save").count(), 0)

    def test_a_dead_fighter_chosen_all_the_same_is_refused_in_words(self):
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(is_dead=True)
        Pairing.objects.all().delete()
        bench = self.choose(self.bench(), actor=self.kael_ref)
        response = self.post_json(
            self.url("workbench_choose"), {**self.form(bench), "target": self.wolf_ref}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["error"],
            words().combat_panel.is_dead.format(name=self.wolf.display_name),
        )

    def test_an_ended_expedition_offers_none_of_it_and_a_player_is_refused(self):
        self.the_wolf_dying()
        services.end_expedition(self.expedition.pk, self.game_master)
        content = self.content()
        for gone in ("/combat/save/", "/combat/mark-dead/", "/combat/revive/"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, content)
        self.assertEqual(
            self.post_json(self.url("fighter_save"), {"fighter": self.wolf_ref}).json()[
                "error"
            ],
            words().refusals.ended,
        )
        self.switch_to(self.player)
        for url in ("fighter_save", "fighter_mark_dead", "fighter_revive"):
            self.assertEqual(
                self.post_json(self.url(url), {"fighter": self.wolf_ref}).status_code,
                403,
            )
