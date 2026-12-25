"""The combat panel on the page and its endpoints (tarmar-studio #427)."""

import re
from unittest import mock

from django.utils import timezone
from django.utils.html import escape
from tarmar_engine import hexes

from characters import services as character_services
from characters.constants import MAX_DEATH_CAUSE_LENGTH
from characters.models import Character
from characters.refusal_words import refusal_words
from common.rolling import Roller
from common.signed_numbers import signed
from common.test_helpers import create_character, main_of
from expeditions import combat, encounters, services
from expeditions import days as day_count
from expeditions.combat import figure_ref, member_ref, read_exchange
from expeditions.combat_views import (
    ACTION_PANELS,
    ARRANGED_PANELS,
    HAPPENED_PANELS,
    UNDO_PANELS,
)
from expeditions.models import (
    ARC_FRONT,
    ARC_REAR,
    ARCS,
    KIND_STANCE,
    KIND_TURN,
    MAX_RANGE_HEXES,
    ExpeditionEvent,
    ExpeditionFigure,
    Pairing,
    Seat,
)
from expeditions.panels import PANEL_MONSTERS, PANEL_PARTY, TURN_PANELS
from expeditions.seating import DEFENDING, DODGING, PRONE
from expeditions.undo import offer
from expeditions.views import (
    CARD_CHANGE_PANELS,
    DAYS_SEEN,
    DAYS_SEEN_TERRAIN,
    PANEL_COMBAT,
    PANEL_LOG,
    RESOLVED_ALL_OUTCOME,
)
from expeditions.wording import words
from parties.models import PartyMembership

from .helpers import set_facts, start_over, survival_save_showing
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

    def pair(self, attacker: str | None = None, target: str | None = None):
        return self.post_json(
            self.url("pair"),
            {
                "attacker": attacker or self.kael_ref,
                "target": target or self.wolf_ref,
            },
        )

    def card(self, ref: str, panel: str | None = None) -> str:
        """One fighter's card on the combat panel, by their reference."""
        return found(
            rf'<li class="expedition-fighter[^"]*" data-fighter="{ref}">.*?</li>',
            panel if panel is not None else self.panel(),
        )

    def row(self, pairing: Pairing, panel: str) -> str:
        return found(
            rf'<li class="expedition-exchange" data-pairing-id="{pairing.pk}".*?</li>\s*(?=<li class="expedition-exchange"|</ul>)',
            panel,
        )


class ThePanelTest(CombatPanelTestCase):
    def test_every_fighter_has_a_card_whose_name_is_a_button(self):
        panel = self.panel()
        for ref, name in (
            (self.kael_ref, "Kael"),
            (member_ref(self.mira.pk), "Mira"),
            (self.wolf_ref, self.wolf.display_name),
        ):
            with self.subTest(fighter=name):
                button = found(
                    rf'<button[^>]*data-expedition-pick="{ref}"[^>]*>', panel
                )
                self.assertIn(f'data-fighter-name="{escape(name)}"', button)
                self.assertIn('aria-pressed="false"', button)
                self.assertIn(
                    f'<li class="expedition-fighter" data-fighter="{ref}">', panel
                )
        said = words().combat_panel
        self.assertIn(escape(said.none), panel)
        self.assertIn(escape(said.turn.format(turn=0)), panel)
        self.assertIn(escape(said.no_dice_note), panel)
        self.assertIn(f'action="{self.url("pair")}"', panel)
        self.assertIn(f'action="{self.url("next_turn")}"', panel)

    def test_a_card_shows_the_fighter_as_the_engine_would_seat_them(self):
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=3)
        card = found(
            rf'<li class="expedition-fighter" data-fighter="{self.kael_ref}">.*?</li>',
            self.panel(),
        )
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
        # A button for each stance, each saying which and that a press takes it.
        for stance in (DEFENDING, DODGING, PRONE):
            with self.subTest(stance=stance):
                self.assertIn(f'name="stance" value="{stance}"', card)
        self.assertEqual(card.count('name="taken" value="1"'), 3)
        self.assertEqual(card.count(f'action="{self.url("stance")}"'), 3)

    def test_a_fighter_who_cannot_be_seated_is_a_name_and_no_button(self):
        unfinished = create_character(self.player, name="Half Made", fatigue_roll=None)
        PartyMembership.objects.create(party=self.party, character=unfinished)
        ref = member_ref(unfinished.pk)
        panel = self.panel()
        card = found(
            rf'<li class="expedition-fighter[^"]*" data-fighter="{ref}">.*?</li>', panel
        )
        self.assertNotIn("data-expedition-pick", card)
        self.assertNotIn("<form", card)
        self.assertIn(
            escape(words().refusals.not_seated.format(name="Half Made")), card
        )

    def test_one_out_of_the_fight_is_said_to_be_and_takes_no_stance(self):
        Character.objects.filter(pk=self.kael.pk).update(fatigue_damage=self.fatigue)
        card = found(
            rf'<li class="expedition-fighter" data-fighter="{self.kael_ref}">.*?</li>',
            self.panel(),
        )
        self.assertIn(escape(words().combat_panel.unconscious), card)
        self.assertNotIn(self.url("stance"), card)
        # They may still be set against, or pointed at: the row says how it is.
        self.assertIn("data-expedition-pick", card)

    def test_a_pairing_s_row_is_what_the_server_reads_for_it(self):
        pairing = self.kael_at_the_wolf(arc=ARC_REAR, modifier=2)
        exchange = read_exchange(pairing)
        row = self.row(pairing, self.panel())
        self.assertIn(f'data-attacker="{self.kael_ref}"', row)
        self.assertIn(f'data-target="{self.wolf_ref}"', row)
        line = found(r'<p class="expedition-exchange-line"[^>]*>.*?</p>', row)
        self.assertIn(f'data-face="{exchange.face}"', line)
        self.assertIn(f'data-target-number="{exchange.target_number}"', line)
        self.assertIn(f'data-bonus="{exchange.bonus}"', line)
        self.assertIn(escape(exchange.line), line)
        self.assertIn(
            escape(
                words().combat_panel.pair_title.format(
                    attacker="Kael", target=self.wolf.display_name
                )
            ),
            row,
        )
        # Its facts as stated, each box held to what a pairing may have.
        facts = found(
            rf'<form[^>]*action="{re.escape(self.url("pairing_facts", pairing.pk))}".*?</form>',
            row,
        )
        self.assertEqual(
            form_fields(facts),
            {
                "arc": ARC_REAR,
                "range": "",
                "modifier": "2",
                # What the form shows, sent back with whatever is changed.
                "seen": combat.facts_mark(self.fresh(pairing)),
            },
        )
        self.assertEqual(re.findall(r'<option value="([^"]*)"', facts), list(ARCS))
        self.assertIn(f'max="{MAX_RANGE_HEXES}"', facts)
        self.assertIn(f'max="{combat.MAX_SITUATIONAL}"', facts)
        self.assertIn(f'min="-{combat.MAX_SITUATIONAL}"', facts)
        self.assertIn(f'action="{self.url("unpair", pairing.pk)}"', row)
        # Every option of the engine's menu, each marked one way or the other.
        self.assertEqual(row.count("data-option="), len(exchange.options))
        self.assertIn('data-option-where="dashboard"', row)
        self.assertIn('data-option-where="table"', row)

    def test_a_row_with_no_number_says_why_and_carries_none(self):
        pairing = self.kael_at_the_wolf(range_hexes=6)
        # Down, Kael has no attack by any name.
        Seat.objects.filter(member=self.kael).update(table_state={PRONE: True})
        pairing = self.fresh(pairing)
        self.assertTrue(read_exchange(pairing).why_not)
        row = self.row(pairing, self.panel())
        self.assertNotIn("expedition-exchange-line", row)
        self.assertIn(escape(read_exchange(pairing).why_not), row)
        self.assertEqual(
            form_fields(found(r'<form[^>]*/facts/".*?</form>', row))["range"],
            "6",
        )

    def test_each_choice_of_arc_says_what_the_rules_add_from_there(self):
        self.kael_at_the_wolf(arc="side")
        row = self.panel()
        for arc, label in combat.arc_choices():
            chosen = " selected" if arc == "side" else ""
            with self.subTest(arc=arc):
                self.assertIn(
                    f'<option value="{arc}"{chosen}>{escape(label)}</option>', row
                )
                self.assertIn(signed(hexes.arc_to_hit_bonus(arc)), label)

    def test_the_row_breaks_the_bonus_out_under_its_line(self):
        pairing = self.kael_at_the_wolf(arc="side", modifier=2)
        exchange = read_exchange(pairing)
        row = self.row(pairing, self.panel())
        side = hexes.arc_to_hit_bonus("side")
        self.assertIn(
            f'data-position-bonus="{side}" data-priced-arc="side">'
            f"{escape(exchange.breakdown)}</p>",
            row,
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
        row = self.row(pairing, self.panel())
        self.assertNotIn("<select", row)
        self.assertIn(escape(exchange.arc_moot), row)
        # The form as drawn still carries the arc that was set, so the
        # range and the modifier can be changed without losing it.
        facts = found(r'<form[^>]*/facts/".*?</form>', row)
        self.assertEqual(form_fields(facts)["arc"], "side")
        sent = {**form_fields(facts), "modifier": "3"}
        self.assertEqual(
            self.post_json(self.url("pairing_facts", pairing.pk), sent).status_code,
            200,
        )
        pairing = self.fresh(pairing)
        self.assertEqual((pairing.arc, pairing.modifier), ("side", 3))

    def test_an_ended_expedition_shows_the_table_and_no_control(self):
        pairing = self.kael_at_the_wolf()
        services.end_expedition(self.expedition.pk, self.game_master)
        panel = self.panel()
        self.assertIn(escape(read_exchange(pairing).line), panel)
        self.assertIn(escape(words().combat_panel.ended), panel)
        # (The one button left is the panel's own "put this refusal away".)
        for gone in ("<form", "data-expedition-pick", 'type="submit"'):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, panel)

    def test_an_ended_expedition_offers_no_resolve_on_a_monster_s_row(self):
        pairing = self.pairing(self.seat(figure=self.wolf), self.seat(member=self.kael))
        live = self.panel()
        self.assertIn(self.url("resolve", pairing.pk), live)
        self.assertIn(self.url("resolve_all"), live)
        self.assertIn(self.url("end_combat"), live)
        services.end_expedition(self.expedition.pk, self.game_master)
        ended = self.panel()
        self.assertIn(escape(read_exchange(pairing).line), ended)
        for gone in ("<form", "/resolve/", "/resolve-all/", "/combat/end/"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, ended)

    def test_no_box_of_the_panel_is_refilled_by_the_browser(self):
        self.kael_at_the_wolf()
        panel = self.panel()
        boxes = re.findall(r'<input type="number"[^>]*>|<select[^>]*>', panel)
        # The arc, the range, the modifier, and the box for a die thrown at
        # the table; and the workbench's Select actor and Select target.
        self.assertEqual(len(boxes), 6)
        for box in boxes:
            with self.subTest(box=box):
                self.assertIn('autocomplete="off"', box)


class ArrangingEndpointsTest(CombatPanelTestCase):
    def test_a_pairing_answers_with_the_panel_alone_and_says_who_against_whom(self):
        kinds_before = self.kinds()
        response = self.pair()
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        pairing = Pairing.objects.get()
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        self.assertEqual(
            answer["said"],
            words().combat_panel.pair_title.format(
                attacker="Kael", target=self.wolf.display_name
            ),
        )
        self.assertIn(f'data-pairing-id="{pairing.pk}"', answer["panels"][PANEL_COMBAT])
        self.assertEqual(self.kinds(), kinds_before)

    def test_the_panel_in_an_answer_is_the_panel_the_page_draws(self):
        answer = self.pair().json()

        def lines(markup):
            return [line.strip() for line in markup.splitlines() if line.strip()]

        page = lines(self.client.get(self.url("dashboard")).content.decode())
        drawn = lines(answer["panels"][PANEL_COMBAT])
        self.assertTrue(drawn)
        self.assertTrue(all(line in page for line in drawn))

    def test_a_refusal_is_400_in_the_configured_words_and_pairs_no_one(self):
        self.pair()
        refusals = words().refusals
        for attacker, target, refusal in (
            (
                self.kael_ref,
                self.wolf_ref,
                refusals.paired_already.format(
                    attacker="Kael", target=self.wolf.display_name
                ),
            ),
            (self.kael_ref, self.kael_ref, refusals.paired_with_themself),
            (self.kael_ref, "figure-999999", refusals.unknown_fighter),
            ("nobody", self.wolf_ref, refusals.unknown_fighter),
        ):
            with self.subTest(target=target):
                response = self.pair(attacker, target)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        missing = self.post_json(self.url("pair"), {})
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.json()["error"], refusals.unknown_fighter)
        self.assertEqual(Pairing.objects.count(), 1)

    def test_the_facts_as_drawn_sent_back_change_nothing_and_new_ones_move_the_line(
        self,
    ):
        pairing = self.kael_at_the_wolf()
        before = read_exchange(pairing)
        facts = found(
            rf'<form[^>]*action="{re.escape(self.url("pairing_facts", pairing.pk))}".*?</form>',
            self.panel(),
        )
        same = self.post_json(self.url("pairing_facts", pairing.pk), form_fields(facts))
        self.assertEqual(same.status_code, 200)
        self.assertEqual(same.json()["said"], before.line)
        self.assertEqual(read_exchange(self.fresh(pairing)).bonus, before.bonus)

        response = self.post_json(
            self.url("pairing_facts", pairing.pk),
            {**form_fields(facts), "arc": ARC_REAR, "range": "", "modifier": "1"},
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        after = read_exchange(self.fresh(pairing))
        self.assertNotEqual(after.bonus, before.bonus)
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        self.assertEqual(answer["said"], after.line)
        self.assertIn(f'data-bonus="{after.bonus}"', answer["panels"][PANEL_COMBAT])

    def test_a_fact_a_pairing_may_not_have_is_refused_in_words(self):
        pairing = self.kael_at_the_wolf()
        refusals = words().refusals
        out_of_band = refusals.modifier_out_of_range.format(
            lowest=signed(-combat.MAX_SITUATIONAL),
            highest=signed(combat.MAX_SITUATIONAL),
        )
        seen = combat.facts_mark(pairing)
        long_run = "9" * 5000
        for body, refusal in (
            ({"arc": "above", "range": "", "modifier": "0"}, refusals.unknown_arc),
            ({"range": "", "modifier": "0"}, refusals.unknown_arc),
            (
                {"arc": ARC_FRONT, "range": "0", "modifier": "0"},
                refusals.range_out_of_range.format(maximum=MAX_RANGE_HEXES),
            ),
            (
                {"arc": ARC_FRONT, "range": long_run, "modifier": "0"},
                refusals.range_out_of_range.format(maximum=MAX_RANGE_HEXES),
            ),
            ({"arc": ARC_FRONT, "range": "", "modifier": "99"}, out_of_band),
            ({"arc": ARC_FRONT, "range": "", "modifier": long_run}, out_of_band),
        ):
            with self.subTest(body=body):
                response = self.post_json(
                    self.url("pairing_facts", pairing.pk), {**body, "seen": seen}
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        self.assertEqual(self.fresh(pairing).arc, ARC_FRONT)

    def test_facts_from_a_form_the_row_has_left_behind_are_refused(self):
        """The form sends all three whichever is changed. One drawn before
        another tab set the range would put the old range back."""
        pairing = self.kael_at_the_wolf()
        stale = form_fields(found(r'<form[^>]*/facts/".*?</form>', self.panel()))
        set_facts(
            self.expedition.pk,
            self.game_master,
            pairing.pk,
            arc=ARC_FRONT,
            range_hexes="4",
            modifier=0,
        )
        refusals = words().refusals
        for body, refusal in (
            ({**stale, "modifier": "2"}, refusals.facts_moved_on),
            ({**stale, "seen": ""}, refusals.facts_moved_on),
            ({**stale, "seen": 7}, refusals.facts_moved_on),
            ({**stale, "seen": True}, refusals.facts_moved_on),
            (
                {name: value for name, value in stale.items() if name != "seen"},
                refusals.nothing_seen,
            ),
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("pairing_facts", pairing.pk), body)
                answer = self.assert_refused(
                    response,
                    refusal,
                    None if refusal == refusals.nothing_seen else ARRANGED_PANELS,
                )
                if "panels" in answer:
                    # Drawn again, the form says the facts as they are.
                    self.assertIn(
                        f'name="seen" value="{combat.facts_mark(self.fresh(pairing))}"',
                        answer["panels"][PANEL_COMBAT],
                    )
        now = self.fresh(pairing)
        self.assertEqual((now.arc, now.range_hexes, now.modifier), (ARC_FRONT, 4, 0))
        # The form as it is drawn now is taken.
        fresh = form_fields(found(r'<form[^>]*/facts/".*?</form>', self.panel()))
        self.assertEqual(fresh["seen"], combat.facts_mark(now))
        self.assertEqual(
            self.post_json(
                self.url("pairing_facts", pairing.pk), {**fresh, "modifier": "2"}
            ).status_code,
            200,
        )
        now = self.fresh(pairing)
        self.assertEqual((now.range_hexes, now.modifier), (4, 2))

    def test_a_pairing_is_parted_and_one_that_is_not_here_is_a_404(self):
        pairing = self.kael_at_the_wolf()
        other = services.create_expedition(self.game_master, "Elsewhere", self.party)
        (theirs,) = self.stand(expedition=other)
        elsewhere = combat.pair(
            other.pk, self.game_master, self.kael_ref, figure_ref(theirs.pk)
        )
        for name in ("unpair", "pairing_facts"):
            for pairing_id in (elsewhere.pk, 999_999, 10**30):
                with self.subTest(address=name, pairing=pairing_id):
                    response = self.post_json(
                        self.url(name, pairing_id),
                        {"arc": ARC_REAR, "range": "", "modifier": "0"},
                    )
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(
                        response.json()["error"], words().refusals.not_found
                    )
        self.assertEqual(Pairing.objects.get(pk=elsewhere.pk).arc, ARC_FRONT)

        response = self.post_json(self.url("unpair", pairing.pk), {})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        self.assertEqual(answer["said"], "")
        self.assertFalse(Pairing.objects.filter(pk=pairing.pk).exists())
        self.assertNotIn("expedition-exchange-line", answer["panels"][PANEL_COMBAT])

    def test_a_body_that_is_not_json_is_refused(self):
        pairing = self.kael_at_the_wolf()
        for url in (
            self.url("pair"),
            self.url("pairing_facts", pairing.pk),
            self.url("stance"),
            self.url("make_ready"),
        ):
            with self.subTest(url=url):
                response = self.client.post(
                    url, "attacker=x", content_type="application/json"
                )
                self.assertEqual(response.status_code, 400)
        self.assertEqual(Pairing.objects.count(), 1)

    def test_an_ended_expedition_s_table_is_changed_no_more(self):
        pairing = self.kael_at_the_wolf()
        services.end_expedition(self.expedition.pk, self.game_master)
        for url, body in (
            (self.url("pair"), {"attacker": self.wolf_ref, "target": self.kael_ref}),
            (
                self.url("pairing_facts", pairing.pk),
                {"arc": ARC_REAR, "range": "", "modifier": "0"},
            ),
            (self.url("unpair", pairing.pk), {}),
            (
                self.url("stance"),
                {"fighter": self.kael_ref, "stance": DEFENDING, "taken": "1"},
            ),
            (self.url("next_turn"), {"turn": "0"}),
        ):
            with self.subTest(url=url):
                response = self.post_json(url, body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], words().refusals.ended)
        self.assertEqual(Pairing.objects.count(), 1)
        self.assertEqual(Seat.objects.exclude(table_state={}).count(), 0)


class StanceAndTurnEndpointsTest(CombatPanelTestCase):
    def stance(self, stance: str, taken: object = "1", fighter: str | None = None):
        return self.post_json(
            self.url("stance"),
            {"fighter": fighter or self.wolf_ref, "stance": stance, "taken": taken},
        )

    def test_a_stance_answers_with_the_panel_and_the_line_it_wrote(self):
        response = self.stance(DEFENDING)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        line = self.expedition.events.get(kind=KIND_STANCE)
        self.assertEqual(tuple(answer["panels"]), HAPPENED_PANELS)
        self.assertEqual(answer["said"], line.message)
        self.assertIn(escape(line.message), answer["panels"][PANEL_LOG])
        card = found(
            rf'<li class="expedition-fighter" data-fighter="{self.wolf_ref}">.*?</li>',
            answer["panels"][PANEL_COMBAT],
        )
        said = words().combat_panel
        self.assertIn(
            f'<span class="expedition-chip">{escape(said.defending)}</span>', card
        )
        # The form as now drawn lets the stance go: the same button, pressed
        # again, sends that.
        self.assertIn(escape(said.stop_defending_button), card)
        form = found(
            rf'<form[^>]*>\s*<input type="hidden" name="fighter"[^>]*><input type="hidden" name="stance" value="{DEFENDING}">.*?</form>',
            card,
        )
        self.assertEqual(form_fields(form)["taken"], "0")
        self.post_json(self.url("stance"), form_fields(form))
        self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, {})

    def test_taken_is_the_form_s_yes_or_no_or_a_plain_true_or_false(self):
        for takes, lets_go in (("1", "0"), (True, False)):
            with self.subTest(takes=takes):
                self.assertEqual(self.stance(PRONE, takes).status_code, 200)
                self.assertEqual(
                    Seat.objects.get(figure=self.wolf).table_state, {PRONE: True}
                )
                self.assertEqual(self.stance(PRONE, lets_go).status_code, 200)
                self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, {})

    def test_anything_else_is_refused_and_lets_no_stance_go(self):
        """Once read as "not taken": a missing field stood a figure up."""
        self.stance(PRONE)
        lines_before = self.expedition.events.count()
        for body in (
            {"fighter": self.wolf_ref, "stance": PRONE},
            *(
                {"fighter": self.wolf_ref, "stance": PRONE, "taken": taken}
                for taken in ("", None, 1, 0, "yes", "true", ["1"], {"1": 1})
            ),
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("stance"), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["error"], words().refusals.stance_taken_unknown
                )
        self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, {PRONE: True})
        self.assertEqual(self.expedition.events.count(), lines_before)

    def test_a_stance_asked_for_that_already_holds_is_said_so_and_logs_nothing(self):
        lines_before = self.expedition.events.count()
        response = self.stance(PRONE, "0")
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer["said"], words().combat_panel.stance_unchanged)
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        self.assertEqual(self.expedition.events.count(), lines_before)

    def test_a_stance_refused_is_said_in_words(self):
        refusals = words().refusals
        for body, refusal in (
            (
                {"fighter": self.wolf_ref, "stance": "flying", "taken": "1"},
                refusals.unknown_stance,
            ),
            (
                {"fighter": "nobody", "stance": DEFENDING, "taken": "1"},
                refusals.unknown_fighter,
            ),
            ({}, refusals.unknown_fighter),
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("stance"), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)

    def test_the_next_turn_answers_with_the_panel_and_the_line(self):
        self.stance(DEFENDING)
        response = self.post_json(self.url("next_turn"), {"turn": "0"})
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
        response = self.post_json(
            self.url("member_pools", self.kael.pk), {"fatigue": "1"}
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), CARD_CHANGE_PANELS)
        after = read_exchange(self.fresh(pairing))
        self.assertNotEqual(after.bonus, before.bonus)
        row = self.row(pairing, answer["panels"][PANEL_COMBAT])
        self.assertIn(f'data-bonus="{after.bonus}"', row)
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
            (self.url("figure_vary", self.wolf.pk), {}),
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
        self.at_kael = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, self.kael_ref
        )
        self.at_wolf = combat.pair(
            self.expedition.pk, self.game_master, self.kael_ref, self.wolf_ref
        )

    def test_a_monster_s_row_has_resolve_and_a_member_s_says_who_rolls(self):
        panel = self.panel()
        monsters = self.row(self.at_kael, panel)
        members = self.row(self.at_wolf, panel)
        said = words().combat_panel
        self.assertIn(f'action="{self.url("resolve", self.at_kael.pk)}"', monsters)
        self.assertNotIn(escape(said.member_note.format(name="Kael")), monsters)
        self.assertIn(escape(said.member_note.format(name="Kael")), members)
        # A member's row has Resolve too, the site's dice, beside the box
        # for dice thrown at the table: one form that names no option.
        theirs = re.findall(
            rf'<form[^>]*action="{self.url("resolve", self.at_wolf.pk)}".*?</form>',
            members,
            re.S,
        )
        self.assertEqual(sum('name="letter"' not in form for form in theirs), 1)
        self.assertIn(self.url("state_die", self.at_wolf.pk), members)
        self.assertNotIn(f'data-expedition-details="state-{self.at_wolf.pk}"', members)
        # Each option the dashboard resolves has its own button, sending the
        # engine's letter; the paired attack has Resolve instead.
        exchange = read_exchange(self.at_kael)
        offered = [option.letter for option in exchange.options if option.can_act]
        self.assertTrue(offered)
        for letter in offered:
            with self.subTest(letter=letter):
                self.assertIn(f'name="letter" value="{letter}"', monsters)
        self.assertEqual(monsters.count('name="letter"'), len(offered))
        self.assertIn(f'action="{self.url("resolve_all")}"', panel)
        self.assertIn(f'action="{self.url("end_combat")}"', panel)
        self.assertIn(escape(said.end_combat_confirm), panel)

    def test_resolving_answers_with_every_panel_a_blow_may_touch(self):
        response = self.post_json(self.url("resolve", self.at_kael.pk), {})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        line = self.expedition.events.filter(kind="action").get()
        self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
        self.assertEqual(answer["said"], line.message)
        self.assertTrue(line.lines)
        for under in line.lines:
            self.assertIn(escape(under), answer["panels"][PANEL_LOG])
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

    def test_an_option_is_resolved_by_its_letter(self):
        exchange = read_exchange(self.at_kael)
        (defend,) = [
            option.letter
            for option in exchange.options
            if option.can_act and option.letter == "k"
        ]
        response = self.post_json(
            self.url("resolve", self.at_kael.pk), {"letter": defend}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            Seat.objects.get(figure=self.wolf).table_state, {DEFENDING: True}
        )
        self.assertIn(
            escape(words().combat_panel.defending),
            response.json()["panels"][PANEL_COMBAT],
        )

    def test_a_refusal_is_said_in_the_configured_words(self):
        refusals = words().refusals
        names = {"attacker": self.wolf.display_name, "target": "Kael"}
        for url, body, refusal in (
            (
                self.url("resolve", self.at_wolf.pk),
                {"letter": "f"},
                refusals.not_on_the_menu.format(
                    attacker="Kael", target=self.wolf.display_name
                ),
            ),
            (
                self.url("resolve", self.at_kael.pk),
                {"letter": "f"},
                refusals.not_on_the_menu.format(**names),
            ),
            (
                self.url("resolve", self.at_kael.pk),
                {"letter": 7},
                refusals.unknown_option,
            ),
        ):
            with self.subTest(body=body):
                response = self.post_json(url, body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        self.assertEqual(self.expedition.events.filter(kind="action").count(), 0)

    def test_a_body_that_is_not_json_is_refused_and_nothing_is_rolled(self):
        response = self.client.post(
            self.url("resolve", self.at_kael.pk),
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.expedition.events.filter(kind="action").count(), 0)

    def test_a_member_s_blow_is_resolved_with_the_site_s_dice_when_asked(self):
        response = self.post_json(self.url("resolve", self.at_wolf.pk), {})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
        line = self.expedition.events.filter(kind="action").get()
        self.assertEqual(answer["said"], line.message)
        self.assertIn("Kael", line.message)
        self.assertTrue(line.payload["rolls"])
        self.assertFalse(any(roll["stated"] for roll in line.payload["rolls"]))

    def test_a_member_s_card_says_whose_dice_roll_and_a_press_changes_it(self):
        said = words().combat_panel
        card = self.card(self.kael_ref)
        form = found(r'<form[^>]*/combat/rolled-here/".*?</form>', card)
        self.assertEqual(
            form_fields(form), {"fighter": self.kael_ref, "rolled_here": "1"}
        )
        self.assertIn(escape(said.rolled_here_button), form)
        self.assertNotIn(escape(said.rolled_here_chip), card)
        self.assertNotIn("/combat/rolled-here/", self.card(self.wolf_ref))

        response = self.post_json(self.url("rolled_here"), form_fields(form))
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        self.assertEqual(answer["said"], said.rolled_here_said.format(name="Kael"))
        card = self.card(self.kael_ref, answer["panels"][PANEL_COMBAT])
        self.assertIn(
            f'<span class="expedition-chip expedition-chip-dice">{escape(said.rolled_here_chip)}</span>',
            card,
        )
        form = found(r'<form[^>]*/combat/rolled-here/".*?</form>', card)
        self.assertEqual(form_fields(form)["rolled_here"], "0")
        self.assertIn(escape(said.rolled_at_table_button), form)
        # Pressed twice from a page that showed it off: nothing to change.
        again = self.post_json(
            self.url("rolled_here"), {"fighter": self.kael_ref, "rolled_here": "1"}
        ).json()
        self.assertEqual(again["said"], said.rolled_unchanged.format(name="Kael"))
        back = self.post_json(self.url("rolled_here"), form_fields(form)).json()
        self.assertEqual(back["said"], said.rolled_at_table_said.format(name="Kael"))
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.rolled_here, [])

    def test_whose_dice_refused_is_said_in_words(self):
        refusals = words().refusals
        for body, refusal in (
            (
                {"fighter": self.wolf_ref, "rolled_here": "1"},
                refusals.rolled_here_members_only,
            ),
            ({"fighter": self.kael_ref}, refusals.rolled_here_unknown),
            (
                {"fighter": self.kael_ref, "rolled_here": "maybe"},
                refusals.rolled_here_unknown,
            ),
            ({"fighter": "nobody", "rolled_here": "1"}, refusals.unknown_fighter),
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("rolled_here"), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        bad = self.client.post(
            self.url("rolled_here"), data="not json", content_type="application/json"
        )
        self.assertEqual(bad.status_code, 400)
        self.expedition.refresh_from_db()
        self.assertEqual(self.expedition.rolled_here, [])

    def test_resolve_every_attack_takes_in_a_member_set_to_it(self):
        said = words().combat_panel
        combat.set_rolled_here(
            self.expedition.pk, self.game_master, self.kael_ref, True
        )
        answer = self.post_json(self.url("resolve_all"), {}).json()
        self.assertEqual(answer["said"], said.resolved_all.format(count=2))
        self.assertEqual(self.expedition.events.filter(kind="action").count(), 2)

    def test_resolve_all_shows_how_many_and_which_were_passed_over(self):
        said = words().combat_panel
        response = self.post_json(self.url("resolve_all"), {})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
        line = said.resolved_all.format(count=1)
        self.assertEqual(answer["said"], line)
        # Shown under the button as well as said: the answer names the
        # element, and the combat panel it draws has that element, hidden
        # until the page writes the line in.
        self.assertEqual(answer["outcomes"], {RESOLVED_ALL_OUTCOME: line})
        self.assertIn(
            f'data-expedition-outcome="{RESOLVED_ALL_OUTCOME}" hidden',
            answer["panels"][PANEL_COMBAT],
        )

        # One resolved and one passed over: both are said.
        (mate,) = self.stand()
        combat.pair(
            self.expedition.pk, self.game_master, figure_ref(mate.pk), self.kael_ref
        )
        Seat.objects.filter(figure=self.wolf).update(table_state={PRONE: True})
        answer = self.post_json(self.url("resolve_all"), {}).json()
        line = said.resolved_some.format(
            count=1,
            passed=said.passed_over.format(
                attacker=self.wolf.display_name,
                target="Kael",
                reason=words().refusals.no_attack_to_resolve.format(
                    attacker=self.wolf.display_name, target="Kael"
                ),
            ),
        )
        self.assertEqual(
            (answer["said"], answer["outcomes"]), (line, {RESOLVED_ALL_OUTCOME: line})
        )

    def test_resolve_all_that_resolves_nothing_is_refused_saying_why(self):
        """Spencer's preview, 2026-12-23: the only pairing was a party member
        against a Gray Wolf, and four presses answered with the same page and
        said nothing."""
        said = words().combat_panel
        Pairing.objects.filter(pk=self.at_kael.pk).delete()
        lines = self.expedition.events.count()
        response = self.post_json(self.url("resolve_all"), {})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], said.no_monster_set)
        self.assertEqual(self.expedition.events.count(), lines)

        # Every monster set against somebody passed over: each is named.
        combat.pair(self.expedition.pk, self.game_master, self.wolf_ref, self.kael_ref)
        Seat.objects.filter(figure=self.wolf).update(table_state={PRONE: True})
        response = self.post_json(self.url("resolve_all"), {})
        self.assertEqual(response.status_code, 400)
        reason = words().refusals.no_attack_to_resolve.format(
            attacker=self.wolf.display_name, target="Kael"
        )
        self.assertEqual(
            response.json()["error"],
            said.resolved_none.format(
                passed=said.passed_over.format(
                    attacker=self.wolf.display_name, target="Kael", reason=reason
                )
            ),
        )
        self.assertEqual(self.expedition.events.count(), lines)

    def test_ending_combat_with_no_fight_at_the_table_changes_and_logs_nothing(self):
        Seat.objects.all().delete()
        lines_before = self.expedition.events.count()
        response = self.post_json(self.url("end_combat"), {})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer["said"], words().combat_panel.no_combat_to_end)
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        self.assertEqual(self.expedition.events.count(), lines_before)

    def test_ending_combat_answers_with_the_table_cleared(self):
        response = self.post_json(self.url("end_combat"), {})
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
        self.assertEqual(answer["said"], words().log.combat_ended.format(turn=0))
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
        # here a stance taken, a line Undo does not take back.
        answer = self.post_json(
            self.url("stance"),
            {"fighter": member_ref(self.kael.pk), "stance": DEFENDING, "taken": "1"},
        ).json()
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

    def test_the_undo_form_names_the_line_offered_and_not_the_newest(self):
        """The newest line is often one Undo does not take back (a member
        added, a turn begun). The form's hidden number is the offered
        line's: sent the newest line's instead, nothing is undone."""
        offered = day_count.step_days(
            self.expedition.pk, self.game_master, 1, **self.shown()
        )
        newest = combat.set_stance(
            self.expedition.pk,
            self.game_master,
            member_ref(self.kael.pk),
            DEFENDING,
            True,
        )
        assert newest is not None
        self.assertGreater(newest.sequence, offered.sequence)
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
        self.expedition.events.update(undoable=False)
        self.assertNotIn(self.url("undo"), self.log())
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
        form = found(r'<form[^>]*/combat/next-turn/".*?</form>', self.panel())
        self.assertEqual(form_fields(form), {"turn": "0"})
        self.assertEqual(
            self.post_json(self.url("next_turn"), form_fields(form)).status_code, 200
        )
        refusal = words().refusals.turn_moved_on.format(turn=1)
        for body, why in (
            (form_fields(form), refusal),
            ({"turn": ""}, refusal),
            ({"turn": "soon"}, refusal),
            ({"turn": "9" * 5000}, refusal),
            # No turn named at all: said as that, not as a turn moved on.
            ({}, words().refusals.nothing_seen),
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("next_turn"), body)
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

    def test_stopped_by_a_seal_the_log_says_why(self):
        self.expedition.events.update(undoable=False)
        services.set_member_pools(
            self.expedition.pk, self.game_master, self.kael.pk, fatigue=3
        )
        services.mark_member_dead(
            self.expedition.pk, self.game_master, self.kael.pk, "a fall"
        )
        log = self.log()
        self.assertNotIn(self.url("undo"), log)
        said = words()
        self.assertIn(
            escape(said.log.undo_cannot.format(reason=said.refusals.undo_sealed)), log
        )

    def test_an_ended_expedition_offers_no_undo(self):
        day_count.step_days(self.expedition.pk, self.game_master, 1, **self.shown())
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertNotIn(self.url("undo"), self.log())


class StatedDiceEndpointsTest(CombatPanelTestCase):
    """Dice thrown at the table: the row's box, the answers, the lock."""

    def setUp(self):
        super().setUp()
        self.mine = combat.pair(
            self.expedition.pk, self.game_master, self.kael_ref, self.wolf_ref
        )
        self.theirs = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, self.kael_ref
        )
        never = mock.patch.object(
            Roller,
            "roll",
            side_effect=AssertionError("the site's roller was asked for a stated die"),
        )
        never.start()
        self.addCleanup(never.stop)

    def state(self, total: object, pairing: Pairing | None = None):
        """Send a total as the row's own box would: with how many dice the
        row holds and which roll it asks for, which is what a page just
        drawn shows."""
        row = Pairing.objects.get(pk=(pairing or self.mine).pk)
        return self.post_json(
            self.url("state_die", row.pk),
            {
                "total": total,
                "held": str(len(row.stated)),
                "asked": read_exchange(row).asked_mark,
            },
        )

    def a_hit(self) -> int:
        face = read_exchange(self.fresh(self.mine)).face
        assert face is not None and face < 20
        return face

    def box(self, row: str) -> str:
        return found(r'<form[^>]*/state/".*?</form>', row)

    def test_a_member_s_row_has_the_box_and_a_monster_s_keeps_it_folded(self):
        panel = self.panel()
        said = words().combat_panel
        members = self.row(self.mine, panel)
        box = self.box(members)
        owed = read_exchange(self.mine).owed
        assert owed is not None
        self.assertIn(
            escape(
                said.state_label.format(
                    dice="1d20", purpose="attack", minimum=1, maximum=20
                )
            ),
            box,
        )
        self.assertIn('name="total" min="1" max="20" required', box)
        self.assertIn('data-owed-dice="1d20" data-owed-purpose="attack"', box)
        self.assertEqual(
            escape(said.state_adds.format(modifier=signed(owed.modifier))) in box,
            bool(owed.modifier),
        )
        self.assertNotIn(f'data-expedition-details="state-{self.mine.pk}"', members)
        self.assertNotIn(self.url("start_over", self.mine.pk), members)
        # A monster's dice are the server's: stating his own is there, and
        # folded away under its own summary, beside Resolve.
        monsters = self.row(self.theirs, panel)
        folded = found(
            rf'<details class="expedition-control" data-expedition-details="state-{self.theirs.pk}">.*?</details>',
            monsters,
        )
        self.assertIn(escape(said.state_summary), folded)
        self.assertIn(self.url("state_die", self.theirs.pk), folded)
        self.assertIn(f'action="{self.url("resolve", self.theirs.pk)}"', monsters)

    def test_a_die_taken_with_another_owed_answers_with_the_row_asking_for_it(self):
        face = self.a_hit()
        lines_before = self.expedition.events.count()
        response = self.state(str(face))
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        said = words().combat_panel
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        self.assertEqual(
            answer["said"], said.owed_said.format(dice="2d6", purpose="damage")
        )
        self.assertEqual(self.expedition.events.count(), lines_before)
        row = self.row(self.mine, answer["panels"][PANEL_COMBAT])
        self.assertIn(escape(said.stated_so_far.format(totals=str(face))), row)
        self.assertIn('data-owed-dice="2d6" data-owed-purpose="damage"', row)
        self.assertIn('name="total" min="2" max="12" required', row)
        self.assertIn(f'action="{self.url("start_over", self.mine.pk)}"', row)
        # The numbers the die was thrown against are locked, and said to be.
        self.assertIn(escape(said.facts_locked_note), row)
        facts = found(r'<form[^>]*/facts/".*?</form>', row)
        self.assertEqual(facts.count(" disabled"), 4)
        locked = self.post_json(
            self.url("pairing_facts", self.mine.pk),
            {**form_fields(facts), "arc": "rear", "range": "", "modifier": "0"},
        )
        self.assertEqual(locked.status_code, 400)
        self.assertEqual(locked.json()["error"], words().refusals.facts_locked)

    def test_the_last_die_answers_as_any_action_resolved_does(self):
        self.state(self.a_hit())
        response = self.state(9)
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(tuple(answer["panels"]), ACTION_PANELS)
        line = self.expedition.events.filter(kind="action").get()
        self.assertEqual(answer["said"], line.message)
        self.assertTrue(line.message.endswith(words().log.action_stated))
        log = answer["panels"][PANEL_LOG]
        self.assertIn(escape(words().log.stated_faces.format(total=9)), log)
        # The row is as it began: no dice held, the facts free again.
        row = self.row(self.mine, answer["panels"][PANEL_COMBAT])
        self.assertNotIn(self.url("start_over", self.mine.pk), row)
        self.assertNotIn(" disabled", found(r'<form[^>]*/facts/".*?</form>', row))

    def test_a_monster_s_row_with_dice_held_offers_no_resolve(self):
        hit = read_exchange(self.theirs).face
        assert hit is not None and hit < 20
        self.state(hit, self.theirs)
        row = self.row(self.theirs, self.panel())
        # No Resolve: every form left that posts there names an option.
        resolve_forms = re.findall(
            rf'<form[^>]*action="{self.url("resolve", self.theirs.pk)}".*?</form>',
            row,
            re.S,
        )
        for form in resolve_forms:
            self.assertIn('name="letter"', form)
        # Its disclosure is open on what is held.
        self.assertIn(f'data-expedition-details="state-{self.theirs.pk}" open', row)
        refused = self.post_json(self.url("resolve", self.theirs.pk), {})
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json()["error"], words().refusals.dice_held)

    def test_a_total_refused_is_said_in_words_and_holds_nothing(self):
        refusals = words().refusals
        range_words = refusal_words().skill_checks.stated_total_range.format(
            dice="1d20", minimum=1, maximum=20
        )
        for total, refusal in (
            ("", refusals.stated_not_a_number),
            (None, refusals.stated_not_a_number),
            ("seventeen", refusals.stated_not_a_number),
            (1.5, refusals.stated_not_a_number),
            (True, refusals.stated_not_a_number),
            ("0", range_words),
            (21, range_words),
            # Below nothing and past any die: still told the range.
            ("-3", range_words),
            (-3, range_words),
            (str(10**30), range_words),
            (10**30, range_words),
            # A run of digits longer than Python will read as a number.
            ("9" * 5000, range_words),
            ("-" + "9" * 5000, range_words),
        ):
            with self.subTest(total=total):
                response = self.state(total)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        missing = self.post_json(self.url("state_die", self.mine.pk), {"held": "0"})
        self.assertEqual(missing.json()["error"], refusals.stated_not_a_number)
        self.assertEqual(Pairing.objects.get(pk=self.mine.pk).stated, [])

    def test_a_total_from_a_page_the_row_has_left_behind_is_refused(self):
        """The box as drawn says how many dice it shows as held. A second
        tab's box, drawn before the d20 was stated, sends 0."""
        stale = form_fields(self.box(self.row(self.mine, self.panel())))
        self.assertEqual(stale, {"held": "0", "asked": "1d20,attack", "total": ""})
        face = self.a_hit()
        self.state(face)
        now = form_fields(self.box(self.row(self.mine, self.panel())))
        self.assertEqual(now, {"held": "1", "asked": "2d6,damage", "total": ""})
        refusals = words().refusals
        for body, refusal in (
            ({**stale, "total": "3"}, refusals.stated_out_of_step),
            ({**now, "total": "3", "held": ""}, refusals.stated_out_of_step),
            ({**now, "total": "3", "held": "one"}, refusals.stated_out_of_step),
            ({**now, "total": "3", "held": "9" * 5000}, refusals.stated_out_of_step),
            # As many held as the row holds, and another roll asked for.
            (
                {**now, "total": "3", "asked": "1d20,attack"},
                refusals.stated_out_of_step,
            ),
            ({**now, "total": "3", "asked": ""}, refusals.stated_out_of_step),
            ({**now, "total": "3", "asked": 2}, refusals.stated_out_of_step),
            # Not said at all.
            ({"total": "3", "asked": now["asked"]}, refusals.nothing_seen),
            ({"total": "3", "held": "1"}, refusals.nothing_seen),
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("state_die", self.mine.pk), body)
                answer = self.assert_refused(
                    response,
                    refusal,
                    None if refusal == refusals.nothing_seen else ACTION_PANELS,
                )
                if "panels" in answer:
                    # Drawn again, the box asks for the roll the row now owes.
                    self.assertEqual(
                        form_fields(
                            self.box(
                                self.row(self.mine, answer["panels"][PANEL_COMBAT])
                            )
                        ),
                        now,
                    )
        self.assertEqual(Pairing.objects.get(pk=self.mine.pk).stated, [face])
        self.assertEqual(self.expedition.events.filter(kind="action").count(), 0)

    def test_a_row_that_prices_nothing_still_shows_the_dice_held_and_start_over(self):
        """Held, then the target goes down: the dice were gone from the row,
        the facts refused with "start over", and there was no button."""
        face = self.a_hit()
        self.state(face)
        ExpeditionFigure.objects.filter(pk=self.wolf.pk).update(
            body_damage=self.wolf.body_maximum
        )
        row = self.row(self.mine, self.panel())
        said = words().combat_panel
        self.assertNotIn("expedition-exchange-line", row)
        self.assertIn(escape(said.stated_so_far.format(totals=str(face))), row)
        start_over = found(r'<form[^>]*/start-over/".*?</form>', row)
        self.assertIn('class="expedition-control-form"', start_over)
        self.assertNotIn(self.url("state_die", self.mine.pk), row)
        self.assertEqual(form_fields(start_over), {"stated": str(face)})
        self.assertEqual(
            self.post_json(
                self.url("start_over", self.mine.pk), form_fields(start_over)
            ).status_code,
            200,
        )
        self.assertNotIn("/start-over/", self.row(self.mine, self.panel()))

    def test_a_body_that_is_not_json_states_nothing(self):
        response = self.client.post(
            self.url("state_die", self.mine.pk),
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Pairing.objects.get(pk=self.mine.pk).stated, [])

    def test_starting_over_lets_the_dice_go_and_says_so(self):
        said = words().combat_panel
        face = self.a_hit()
        self.state(face)
        response = self.post_json(
            self.url("start_over", self.mine.pk), {"stated": str(face)}
        )
        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer["said"], said.started_over)
        self.assertEqual(tuple(answer["panels"]), ARRANGED_PANELS)
        self.assertEqual(Pairing.objects.get(pk=self.mine.pk).stated, [])
        self.assertIn(
            'data-owed-purpose="attack"',
            self.row(self.mine, answer["panels"][PANEL_COMBAT]),
        )
        # Pressed again, from any page: nothing is held, and that is said.
        for body in ({"stated": str(face)}, {"stated": ""}, {}):
            again = self.post_json(self.url("start_over", self.mine.pk), body).json()
            self.assertEqual(again["said"], said.nothing_held)

    def test_starting_over_from_a_page_the_dice_have_left_behind_is_refused(self):
        """A page that showed one die held lets go of that die, and not of
        the dice stated since in another tab."""
        face = self.a_hit()
        self.state(face)
        stale = form_fields(
            found(
                r'<form[^>]*/start-over/".*?</form>', self.row(self.mine, self.panel())
            )
        )
        self.assertEqual(stale, {"stated": str(face)})
        start_over(self.expedition.pk, self.game_master, self.mine.pk)
        other = face + 1 if face < 19 else face - 1
        self.state(other)
        refusals = words().refusals
        for body, refusal in (
            (stale, refusals.start_over_moved_on),
            ({"stated": ""}, refusals.start_over_moved_on),
            ({"stated": other}, refusals.start_over_moved_on),
            ({"stated": True}, refusals.start_over_moved_on),
            ({}, refusals.nothing_seen),
        ):
            with self.subTest(body=body):
                response = self.post_json(self.url("start_over", self.mine.pk), body)
                answer = self.assert_refused(
                    response,
                    refusal,
                    None if refusal == refusals.nothing_seen else ARRANGED_PANELS,
                )
                if "panels" in answer:
                    # Drawn again, Start over names the dice now held.
                    self.assertIn(
                        f'name="stated" value="{other}"',
                        answer["panels"][PANEL_COMBAT],
                    )
        self.assertEqual(Pairing.objects.get(pk=self.mine.pk).stated, [other])
        bad = self.client.post(
            self.url("start_over", self.mine.pk),
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(Pairing.objects.get(pk=self.mine.pk).stated, [other])

    def test_dice_held_that_no_longer_fit_leave_only_start_over(self):
        self.state(self.a_hit())
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        row = self.row(self.mine, self.panel())
        said = words().combat_panel
        self.assertIn(
            escape(said.stated_stale.format(reason=said.stated_stale_changed)), row
        )
        self.assertNotIn(self.url("state_die", self.mine.pk), row)
        self.assertIn(self.url("start_over", self.mine.pk), row)

    def test_an_ended_expedition_takes_no_dice(self):
        services.end_expedition(self.expedition.pk, self.game_master)
        self.assertNotIn("/state/", self.panel())
        response = self.state(15)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], words().refusals.ended)

    def test_a_player_states_nothing(self):
        self.switch_to(self.player)
        self.assertEqual(self.state(15).status_code, 403)
        self.assertEqual(
            self.post_json(self.url("start_over", self.mine.pk), {}).status_code, 403
        )


class TheFallenOnThePageTest(CombatPanelTestCase):
    """Who has fallen, the save they owe and the Game Master's word on a
    death, on the cards and the rows."""

    def setUp(self):
        super().setUp()
        self.at_kael = combat.pair(
            self.expedition.pk, self.game_master, self.wolf_ref, self.kael_ref
        )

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

    def as_drawn(self, ref: str, **shown: object) -> dict[str, object]:
        """What a save's button sends, as the page was first drawn: nobody
        saved yet, and no turn begun; or as the test says it shows."""
        return {"fighter": ref, "turn": "0", "saves": "0", **shown}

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

    def test_a_second_press_of_a_save_s_button_as_first_drawn_rolls_nothing(self):
        """The button is drawn in three places, and each roll can kill with
        no way back. Pressed twice as first drawn (twice on one card, or
        once on each of two), one save is rolled: the second press is
        refused and every panel it could touch is drawn again, showing the
        save it had not seen. From there a further save is the Game
        Master's to call."""
        self.made()
        self.the_wolf_dying()
        refusal = words().refusals.save_moved_on.format(name=self.wolf.display_name)
        first = self.post_json(self.url("fighter_save"), self.as_drawn(self.wolf_ref))
        self.assertEqual(first.status_code, 200)
        # Each place the button is drawn now says one save was seen.
        for where, markup in (
            ("monsters panel", self.monsters_card(first.json()["panels"]["monsters"])),
            (
                "combat card",
                self.card(self.wolf_ref, first.json()["panels"][PANEL_COMBAT]),
            ),
            ("row", self.row(self.at_kael, first.json()["panels"][PANEL_COMBAT])),
        ):
            with self.subTest(where=where):
                self.assertEqual(
                    self.save_forms(markup),
                    [{"fighter": self.wolf_ref, "turn": "0", "saves": "1"}],
                )
        again = self.post_json(self.url("fighter_save"), self.as_drawn(self.wolf_ref))
        answer = self.assert_refused(again, refusal, ACTION_PANELS)
        self.assertEqual(self.saves(), 1)
        self.assertIn('name="saves" value="1"', answer["panels"][PANEL_COMBAT])
        self.assertIn('name="saves" value="1"', answer["panels"]["monsters"])
        for shown in (
            {"saves": "2"},
            {"saves": True},
            {"saves": 1.0},
            {"saves": "one"},
            {"saves": "9" * 5000},
            {"saves": "1", "turn": "1"},
            {"saves": "1", "turn": ""},
        ):
            with self.subTest(shown=shown):
                self.assert_refused(
                    self.post_json(
                        self.url("fighter_save"), self.as_drawn(self.wolf_ref, **shown)
                    ),
                    refusal,
                    ACTION_PANELS,
                )
        # A page that says nothing of what it showed rolls nothing either.
        for body in (
            {"fighter": self.wolf_ref},
            {"fighter": self.wolf_ref, "turn": "0"},
            {"fighter": self.wolf_ref, "saves": "1"},
        ):
            with self.subTest(body=body):
                self.assert_refused(
                    self.post_json(self.url("fighter_save"), body),
                    words().refusals.nothing_seen,
                )
        self.assertEqual(self.saves(), 1)
        # From the page as it now is, the Game Master calls another.
        further = self.post_json(
            self.url("fighter_save"), self.as_drawn(self.wolf_ref, saves="1")
        )
        self.assertEqual(further.status_code, 200)
        self.assertEqual(self.saves(), 2)

    def test_next_turn_draws_every_save_button_again_saying_the_new_turn(self):
        """A save's button says the turn its page shows, and it is drawn in
        four places over three panels. Next turn moves the turn, so its
        answer draws all three again: a button left saying the turn before
        had its next press refused as coming from a stale page."""
        # The guard is generated on real dice, before every die is named.
        guard = self.a_person("guard")
        self.made()
        self.the_wolf_dying()
        self.kael_dying()
        character = Character.objects.get(pk=guard.character_id)
        Character.objects.filter(pk=character.pk).update(
            fatigue_damage=character.pools()[0] * 2
        )
        answer = self.post_json(self.url("next_turn"), {"turn": "0"}).json()
        self.assertEqual(tuple(answer["panels"]), TURN_PANELS)
        party_button = found(
            rf'<form[^>]*{re.escape(self.url("member_survival_save", self.kael.pk))}".*?</form>',
            answer["panels"][PANEL_PARTY],
        )
        # The party panel's own button, on the member's row.
        self.assertEqual(form_fields(party_button), {"turn": "1", "saves": "0"})
        # Each other place, for a monster, a person and a member.
        monsters, table = (
            answer["panels"][PANEL_MONSTERS],
            answer["panels"][PANEL_COMBAT],
        )
        drawn = {
            "the wolf's card": self.monsters_card(monsters),
            "the guard's card": self.figure_card(guard.pk, monsters),
            "the wolf at the table": self.card(self.wolf_ref, table),
            "the guard at the table": self.card(figure_ref(guard.pk), table),
            "Kael at the table": self.card(self.kael_ref, table),
            "the row": self.row(self.at_kael, table),
        }
        for where, markup in drawn.items():
            with self.subTest(where=where):
                forms = self.save_forms(markup)
                self.assertTrue(forms)
                self.assertEqual({form["turn"] for form in forms}, {"1"})
        # Pressed as the answer drew them, from each panel, each is rolled.
        with survival_save_showing(1, 1, 1):
            presses = (
                (
                    self.url("member_survival_save", self.kael.pk),
                    form_fields(party_button),
                ),
                (
                    self.url("fighter_save"),
                    self.save_forms(drawn["the wolf's card"])[0],
                ),
                (
                    self.url("fighter_save"),
                    self.save_forms(drawn["the guard at the table"])[0],
                ),
            )
            for url, body in presses:
                with self.subTest(url=url, body=body):
                    self.assertEqual(self.post_json(url, body).status_code, 200)
        self.assertEqual(self.saves(), 3)

    def test_a_new_turn_asks_for_its_own_save_and_counts_from_none(self):
        self.made()
        self.the_wolf_dying()
        self.post_json(self.url("fighter_save"), self.as_drawn(self.wolf_ref))
        self.post_json(self.url("next_turn"), {"turn": "0"})
        # The page drawn before the turn began is stale.
        self.assert_refused(
            self.post_json(
                self.url("fighter_save"), self.as_drawn(self.wolf_ref, saves="1")
            ),
            words().refusals.save_moved_on.format(name=self.wolf.display_name),
            ACTION_PANELS,
        )
        # The page of the new turn shows no save in it yet.
        self.assertEqual(
            self.save_forms(self.card(self.wolf_ref, self.panel())),
            [{"fighter": self.wolf_ref, "turn": "1", "saves": "0"}],
        )
        self.assertEqual(
            self.post_json(
                self.url("fighter_save"), self.as_drawn(self.wolf_ref, turn="1")
            ).status_code,
            200,
        )
        self.assertEqual(self.saves(), 2)

    def test_a_member_s_saves_are_one_count_whichever_button_rolled_them(self):
        """The party panel's own button and the combat table's count the
        same saves: a press of either as first drawn, after the other, is a
        second save nobody asked for."""
        Character.objects.filter(pk=self.kael.pk).update(
            fatigue_damage=self.kael.pools()[0] * 2
        )
        refusal = words().refusals.save_moved_on.format(name="Kael")
        with survival_save_showing(1, 1, 1):
            party = self.post_json(
                self.url("member_survival_save", self.kael.pk),
                {"turn": "0", "saves": "0"},
            )
            self.assertEqual(party.status_code, 200)
            self.assert_refused(
                self.post_json(self.url("fighter_save"), self.as_drawn(self.kael_ref)),
                refusal,
                ACTION_PANELS,
            )
            table = self.post_json(
                self.url("fighter_save"), self.as_drawn(self.kael_ref, saves="1")
            )
            self.assertEqual(table.status_code, 200)
            self.assert_refused(
                self.post_json(
                    self.url("member_survival_save", self.kael.pk),
                    {"turn": "0", "saves": "1"},
                ),
                refusal,
                ACTION_PANELS,
            )
        self.assertEqual(self.saves(), 2)
        # A person's are counted by their character, apart from anyone's.
        self.assertEqual(
            self.save_forms(self.card(self.kael_ref, self.panel())),
            [{"fighter": self.kael_ref, "turn": "0", "saves": "2"}],
        )

    def test_a_failed_save_is_marked_in_the_log_and_undo_says_it_stands(self):
        """Failed, the save is the newest line and cannot be taken back.
        The log marks it, and Undo's offer says so, naming the older line
        it would take in its place: without that the older line read as
        the last thing that happened."""
        said = words().log
        ExpeditionEvent.objects.filter(expedition=self.expedition).update(
            undone_at=timezone.now()
        )
        older = encounters.set_figure_pools(
            self.expedition.pk,
            self.game_master,
            self.wolf.pk,
            body=-self.wolf.body_maximum,
        )
        with mock.patch.object(Roller, "roll", autospec=True) as rolled:
            rolled.side_effect = lambda roller, specification, **asked: Named(
                (6,)
            ).roll(specification, **asked)
            answer = self.post_json(
                self.url("fighter_save"), self.as_drawn(self.wolf_ref)
            ).json()
        failed = self.expedition.events.get(kind="survival_save")
        self.assertTrue(failed.is_final)
        log = answer["panels"][PANEL_LOG]
        entry = found(
            rf'<li class="expedition-log-entry[^"]*"[^>]*data-event-sequence="{failed.sequence}".*?</li>',
            log,
        )
        self.assertIn('class="expedition-log-entry expedition-log-final"', entry)
        self.assertIn(
            f'<span class="expedition-log-final-mark">({escape(said.final_mark)})</span>',
            entry,
        )
        # No other line is marked: the pools set can still be undone.
        self.assertEqual(log.count("expedition-log-final-mark"), 1)
        offered = found(r'<span[^>]*id="expedition-undo-would".*?</span>', log)
        self.assertIn(
            escape(
                said.undo_last_stands_instead.format(
                    last=failed.message, line=older.message
                )
            ),
            offered,
        )
        self.assertNotIn(escape(said.undo_would.format(line=older.message)), offered)
        # The form still names the older line, which is the one it takes.
        form = found(r'<form[^>]*class="expedition-undo".*?</form>', log)
        self.assertEqual(form_fields(form), {"sequence": str(older.sequence)})
        # With nothing older to take, it says only that the last line stands.
        undone = self.post_json(self.url("undo"), form_fields(form)).json()
        log = undone["panels"][PANEL_LOG]
        self.assertNotIn('class="expedition-undo"', log)
        self.assertIn(
            f'<p class="expedition-saves-note" id="expedition-undo-last-stands">{escape(said.undo_last_stands.format(last=failed.message))}</p>',
            log,
        )

    def test_a_made_save_and_any_line_undo_would_take_are_not_marked(self):
        self.made()
        self.the_wolf_dying()
        answer = self.post_json(
            self.url("fighter_save"), self.as_drawn(self.wolf_ref)
        ).json()
        log = answer["panels"][PANEL_LOG]
        self.assertNotIn("expedition-log-final", log)
        self.assertNotIn("expedition-undo-last-stands", log)
        made = self.expedition.events.get(kind="survival_save")
        self.assertFalse(made.is_final)
        self.assertIn(escape(words().log.undo_would.format(line=made.message)), log)
        # Undone, it is marked as undone and not as final.
        log = self.post_json(self.url("undo"), {"sequence": made.sequence}).json()[
            "panels"
        ][PANEL_LOG]
        self.assertNotIn("expedition-log-final", log)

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
                        {"fighter": fighter, "cause": too_long},
                    ),
                    refusal,
                )
        self.assertFalse(ExpeditionFigure.objects.get(pk=self.wolf.pk).is_dead)
        self.assertEqual(self.expedition.events.filter(kind="death").count(), 0)
        # At the limit it is taken, spaces around it not counted.
        at_the_limit = "y" * MAX_DEATH_CAUSE_LENGTH
        response = self.post_json(
            self.url("fighter_mark_dead"),
            {"fighter": self.wolf_ref, "cause": f"  {at_the_limit}  "},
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
        return [
            form_fields(form)
            for form in re.findall(r'<form[^>]*/combat/save/".*?</form>', markup, re.S)
        ]

    def test_standing_nobody_is_said_to_owe_a_save_and_the_card_offers_mark_dead(self):
        content = self.content()
        self.assertNotIn("/combat/save/", content)
        card = self.monsters_card(content)
        self.assertNotIn("expedition-figure-fallen", card)
        dead = found(r'<form[^>]*/combat/mark-dead/".*?</form>', card)
        self.assertEqual(form_fields(dead), {"fighter": self.wolf_ref, "cause": ""})
        self.assertIn("required", dead)
        self.assertNotIn("/combat/revive/", card)

    def test_one_deep_below_nothing_is_offered_its_save_on_each_card_and_its_row(self):
        said = words()
        self.the_wolf_dying()
        content = self.content()
        owed = escape(said.combat_panel.save_due.format(name=self.wolf.display_name))
        # In the monsters panel, on its combat card and on its row: said,
        # and offered, each button with a name of its own.
        places = {
            "monsters panel": self.monsters_card(content),
            "combat card": self.card(self.wolf_ref, self.panel(content)),
            "row": self.row(self.at_kael, self.panel(content)),
        }
        keys = []
        for where, markup in places.items():
            with self.subTest(where=where):
                self.assertIn(owed, markup)
                # The button says who, and the turn and the saves its page
                # shows: one press of a seen page is one save.
                self.assertEqual(
                    self.save_forms(markup),
                    [{"fighter": self.wolf_ref, "turn": "0", "saves": "0"}],
                )
                self.assertIn(escape(said.party_panel.survival_save_button), markup)
                keys += re.findall(r'data-focus-key="(save-[^"]+)"', markup)
        self.assertEqual(len(keys), 3)
        self.assertEqual(len(set(keys)), 3)
        self.assertIn(
            f'<span class="expedition-member-state expedition-figure-fallen">{escape(said.combat_panel.unconscious)}</span>',
            places["monsters panel"],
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
            self.assertIn(escape(under), answer["panels"][PANEL_LOG])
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
        # Dead: a name, not a button to choose, and no save owed.
        self.assertNotIn("data-expedition-pick", card)
        self.assertIn(escape(said.combat_panel.dead), card)
        self.assertNotIn("/combat/save/", answer["panels"][PANEL_COMBAT])
        monsters = self.monsters_card(answer["panels"]["monsters"])
        self.assertIn(escape(said.combat_panel.dead), monsters)
        revive = found(r'<form[^>]*/combat/revive/".*?</form>', monsters)
        self.assertEqual(form_fields(revive), {"fighter": self.wolf_ref})
        self.assertIn(
            escape(said.party_panel.revive_confirm.format(name=self.wolf.display_name)),
            revive,
        )
        self.assertNotIn("/combat/mark-dead/", monsters)
        # The living wolf's neighbour, Kael, can still be chosen.
        self.assertIn(
            "data-expedition-pick",
            self.card(self.kael_ref, answer["panels"][PANEL_COMBAT]),
        )

    def test_mark_dead_and_revive_answer_with_their_lines(self):
        dead = self.post_json(
            self.url("fighter_mark_dead"),
            {"fighter": self.wolf_ref, "cause": "the rockfall"},
        )
        self.assertEqual(dead.status_code, 200)
        self.assertEqual(tuple(dead.json()["panels"]), ACTION_PANELS)
        self.assertIn("the rockfall", dead.json()["said"])
        self.assertTrue(ExpeditionFigure.objects.get(pk=self.wolf.pk).is_dead)
        back = self.post_json(self.url("fighter_revive"), {"fighter": self.wolf_ref})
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
            self.url("fighter_mark_dead"), {"fighter": ref, "cause": "an arrow"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Character.objects.get(pk=guard.character_id).is_alive)

    def test_each_refusal_is_said_in_words(self):
        refusals = words().refusals
        name = self.wolf.display_name
        for url, body, refusal in (
            (
                "fighter_save",
                self.as_drawn(self.wolf_ref),
                refusals.no_save_due.format(name=name),
            ),
            ("fighter_save", self.as_drawn("nobody"), refusals.unknown_fighter),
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
                response = self.post_json(self.url(url), body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], refusal)
        # A member who owes none: the record's own refusal, said as it is.
        response = self.post_json(
            self.url("fighter_save"), self.as_drawn(self.kael_ref)
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()["error"])
        for url in (
            "fighter_save",
            "fighter_mark_dead",
            "fighter_revive",
            "next_turn",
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
        response = self.pair(self.kael_ref, self.wolf_ref)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json()["error"],
            words().refusals.paired_dead.format(name=self.wolf.display_name),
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
