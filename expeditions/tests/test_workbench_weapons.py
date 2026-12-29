"""Weapons on the combat workbench (tarmar-studio #524).

A fighter starts with the weapon the sheet has in hand
(``Character.weapon_in_hand_index``), and changes it as the rules allow, by
the engine's own options: READY WEAPON (sling the one in hand, ready
another) when disengaged, CHANGE WEAPON (drop it, ready another) when
engaged, PICK UP WEAPON, SHEATHE WEAPON. Each is the actor's own action,
offered with a fighter the target too and read off the pair's table; Undo
takes it back. A fighter with no weapon at all says so.

A weapon used mounted only is taken up on foot by none of them while there
is another, as on the hex board (``battle.mounted_only``, issue #535): what
the option's line names is what resolving it puts in hand.
"""

from types import SimpleNamespace

from tarmar_engine import actions, combat_math, hexes
from tarmar_engine.policy import best_weapon

from battle.services import _catalog_weapon
from characters.equipment import get_item_name
from characters.models import Character
from characters.skills import points_for_level
from characters.weapon_skill import WEAPON_PARRY_SKILL
from expeditions import combat, damage_set, encounters, undo, workbench
from expeditions.dice import HeldDice
from expeditions.models import KIND_ACTION, Pairing, Seat
from expeditions.resolve import PAYLOAD_AIMED, PAYLOAD_LETTER, PAYLOAD_PAIRING
from expeditions.seating import (
    DEFENDING,
    DODGING,
    PRONE,
    SPARE_WEAPONS,
    WEAPON,
    seat_ref,
    seated,
    weapon_held,
    weapon_kept,
)
from expeditions.table import ENGINE_PAYLOAD
from expeditions.wording import words

from .helpers import pair, with_fixed_wording
from .test_resolve import Named
from .test_workbench import WorkbenchPanelTestCase
from .test_workbench_resolve import ResolveTestCase

#: The engine's letters for the weapon handling the tests take
#: (``tarmar_engine.actions``): READY WEAPON, CHANGE WEAPON, SHEATHE WEAPON,
#: DEFEND, DODGE and PICK UP WEAPON.
READY, CHANGE, SHEATHE, DEFEND, DODGE, PICK_UP = "e", "m", "w", "k", "c", "q"
#: Kael's two weapons, the broadsword first and so in hand by default.
SWORD, MACE = "broadsword", "mace"
#: A weapon too long to strike or parry with hand to hand.
HALBERD = "halberd"
TWO_WEAPONS = [
    {"item_id": SWORD, "quantity": 1},
    {"item_id": MACE, "quantity": 1},
]


class WeaponsTestCase(ResolveTestCase):
    def setUp(self):
        super().setUp()
        Character.objects.filter(pk=self.kael.pk).update(equipment=TWO_WEAPONS)
        self.kael.refresh_from_db()

    def kael_in_hand(self) -> str:
        """The catalog id of what Kael's box has in his hand."""
        box = self.read().actor_box
        assert box is not None and box.card.figure is not None
        return box.card.figure.weapon.item_id

    def facing_the_wolf(self, **facts: str) -> workbench.WorkbenchReading:
        """Kael chosen against the wolf, then the pair's facts given."""
        self.choose(actor=self.kael_ref)
        read = self.choose(actor=self.kael_ref, target=self.wolf_ref)
        if facts:
            read = self.choose(actor=self.kael_ref, target=self.wolf_ref, **facts)
        return read

    def offered(self, read: workbench.WorkbenchReading) -> dict[str, str]:
        """The options the page lists, by letter, each its name."""
        return {option.letter: option.name for option in read.shown_options}

    def take(self, letter: str, **facts: str):
        """Choose Kael's option facing the wolf and press Resolve."""
        self.choose(actor=self.kael_ref, target=self.wolf_ref, letter=letter, **facts)
        return workbench.resolve_chosen(
            self.expedition.pk, self.game_master, self.read().mark, 0, ""
        )

    def kael_seat(self) -> Seat:
        return Seat.objects.get(member=self.kael)


class TheDefaultInHandTest(WeaponsTestCase):
    def test_a_fighter_starts_with_the_sheet_s_weapon_in_hand(self):
        self.choose(actor=self.kael_ref)
        self.assertEqual(self.kael_in_hand(), SWORD)

    def test_the_default_is_read_through_the_sheet_s_one_answer(self):
        """The weapon the sheet has in hand, read by
        ``Character.weapon_in_hand_index`` (which #525's default will
        change), is the one the workbench seats: here the mace, readied on
        the sheet though listed second."""
        equipment = [dict(item) for item in TWO_WEAPONS]
        equipment[1]["equipped"] = True
        Character.objects.filter(pk=self.kael.pk).update(equipment=equipment)
        self.kael.refresh_from_db()
        index = self.kael.weapon_in_hand_index
        assert index is not None
        self.choose(actor=self.kael_ref)
        self.assertEqual(self.kael_in_hand(), equipment[index]["item_id"])
        self.assertEqual(self.kael_in_hand(), MACE)


class SwitchingFacingATargetTest(WeaponsTestCase):
    def test_in_melee_he_may_drop_and_draw_or_sheathe_not_sling_and_draw(self):
        """Engaged with the target, the rules give CHANGE WEAPON ("drop
        current, ready new") and SHEATHE WEAPON; READY WEAPON is for a
        figure disengaged. Each name has the weapon in it."""
        offered = self.offered(self.facing_the_wolf())
        self.assertIn(CHANGE, offered)
        self.assertIn(SHEATHE, offered)
        self.assertNotIn(READY, offered)
        self.assertIn(get_item_name(MACE), offered[CHANGE])
        self.assertIn(get_item_name(SWORD), offered[SHEATHE])

    def test_from_a_range_he_may_sling_and_draw(self):
        offered = self.offered(self.facing_the_wolf(range="3"))
        self.assertIn(READY, offered)
        self.assertNotIn(CHANGE, offered)
        self.assertIn(get_item_name(MACE), offered[READY])

    def test_a_change_is_his_action_written_on_the_pair_and_moves_on(self):
        """The change is resolved on the pair's table, the menu it was read
        from: the mace in hand, the broadsword dropped at his feet. It is his
        action for the turn, aimed at nobody: the workbench moves on (#520),
        the wolf's Defend is left as it was, and there is no damage to set."""
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        wolf_state = Seat.objects.get(figure=self.wolf).table_state
        self.facing_the_wolf()
        event = self.take(CHANGE)
        self.assertEqual(event.kind, KIND_ACTION)
        self.assertEqual(event.payload[PAYLOAD_LETTER], CHANGE)
        self.assertIsNotNone(event.payload[PAYLOAD_PAIRING])
        self.assertIs(event.payload[PAYLOAD_AIMED], False)
        self.assertFalse(damage_set.aimed(event))
        seat = self.kael_seat()
        self.assertEqual(seated(seat, 1).weapon.item_id, MACE)
        self.assertEqual([kept["item_id"] for kept in seat.ground_weapons], [SWORD])
        self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, wolf_state)
        read = self.read()
        self.assertNotEqual(read.actor, self.kael_ref)
        self.assertTrue(workbench._has_acted(self.expedition, self.kael_ref))
        # Shown as his own action: no blow's heading, no losses, no setting.
        last = read.last_blow
        assert last is not None
        self.assertEqual(
            last.heading, words().workbench.last_own_heading.format(actor="Kael")
        )
        self.assertEqual((last.losses, last.setting), ((), None))

    def test_undo_takes_the_change_back(self):
        self.facing_the_wolf()
        event = self.take(CHANGE)
        undo.undo(self.expedition.pk, self.game_master, event.sequence)
        # The seats and the pairing the change made are gone with it: his
        # broadsword back in hand, nothing on the ground.
        self.assertFalse(Seat.objects.filter(member=self.kael).exists())
        self.assertFalse(Pairing.objects.exists())
        read = self.read()
        self.assertEqual((read.actor, read.target), (self.kael_ref, self.wolf_ref))
        self.assertEqual(self.kael_in_hand(), SWORD)

    def test_undo_puts_seats_already_at_the_table_back_as_they_were(self):
        """The wolf has bitten at Kael already, so both are seated before the
        change, and the wolf is defending. Undo leaves the seats and puts
        each back as it was: his broadsword in hand, nothing on the ground,
        the wolf still defending. Of the pairings, the wolf's at Kael from
        the bite stays with its facts as they were, and Kael's at the wolf,
        which the change made, goes with it."""
        self.chosen()
        self.resolve_now(Named((self.hit() - 1,)))
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, DEFENDING, True
        )
        kael_before = self.kael_seat()
        wolf_state = Seat.objects.get(figure=self.wolf).table_state
        self.assertIs(wolf_state.get(DEFENDING), True)
        pairings_before = self.pairings()
        self.assertEqual(
            [(attacker, target) for _pk, attacker, target, *_facts in pairings_before],
            [(self.wolf_ref, self.kael_ref)],
        )
        self.facing_the_wolf()
        event = self.take(CHANGE)
        self.assertEqual(seated(self.kael_seat(), 1).weapon.item_id, MACE)
        self.assertIn(
            (self.kael_ref, self.wolf_ref),
            [(attacker, target) for _pk, attacker, target, *_facts in self.pairings()],
        )
        undo.undo(self.expedition.pk, self.game_master, event.sequence)
        seat = self.kael_seat()
        self.assertEqual(seat.pk, kael_before.pk)
        self.assertEqual(seated(seat, 1).weapon.item_id, SWORD)
        self.assertEqual(seat.ground_weapons, [])
        self.assertEqual(seat.table_state, kael_before.table_state)
        self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, wolf_state)
        self.assertEqual(self.pairings(), pairings_before)

    def pairings(self) -> list[tuple]:
        """Each pairing at the table: its key, attacker and target, and the
        facts the Game Master states of it (arc, range, modifier)."""
        return [
            (
                pairing.pk,
                seat_ref(pairing.attacker),
                seat_ref(pairing.target),
                pairing.arc,
                pairing.range_hexes,
                pairing.modifier,
            )
            for pairing in Pairing.objects.select_related(
                "attacker", "target"
            ).order_by("pk")
        ]

    def test_the_next_blow_is_struck_with_the_weapon_drawn(self):
        self.facing_the_wolf(range="3")
        self.take(READY, range="3")
        self.next_turn()
        read = self.facing_the_wolf(range="")
        exchange = read.exchange
        assert exchange is not None
        self.assertEqual(self.kael_in_hand(), MACE)
        self.assertIn(get_item_name(MACE), exchange.line)
        # The broadsword is slung, still carried, and may be drawn again.
        self.assertIn(get_item_name(SWORD), self.offered(read)[CHANGE])

    def test_with_the_hand_empty_a_change_drops_nothing(self):
        """Sheathed, his hand is empty: CHANGE WEAPON draws, and costs
        nothing in hand."""
        self.facing_the_wolf()
        self.take(SHEATHE)
        self.next_turn()
        read = self.facing_the_wolf()
        self.assertEqual(self.kael_in_hand(), "")
        change = next(
            option for option in read.shown_options if option.letter == CHANGE
        )
        self.assertEqual(change.cost, "")


#: A weapon for use mounted only, the one an unmounted fighter takes instead,
#: and what is in hand before: every canon the studio loads has them
#: (``battle/tests/test_mounted_only_weapon.py``).
LANCE, SABER, DAGGER, LONGBOW = "cavalry_lance", "saber", "dagger", "longbow"


class MountedOnlyWeaponTest(WeaponsTestCase):
    """What a rearming option's line names is what resolving it takes up,
    with a weapon for use mounted only in reach (issue #535)."""

    #: Each rearming option, with the weapon in hand and the pair's facts the
    #: rules offer it at, and whether it takes from the ground.
    REARMING = (
        (READY, LONGBOW, {"range": "3"}, False),
        (CHANGE, DAGGER, {"range": ""}, False),
        (PICK_UP, DAGGER, {"range": ""}, True),
    )

    def arm(self, in_hand: str, within_reach: tuple[str, ...], *, lying: bool) -> Seat:
        """Seat Kael with a weapon in hand, and the others slung or lying at
        his feet."""
        others = [weapon_kept(_catalog_weapon(item_id)) for item_id in within_reach]
        seat, _made = Seat.objects.update_or_create(
            expedition=self.expedition,
            member=self.kael,
            defaults={
                "table_state": {
                    WEAPON: weapon_kept(_catalog_weapon(in_hand)),
                    SPARE_WEAPONS: [] if lying else others,
                },
                "ground_weapons": others if lying else [],
            },
        )
        return seat

    def left_in_reach(self, seat: Seat, *, lying: bool) -> list[str]:
        """The ids of the weapons still slung, or still at his feet."""
        kept = seat.ground_weapons if lying else seat.table_state[SPARE_WEAPONS]
        return [weapon["item_id"] for weapon in kept]

    def assert_takes_what_its_line_names(
        self, within_reach: tuple[str, ...], taken: str
    ) -> None:
        """Each rearming option, facing the wolf: its line, what the engine
        said as it was resolved and the weapon then in hand are one."""
        for letter, in_hand, facts, lying in self.REARMING:
            with self.subTest(letter=letter):
                self.arm(in_hand, within_reach, lying=lying)
                line = self.offered(self.facing_the_wolf(**facts))[letter]
                self.assertIn(get_item_name(taken), line)
                event = self.take(letter, **facts)
                seat = self.kael_seat()
                # Undone before anything is asserted, so that no option's
                # failure is the next one's too.
                undo.undo(self.expedition.pk, self.game_master, event.sequence)
                self.assertTrue(
                    any(get_item_name(taken) in told for told in event.lines),
                    event.lines,
                )
                self.assertEqual(seated(seat, 1).weapon.item_id, taken)
                left = self.left_in_reach(seat, lying=lying)
                for item_id in within_reach:
                    self.assertEqual(item_id in left, item_id != taken, left)

    def test_on_foot_he_takes_up_the_other_weapon_the_line_names(self):
        kael = seated(self.arm(DAGGER, (LANCE, SABER), lying=False), 1)
        # The engine left to itself would take the lance.
        best = best_weapon(kael, kael.spare_weapons)
        assert best is not None
        self.assertEqual(best.item_id, LANCE)
        self.assert_takes_what_its_line_names((LANCE, SABER), SABER)

    def test_with_nothing_else_the_game_master_may_have_him_take_it_up(self):
        """The workbench is the Game Master's alone, and the option's line
        says which weapon it is: resolving it is his word for it."""
        self.assert_takes_what_its_line_names((LANCE,), LANCE)

    def test_alone_he_takes_up_what_the_line_names(self):
        """With Nobody the target: his own action, on a table of his own."""
        for letter, in_hand, _facts, lying in self.REARMING:
            if letter == CHANGE:
                # Only for a figure engaged, which one alone is not.
                continue
            for within_reach, taken in (((LANCE, SABER), SABER), ((LANCE,), LANCE)):
                with self.subTest(letter=letter, within_reach=within_reach):
                    self.arm(in_hand, within_reach, lying=lying)
                    self.choose(actor=self.kael_ref)
                    alone = {"actor": self.kael_ref, "target": workbench.NOBODY}
                    line = self.offered(self.choose(**alone))[letter]
                    self.assertIn(get_item_name(taken), line)
                    self.choose(**alone, letter=letter)
                    event = workbench.resolve_chosen(
                        self.expedition.pk, self.game_master, self.read().mark, 0, ""
                    )
                    seat = self.kael_seat()
                    undo.undo(self.expedition.pk, self.game_master, event.sequence)
                    self.assertEqual(seated(seat, 1).weapon.item_id, taken)

    def test_played_on_scratch_figures_it_takes_up_the_same(self):
        pairing = pair(self.expedition.pk, self.kael_ref, self.wolf_ref)
        for letter, in_hand, facts, lying in self.REARMING:
            for within_reach, taken in (((LANCE, SABER), SABER), ((LANCE,), LANCE)):
                with self.subTest(letter=letter, within_reach=within_reach):
                    pairing.attacker = self.arm(in_hand, within_reach, lying=lying)
                    pairing.range_hexes = int(facts["range"] or 0) or None
                    played = combat.play_held(pairing, letter, HeldDice([]))
                    told = [event[ENGINE_PAYLOAD] for event in played.told]
                    self.assertIn(
                        get_item_name(taken),
                        [payload.get("weapon") for payload in told if payload],
                    )


class AStanceFacingATargetTest(WeaponsTestCase):
    """Defend and Dodge taken as his own action facing the wolf: the stance
    is his, written on his seat when Resolve is pressed, and the wolf's own
    stance is left as it was. The rules offer Defend in melee and Dodge
    from a range."""

    def takes_stance(
        self, letter: str, stance: str, wolf_stance: str, **facts: str
    ) -> None:
        combat.set_stance(
            self.expedition.pk, self.game_master, self.wolf_ref, wolf_stance, True
        )
        wolf_state = Seat.objects.get(figure=self.wolf).table_state
        self.facing_the_wolf(**facts)
        event = self.take(letter, **facts)
        self.assertIs(event.payload[PAYLOAD_AIMED], False)
        self.assertIs(self.kael_seat().table_state.get(stance), True)
        self.assertEqual(Seat.objects.get(figure=self.wolf).table_state, wolf_state)

    def test_defend(self):
        self.takes_stance(DEFEND, DEFENDING, DODGING)

    def test_dodge(self):
        self.takes_stance(DODGE, DODGING, DEFENDING, range="3")


class CharacterCarriesNoWeaponTest(WeaponsTestCase):
    """``Character.carries_no_weapon``: no weapon at all on the record."""

    def carries_none(self, equipment: list[dict]) -> bool:
        return Character(equipment=equipment).carries_no_weapon

    def test_nothing_or_no_weapon_is_none(self):
        self.assertTrue(self.carries_none([]))
        self.assertTrue(
            self.carries_none([{"item_id": "leather_armor", "quantity": 1}])
        )

    def test_a_weapon_anywhere_is_one(self):
        """In hand, carried, packed, or one of the player's own making."""
        self.assertFalse(self.carries_none(TWO_WEAPONS))
        self.assertFalse(
            self.carries_none([{"item_id": MACE, "quantity": 1, "in_pack": True}])
        )
        self.assertFalse(
            self.carries_none([{"name": "Grandfather's cudgel", "category": "weapons"}])
        )


class CarriesNoWeaponTest(WeaponsTestCase):
    def test_a_fighter_with_no_weapon_at_all_says_so(self):
        Character.objects.filter(pk=self.kael.pk).update(equipment=[])
        self.choose(actor=self.kael_ref)
        box = self.read().actor_box
        assert box is not None
        self.assertTrue(box.card.carries_no_weapon)

    def test_one_with_a_weapon_does_not(self):
        self.choose(actor=self.kael_ref)
        box = self.read().actor_box
        assert box is not None
        self.assertFalse(box.card.carries_no_weapon)

    def test_a_monster_never_does(self):
        self.choose(actor=self.wolf_ref)
        box = self.read().actor_box
        assert box is not None
        self.assertFalse(box.card.carries_no_weapon)

    def test_one_who_has_picked_a_weapon_up_at_the_table_does_not(self):
        """Nothing on the record, but the table gave him one: in hand, or
        lying at his feet."""
        Character.objects.filter(pk=self.kael.pk).update(equipment=[])
        sword = seated(Seat(expedition=self.expedition, member=self.kael), 1)
        mace = weapon_held(
            {**weapon_kept(sword.weapon), "item_id": MACE, "name": get_item_name(MACE)}
        )
        seat = Seat.objects.create(
            expedition=self.expedition,
            member=self.kael,
            ground_weapons=[weapon_kept(mace)],
        )
        self.assertFalse(combat.card_of(seat, {}).carries_no_weapon)


class CarriesNoWeaponPanelTest(WorkbenchPanelTestCase):
    def test_a_person_s_card_reads_the_same_predicate(self):
        person = self.a_person()
        character = person.character
        assert character is not None
        self.assertEqual(
            encounters._person_reading(person).carries_no_weapon,
            character.carries_no_weapon,
        )
        Character.objects.filter(pk=character.pk).update(equipment=[])
        person.refresh_from_db()
        self.assertTrue(encounters._person_reading(person).carries_no_weapon)
        said = words().party_panel.carries_no_weapon
        self.assertIn(f'<p class="expedition-member-weapon">{said}</p>', self.content())

    def test_the_party_row_and_the_actor_box_say_it(self):
        Character.objects.filter(pk=self.kael.pk).update(equipment=[])
        said = words().party_panel.carries_no_weapon
        workbench.choose(
            self.expedition.pk,
            self.game_master,
            workbench.reading(self.expedition, self.game_master).mark,
            {"actor": self.kael_ref},
        )
        page = self.content()
        box = page.split('id="expedition-workbench-actor-box"', 1)[1]
        self.assertIn(said, box.split("</div>", 1)[0])
        self.assertIn(f'<p class="expedition-member-weapon">{said}</p>', page)


class ShortNamesTest(WeaponsTestCase):
    """Issue #595: each of a fighter's own options has a short name, and its
    details under it, never the hex board's sentence."""

    def listed(
        self, read: workbench.WorkbenchReading
    ) -> dict[str, tuple[str, str, str]]:
        """What the page says of each option listed, by letter: its name, its
        details and its cost."""
        return {
            option.letter: (option.name, option.details, option.cost)
            for option in read.shown_options
            if not option.aimed
        }

    @with_fixed_wording
    def test_in_melee(self):
        said = words().combat_panel
        kael = seated(Seat(expedition=self.expedition, member=self.kael), 1)
        listed = self.listed(self.facing_the_wolf())
        name, details, cost = listed.pop(CHANGE)
        self.assertEqual(name, said.change_name.format(weapon=get_item_name(MACE)))
        self.assertEqual(details, said.takes_the_action)
        # That the broadsword is dropped is the change's cost, still said.
        self.assertIn(get_item_name(SWORD), cost)
        self.assertEqual(
            listed,
            {
                DEFEND: (
                    said.defend_name,
                    self.and_the_action(
                        said.defend_details.format(bonus=combat_math.defend_bonus(kael))
                    ),
                    "",
                ),
                SHEATHE: (
                    said.sheathe_name.format(weapon=get_item_name(SWORD)),
                    said.takes_the_action,
                    "",
                ),
            },
        )

    def and_the_action(self, *effects: str) -> str:
        """An option's details: what it does, then that it is the action."""
        return " ".join([*effects, words().combat_panel.takes_the_action])

    @with_fixed_wording
    def test_defend_says_what_weapon_parry_adds_and_when_that_is_lost(self):
        """A weapon too long to parry with hand to hand leaves the plain
        Defend there; a shorter one parries there too, and a long one without
        the skill has nothing to lose."""
        said = words().combat_panel
        plain = hexes.DEFEND_DODGE_TN_BONUS
        for weapon, level, falls in (
            (HALBERD, 1, True),
            (HALBERD, 2, True),
            (HALBERD, 0, False),
            (SWORD, 1, False),
            (SWORD, 2, False),
        ):
            Character.objects.filter(pk=self.kael.pk).update(
                equipment=[{"item_id": weapon, "quantity": 1}],
                skills={WEAPON_PARRY_SKILL: points_for_level(level)} if level else {},
            )
            self.kael.refresh_from_db()
            kael = seated(Seat(expedition=self.expedition, member=self.kael), 1)
            self.assertEqual(kael.weapon_parry_level, level)
            bonus = plain + combat_math.WEAPON_PARRY_TN_PER_LEVEL * level
            effects = [said.defend_details.format(bonus=bonus)]
            if falls:
                effects.append(said.defend_hand_to_hand.format(bonus=plain))
            with self.subTest(weapon=weapon, level=level):
                self.assertEqual(
                    self.listed(self.facing_the_wolf())[DEFEND],
                    (said.defend_name, self.and_the_action(*effects), ""),
                )

    @with_fixed_wording
    def test_from_a_range(self):
        said = words().combat_panel
        listed = self.listed(self.facing_the_wolf(range="3"))
        bonus = hexes.DEFEND_DODGE_TN_BONUS
        self.assertEqual(
            (listed[DODGE], listed[READY]),
            (
                (
                    said.dodge_name,
                    self.and_the_action(said.dodge_details.format(bonus=bonus)),
                    "",
                ),
                (
                    said.ready_name.format(weapon=get_item_name(MACE)),
                    said.takes_the_action,
                    "",
                ),
            ),
        )

    @with_fixed_wording
    def test_down_and_with_a_weapon_at_the_feet(self):
        said = words().combat_panel
        seat = Seat.objects.create(
            expedition=self.expedition,
            member=self.kael,
            ground_weapons=[weapon_kept(_catalog_weapon(MACE))],
        )
        name, details, _cost = self.listed(self.facing_the_wolf())[PICK_UP]
        self.assertEqual(name, said.pick_up_name.format(weapon=get_item_name(MACE)))
        self.assertEqual(details, said.takes_the_action)
        seat.table_state = {PRONE: True}
        seat.save()
        self.assertIn(
            (said.stand_up_name, said.takes_the_action, ""),
            self.listed(self.read()).values(),
        )

    @with_fixed_wording
    def test_with_nobody_the_target_they_read_the_same(self):
        facing = self.listed(self.facing_the_wolf(range="3"))
        self.choose(actor=self.kael_ref)
        alone = self.listed(self.choose(actor=self.kael_ref, target=workbench.NOBODY))
        self.assertIn(DODGE, alone)
        for letter, said in alone.items():
            with self.subTest(letter=letter):
                self.assertEqual(said, facing[letter])

    @with_fixed_wording
    def test_every_option_the_dashboard_resolves_has_words_of_its_own(self):
        """None falls back on the engine's sentence, draw dagger among them,
        which the dashboard's tables never offer."""
        mace = _catalog_weapon(MACE)
        seat = Seat(
            expedition=self.expedition,
            member=self.kael,
            ground_weapons=[weapon_kept(mace)],
        )
        kael = seated(seat, 1)
        state = combat.lay_own(seat, kael)
        own = combat.ON_THE_DASHBOARD - {combat.ATTACK, *combat.SHOTS}
        self.assertLessEqual(own, set(actions.ALL_OPTIONS.values()))
        for letter, rules_name in actions.ALL_OPTIONS.items():
            if rules_name not in own:
                continue
            with self.subTest(letter=letter):
                option = SimpleNamespace(
                    name=rules_name, letter=letter, plain="the hex board's sentence"
                )
                name, details = combat.option_words(state, kael, option)
                self.assertNotEqual(name, option.plain)
                # Each of them is the turn's action, and says so.
                self.assertTrue(details.endswith(words().combat_panel.takes_the_action))
