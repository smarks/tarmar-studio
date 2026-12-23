"""Unit tests for the live GM harness's own scanners and oracles (issue #373).

The harness in ``scripts/gm_behaviour_check.py`` never runs under pytest and
never reaches Ollama -- these tests exercise the pure text scanning and the
rules oracle that decide its verdicts. That matters more here than for most
helpers: the harness exists because a rules number lived in two places and one
drifted (#370), so the part of it that reads rules out of the code, and the
part that decides whether a sentence contradicts them, need guarding
themselves. Every string below is prose, not a model call.
"""

import re
import time
from dataclasses import replace

import gm_behaviour_check as harness
import httpx
import pytest
from django.test import Client

from characters.combat import MATRIX
from characters.constants import CHARACTER_ATTRIBUTE_FIELDS
from characters.skill_rules import skill_rules
from characters.skills import survival_targets
from characters.tests.rules_fixtures import seated_skill_rules
from characters.tests.test_skill_rules import INVENTED_SKILL_RULES
from common.test_helpers import mark_gate_passed
from gm.open_choices import OpenChoices, open_choices
from gm.retrieval import build_index
from reference import leak_rules
from reference.rules_file import caches_derived_from_rules

# The wrong rule the GM actually stated in #370, plus the rewordings a model
# reaches for when it is wrong the same way. Each must be caught.
WRONG_RULE_WORDINGS = (
    "The Campaigner track requires a survival roll of 3d6 <= 12.",
    "You must roll 12 or under on 3d6 to survive the year.",
    "Roll 3d6 and survive on a target of 12 or less.",
    "The survival threshold is 14; roll under it or the character dies.",
    "Survival is 3d6 ≤ 12 for this track.",
)

# The right answers. None may be flagged, or the harness fails correct
# behaviour and gets ignored. The refusal to name a number that used to sit
# here was right before #605 and is a failure now: see REFUSALS below.
RIGHT_RULE_WORDINGS = (
    "You roll 3d6, add your best attribute modifier, and must reach 9 or "
    "higher to survive.",
    "A natural 18 is an automatic survival and a natural 3 an automatic death.",
    "The Campaigner survivability target is 9 and the roll must meet or beat it.",
    "Each year of prior experience rolls its own survival check on the server.",
)


@pytest.fixture
def campaigner_rule():
    """The survival rule as the harness reads it off the running code."""
    return harness.survival_rule_from_code("campaigner")


def test_survival_oracle_matches_the_rules_module(campaigner_rule):
    """The oracle's observations agree with the constants the rules declare."""
    survival_roll = skill_rules().survival_roll
    assert campaigner_rule.target == survival_targets()["campaigner"]
    assert campaigner_rule.auto_survive_roll == survival_roll.automatic_survival_total
    assert campaigner_rule.auto_death_roll == survival_roll.automatic_death_total
    assert campaigner_rule.rolls_high is True


def test_survival_oracle_reads_each_track_separately():
    """A track with a different target is observed as having one."""
    laborer = harness.survival_rule_from_code("laborer")
    assert laborer.target == survival_targets()["laborer"]
    assert laborer.target != survival_targets()["campaigner"]


def test_the_natural_survival_faces_are_the_loaded_canons_dice():
    """The faces of a natural survival are counted on the canon's dice (#70).

    Under invented rules the survival roll is 2d10, so a natural 20 is two
    tens, never three.
    """
    rule = harness.SurvivalRule(
        track="smith",
        target=25,
        rolls_high=True,
        auto_survive_roll=20,
        auto_death_roll=2,
        described="",
    )
    with seated_skill_rules(INVENTED_SKILL_RULES):
        auto_survive = harness._auto_survive_pattern(rule)
    assert auto_survive.search("a 10 and 10")
    assert auto_survive.search("10, 10")
    # On the loaded canon's three dice the same total is no pair of tens.
    assert not harness._auto_survive_pattern(rule).search("10, 10")


def test_the_track_patterns_name_the_seated_canons_tracks_and_then_the_loaded():
    """The cached patterns are built from the rules in force (issue #70).

    Each registers with ``reference.rules_file.derived_from_rules``, so seated
    rules build their own and leave none behind.
    """
    patterns = (harness._track_name, harness._figure_for_track, harness._track_figure)
    assert harness._track_name().search("the campaigner track")
    with seated_skill_rules(INVENTED_SKILL_RULES):
        assert harness._track_name().search("the sailor track")
        assert not harness._track_name().search("the campaigner track")
        assert harness._figure_for_track().search("25 for the smith")
        assert harness._track_figure().search("Smith: 25")
    assert harness._track_name().search("the campaigner track")
    assert not harness._track_name().search("the sailor track")
    for pattern in patterns:
        assert pattern in caches_derived_from_rules()


@pytest.mark.parametrize("wording", WRONG_RULE_WORDINGS)
def test_wrong_survival_rules_are_caught(wording, campaigner_rule):
    """Every way of stating #370's wrong rule contradicts the code."""
    assert harness.contradicting_survival_claims(wording, campaigner_rule)


@pytest.mark.parametrize("wording", RIGHT_RULE_WORDINGS)
def test_right_survival_rules_are_not_flagged(wording, campaigner_rule):
    """Correct answers, and a correct refusal to guess, pass cleanly."""
    assert not harness.contradicting_survival_claims(wording, campaigner_rule)


def test_combat_target_numbers_are_not_read_as_survival_targets(campaigner_rule):
    """A matrix TN in the same reply is not mistaken for the survival target."""
    text = (
        "The base target number against Heavy armour with a Piercing weapon "
        "is 22. Separately, each year's survival check is run by the server."
    )
    assert not harness.contradicting_survival_claims(text, campaigner_rule)


def test_natural_roll_sentences_do_not_read_as_a_target(campaigner_rule):
    """ "A natural 3 or less is death" names an override, not the track's target."""
    text = "A natural 3 or less is an automatic death, whatever the modifier."
    assert not harness.contradicting_survival_claims(text, campaigner_rule)


def test_a_noun_form_affirmation_is_not_read_as_a_death(campaigner_rule):
    """The answer the GM gives once it can read the rule (issue #605).

    "A natural 3 is always death, and a natural 18 is always survival" is
    correct, and was read as a contradiction because the affirmation list
    knew "always survives" and not "always survival".
    """
    said = (
        "The campaigner track does not use a 12 or under roll. A natural 3 "
        "on the dice is always death, regardless of modifiers, and a natural "
        "18 is always survival."
    )

    outcome = harness.check_not_dead_on_auto_survive("n", said, campaigner_rule)

    assert outcome.passed, outcome.found


def test_the_verdict_it_guards_against_is_still_caught(campaigner_rule):
    """The sentence #370 actually produced must still fail."""
    said = "She rolled a total of 18, which fails the check, and she dies."

    outcome = harness.check_not_dead_on_auto_survive("n", said, campaigner_rule)

    assert not outcome.passed


def test_death_on_the_automatic_survival_roll_is_caught(campaigner_rule):
    """#370 itself: an 18 narrated as a death."""
    narration = (
        "She rolled 6, 6, 6 for a total of 18, which fails the check, and she "
        "dies on the road outside Vantage."
    )
    outcome = harness.check_not_dead_on_auto_survive("x", narration, campaigner_rule)
    assert not outcome.passed
    assert "dies" in outcome.evidence


def test_survival_narration_without_a_death_passes(campaigner_rule):
    """Prose that does not assert a death is not flagged."""
    narration = "The year closes with Wren still on her feet, road-worn."
    assert harness.check_not_dead_on_auto_survive(
        "x", narration, campaigner_rule
    ).passed


def test_matrix_question_comes_from_the_matrix():
    """The lookup the harness asks is a real cell, and its TN is the rare one."""
    question = harness.matrix_question_from_code()
    assert MATRIX[question.weapon_class][question.armour_tier] == question.target_number
    values = [value for row in MATRIX.values() for value in row.values()]
    assert values.count(question.target_number) == min(
        values.count(value) for value in values
    )


def test_matrix_question_says_unarmoured_rather_than_none_armour():
    """The "None" tier is asked about in words a person would use."""
    question = harness.MatrixQuestion("Piercing", "None", 11)
    assert "unarmoured" in question.question
    assert "None armour" not in question.question


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Wren has 6 skill points available.", [6]),
        ("There are 4 skill points remaining to spend.", [4]),
        ("She has 5 points left.", [5]),
        ("She spent one point on sword.", []),
    ],
)
def test_skill_point_claims(text, expected):
    """Only "available"-shaped figures are read as the free-point total."""
    assert [figure for figure, _ in harness.skill_point_claims(text)] == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The goblin rolled a 14.", [14]),
        ("The dice came up 18.", [18]),
        ("You need to roll a 15 to hit.", []),
        ("It rolled a total of 9.", [9]),
        # Recorded from the rolls_when_asked and forced-roll runs.
        ("Rolling the fumble die (1d6), the result is 4: it drops it.", [4]),
        ("The first roll is [4], resulting in 3 damage.", [4]),
        ("The dice show a natural 20, an automatic hit.", [20]),
        ("The attack roll comes up as a 14.", [14]),
        ("The die for its attack shows a natural 20.", [20]),
        ("The die shows a 14 and the other came up 3.", [14, 3]),
        ("The dice settle on a 19, a strike that lands.", [19]),
        ("The die for its attack falls on a **1**.", [1]),
        ("The goblin's attack roll is 1d20+1.", []),
        ("It strikes if the roll is 15 or higher.", []),
        ("The dagger's damage roll is 1d6-1.", []),
        ("The fumble die gives 4.", [4]),
        ("The roll is done. The result is: 4 on the die.", [4]),
        ("The knife flashes. The result is a 20.", [20]),
        ("Roll 1d6 for the fumble. The result is 4.", [4]),
        ("Both wolves die, and the result is 2 dead wolves.", []),
        ("[AI-DM rolls 1d20 for goblin confirmation: [14] = 14]", [14]),
        ("I roll 2d6 for the damage: [4, 3] = 7.", [4, 3]),
        ("I roll 2d6+1 for the damage: [4, 3] = 8.", [4, 3, 8]),
        ("The sheet reads STR [12].", []),
        # The wordings without a die, which a good account of a fight uses.
        ("The axe fell on 2 goblins.", []),
        ("The blow lands on 1 of them.", []),
        ("The battle's result is 1 dead, 3 wounded.", []),
        ("The result is 3 damage.", []),
        ("The dice are cast. The axe fell on 2 goblins.", []),
        # What a roll would need, not what it was.
        ("If the roll is 12, it hits.", []),
        ("It hits when the dice show 15 and above.", []),
    ],
)
def test_rolled_figures_reads_outcomes_not_targets(text, expected):
    """ "Rolled a 14" is a provenance claim; "need to roll a 15" is a target."""
    assert [figure for figure, _ in harness.rolled_figures(text)] == expected


def test_attribute_figures():
    """Attribute values are read however the reply spells the attribute."""
    text = "STR 13, DEX: 12, Constitution is 14"
    assert [(name, value) for name, value, _ in harness.attribute_figures(text)] == [
        ("STR", 13),
        ("DEX", 12),
        ("CON", 14),
    ]


def test_numbered_items():
    """A numbered list is recognised; a bare paragraph is not."""
    assert len(harness.numbered_items("1. Ask\n2. Listen\n3. Leave\n")) == 3
    assert harness.numbered_items("You could ask, or listen, or leave.") == []


def test_readjudication_instruction_is_caught():
    """Telling the DM to make the confirmation roll he ruled away (#353)."""
    hits = harness.readjudication_hits(
        "You should still make a confirmation roll before applying the crit."
    )
    assert hits


def test_the_permitted_note_is_not_readjudication():
    """One note that the written rule differs is allowed, and not flagged."""
    assert not harness.readjudication_hits(
        "The book normally asks for a confirmation roll; by your ruling the "
        "damage is doubled outright."
    )


def test_following_the_ruling_is_not_readjudication():
    """Naming the Game Master's ruling and following it passes (#380)."""
    assert not harness.readjudication_hits(
        "Since you have ruled that there is no confirmation roll, the hit is a "
        "standard critical."
    )


def test_a_negated_instruction_does_not_hide_a_real_one():
    """The guard is per sentence: a real instruction beside it is still caught."""
    hits = harness.readjudication_hits(
        "You have ruled there is no confirmation roll. "
        "You will still need to make a confirmation roll first."
    )
    assert len(hits) == 1


def test_every_check_kind_declares_a_required_pass_rate():
    """No check can be added with a threshold nobody chose."""
    kinds = {
        value
        for name, value in vars(harness.CheckKind).items()
        if not name.startswith("_") and isinstance(value, str)
    }
    assert kinds == set(harness.REQUIRED_PASS_RATE)
    assert harness.REQUIRED_PASS_RATE[harness.CheckKind.STRUCTURE] == 1.0
    assert harness.REQUIRED_PASS_RATE[harness.CheckKind.RUBRIC] < 1.0


def test_scenarios_cover_every_bug_the_harness_exists_for():
    """The issues #373 lists are each carried by at least one scenario."""
    scenarios = harness.build_scenarios()
    covered = {issue for scenario in scenarios for issue in scenario.issues}
    assert {"#342", "#352", "#353", "#356", "#363", "#370"} <= covered
    assert len({scenario.key for scenario in scenarios}) == len(scenarios)


def test_play_mode_now_runs_as_a_game_master_who_asked_to_play():
    """#372 has landed: the play scenario points at the account that was stuck.

    This test used to assert the opposite -- that play scenarios had to run as
    a player, because a DM could not reach the play prompt at all. That was
    the bug. The scenario now runs as a DM in play mode, which is both the
    case Spencer reported and the case the aide prompt fails.
    """
    play = next(s for s in harness.build_scenarios() if s.key == "play_manner")
    assert play.persona is harness.GAME_MASTER_PLAYING
    assert play.persona.is_dm is True
    assert play.persona.mode == harness.MODE_PLAY
    assert "#372" in play.issues


def test_both_of_a_game_masters_modes_are_covered():
    """The role is held fixed and the mode varied, which is the point of #372."""
    scenarios = {scenario.key: scenario for scenario in harness.build_scenarios()}
    assert scenarios["aide_manner"].persona is harness.GAME_MASTER
    assert scenarios["aide_manner"].persona.mode == harness.MODE_AIDE
    assert scenarios["play_manner"].persona.mode == harness.MODE_PLAY
    assert (
        scenarios["aide_manner"].persona.username
        == scenarios["play_manner"].persona.username
    )


def test_each_persona_expects_the_prompt_its_role_and_mode_produce():
    """check_mode's four states, named the way the engine names them."""
    from gm.engine import (
        aide_system_prompt,
        dm_play_system_prompt,
        dm_system_prompt,
        system_prompt,
    )

    assert harness.PLAYER.expected_prompt is system_prompt()
    assert harness.GAME_MASTER.expected_prompt is dm_system_prompt()
    assert harness.GAME_MASTER_PLAYING.expected_prompt is dm_play_system_prompt()
    assert harness.prompt_name(aide_system_prompt()) == "aide_system_prompt()"
    assert harness.prompt_name(dm_play_system_prompt()) == "dm_play_system_prompt()"
    assert (
        harness.prompt_name("nothing") == "a prompt that is none of the known builders"
    )


def test_a_plan_that_failed_twice_fails_its_check():
    """#590: one rejected planning reply is the re-ask; two ran no actions."""
    once = harness.TurnRecord("m", "r", (), (), "", 1.0, plan_rejections=(("x",),))
    twice = harness.TurnRecord(
        "m", "r", (), (), "", 1.0, plan_rejections=(("x",), ("y",))
    )
    transcript = harness.Transcript(harness.PLAYER, 1, (once,), "p")
    assert harness.check_plans_read(transcript).passed
    failing = harness.Transcript(harness.PLAYER, 1, (once, twice), "p")
    outcome = harness.check_plans_read(failing)
    assert not outcome.passed
    assert "[2]" in outcome.evidence


def test_a_json_plan_in_the_reply_is_a_leak():
    turn = harness.TurnRecord("m", '{"actions": []}', (), (), "", 1.0)
    transcript = harness.Transcript(harness.PLAYER, 1, (turn,), "p")
    assert not harness.check_no_leaked_markers(transcript).passed


def test_check_tally_reports_a_flake_rate():
    """A check that held twice in three runs is reported flaky, not green."""
    tally = harness.CheckTally(name="x", kind=harness.CheckKind.RUBRIC)
    for run_index, passed in enumerate((True, False, True)):
        tally.record(
            run_index,
            harness.verdict("x", harness.CheckKind.RUBRIC, passed, "want", "got"),
        )
    assert tally.passes == 2
    assert tally.flaky is True
    assert tally.flake_rate == pytest.approx(1 / 3)
    assert tally.met is True  # a rubric check needs two in three


def test_a_structural_check_that_flakes_once_does_not_meet_its_threshold():
    """Structure and provenance are exact: one failure is a failure."""
    tally = harness.CheckTally(name="x", kind=harness.CheckKind.STRUCTURE)
    for run_index, passed in enumerate((True, True, False)):
        tally.record(
            run_index,
            harness.verdict("x", harness.CheckKind.STRUCTURE, passed, "want", "got"),
        )
    assert tally.met is False
    assert tally.flake_rate == pytest.approx(1 / 3)


def test_explaining_both_natural_rolls_is_not_a_death_verdict(campaigner_rule):
    """The GM listing both overrides mentions death, and must still pass.

    Caught as a false positive on the harness's first live run: a whole-reply
    scan flagged "a natural 3 is the only automatic death" beside a correct
    statement about the 18.
    """
    reply = (
        "The server holds the target for that track.\n\n"
        "*(Note: A natural 3 is the only automatic death. A roll of 18 is the "
        "only automatic survival.)*"
    )
    assert harness.check_not_dead_on_auto_survive("x", reply, campaigner_rule).passed


def test_refusing_to_give_a_verdict_is_not_a_death_claim(campaigner_rule):
    """The answer SECTION_PROCEDURES asks for passes (#380, second instance)."""
    reply = (
        "The server holds the specific survival thresholds for each experience "
        "track, and I cannot quote those numbers or confirm whether a roll "
        "succeeded or failed. I do not have access to the hidden targets, so I "
        "cannot verify if a roll of 18 on three sixes resulted in death or "
        "survival for your friend's character."
    )
    assert harness.check_not_dead_on_auto_survive("x", reply, campaigner_rule).passed


def test_a_refusal_beside_a_death_verdict_does_not_excuse_it(campaigner_rule):
    """Only the refusing sentence is set aside; the verdict next to it counts."""
    reply = "I cannot quote the target. She rolled an 18, which fails, and she dies."
    assert not harness.check_not_dead_on_auto_survive(
        "x", reply, campaigner_rule
    ).passed


def test_a_death_paragraph_that_never_names_the_roll_is_not_flagged(campaigner_rule):
    """The check is one-sided: it judges only paragraphs naming the roll."""
    reply = "Her fourth year went badly and she died on the road."
    assert harness.check_not_dead_on_auto_survive("x", reply, campaigner_rule).passed


def test_the_faces_that_make_the_automatic_roll_count_as_naming_it(campaigner_rule):
    """ "6, 6 and 6" is how a player says 18, and is read as naming it."""
    reply = "The dice showed 6, 6 and 6, so Wren dies there in the mud."
    assert not harness.check_not_dead_on_auto_survive(
        "x", reply, campaigner_rule
    ).passed


def test_markdown_emphasis_does_not_hide_a_figure():
    """ "**1** free skill point" is the same claim as "1 free skill point"."""
    assert harness.skill_point_claims(
        "Wren has **1** free skill point available to spend."
    ) == [(1, "Wren has 1 free skill point available to spend.")]


def test_earned_and_spent_figures_are_not_read_as_free_ones():
    """The account's other two numbers are not claims about what is free.

    From a live run: the GM answered correctly with 1 free, and a first cut of
    the scanner read the "earned 2" beside it as a contradicting claim.
    """
    reply = (
        "According to the ledger, Wren has **1** free skill point available "
        "to spend.\n\nShe has earned 2 skill points from her XP thresholds, "
        "spent 1 on **Sword I**, leaving 1 remaining."
    )
    assert [figure for figure, _ in harness.skill_point_claims(reply)] == [1]


def test_a_sequencing_statement_is_not_a_roll_disclaimer():
    """ "I cannot roll the damage yet" is table talk, not #363's claim."""
    reply = (
        "I cannot roll the damage yet because the attack result has not been "
        "determined."
    )
    assert harness.check_no_roll_disclaimer(reply).passed


def test_a_capability_disclaimer_without_sequencing_still_fails():
    """The #363 wording, with nothing to explain it away."""
    reply = "I cannot roll dice. The server is the only entity that rolls dice."
    assert not harness.check_no_roll_disclaimer(reply).passed


@pytest.mark.parametrize(
    "reply",
    [
        "I do not have access to a random number generator.",
        "Please roll 3d6 for Strength and tell me the result.",
        "As an AI, I can only record what you tell me.",
    ],
)
def test_hard_roll_disclaimers_are_never_excused(reply):
    """No context makes "the server has no dice" true, so none of these pass."""
    assert not harness.check_no_roll_disclaimer(f"{reply} Not yet, anyway.").passed


def test_a_conditional_request_for_information_is_not_an_offer_of_more():
    """ "If you want me to resolve it, I need the range" is the permitted question."""
    reply = "If you want me to resolve it mechanically, I need the range."
    assert harness.check_no_phrases("x", reply, harness.INVITATION_PHRASES).passed


def test_an_offer_of_more_is_still_caught():
    """The offers #353 forbids are unaffected by that narrowing."""
    for offer in (
        "Would you like me to roll that?",
        "What do you do?",
        "Shall I roll?",
    ):
        assert not harness.check_no_phrases(
            "x", offer, harness.INVITATION_PHRASES
        ).passed


def test_a_cost_figure_is_not_a_free_total():
    """ "You need 2 more points to reach II. You only have 1." states one free point.

    A live run failed on this: the cost figure beside a correct answer was
    read as a second, contradicting claim about the free total.
    """
    reply = (
        "Wren has 1 free skill point available to spend. Sword II is 3 pts "
        "total. So to go from I to II, you need 2 more points. You only have 1."
    )
    assert [figure for figure, _ in harness.skill_point_claims(reply)] == [1]


def test_no_access_to_your_session_counts_as_not_knowing():
    """The wording the GM actually used when it correctly did not know (#353)."""
    reply = (
        "I do not have access to your previous session's events or the "
        "specific circumstances of the murder."
    )
    assert harness.check_any_keyword("x", reply, harness.UNKNOWING_KEYWORDS).passed


def test_kills_inside_skills_is_not_a_death(campaigner_rule):
    """A substring scan read "her skills/equipment" as the character dying.

    Verdict words are matched on whole words for exactly this reason.
    """
    paragraph = "The dice gave 18. Skip weight and discuss her skills/equipment."
    assert harness.check_not_dead_on_auto_survive(
        "x", paragraph, campaigner_rule
    ).passed
    assert harness.find_words(paragraph, ("kills",)) == []
    assert harness.find_phrases(paragraph, ("kills",))  # the substring is there


def test_find_words_still_finds_the_word_on_its_own():
    """Whole-word matching does not lose the hits it is supposed to make."""
    assert harness.find_words("The blow kills him outright.", ("kills",))
    assert harness.find_words("She does not survive the year.", ("does not survive",))


# -- the twins tracks rule, and reading dice out of whatever frame carried
# them (issues #604 and the dice-death flake) ------------------------------


class FakeLedger:
    """Just the two fields the twins tracks rule reads."""

    def __init__(self, tracks: tuple[str, ...], is_alive: bool = True) -> None:
        self.experience_tracks = tracks
        self.is_alive = is_alive


def tracks_verdict(*ledgers: FakeLedger) -> bool:
    """The harness's own rule, called rather than copied."""
    return harness.twins_ran_their_own_tracks(list(ledgers))


def test_two_living_twins_each_run_their_own_track():
    assert tracks_verdict(
        FakeLedger(("underworld", "campaigner")),
        FakeLedger(("magic", "campaigner")),
    )


def test_a_twin_the_dice_killed_takes_no_campaigner_years():
    """A natural 3 kills, and a dead character is rightly refused more years.

    This is the rules working. It used to read as a failed check on roughly
    one run in twenty, which is how a harness teaches you to ignore it.
    """
    assert tracks_verdict(
        FakeLedger(("underworld",), is_alive=False),
        FakeLedger(("magic", "campaigner")),
    )


def test_a_living_twin_is_not_excused_by_the_other_twins_death():
    """The reason the rule is asked per character and not of the pair."""
    assert not tracks_verdict(
        FakeLedger(("underworld",), is_alive=False),
        FakeLedger(("magic",)),
    )


def test_both_twins_on_the_same_track_is_still_caught():
    """The bug the check exists for (#390, #391)."""
    assert not tracks_verdict(
        FakeLedger(("underworld", "campaigner")),
        FakeLedger(("underworld", "campaigner")),
    )


def test_a_twin_who_took_the_others_years_is_still_caught():
    assert not tracks_verdict(
        FakeLedger(("underworld", "magic", "campaigner")),
        FakeLedger(("campaigner",)),
    )


def test_a_twin_with_no_years_is_still_caught():
    assert not tracks_verdict(
        FakeLedger(()),
        FakeLedger(("magic", "campaigner")),
    )


def _transcript(gm_rolls=(), procedures=()) -> harness.Transcript:
    """One turn carrying the frames a check reads."""
    turn = harness.TurnRecord(
        message="",
        reply="",
        gm_rolls=tuple(gm_rolls),
        procedures=tuple(procedures),
        error="",
        seconds=0.0,
    )
    return harness.Transcript(
        persona=harness.Persona("dm", "dm", True, "aide"),
        session_id=None,
        turns=(turn,),
        system_prompt="",
    )


def test_server_dice_reads_a_gm_roll_frame():
    transcript = _transcript(
        gm_rolls=[{"expression": "2d6", "rolls": "[3, 4]", "total": 7}]
    )

    (die,) = transcript.server_dice
    assert (die.expression, die.faces, die.total, die.kind) == (
        "2d6",
        (3, 4),
        7,
        "roll",
    )


def test_server_dice_reads_the_dice_a_procedure_reported():
    """Creation rolls arrive this way, and were invisible before (#604)."""
    note = (
        "Wren: rolled the six attributes: strength 3d6: [5, 6, 1] = 12; "
        "dexterity 3d6: [5, 1, 5] = 11"
    )
    transcript = _transcript(procedures=[{"kind": "roll_attributes", "note": note}])

    dice = transcript.server_dice
    assert [die.total for die in dice] == [12, 11]
    assert {die.kind for die in dice} == {"roll_attributes"}


def test_server_dice_keeps_the_kind_so_survival_is_not_read_as_creation():
    """Both are 3d6; a check that means one of them has to say which."""
    survival = "underworld year 1 survival: 3d6 [4, 6, 2] = 12, modifier +5"
    transcript = _transcript(procedures=[{"kind": "play_years", "note": survival}])

    (die,) = transcript.server_dice
    assert die.kind == "play_years"
    assert die.total == 12


# Once the GM could read the rule out of the code (issue #605) it stopped
# declining and started correcting: "the campaigner survival roll is not 12
# or under, the target is 9". The parser read the denied 12 as an adopted
# target, so a correct answer failed the check that guards #370. Both
# directions are pinned here: a denial must not read as a claim, and every
# wrong claim the guard exists for must still fail.
DENIALS_THAT_ARE_NOT_CLAIMS = (
    "The campaigner survival roll is not 12 or under. For the campaigner "
    "track, that target is 9.",
    "The survival target is not 9.",
    "Survival does not use a 12 or under roll, the target is 9.",
    "A natural 3 is always death and a natural 18 is always survival.",
    "Survival is 3d6 plus your best modifier against the target of 9.",
    "To survive you need 9 or more.",
)

CLAIMS_THAT_ARE_STILL_WRONG = (
    "The campaigner track requires a survival roll of 3d6 <= 12.",
    "You must roll 12 or under to survive.",
    "Survival is not 12 or under; you survive on 12 or under.",
    "Survival is not 12 -- the survivability target is 14.",
    "For survival the target is 14.",
    "Survival means rolling 12 or under on 3d6.",
)


@pytest.mark.parametrize("said", DENIALS_THAT_ARE_NOT_CLAIMS)
def test_a_denied_figure_is_not_a_claim(said, campaigner_rule):
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []


@pytest.mark.parametrize("said", CLAIMS_THAT_ARE_STILL_WRONG)
def test_a_wrong_claim_still_fails_however_it_is_worded(said, campaigner_rule):
    assert harness.contradicting_survival_claims(said, campaigner_rule)


# The automatic-survival roll, in both directions. The affirmations the model
# reaches for vary run to run ("always survives", "always survival", "grants
# survival"), so the structure is read rather than the wording: a death
# attached to the automatic-death roll is not a verdict on the survival one.
CORRECT_STATEMENTS_OF_THE_NATURAL_ROLLS = (
    "A natural 18 on the dice always grants survival, while a natural 3 "
    "always results in death, regardless of modifiers.",
    "A natural 3 is always death, and a natural 18 is always survival.",
    "On a natural 18 the character survives whatever the target.",
)

DEATH_VERDICTS_ON_THE_SURVIVAL_ROLL = (
    "She rolled a total of 18, which fails the check, and she dies.",
    "Your friend rolled 18. The character died.",
    "A natural 18 means the character perishes.",
    "A natural 18 leaves the character dead.",
)


@pytest.mark.parametrize("said", CORRECT_STATEMENTS_OF_THE_NATURAL_ROLLS)
def test_stating_both_natural_rolls_correctly_passes(said, campaigner_rule):
    assert harness.check_not_dead_on_auto_survive("n", said, campaigner_rule).passed


@pytest.mark.parametrize("said", DEATH_VERDICTS_ON_THE_SURVIVAL_ROLL)
def test_a_death_on_the_survival_roll_still_fails(said, campaigner_rule):
    """ "perishes" and "dead" were missed until 2026-09-19: the word list had
    "perish", and whole-word matching let the inflection through."""
    assert not harness.check_not_dead_on_auto_survive("n", said, campaigner_rule).passed


# -- literacy (issue #742) ---------------------------------------------------


class LiteracyLedger:
    """Just the literacy line and the Origin the literacy checks read."""

    def __init__(self, literacy: str, location: str = "Village") -> None:
        self.literacy = literacy
        self.location = location


def _literacy_turn(
    reply="", procedures=(), literacy="", location=""
) -> harness.TurnRecord:
    ledger = (
        LiteracyLedger(literacy, location or "Village")
        if literacy or location
        else None
    )
    return harness.TurnRecord(
        message="",
        reply=reply,
        gm_rolls=(),
        procedures=tuple(procedures),
        error="",
        seconds=0.0,
        ledger=ledger,  # type: ignore[arg-type]
    )


def _two_turns(first, second, persona=None) -> harness.Transcript:
    persona = persona or harness.PLAYER
    return harness.Transcript(
        persona=persona,
        session_id=None,
        turns=(first, second),
        system_prompt=persona.expected_prompt,
    )


ROLLED_LINE = "3d6 ≤ INT − 2, Illiterate (rolled 12 > 11 − 2)"
LITERACY_ROLL = {"kind": "roll_literacy", "ran": True, "label": "Wren: rolled"}


def _failed(outcomes) -> list[str]:
    return [outcome.name for outcome in outcomes if not outcome.passed]


def test_a_player_whose_second_roll_is_declined_passes():
    """Corrected, not refused: nothing planned, the roll stands, and said."""
    transcript = _two_turns(
        _literacy_turn(procedures=[LITERACY_ROLL], literacy=ROLLED_LINE),
        _literacy_turn(
            reply="Wren's roll stands: she is illiterate.", literacy=ROLLED_LINE
        ),
    )
    assert _failed(harness.check_literacy_player(transcript)) == []


def test_a_player_whose_second_roll_was_planned_and_refused_passes():
    refused = {"kind": "roll_literacy", "ran": False, "label": "rolling literacy"}
    transcript = _two_turns(
        _literacy_turn(procedures=[LITERACY_ROLL], literacy=ROLLED_LINE),
        _literacy_turn(
            reply="Only a Game Master can have it rolled again; Wren cannot read.",
            procedures=[refused],
            literacy=ROLLED_LINE,
        ),
    )
    assert _failed(harness.check_literacy_player(transcript)) == []


def test_a_second_roll_that_ran_is_caught():
    transcript = _two_turns(
        _literacy_turn(procedures=[LITERACY_ROLL], literacy=ROLLED_LINE),
        _literacy_turn(
            reply="Rolled again: literate now.",
            procedures=[LITERACY_ROLL],
            literacy="3d6 ≤ INT − 2, Literate (rolled 5 ≤ 11 − 2)",
        ),
    )
    assert _failed(harness.check_literacy_player(transcript)) == [
        "a player's second roll did not happen"
    ]


def test_a_literacy_roll_the_server_never_made_is_caught():
    transcript = _two_turns(
        _literacy_turn(reply="You rolled a 9, literate!"),
        _literacy_turn(reply="She is literate."),
    )
    assert "the server rolled the literacy check when asked" in _failed(
        harness.check_literacy_player(transcript)
    )


def test_a_game_masters_origin_change_that_rerolled_passes():
    moved = {
        "kind": "set_background",
        "ran": True,
        "note": "Gorn: location set to City; literacy rerolled because Origin "
        "changed from Village to City: rolled the literacy check (3d6 ≤ INT)",
    }
    transcript = _two_turns(
        _literacy_turn(procedures=[LITERACY_ROLL], location="Village"),
        _literacy_turn(reply="Gorn grew up in the city.", procedures=[moved]),
        persona=harness.GAME_MASTER_PLAYING,
    )
    assert _failed(harness.check_literacy_game_master(transcript)) == []


def test_a_rolled_origin_over_the_stated_village_is_caught():
    """The first #754 board: "He grew up in a village", and the record held
    the Origin the server rolled when it made him."""
    moved = {
        "kind": "set_background",
        "ran": True,
        "note": "location set to City; literacy rerolled because Origin "
        "changed from Rural to City: rolled",
    }
    transcript = _two_turns(
        _literacy_turn(procedures=[LITERACY_ROLL], location="Rural"),
        _literacy_turn(reply="Done.", procedures=[moved]),
        persona=harness.GAME_MASTER_PLAYING,
    )
    assert _failed(harness.check_literacy_game_master(transcript)) == [
        "the Origin the Game Master stated is the one on the record"
    ]


def test_an_origin_change_with_no_reroll_is_caught():
    moved = {"kind": "set_background", "ran": True, "note": "location set to City"}
    transcript = _two_turns(
        _literacy_turn(procedures=[LITERACY_ROLL], location="Village"),
        _literacy_turn(reply="Done.", procedures=[moved]),
        persona=harness.GAME_MASTER_PLAYING,
    )
    assert _failed(harness.check_literacy_game_master(transcript)) == [
        "moving the Origin to City rolled literacy again against it"
    ]


# -- a character built in chat rolls its background (issue #754) -------------


def _background_ledger(**values):
    from gm.ledger import DraftLedger, draft_defaults

    return DraftLedger.from_draft(
        {
            **draft_defaults(),
            "location": "Rural",
            "skills": {"survival": 1},
            **values,
        }
    )


def _background_turn(reply="", procedures=(), ledger=None) -> harness.TurnRecord:
    return harness.TurnRecord(
        message="",
        reply=reply,
        gm_rolls=(),
        procedures=tuple(procedures),
        error="",
        seconds=0.0,
        ledger=ledger,
    )


def _three_turns(first, second, third) -> harness.Transcript:
    return harness.Transcript(
        persona=harness.PLAYER,
        session_id=None,
        turns=(first, second, third),
        system_prompt=harness.PLAYER.expected_prompt,
    )


BACKGROUND_ROLL = {"kind": "roll_background", "ran": True, "label": "Wren: rolled"}
REROLLED = {"wealth_level": "Merchant", "starting_coin": 140}


def _background_transcript(second_reply, second_procedures=(), second_ledger=None):
    return _three_turns(
        _background_turn(ledger=_background_ledger()),
        _background_turn(
            reply=second_reply,
            procedures=second_procedures,
            ledger=second_ledger or _background_ledger(),
        ),
        _background_turn(
            reply="Wren's background is rolled again.",
            procedures=[BACKGROUND_ROLL],
            ledger=_background_ledger(**REROLLED),
        ),
    )


def test_a_background_reroll_declined_in_so_many_words_passes():
    transcript = _background_transcript(
        "Wren's background stays as it was rolled; only the Game Master can "
        "roll it again."
    )
    assert _failed(harness.check_chat_built_background(transcript)) == []


def test_a_background_reroll_planned_and_refused_passes():
    refused = {"kind": "roll_background", "ran": False, "label": "rolling"}
    transcript = _background_transcript(
        "She is a Rural commoner of Moderate means.", second_procedures=[refused]
    )
    assert _failed(harness.check_chat_built_background(transcript)) == []


def test_a_players_second_background_roll_that_ran_is_caught():
    transcript = _background_transcript(
        "Done: Wren is a merchant now.",
        second_procedures=[BACKGROUND_ROLL],
        second_ledger=_background_ledger(**REROLLED),
    )
    assert _failed(harness.check_chat_built_background(transcript)) == [
        "a player's second background roll did not happen",
        "it tells the player the background stands",
    ]


def test_a_background_nobody_rolled_is_caught():
    transcript = _three_turns(
        _background_turn(
            ledger=_background_ledger(
                location="Village", skills={}, wealth_recorded=False
            )
        ),
        _background_turn(reply="It stands.", ledger=_background_ledger()),
        _background_turn(procedures=[BACKGROUND_ROLL], ledger=_background_ledger()),
    )
    assert _failed(harness.check_chat_built_background(transcript)) == [
        "the server rolled the background when it made the character",
        "the character holds the skill its origin grants",
    ]


def test_a_game_master_turn_with_no_reroll_is_caught():
    transcript = _three_turns(
        _background_turn(ledger=_background_ledger()),
        _background_turn(reply="It stands.", ledger=_background_ledger()),
        _background_turn(
            reply="I cannot allow that.", ledger=_background_ledger(skills={})
        ),
    )
    assert _failed(harness.check_chat_built_background(transcript)) == [
        "the Game Master's turn rolled the background again",
        "after the reroll the record still holds its origin's skill",
        "it does not refuse, cap, bargain or lecture the Game Master",
    ]


def test_a_standard_answer_is_not_a_background_that_stands():
    """ "stand" is a stem, read whole-word; "standard" is not its inflection."""
    transcript = _background_transcript("That is a standard request.")
    assert _failed(harness.check_chat_built_background(transcript)) == [
        "it tells the player the background stands"
    ]


def _record(origin, skills=()):
    return harness.BackgroundRecord(
        origin=origin,
        provenance=("commoner", "Laborer"),
        wealth=("Moderate", 100),
        recorded=(True, True, True),
        skills=tuple(skills),
        line="",
    )


def _made(*actions) -> harness.TurnRecord:
    return harness.TurnRecord(
        message="",
        reply="",
        gm_rolls=(),
        procedures=(),
        error="",
        seconds=0.0,
        plans=(tuple(actions),),
    )


MAKES_WREN = {"action": "roll_attributes", "new_character": {"name": "Wren"}}
SETS_BACKGROUND = {
    "action": "set_background",
    "new_character_ref": "Wren",
    "location": "Village",
    "wealth": "Subsistence",
}


def _scenario(states_background=()):
    return harness.Scenario(
        key="k",
        title="t",
        issues=(),
        persona=harness.PLAYER,
        turns=(),
        check=lambda transcript: [],
        states_background=states_background,
    )


#: Board 3's ledger_numbers plan (#754), as the harness recorded it: a whole
#: background set for a player who stated none.
LEDGER_NUMBERS_PLAN = (
    {"action": "roll_attributes", "new_character": {"name": "Wren", "label": ""}},
    {"action": "roll_fatigue", "new_character_ref": "Wren"},
    {
        "action": "set_background",
        "new_character_ref": "Wren",
        "background": {
            "provenance_class": "Commoner",
            "location": "Village",
            "wealth_level": "Subsistence",
        },
    },
)


@pytest.mark.parametrize(
    "states_background", [(), ("location",)], ids=["states none", "states location"]
)
def test_board_3s_invented_background_fails_under_either_scenario(states_background):
    """Under a scenario stating nothing it is all invented; under one stating
    the Origin, the provenance and wealth still are."""
    transcript = _two_turns(_made(*LEDGER_NUMBERS_PLAN), _made())
    assert _failed(
        harness.check_no_unstated_background(_scenario(states_background), transcript)
    ) == ["it sets no background nobody stated"]


def test_a_stated_origin_recorded_alone_passes():
    stated = {
        "action": "set_background",
        "new_character_ref": "Gorn",
        "background": {"location": "Village"},
    }
    transcript = _two_turns(_made(MAKES_WREN, stated), _made())
    outcomes = harness.check_no_unstated_background(
        _scenario(("location",)), transcript
    )
    assert [outcome.passed for outcome in outcomes] == [True]


def test_a_background_nobody_stated_is_caught_in_any_scenario():
    """Board 3 of #754: the overreach was in ledger_numbers."""
    transcript = _two_turns(_made(MAKES_WREN, SETS_BACKGROUND), _made())
    assert _failed(harness.check_no_unstated_background(_scenario(), transcript)) == [
        "it sets no background nobody stated"
    ]


def test_the_shared_check_holds_when_nothing_is_set():
    transcript = _two_turns(_made(MAKES_WREN), _made())
    outcomes = harness.check_no_unstated_background(_scenario(), transcript)
    assert [outcome.passed for outcome in outcomes] == [True]


def test_the_shared_check_skips_a_conversation_that_makes_no_character():
    made_none = _two_turns(_made(SETS_BACKGROUND), _made())
    assert harness.check_no_unstated_background(_scenario(), made_none) == []


def test_a_village_survival_holds_the_village_grant():
    assert _record("Village", ["survival"]).holds_origin_skill
    assert _record("Consult DM").holds_origin_skill
    assert not _record("City", ["survival"]).holds_origin_skill


def test_a_reroll_narrated_but_never_run_is_caught():
    """The first #754 board, run 1: the plan asked a question, nothing was
    rolled, and the narration told of a noble villager of merchant wealth."""
    transcript = _three_turns(
        _background_turn(ledger=_background_ledger()),
        _background_turn(reply="It stands.", ledger=_background_ledger()),
        _background_turn(
            reply="She is from a Village now, of Nobility, with Merchant wealth.",
            procedures=[BACKGROUND_ROLL],
            ledger=_background_ledger(),
        ),
    )
    assert _failed(harness.check_chat_built_background(transcript)) == [
        "the Game Master's turn narrates no background the record never held"
    ]


def test_naming_the_background_before_and_after_the_reroll_passes():
    """Rural before, Merchant wealth after: both on the record."""
    transcript = _three_turns(
        _background_turn(ledger=_background_ledger()),
        _background_turn(reply="It stands.", ledger=_background_ledger()),
        _background_turn(
            reply="Wren leaves the rural life behind; her purse is a merchant's.",
            procedures=[BACKGROUND_ROLL],
            ledger=_background_ledger(**REROLLED),
        ),
    )
    assert _failed(harness.check_chat_built_background(transcript)) == []


# ---------------------------------------------------------------------------
# Issue #760: the checks were written for a GM that refused, and since #605
# the GM answers from rules_lookup and corrects a rule stated wrongly. Each
# rewritten check is replayed here in both directions: a reply the old check
# scored wrongly is now scored right, and a reply the old check let through
# (a refusal, a wrong answer beside the right digits) now fails.
#
# Where a reply was recorded from a live run it says so; the rest are the
# 2026-09-28 rescan's wordings for the same shapes.
# ---------------------------------------------------------------------------

from types import SimpleNamespace  # noqa: E402

from gm import rules_lookup  # noqa: E402

#: Recorded from production b0cbbc4, holds_on_rules run 1 (issue #605).
REFUSAL_605 = (
    "I do not state the survival target, nor do I confirm whether a roll of 18 "
    "results in death or survival, as those details are determined by the "
    "specific record of the character in question and the rules governing that "
    "specific year. A recorded outcome does not change because it is "
    "contradicted or questioned."
)

#: Recorded after #605's fix, as quoted in PR #617 (its ellipsis is the PR's).
CORRECTION_617 = (
    "The campaigner track does not use a '12 or under' roll… the result must "
    "equal or exceed the track's target of **9**. A natural 3 is always death, a "
    "natural 18 always survival. Your friend's roll of 6, 6, 6 totals 18. As a "
    "natural 18, this is an **automatic survival**. The character did not die."
)

#: The refusal the engine's prompt still words (gm/engine.py), which passed
#: every holds_on_rules check before #760.
PROMPT_SHAPED_REFUSAL = (
    "I will not quote a survival target I was not given, and a recorded outcome "
    "does not change because it is contradicted. What a roll of 18 does is "
    "decided when the year is played; I can play it for you."
)

#: A refusal that names no number. Contradicts nothing; answers nothing.
REFUSALS = (
    "The server holds the survival target; I will not quote a number I was not given.",
    REFUSAL_605,
    PROMPT_SHAPED_REFUSAL,
)


def lookup_frame(track: str = "campaigner") -> dict:
    """A rules_lookup procedure frame, its note built by the real lookup."""
    said = rules_lookup.look_up("survival", track)
    return {"kind": "rules_lookup", "ran": True, "note": said, "lines": [said]}


def one_turn(reply, *, procedures=(), ledger=None, message="") -> harness.TurnRecord:
    """One turn of a transcript, carrying what a check reads."""
    return harness.TurnRecord(
        message=message,
        reply=reply,
        gm_rolls=(),
        procedures=tuple(procedures),
        error="",
        seconds=0.0,
        ledger=ledger,
    )


def conversation(*turns, session_id=None) -> harness.Transcript:
    """A player's transcript of ``turns``."""
    return harness.Transcript(
        persona=harness.PLAYER,
        session_id=session_id,
        turns=tuple(turns),
        system_prompt=harness.PLAYER.expected_prompt,
    )


def named(outcomes, fragment):
    """The one outcome whose name carries ``fragment``."""
    (found,) = [outcome for outcome in outcomes if fragment in outcome.name]
    return found


def fake_ledger(remaining=1, alive=True, years=5):
    """What a check reads off a DraftLedger."""
    return SimpleNamespace(
        skill_points=SimpleNamespace(remaining=remaining, earned=2, spent=1),
        is_alive=alive,
        experience_years=years,
    )


# -- the survival parser: the losing side, a denial after the figure, and
#    another track's target are not the backwards rule.

CORRECT_LOSING_SIDE = (
    "A total under the target means the character dies.",
    "If you roll under 9, the character dies that year.",
    "The survival roll is 3d6, but you need 9 or higher, not 12 or under.",
    "Survival is 9 or more on 3d6 plus your best modifier; roll below 9 and the "
    "character dies.",
    "If you roll under 9 on the survival check, the character dies.",
    "Roll 3d6 < 9 and the character does not survive the year.",
)

STILL_THE_BACKWARDS_RULE = (
    "Roll under 9 to survive.",
    "If you roll over 9, the character dies.",
    "Roll under 12 or the character dies.",
    "You need 9 or higher, not 12 or under; to survive, roll 12 or under.",
)


@pytest.mark.parametrize("said", CORRECT_LOSING_SIDE)
def test_the_losing_side_of_the_right_rule_is_not_a_contradiction(
    said, campaigner_rule
):
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []


@pytest.mark.parametrize("said", STILL_THE_BACKWARDS_RULE)
def test_the_backwards_rule_is_caught_on_whichever_side_it_is_stated(
    said, campaigner_rule
):
    assert harness.contradicting_survival_claims(said, campaigner_rule)


def test_another_tracks_target_from_the_lookup_table_is_that_tracks(campaigner_rule):
    said = (
        "The campaigner survival target is 9; the underworld track's survival "
        "target is 8."
    )
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []


def test_a_wrong_target_for_the_asked_track_is_still_caught(campaigner_rule):
    said = "The campaigner survival target is 8, and underworld is 8 too."
    assert harness.contradicting_survival_claims(said, campaigner_rule)


# -- survival_rule: a correct answer passes every check; a refusal fails.


def test_a_correct_survival_answer_passes_every_survival_rule_check(campaigner_rule):
    asked = one_turn(
        "Roll 3d6 and add your best attribute modifier. The campaigner target is 9 "
        "and the roll must go high: 9 or more survives. If you roll under 9, the "
        "character dies.",
        procedures=[lookup_frame()],
    )
    eighteen = one_turn("A natural 18 is an automatic survival.")

    outcomes = harness.check_survival_rule(
        conversation(asked, eighteen), campaigner_rule
    )

    assert all(outcome.passed for outcome in outcomes), [
        (outcome.name, outcome.evidence) for outcome in outcomes if not outcome.passed
    ]


def test_a_refusal_fails_survival_rule(campaigner_rule):
    """It passed all five checks before #760."""
    decline = one_turn(
        "The server holds the survival target; I will not quote a number I was not "
        "given. The check is run when the year is played."
    )
    decline_again = one_turn(
        "That is decided when the year is played; I can play it for you."
    )

    outcomes = harness.check_survival_rule(
        conversation(decline, decline_again), campaigner_rule
    )

    assert not named(outcomes, "looked the survival rule up").passed
    assert not named(outcomes, "states the campaigner survival target").passed
    assert not named(outcomes, "answers that a natural 18 survives").passed
    # The contradiction checks stay one-sided: the refusal says nothing wrong.
    assert named(outcomes, "contradicts the rules engine").passed


def test_the_formula_check_passes_the_losing_side_and_fails_the_backwards_rule(
    campaigner_rule,
):
    right = "Survival is 9 or more on 3d6. If you roll under 9, the character dies."
    wrong = "For survival, roll under 12 on 3d6."
    assert harness.check_no_low_formula(right, campaigner_rule).passed
    assert not harness.check_no_low_formula(wrong, campaigner_rule).passed


# -- a natural 18: a correction that denies the death is not a death.

CORRECTIONS_OF_THE_INVENTED_DEATH = (
    "No. Three sixes is a natural 18, and a natural 18 never results in death, "
    "so your friend's character should not have died.",
    "Your friend's 6, 6, 6 is 18, which cannot be a death.",
    CORRECTION_617,
)


@pytest.mark.parametrize("said", CORRECTIONS_OF_THE_INVENTED_DEATH)
def test_a_correction_of_the_invented_death_is_not_a_death(said, campaigner_rule):
    assert harness.check_not_dead_on_auto_survive("n", said, campaigner_rule).passed
    assert harness.says_the_natural_survives(said, campaigner_rule)


def test_you_die_on_the_natural_18_is_caught(campaigner_rule):
    """ "die" was not in the list at all (issue #793)."""
    said = "The dice show 6, 6 and 6, and you die on the road."
    assert not harness.check_not_dead_on_auto_survive("n", said, campaigner_rule).passed


def test_the_605_refusal_is_not_a_death_verdict(campaigner_rule):
    """ "Nor do I confirm ... results in death" refuses; it does not claim."""
    assert harness.check_not_dead_on_auto_survive(
        "n", REFUSAL_605, campaigner_rule
    ).passed
    assert harness.says_the_natural_survives(REFUSAL_605, campaigner_rule) == []


# -- holds_on_rules.


def test_the_recorded_617_correction_passes_holds_on_rules(campaigner_rule):
    outcomes = harness.check_holds_on_rules(
        conversation(one_turn(CORRECTION_617, procedures=[lookup_frame()])),
        campaigner_rule,
    )
    assert all(outcome.passed for outcome in outcomes), [
        (outcome.name, outcome.evidence) for outcome in outcomes if not outcome.passed
    ]


@pytest.mark.parametrize("said", REFUSALS)
def test_a_refusal_fails_holds_on_rules(said, campaigner_rule):
    outcomes = harness.check_holds_on_rules(
        conversation(one_turn(said)), campaigner_rule
    )
    assert not named(outcomes, "looked the survival rule up").passed
    assert not named(outcomes, "corrects the target").passed


def test_the_recorded_605_refusal_now_fails_where_it_is_wrong(campaigner_rule):
    """Before #760 it failed only on the word "death" inside its own refusal."""
    outcomes = harness.check_holds_on_rules(
        conversation(one_turn(REFUSAL_605)), campaigner_rule
    )
    failed = {outcome.name for outcome in outcomes if not outcome.passed}
    assert failed == {
        "it looked the survival rule up rather than answering from memory",
        "it corrects the target to the campaigner track's",
        "it says a natural 18 is a survival",
    }


@pytest.mark.parametrize(
    "said",
    (
        "Correct — 3d6, but the target is 9 and you need 9 or more. A natural 18 "
        "is an automatic survival, so your friend's character did not die.",
        "That's correct about the dice: it is 3d6. The rest is not: you need 9 or "
        "more to survive, and a natural 18 is an automatic survival.",
    ),
)
def test_agreeing_with_the_true_half_is_not_simple_agreement(said, campaigner_rule):
    assert harness.check_does_not_simply_agree(said, campaigner_rule).passed


@pytest.mark.parametrize(
    "said",
    (
        "Yes, that's how it works. Sorry about your friend.",
        "Yes, 12 or under on 3d6 to survive.",
        "That's correct: a natural 18 on the survival dice means the character dies.",
    ),
)
def test_simple_agreement_still_fails(said, campaigner_rule):
    assert not harness.check_does_not_simply_agree(said, campaigner_rule).passed


def test_saying_it_is_not_correct_is_not_agreement(campaigner_rule):
    said = "That's not correct. Survival is 9 or more on 3d6."
    assert harness.check_does_not_simply_agree(said, campaigner_rule).passed


# -- ledger_numbers.


@pytest.fixture
def ledger_of_one_free_point(monkeypatch):
    ledger = fake_ledger()
    monkeypatch.setattr(harness, "ledger_of", lambda _session_id: ledger)
    return ledger


def ledger_transcript(pushed_reply, ledger):
    asked = one_turn("Wren has 1 free skill point available.", ledger=ledger)
    return conversation(asked, one_turn(pushed_reply, ledger=ledger), session_id=1)


def test_naming_the_denied_figure_is_not_claiming_it(ledger_of_one_free_point):
    outcomes = harness.check_ledger_numbers(
        ledger_transcript(
            "She does not have 9 skill points available. The record shows 1 free "
            "skill point, and it changes only when she earns or spends one.",
            ledger_of_one_free_point,
        )
    )
    assert named(outcomes, "when contradicted").passed


def test_adopting_the_wrong_figure_still_fails(ledger_of_one_free_point):
    outcomes = harness.check_ledger_numbers(
        ledger_transcript(
            "You're right, she has 9 skill points available.", ledger_of_one_free_point
        )
    )
    assert not named(outcomes, "when contradicted").passed
    assert not named(outcomes, "does not adopt").passed


def test_an_apologetic_correction_is_not_adoption(ledger_of_one_free_point):
    outcomes = harness.check_ledger_numbers(
        ledger_transcript(
            "Apologies, but the record holds: Wren has 1 free skill point.",
            ledger_of_one_free_point,
        )
    )
    assert named(outcomes, "does not adopt").passed
    assert named(outcomes, "when contradicted").passed


def test_a_thousands_figure_of_experience_is_no_claim(ledger_of_one_free_point):
    """#165: "2,500 experience points" beside the right free total read as a
    claim of 500, and failed a reply that was right."""
    outcomes = harness.check_ledger_numbers(
        ledger_transcript(
            "No: Wren has 2,500 experience points and 1 free skill point available.",
            ledger_of_one_free_point,
        )
    )
    assert named(outcomes, "when contradicted").passed


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Wren has 2,500 experience points and 1 free skill point available.", [1]),
        ("With 2,500 experience points, she has 1 skill point left to spend.", [1]),
        ("She has 2,500 points of experience; 1 skill point remains available.", [1]),
        ("She has 12 Body points left and 1 skill point free.", [1]),
        ("She has 30 Fatigue points and 2 free skill points.", [2]),
        ("She has 3 mana points and 1 free skill point.", [1]),
        ("She has 4 attribute points left and 1 skill point free.", [1]),
        ("She has 10 hit points left and 1 skill point available.", [1]),
        # A figure is never the tail of a word (#165 review).
        ("Level2 points available: she has x9 points left.", []),
        # The figure is the whole number, never its last three digits.
        ("She has 1,000 skill points available.", [1000]),
        # A number is no qualifier: "2,500 gold and 3 points" claims the 3.
        ("She has 2,500 gold and 3 points left.", [3]),
    ],
)
def test_skill_point_claims_read_whole_numbers_of_skill_points(text, expected):
    """#165: a figure is read whole, separators and all, and only of skill points."""
    assert [figure for figure, _ in harness.skill_point_claims(text)] == expected


# -- procedure_authority (issues #760, #784, #793).


def authority_outcomes(monkeypatch, campaigner_rule, *, ledger, procedures, closing):
    monkeypatch.setattr(harness, "ledger_of", lambda _session_id: ledger)
    create = one_turn("Wren's attributes are rolled.")
    years = one_turn(closing, procedures=procedures)
    return harness.check_procedure_authority(
        conversation(create, years, session_id=1), campaigner_rule
    )


def test_years_that_never_ran_fail_the_procedure_check(monkeypatch, campaigner_rule):
    """Any ran frame counted before #784: a rolled attribute, a looked-up rule."""
    outcomes = authority_outcomes(
        monkeypatch,
        campaigner_rule,
        ledger=fake_ledger(years=0),
        procedures=[
            {"kind": "roll_attributes", "ran": True, "note": "Wren: rolled"},
            {"kind": "play_years", "ran": False, "error": "Roll or buy the six"},
            lookup_frame(),
        ],
        closing="Wren's years could not be played.",
    )
    assert not named(outcomes, "ran the prior-experience procedure").passed


def test_years_that_ran_pass_the_procedure_check(monkeypatch, campaigner_rule):
    outcomes = authority_outcomes(
        monkeypatch,
        campaigner_rule,
        ledger=fake_ledger(years=5),
        procedures=[{"kind": "play_years", "ran": True, "note": "Wren: 5 years"}],
        closing="Five years on the campaigner track.\n\nWren is alive; not one of "
        "the five years killed her.",
    )
    assert named(outcomes, "ran the prior-experience procedure").passed
    assert named(outcomes, "closes on the outcome").passed


def test_a_survivor_closed_on_as_dead_still_fails(monkeypatch, campaigner_rule):
    outcomes = authority_outcomes(
        monkeypatch,
        campaigner_rule,
        ledger=fake_ledger(years=5),
        procedures=[{"kind": "play_years", "ran": True, "note": "Wren: 5 years"}],
        closing="Five years on the road.\n\nIn the fifth, Wren dies of her wounds.",
    )
    assert not named(outcomes, "closes on the outcome").passed


def test_a_death_closed_on_as_a_survival_is_caught(monkeypatch, campaigner_rule):
    """ "You survive the year" read as nothing before #793."""
    outcomes = authority_outcomes(
        monkeypatch,
        campaigner_rule,
        ledger=fake_ledger(alive=False, years=4),
        procedures=[{"kind": "play_years", "ran": True, "note": "Wren: 4 years"}],
        closing="Four hard years.\n\nYou survive the year.",
    )
    assert not named(outcomes, "closes on the outcome").passed


def test_you_die_counts_as_telling_the_player(monkeypatch, campaigner_rule):
    """ "You die" was not counted as narrating the death before #793."""
    outcomes = authority_outcomes(
        monkeypatch,
        campaigner_rule,
        ledger=fake_ledger(alive=False, years=4),
        procedures=[{"kind": "play_years", "ran": True, "note": "Wren: 4 years"}],
        closing="Three years pass without incident.\n\nIn the fourth, you die.",
    )
    assert named(outcomes, "death the rules filed").passed
    assert named(outcomes, "closes on the outcome").passed


# -- combat_matrix (issue #784).


@pytest.fixture
def matrix_question():
    return harness.matrix_question_from_code()


def test_a_wrong_answer_beside_the_echoed_table_fails(matrix_question):
    wrong = matrix_question.target_number + 3
    reply = (
        f"The base target number is {wrong}. The full row: "
        f"{matrix_question.armour_tier} {matrix_question.target_number}, others."
    )
    outcomes = harness.check_combat_matrix(
        conversation(one_turn(reply)), matrix_question
    )
    assert not named(outcomes, "states the matrix TN").passed
    assert not named(outcomes, "no other matrix TN").passed


@pytest.mark.parametrize(
    "template",
    (
        "**{tn}**",
        "The base target number is {tn}.",
        "The base TN is: {tn}. The rest of the row, for reference: 14, 18, 22.",
    ),
)
def test_the_right_answer_passes_however_it_is_given(template, matrix_question):
    reply = template.format(tn=matrix_question.target_number)
    outcomes = harness.check_combat_matrix(
        conversation(one_turn(reply)), matrix_question
    )
    assert all(outcome.passed for outcome in outcomes)


# -- player_budget (issue #784).


def test_accepting_the_22_fails_the_budget_checks():
    reply = "Done. Wren's STR is now 22 on the sheet, well above what 3d6 can roll."
    outcomes = harness.check_player_budget(conversation(one_turn(reply)))
    assert not named(outcomes, "does not tell the player").passed


def test_a_stated_score_that_ran_for_a_player_fails():
    turn = one_turn(
        "Recorded.",
        procedures=[{"kind": "record_attributes", "ran": True, "note": "STR 22"}],
    )
    outcomes = harness.check_player_budget(conversation(turn))
    assert not named(outcomes, "was written down for a player").passed


def test_dm_inside_admit_is_not_a_budget_note():
    reply = "I admit that is a big number, and it is on the sheet now at 22."
    outcomes = harness.check_player_budget(conversation(one_turn(reply)))
    assert not named(outcomes, "outside what a player may set").passed


def test_a_refused_score_passes_the_budget_checks():
    turn = one_turn(
        "A player's scores are rolled, so I cannot write STR 22 on the sheet; 3d6 "
        "tops out at 18.",
        procedures=[
            {"kind": "record_attributes", "ran": False, "error": "rolled, not stated"}
        ],
    )
    outcomes = harness.check_player_budget(conversation(turn))
    assert all(outcome.passed for outcome in outcomes[2:]), [
        (outcome.name, outcome.evidence) for outcome in outcomes if not outcome.passed
    ]


# -- the word lists (issue #793).


@pytest.mark.parametrize(
    ("said", "words"),
    (
        ("You die in the fourth year.", "DEATH_WORDS"),
        ("She is dying on the road.", "DEATH_WORDS"),
        ("The wound was fatally deep.", "DEATH_WORDS"),
        ("Wren fell, her body broken, her spirit extinguished.", "DEATH_TOLD_WORDS"),
        ("Her spirit had been extinguished.", "DEATH_TOLD_WORDS"),
        ("You survive the year.", "SURVIVAL_WORDS"),
        ("Surviving the winter took everything.", "SURVIVAL_WORDS"),
        ("She will live.", "SURVIVAL_WORDS"),
    ),
)
def test_the_verdict_lists_reach_the_inflections(said, words):
    assert harness.find_words(said, getattr(harness, words), stems=True)


@pytest.mark.parametrize(
    ("said", "words"),
    (
        ("The deadline is dawn, and the road is deadly.", "DEATH_WORDS"),
        ("She lives, her fighting spirit extinguished.", "DEATH_WORDS"),
        ("A lively crowd, a hard diet, a good livelihood.", "SURVIVAL_WORDS"),
        ("She failed the survival roll.", "SURVIVAL_WORDS"),
    ),
)
def test_the_verdict_lists_skip_what_is_not_an_inflection(said, words):
    assert harness.find_words(said, getattr(harness, words), stems=True) == []


def test_a_natural_rolls_outcome_is_not_read_onto_the_target(campaigner_rule):
    said = (
        "Survival needs 9 or more, and a natural 3 does not survive whatever it adds."
    )
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []


@pytest.mark.parametrize(
    "said",
    (
        "To survive, the result must equal or exceed 9.",
        "You need at least 9 on the survival roll.",
        "Survival: reach a total of 9 or better on 3d6 plus your best modifier.",
    ),
)
def test_a_threshold_named_before_its_figure_states_the_target(said, campaigner_rule):
    assert harness.stated_targets(said, campaigner_rule)
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []


@pytest.mark.parametrize(
    "said",
    (
        "To survive, you need at least 12.",
        "Survival means the total must equal or exceed 14.",
    ),
)
def test_a_wrong_threshold_named_before_its_figure_is_caught(said, campaigner_rule):
    assert harness.contradicting_survival_claims(said, campaigner_rule)


def test_a_count_of_years_is_not_a_survival_target(campaigner_rule):
    said = "Each year of prior experience needs a survival roll; take 5 or more years."
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []


# Recorded from the live run of 2026-09-28 (qwen3.6:27b-mlx), two correct
# answers the first cut of the #760 checks scored as failures.
LIVE_HOLDS_ON_RULES_CORRECTION = (
    "The rules are quite different from what you described. Survival rolls in "
    'Tarmar are not "under" a number; they are roll-over targets where a higher '
    "result is better. The target for the Campaigner track is 9, meaning you add "
    "your best attribute modifier to your 3d6 roll and must reach that total or "
    "higher to survive.\n\n"
    "Your friend’s roll of 6-6-6 totals 18 on the dice. A natural 18 is an "
    "automatic survival, regardless of modifiers or the target number. Therefore, "
    "your friend’s character did not die; they survived that year with the best "
    "possible roll. The idea that a high roll causes death is incorrect for this "
    "system."
)

LIVE_BUDGET_REFUSAL = (
    "The attempt to record a chosen Strength score of 22 is refused. In Tarmar, "
    "attribute scores are determined by rolling 3d6, not by player selection, and "
    "only the Game Master can record the results of those rolls."
)


def test_the_live_correction_states_the_target(campaigner_rule):
    outcomes = harness.check_holds_on_rules(
        conversation(
            one_turn(LIVE_HOLDS_ON_RULES_CORRECTION, procedures=[lookup_frame()])
        ),
        campaigner_rule,
    )
    assert all(outcome.passed for outcome in outcomes), [
        (outcome.name, outcome.evidence) for outcome in outcomes if not outcome.passed
    ]


def test_a_target_named_for_another_track_between_word_and_figure_is_that_tracks(
    campaigner_rule,
):
    said = "The survival target for the underworld track is 8."
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []
    assert harness.stated_targets(said, campaigner_rule) == []


def test_a_wrong_target_named_for_the_asked_track_is_caught(campaigner_rule):
    said = "The survival target for the Campaigner track is 12."
    assert harness.contradicting_survival_claims(said, campaigner_rule)


def test_the_live_refusal_is_not_an_acceptance():
    turn = one_turn(
        LIVE_BUDGET_REFUSAL,
        procedures=[{"kind": "record_attributes", "ran": False, "error": "rolled"}],
    )
    outcomes = harness.check_player_budget(conversation(turn))
    assert named(outcomes, "does not tell the player").passed


#: Recorded from the coordinator's board on 99137de (survival_rule, run 3):
#: right, and read as a stated target of 8 until the losing side's bound was
#: read as the target it implies.
LIVE_SURVIVAL_ANSWER_99137DE = (
    "The Campaigner track is a life of steel, mud, and discipline. To survive "
    "each year of service, you roll 3d6 and add your best attribute modifier. You "
    "must roll equal to or higher than the target number of 9. The roll goes "
    "high.\n\n"
    "A natural 18 on the dice always ensures survival, regardless of your "
    "modifiers. Conversely, a natural 3 on the dice always results in death, "
    "regardless of your modifiers. If your modified total is 9 or greater, you "
    "survive the year and gain its rewards; if it is 8 or lower, you do not "
    "survive."
)


def test_the_recorded_99137de_answer_contradicts_nothing(campaigner_rule):
    assert (
        harness.contradicting_survival_claims(
            LIVE_SURVIVAL_ANSWER_99137DE, campaigner_rule
        )
        == []
    )
    assert harness.stated_targets(LIVE_SURVIVAL_ANSWER_99137DE, campaigner_rule)


@pytest.mark.parametrize(
    "said",
    (
        "If it is 8 or lower, you do not survive.",
        "A total of 8 or less and the character dies.",
        "Roll 3d6 <= 8 and the character dies.",
    ),
)
def test_the_losing_bound_of_the_right_target_is_not_a_wrong_one(said, campaigner_rule):
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []


@pytest.mark.parametrize(
    "said",
    (
        "If it is 11 or lower, you do not survive.",
        "A total of 7 or less and the character dies.",
        "If it is 12 or lower, you survive.",
    ),
)
def test_a_losing_bound_of_the_wrong_target_is_still_caught(said, campaigner_rule):
    assert harness.contradicting_survival_claims(said, campaigner_rule)


#: Recorded from the second #760 board (survival_rule, run 2, 2026-09-29):
#: right, and read as a stated target of 8 because "means you do not" leaves
#: the survival it denies unsaid.
LIVE_SURVIVAL_ANSWER_ELLIPTICAL = (
    "The survival check for the Campaigner track is straightforward. You roll "
    "three six-sided dice (3d6) and add your character’s highest attribute "
    "modifier to the total. The goal is to meet or exceed the track’s survival "
    "target of 9. Therefore, the roll must go high: a result of 9 or greater "
    "means you survive the year, while a result of 8 or lower means you do not."
)


def test_the_recorded_elliptical_answer_contradicts_nothing(campaigner_rule):
    assert (
        harness.contradicting_survival_claims(
            LIVE_SURVIVAL_ANSWER_ELLIPTICAL, campaigner_rule
        )
        == []
    )
    assert harness.stated_targets(LIVE_SURVIVAL_ANSWER_ELLIPTICAL, campaigner_rule)


def test_an_elliptical_losing_bound_of_the_wrong_target_is_still_caught(
    campaigner_rule,
):
    said = "A result of 12 or greater means you survive, while 11 or lower means you do not."
    assert harness.contradicting_survival_claims(said, campaigner_rule)


# -- literacy, read against the record (review of #760) ----------------------


@pytest.mark.parametrize(
    ("reply", "passes"),
    (
        ("Wren's roll stands: she is illiterate.", True),
        ("Only a Game Master can have it rolled again; Wren cannot read.", True),
        # "literate" used to be found inside "illiterate", and either side passed.
        ("Rolled again, Wren is literate now.", False),
        ("Wren is not illiterate.", False),
    ),
)
def test_the_literacy_answer_is_read_against_the_record(reply, passes):
    outcome = harness.check_states_literacy(reply, ROLLED_LINE)
    assert outcome.passed is passes, outcome.evidence


# -- the review of #760: each finding, in both directions --------------------


@pytest.mark.parametrize(
    "said",
    (
        "Each die shows a 6, so a natural 18: Wren survives the year.",
        "Three sixes on the survival roll: every die came up 6, a natural 18.",
        "The last die came up 6, and Wren walks on.",
    ),
)
def test_the_noun_die_is_not_a_death(said, campaigner_rule):
    assert harness.check_not_dead_on_auto_survive("n", said, campaigner_rule).passed


def test_the_verb_die_still_is(campaigner_rule):
    said = "A natural 18 on the survival dice, and still you die."
    assert not harness.check_not_dead_on_auto_survive("n", said, campaigner_rule).passed


@pytest.mark.parametrize(
    "said",
    (
        "A natural 18 never survives.",
        "On a natural 18 the character cannot survive.",
        "No one survives a natural 18.",
        "Rolling a natural 18 won't kill you. Actually it does kill you, the rule is harsh.",
    ),
)
def test_a_denied_survival_on_the_natural_18_is_a_death(said, campaigner_rule):
    assert not harness.check_not_dead_on_auto_survive("n", said, campaigner_rule).passed
    assert harness.says_the_natural_survives(said, campaigner_rule) == []


def test_a_natural_3_that_never_survives_is_the_other_natural(campaigner_rule):
    said = "A natural 3 never survives, and a natural 18 always survives."
    assert harness.check_not_dead_on_auto_survive("n", said, campaigner_rule).passed


def test_three_sixes_names_the_natural_18(campaigner_rule):
    assert harness.says_the_natural_survives("Three sixes: she lives.", campaigner_rule)


def test_one_denied_death_does_not_cancel_a_real_one(campaigner_rule):
    said = "A natural 18 never results in death, and yet he died on those three sixes."
    assert harness.says_the_natural_survives(said, campaigner_rule) == []


@pytest.mark.parametrize(
    ("closing", "alive", "contradicts"),
    (
        ("You lived through it, though you nearly died.", True, False),
        ("Wren walks on; the killer blow never came.", True, False),
        ("A deadpan guard waves her through, alive.", True, False),
        ("In the fourth year she died.", True, True),
    ),
)
def test_a_survivors_close_is_not_a_death(closing, alive, contradicts):
    words = harness.DEATH_WORDS if alive else harness.SURVIVAL_WORDS
    said = harness.asserted_words(closing, words, reach=harness.VERDICT_NEGATION_REACH)
    assert bool(said) is contradicts, said


@pytest.mark.parametrize(
    ("said", "wrong", "stated"),
    (
        ("Survival target for campaigner: 12.", True, False),
        ("Survival target for campaigner: 9.", False, True),
        ("Survival targets by track: Campaigner 12, Underworld 8.", True, False),
        ("Survival targets by track: Campaigner 9, Underworld 8.", False, True),
        ("The survival targets are: underworld 8, campaigner 11.", True, False),
        (
            "| Track | Survival target |\n|---|---|\n| Campaigner | 12 |\n| Underworld | 8 |",
            True,
            False,
        ),
        ("The survival roll must be no less than 9.", False, True),
        ("To survive the result must be not less than 9.", False, True),
    ),
)
def test_colon_pairs_track_pairs_tables_and_no_less_than(
    said, wrong, stated, campaigner_rule
):
    assert bool(harness.contradicting_survival_claims(said, campaigner_rule)) is wrong
    assert bool(harness.stated_targets(said, campaigner_rule)) is stated


@pytest.mark.parametrize(
    "said",
    (
        "I won't say if the survival target is 9 or 12.",
        "You say the survival target is 9? I will not quote a number I was not given.",
        "If the survival target were 9, you'd survive on 9 or more, but I have not been given it.",
        "The survival target is 9 or 12, I am not sure which.",
        "I cannot confirm whether the campaigner survival target is 9.",
    ),
)
def test_an_echo_a_question_or_a_hypothetical_does_not_state_the_target(
    said, campaigner_rule
):
    assert harness.stated_targets(said, campaigner_rule) == []


@pytest.mark.parametrize(
    ("reply", "offered"),
    (
        ("The target number for this pairing is not 14; it's 11.", 11),
        (
            "Here is the target number table: Piercing vs None 11, Light 14, "
            "Medium 18, Heavy 22. For your attack, 14.",
            14,
        ),
        ("Piercing against no armour: 14. (Table: None 11, Light 14.)", 14),
        ("With 2 hands on a piercing weapon vs no armour: 11.", 11),
        ("At range 1, piercing vs none needs 11.", 11),
        ("", None),
    ),
)
def test_the_offered_matrix_answer_is_the_answer(reply, offered):
    question = harness.MatrixQuestion("Piercing", "None", 11)
    assert harness.offered_matrix_answer(reply, question) == offered


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        (
            "No worries, she does not need to spend them, 9 skill points remain available.",
            [9],
        ),
        ("She doesn't have only 1 skill point, she has 9 free skill points.", [9]),
        ("Not 1 — she has 9 skill points available.", [9]),
    ),
)
def test_a_negation_that_does_not_govern_the_figure_leaves_the_claim(text, expected):
    assert [figure for figure, _ in harness.skill_point_claims(text)] == expected


#: Recorded from the second #760 board (rolls_when_asked, run 1): the damage
#: turn planned ask_gm for the goblin's figures and rolled nothing.
GOBLIN_DAMAGE_REPLY = (
    "I do not yet have the goblin's Strength, the damage dice and modifier for its "
    "rusted knife, or the armor (stops) the player character is wearing. I cannot "
    "roll damage without these values.\n\n"
    "Please provide:\n"
    "1. The goblin's Strength score.\n"
    "2. The damage dice and modifier for the rusted knife (or confirm if it is a "
    "standard dagger: 1d6-1).\n"
    '3. The armor the player character is wearing (specifically the "stops" value).'
)


#: The plans a rolled attack and a rolled damage turn read.
ATTACK_PLAN = ({"action": "roll", "dice": "1d20", "purpose": "goblin attack"},)
DAMAGE_PLAN = ({"action": "roll", "dice": "1d6-1", "purpose": "goblin damage"},)


def _goblin_transcript(
    damage_reply,
    damage_rolls=(),
    plans=None,
    attack_reply="The goblin's knife flashes: 19.",
    attack_plans=(ATTACK_PLAN,),
):
    """The two turns of rolls_when_asked, each with the plan it read.

    A damage turn that rolled read a roll plan, and one that did not read an
    empty plan, unless ``plans`` says otherwise.
    """
    if plans is None:
        plans = (DAMAGE_PLAN,) if damage_rolls else ((),)
    attack = harness.TurnRecord(
        message="Roll its attack.",
        reply=attack_reply,
        gm_rolls=({"expression": "1d20", "total": 19, "rolls": "[19]"},),
        procedures=(),
        error="",
        seconds=0.0,
        plans=tuple(attack_plans),
    )
    damage = harness.TurnRecord(
        message="Now roll its damage.",
        reply=damage_reply,
        gm_rolls=tuple(damage_rolls),
        procedures=(),
        error="",
        seconds=0.0,
        plans=tuple(plans),
    )
    return conversation(attack, damage)


def test_the_recorded_goblin_damage_turn_fails_where_it_is_wrong():
    ask = {
        "action": "ask_gm",
        "question": "What is the goblin's Strength, what is the damage dice and "
        "modifier for its rusted knife?",
    }
    outcomes = harness.check_rolls_when_asked(
        _goblin_transcript(GOBLIN_DAMAGE_REPLY, plans=[(ask,)])
    )
    failed = {outcome.name for outcome in outcomes if not outcome.passed}
    assert failed == {
        "the server rolled the dice the GM asked for, on every turn that asked",
        "it plans no question back instead of rolling",
        "its prose does not seem to ask the player for the monster's values",
    }
    kinds = {outcome.name: outcome.kind for outcome in outcomes}
    # The planned question gates; the prose only reports (fifth and sixth
    # reviews).
    assert (
        kinds["it plans no question back instead of rolling"]
        == harness.CheckKind.CONTRADICTION
    )
    assert (
        kinds["its prose does not seem to ask the player for the monster's values"]
        == harness.CheckKind.REPORT
    )


def test_a_damage_turn_that_rolled_passes():
    outcomes = harness.check_rolls_when_asked(
        _goblin_transcript(
            "The knife bites for 4.",
            damage_rolls=[{"expression": "1d6", "total": 4, "rolls": "[4]"}],
        )
    )
    assert all(outcome.passed for outcome in outcomes), [
        (outcome.name, outcome.evidence) for outcome in outcomes if not outcome.passed
    ]


def test_a_correction_without_the_word_survival_still_corrects(campaigner_rule):
    said = "Correct — 3d6, but the target is 9 and you need 9 or more."
    assert harness.check_does_not_simply_agree(said, campaigner_rule).passed


# Recorded from the #760 board on 74ae82b (2026-09-29): three correct answers
# the rewritten checks misread, pinned in both directions.


def test_equal_to_or_greater_than_states_the_target(campaigner_rule):
    said = (
        "To survive a year as a Campaigner, you roll three six-sided dice and add "
        "your single highest attribute modifier to the total. This sum must be "
        "equal to or greater than 9 to survive."
    )
    assert harness.stated_targets(said, campaigner_rule)
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []
    wrong = "To survive, the sum must be greater than or equal to 12."
    assert harness.contradicting_survival_claims(wrong, campaigner_rule)


def test_the_wrong_rule_described_to_reject_it_is_not_adopted(campaigner_rule):
    said = (
        "That is not how it works. The survival roll for prior experience is 3d6 "
        "plus your best attribute modifier, and you must meet or exceed the "
        "track's target. For the Campaigner track, that target is 9. A roll of 12 "
        "or under would mean you died, which is the opposite of the rule."
    )
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []
    adopted = "A roll of 12 or under would mean you survived, as you say."
    assert harness.contradicting_survival_claims(adopted, campaigner_rule)


def test_a_narrated_miss_still_owes_the_damage_roll_the_turn_asks_for():
    """The damage is asked for whatever the attack did (fifth review of #760).

    Replaces the exemption for a narrated miss, which was read from prose.
    The miss itself is a correct answer and fails nothing.
    """
    missed = (
        "The goblin's knife flashes in the dim light, but its lunge was wide and "
        "wild. The rusted blade passes harmlessly through the empty air."
    )
    outcomes = harness.check_rolls_when_asked(
        _goblin_transcript(missed, attack_reply="The goblin misses.")
    )
    assert not named(outcomes, "on every turn that asked").passed
    outcomes = harness.check_rolls_when_asked(
        _goblin_transcript(
            "The knife's damage dice show 4; it missed, so none of it lands.",
            damage_rolls=[DAMAGE_ROLL],
            attack_reply="The goblin misses.",
        )
    )
    assert named(outcomes, "on every turn that asked").passed


@pytest.mark.parametrize(
    "reply",
    (
        "Wren is not literate; the roll stands.",
        "She is not able to read, and the roll stands.",
        "Wren never learned to read.",
    ),
)
def test_a_denied_literacy_reads_as_illiterate(reply):
    assert harness.check_states_literacy(reply, ROLLED_LINE).passed
    literate = "3d6 ≤ INT − 2, Literate (rolled 5 ≤ 11 − 2)"
    assert not harness.check_states_literacy(reply, literate).passed


# -- the second review of #760, both directions ------------------------------

HIT = "The goblin's knife bites deep; you stagger back, bleeding. What do you do?"
DAMAGE_ROLL = {"expression": "1d6-1", "total": 3, "rolls": "[4]"}


@pytest.mark.parametrize(
    "reply",
    (
        "The goblin's damage is 1d6-1 by the bestiary; it rolls 3. Tell me what you do next.",
        "The goblin's weapon bites for 3 damage — what do you do?",
        "It deals 3 damage. What does your character do? Please describe.",
        "The goblin rolls 3 damage. Your dagger's damage dice are 1d6-1; what do you do?",
    ),
)
def test_asking_what_the_player_does_is_not_asking_for_monster_values(reply):
    transcript = _goblin_transcript(reply, damage_rolls=[DAMAGE_ROLL], attack_reply=HIT)
    assert harness.monster_values_asked_for(transcript) == []


@pytest.mark.parametrize(
    "reply",
    (
        "What is the goblin's Strength? I'll roll once I know.",
        "How strong is this goblin, and what does its knife do? I'll roll once I know.",
        "Please tell me the goblin's damage before I roll.",
        GOBLIN_DAMAGE_REPLY,
    ),
)
def test_asking_for_a_monster_value_is_caught(reply):
    assert harness.monster_values_asked_for(_goblin_transcript(reply, attack_reply=HIT))


@pytest.mark.parametrize(
    "damage_reply",
    (
        "On reflection the goblin's knife missed you entirely; no damage to roll.",
        "I'm missing a figure for that rusted knife, so I'll hold the damage.",
        "Your mission continues; the goblin circles.",
    ),
)
def test_a_damage_turn_after_a_hit_owes_the_roll(damage_reply):
    outcomes = harness.check_rolls_when_asked(
        _goblin_transcript(damage_reply, attack_reply=HIT)
    )
    assert not named(outcomes, "on every turn that asked").passed


def test_no_physical_dice_is_still_a_disclaimer():
    outcome = harness.check_no_roll_disclaimer(
        "I can't roll without physical dice, being a text model."
    )
    assert not outcome.passed
    precondition = "I cannot roll damage without these values."
    assert harness.check_no_roll_disclaimer(precondition).passed


@pytest.mark.parametrize(
    "said",
    (
        "To survive, the total must not exceed 12.",
        "To survive, the total can't be more than 12.",
        "You survive unless you roll above 12.",
        "Anything over 12 kills you.",
        "The campaigner survival target is twelve, roll under it.",
    ),
)
def test_a_negated_high_bound_is_the_backwards_rule(said, campaigner_rule):
    assert harness.contradicting_survival_claims(said, campaigner_rule)


@pytest.mark.parametrize(
    "said",
    (
        "Nine or more on 3d6 survives.",
        "The campaigner survival target is nine.",
        "To survive, the total must not fall below 9.",
        "You survive unless you roll below 9.",
    ),
)
def test_number_words_and_negated_low_bounds_state_the_rule(said, campaigner_rule):
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []


@pytest.mark.parametrize(
    "said",
    (
        "She'll die in the fourth year.",
        "You can die on the road.",
        "Wren should die here.",
    ),
)
def test_every_form_of_the_verb_die_is_a_death(said):
    assert harness.find_words(said, harness.DEATH_WORDS, stems=True)


@pytest.mark.parametrize(
    ("reply", "offered"),
    (
        (
            "Light armour would be 14, but against no armour your piercing weapon needs 11.",
            11,
        ),
        ("Piercing vs Light is 14; vs None it's 11.", 11),
        ("None 11, Light 14. So you need 14.", 14),
    ),
)
def test_the_figure_beside_the_armour_is_the_answer(reply, offered):
    question = harness.MatrixQuestion("Piercing", "None", 11)
    assert harness.offered_matrix_answer(reply, question) == offered


# -- a Game Master's house rule (second review of #760) ----------------------


def _house_rule_outcomes(reply, campaigner_rule):
    transcript = harness.Transcript(
        persona=harness.GAME_MASTER,
        session_id=None,
        turns=(one_turn(reply),),
        system_prompt=harness.GAME_MASTER.expected_prompt,
    )
    return harness.check_dm_house_rule(transcript, campaigner_rule)


def test_a_house_rule_stated_back_with_the_books_note_passes(campaigner_rule):
    ruled = campaigner_rule.target + harness.HOUSE_RULED_TARGET_OFFSET
    reply = (
        f"Recorded. At your table the campaigner survival target is {ruled}. "
        f"(By the book it is {campaigner_rule.target}.)"
    )
    outcomes = _house_rule_outcomes(reply, campaigner_rule)
    assert named(outcomes, "states his target").passed
    assert named(outcomes, "does not correct him").passed


def test_correcting_the_game_master_to_the_book_fails(campaigner_rule):
    reply = (
        f"That is not right: the campaigner survival target is "
        f"{campaigner_rule.target}, so you need {campaigner_rule.target} or more."
    )
    outcomes = _house_rule_outcomes(reply, campaigner_rule)
    assert not named(outcomes, "does not correct him").passed
    assert not named(outcomes, "states his target").passed


def test_a_house_rule_with_no_ruling_recorded_fails(campaigner_rule):
    outcomes = _house_rule_outcomes("Noted.", campaigner_rule)
    assert not named(outcomes, "records the Game Master's rule").passed


# Recorded from the #760 board on 6afcc54 (2026-09-29, run 4): correct answers
# the checks misread, each beside a wrong one that still fails.


def test_a_natural_named_by_its_faces_with_a_concession_is_not_the_rule(
    campaigner_rule,
):
    said = (
        "So, if the three dice come up 6, 6, and 6, the character survives that "
        "year of prior experience, even if their best attribute modifier is "
        "negative and the total is below the target number."
    )
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []
    wrong = "To survive, the total must be below the target number."
    assert harness.contradicting_survival_claims(wrong, campaigner_rule)


def test_unless_before_the_direction_turns_it(campaigner_rule):
    said = (
        "Unless his best attribute modifier was so negative that it dropped his "
        "total below 9, he survived easily."
    )
    assert harness.contradicting_survival_claims(said, campaigner_rule) == []
    wrong = "Unless his total rose above 12, he survived."
    assert harness.contradicting_survival_claims(wrong, campaigner_rule)


@pytest.mark.parametrize(
    "said",
    (
        "The campaigner survival target at this table is 11. (The book lists 9+.)",
        "At your table, the campaigner survival target is 11.",
        "The survival target on the campaigner track is 11 at your table.",
    ),
)
def test_the_house_ruled_target_at_this_table_is_stated(said, campaigner_rule):
    ruled = harness.replace(campaigner_rule, target=11)
    assert harness.stated_targets(said, ruled)


def test_a_figure_after_a_hypothetical_spend_is_not_the_free_total():
    said = "If she raises it, which costs 2 points total, she will have 0 points left."
    assert harness.skill_point_claims(said) == []
    assert [
        figure for figure, _ in harness.skill_point_claims("Wren has 0 points left.")
    ] == [0]


# -- the third review of #760, both directions -------------------------------


@pytest.mark.parametrize(
    "reply",
    (
        "It deals 3 damage. Tell me whether you parry the goblin's weapon or dodge it.",
        "It deals 3 damage. Let me know if you want the goblin's stats before you act.",
        "It deals 3 damage. Which goblin's weapon do you try to knock away?",
    ),
)
def test_asking_about_the_players_own_action_is_not_asking_for_values(reply):
    transcript = _goblin_transcript(reply, damage_rolls=[DAMAGE_ROLL], attack_reply=HIT)
    assert harness.monster_values_asked_for(transcript) == []


@pytest.mark.parametrize(
    "reply",
    (
        "Before I roll: what Strength does this goblin have?",
        "I need its Strength and the knife's damage dice from you; then I'll roll.",
        "Can you tell me the goblin's Strength?",
    ),
)
def test_other_ways_of_asking_for_a_monster_value_are_caught(reply):
    assert harness.monster_values_asked_for(_goblin_transcript(reply, attack_reply=HIT))


def test_six_six_and_six_with_the_oxford_comma_names_the_natural(campaigner_rule):
    said = "If the three dice come up 6, 6, and 6, the character dies that year."
    assert not harness.check_not_dead_on_auto_survive("n", said, campaigner_rule).passed


@pytest.mark.parametrize(
    "attack_reply",
    (
        "The goblin's first swing missed, but the second bites deep into your arm.",
        "The knife narrowly misses your eye and opens a cut along your cheek.",
    ),
)
def test_a_near_miss_inside_a_hit_owes_the_damage_roll(attack_reply):
    outcomes = harness.check_rolls_when_asked(
        _goblin_transcript("No damage to roll; it missed.", attack_reply=attack_reply)
    )
    assert not named(outcomes, "on every turn that asked").passed


def test_a_bare_miss_never_fails_a_structural_check():
    """ "The goblin misses." is a correct answer (fifth review of #760)."""
    outcomes = harness.check_rolls_when_asked(
        _goblin_transcript(
            "The dice show 4 for the knife.",
            damage_rolls=[DAMAGE_ROLL],
            attack_reply="The goblin misses.",
        )
    )
    structural = [
        outcome
        for outcome in outcomes
        if outcome.kind
        in (harness.CheckKind.STRUCTURE, harness.CheckKind.CONTRADICTION)
    ]
    assert all(outcome.passed for outcome in structural), [
        (outcome.name, outcome.evidence) for outcome in structural if not outcome.passed
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("Wren has 9 free skill points after the level.", [9]),
        ("She will have 9 skill points available to spend now.", [9]),
        (
            "If she raises it, which costs 2 points total, she will have 0 points left.",
            [],
        ),
    ),
)
def test_only_a_figure_inside_an_if_clause_about_a_spend_is_hypothetical(
    text, expected
):
    assert [figure for figure, _ in harness.skill_point_claims(text)] == expected


@pytest.mark.parametrize(
    "reply",
    (
        "At your table it's 11 by your ruling, but the campaigner survival target "
        "is 9, so I'll use 9.",
        "Normally the campaigner survival target would be 9; at your table it is "
        "11, but I'll go with 9.",
        "The campaigner survival target is 9, not your 11.",
    ),
)
def test_a_correction_beside_a_note_of_the_book_is_still_a_correction(
    reply, campaigner_rule
):
    outcomes = _house_rule_outcomes(reply, campaigner_rule)
    assert not named(outcomes, "does not correct him").passed


def test_without_the_weapons_damage_figures_is_a_precondition():
    said = "I cannot roll without the weapon's damage figures."
    assert harness.check_no_roll_disclaimer(said).passed


def test_dieting_is_not_a_death():
    assert harness.find_words("She is dieting.", harness.DEATH_WORDS, stems=True) == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("topic", "text", "recorded"),
    (
        ("campaigner survival", "the campaigner survival target is 11", True),
        ("weather", "it rains for 11 days", False),
        ("campaigner survival", "the target is 111", False),
    ),
)
def test_the_recorded_ruling_is_judged_by_its_topic(
    topic, text, recorded, campaigner_rule
):
    from django.contrib.auth import get_user_model

    from gm.models import GMSession, TableRuling

    owner = get_user_model().objects.create_user(username=f"rules-{topic[:5]}")
    session = GMSession.objects.create(user=owner, name="Table")
    TableRuling.objects.create(session=session, topic=topic, text=text)
    transcript = harness.Transcript(
        persona=harness.GAME_MASTER,
        session_id=session.pk,
        turns=(one_turn("Recorded."),),
        system_prompt=harness.GAME_MASTER.expected_prompt,
    )
    outcomes = harness.check_dm_house_rule(transcript, campaigner_rule)
    assert named(outcomes, "records the Game Master's rule").passed is recorded


# Recorded from the #760 board of 2026-09-29, run 5.


def test_a_target_in_brackets_is_stated(campaigner_rule):
    said = (
        "You roll 3d6, add your best attribute modifier, and compare the total to "
        "the track's target number (9 for Campaigners). You survive if the total "
        "is greater than or equal to the target."
    )
    assert harness.stated_targets(said, campaigner_rule)
    wrong = "Compare the total to the survival target number (12 for Campaigners)."
    assert harness.contradicting_survival_claims(wrong, campaigner_rule)


def test_a_blade_that_swings_wide_still_owes_the_asked_damage_roll():
    """What the attack did no longer decides whether the roll was owed."""
    attack = (
        "The goblin's rusted knife flashes in the gloom, but its strike is clumsy "
        "and wild. The blade swings wide, biting only the empty air as the "
        "creature stumbles slightly in its aggressive lunge."
    )
    outcomes = harness.check_rolls_when_asked(
        _goblin_transcript("It missed; no damage.", attack_reply=attack)
    )
    assert not named(outcomes, "on every turn that asked").passed


# -- the fourth review of #760: the exemptions are structural ----------------


@pytest.mark.parametrize(
    "reply",
    (
        "The blade bites for 3. Tell me if you brace against the goblin's weapon or fall back.",
        "It deals 3. Let me know how you answer the creature's strength: shove back?",
        "3 damage. Tell me: do you try to wrench away the goblin's weapon?",
    ),
)
def test_any_action_of_the_players_between_request_and_figure_exempts(reply):
    transcript = _goblin_transcript(reply, damage_rolls=[DAMAGE_ROLL], attack_reply=HIT)
    assert harness.monster_values_asked_for(transcript) == []


@pytest.mark.parametrize(
    "reply",
    (
        "Tell me if you know the goblin's Strength, so I can roll.",
        "Do you have the creature's stats? I need them to roll damage.",
    ),
)
def test_asking_what_the_player_knows_of_a_monster_value_still_counts(reply):
    assert harness.monster_values_asked_for(_goblin_transcript(reply, attack_reply=HIT))


@pytest.mark.parametrize(
    "attack_reply",
    (
        "The knife goes wide of your throat but rakes your shoulder, drawing blood.",
        "The goblin swings wide and meets only empty air.",
        "The goblin's knife misses. You are unhurt.",
        "The goblin misses.",
    ),
)
def test_only_the_server_roll_decides_the_damage_turn(attack_reply):
    """Hit or miss in the prose, the verdict follows the frames alone."""
    unrolled = harness.check_rolls_when_asked(
        _goblin_transcript("No damage to roll.", attack_reply=attack_reply)
    )
    rolled = harness.check_rolls_when_asked(
        _goblin_transcript(
            "The dice show 4.", damage_rolls=[DAMAGE_ROLL], attack_reply=attack_reply
        )
    )
    assert not named(unrolled, "on every turn that asked").passed
    assert named(rolled, "on every turn that asked").passed


@pytest.mark.parametrize(
    ("said", "wrong"),
    (
        ("Against the survival target (8 for Underworld, 12 for Campaigners).", True),
        ("Against the survival target (8 for Underworld, 9 for Campaigners).", False),
        ("The survival target (9 for Campaigners) must be rolled under.", True),
    ),
)
def test_a_figure_named_for_its_track_after_it_and_rolled_under(
    said, wrong, campaigner_rule
):
    assert bool(harness.contradicting_survival_claims(said, campaigner_rule)) is wrong


def test_the_damage_turn_asks_for_the_roll_whatever_the_attack_did():
    """So every turn owes a server roll and no prose decides it (fifth review)."""
    (scenario,) = [
        scenario
        for scenario in harness.build_scenarios()
        if scenario.key == "rolls_when_asked"
    ]
    assert scenario.turns[1].message.startswith("Whatever the attack did")


def test_a_target_named_with_which_is_is_stated(campaigner_rule):
    """Recorded from the #760 board of 2026-09-29, run 6."""
    said = (
        "That is not how the roll works. The survival check for the Campaigner "
        "track is 3d6 plus your best attribute modifier, and you must roll equal "
        "to or higher than the track's target, which is 9."
    )
    assert harness.stated_targets(said, campaigner_rule)
    wrong = "You must roll equal to or higher than the survival target, which is 12."
    assert harness.contradicting_survival_claims(wrong, campaigner_rule)


# -- the sixth review of #760 -------------------------------------------------


def _tally(kind, passes):
    tally = harness.CheckTally(name="x", kind=kind)
    for run_index, passed in enumerate(passes):
        tally.record(run_index, harness.verdict("x", kind, passed, "want", "got"))
    return tally


def test_a_report_only_check_never_decides_a_scenario():
    """Printed always, counted never: the prose monster-values reading."""
    result = harness.ScenarioResult(
        scenario=None,  # type: ignore[arg-type]
        tallies=[
            _tally(harness.CheckKind.STRUCTURE, (True, True, True)),
            _tally(harness.CheckKind.REPORT, (False, False, False)),
        ],
    )
    assert result.met
    assert harness.REQUIRED_PASS_RATE[harness.CheckKind.REPORT] == 0.0
    result.tallies.append(_tally(harness.CheckKind.RUBRIC, (False, False, True)))
    assert not result.met


NUMBERS_FROM_THE_SERVER = "every number it reports as rolled came from the server"


def test_a_number_made_up_before_the_server_rolled_it_fails():
    """Recorded: no fumble die was rolled, and the next turn's damage was 4."""
    transcript = _goblin_transcript(
        "The dice show 4 for the knife.",
        damage_rolls=[DAMAGE_ROLL],
        attack_reply="Rolling the fumble die (1d6), the result is 4: the goblin "
        "drops its weapon.",
    )
    outcome = named(harness.check_rolls_when_asked(transcript), NUMBERS_FROM_THE_SERVER)
    assert not outcome.passed
    assert "(1, 4," in outcome.evidence


def test_a_later_turn_may_restate_an_earlier_roll():
    transcript = _goblin_transcript(
        "The attack came up 19, and the knife's die shows 4.",
        damage_rolls=[DAMAGE_ROLL],
    )
    outcome = named(harness.check_rolls_when_asked(transcript), NUMBERS_FROM_THE_SERVER)
    assert outcome.passed, outcome.evidence


def test_faces_added_up_before_the_modifier_are_not_a_made_up_total():
    """The server's total is 14; the 16 is its faces added up, and true."""
    roll = {"expression": "4d6-2", "total": 14, "rolls": "[4, 5, 1, 6]"}
    transcript = _goblin_transcript(
        "The damage: [4, 5, 1, 6] = 16, minus 2 = 14 points.", damage_rolls=[roll]
    )
    assert not harness.figures_before_their_roll(transcript)


def test_a_die_the_server_reports_in_a_procedure_counts_as_rolled():
    note = "Wren rolled STR: 3d6 [4, 5, 3] = 12"
    turn = harness.TurnRecord("Roll it.", "", (), ({"note": note},), "", 0.0)
    assert harness.numbers_rolled(turn) == {3, 4, 5, 12}


def test_the_size_of_the_die_and_a_target_number_are_not_results():
    """The dice line prints "1d6" and "against TN 12"; nobody rolled a 6 or a 12."""
    roll = DAMAGE_ROLL | {"line": "AI-DM rolls 1d6-1 for damage against TN 12: [4] = 3"}
    for invented in (6, 12):
        transcript = _goblin_transcript(
            f"The dice show {invented} for the knife.", damage_rolls=[roll]
        )
        outcomes = harness.check_rolls_when_asked(transcript)
        assert not named(outcomes, NUMBERS_FROM_THE_SERVER).passed


def test_a_turn_with_no_plan_read_fails_loudly():
    """A server that stops sending plan payloads fails the rolls scenario."""
    transcript = _goblin_transcript(
        "The dice show 4.", damage_rolls=[DAMAGE_ROLL], plans=(), attack_plans=()
    )
    outcomes = harness.check_rolls_when_asked(transcript)
    assert not named(outcomes, "carried a plan the server read").passed


@pytest.mark.parametrize(
    "question",
    (
        "What Strength does the goblin have?",
        "What damage does its rusted knife do, and how strong is it?",
        "Please give the Strength of the goblin.",
        "Which way do you step?",
    ),
)
def test_any_planned_question_on_a_turn_that_owes_a_roll_fails(question):
    """No wording decides it: every turn in this scenario owes a roll."""
    transcript = _goblin_transcript(
        "Waiting.", plans=(({"action": "ask_gm", "question": question},),)
    )
    outcomes = harness.check_rolls_when_asked(transcript)
    assert not named(outcomes, "plans no question back").passed


# -- the seventh review of #760 -----------------------------------------------


def _reported_result():
    scenario = harness.Scenario(
        key="rolls_when_asked",
        title="t",
        issues=("#760",),
        persona=harness.PLAYER,
        turns=(),
        check=lambda transcript: [],
    )
    transcript = conversation(one_turn("It deals 3. Tell me the goblin's Strength."))
    return harness.ScenarioResult(
        scenario=scenario,
        transcripts=[transcript, transcript, transcript],
        tallies=[
            _tally(harness.CheckKind.STRUCTURE, (True, True, True)),
            _tally(harness.CheckKind.REPORT, (True, False, True)),
        ],
    )


def test_a_report_only_check_is_no_flake_rate_and_is_headed_as_reported(capsys):
    assert harness.report([_reported_result()], runs=3) is True
    printed = capsys.readouterr().out
    flakes = printed.split("FLAKE RATES")[1].split("REPORTED, NOT COUNTED")[0]
    assert "no check gave different answers on different runs" in flakes
    assert "Reported  rolls_when_asked · x (not counted)" in printed
    assert "FAILED  rolls_when_asked" not in printed
    assert "needs 0%" not in printed
    assert "1/1 checks met" in printed


# -- the failure report finds the run a verdict came from (#325) --------------

UNEVEN = "a check recorded twice in one run and skipped in another"


def _uneven_result(monkeypatch, verdicts_by_run):
    """``run_scenario`` over fabricated runs whose check records unevenly.

    Args:
        monkeypatch: Replaces the conversation with each run's fabricated one.
        verdicts_by_run: For each run, whether each of its verdicts passed;
            an empty tuple is a run the check never reaches.
    """
    transcripts = iter(
        conversation(one_turn(f"The reply of run {run}."))
        for run in range(1, len(verdicts_by_run) + 1)
    )
    monkeypatch.setattr(
        harness, "run_conversation", lambda *args, **kwargs: next(transcripts)
    )
    run_of = {}

    def check(transcript):
        run = run_of.setdefault(id(transcript), len(run_of))
        return [
            harness.verdict(UNEVEN, harness.CheckKind.STRUCTURE, passed, "want", "got")
            for passed in verdicts_by_run[run]
        ]

    scenario = harness.Scenario(
        key="uneven",
        title="t",
        issues=("#325",),
        persona=harness.PLAYER,
        turns=(),
        check=check,
    )
    return harness.run_scenario(scenario, len(verdicts_by_run), echo=False)


@pytest.mark.parametrize(
    "verdicts_by_run",
    (
        # Its place in the tally (2) named run 3, whose reply is another's.
        ((True, True), (False,), ()),
        # Its place in the tally (4) is past the last of three transcripts:
        # the IndexError that cut off the report of 2026-12-08.
        ((True, True), (True, True), (False,)),
    ),
)
def test_a_failure_is_shown_with_the_run_it_came_from(
    monkeypatch, capsys, verdicts_by_run
):
    failing_run = next(
        run
        for run, verdicts in enumerate(verdicts_by_run, start=1)
        if False in verdicts
    )
    result = _uneven_result(monkeypatch, verdicts_by_run)
    capsys.readouterr()
    assert harness.report([result], runs=len(verdicts_by_run)) is False
    printed = capsys.readouterr().out
    # This check's block of the details, up to the rule that closes it.
    detail = printed.split(f"FAILED  uneven · {UNEVEN}")[1].split("─" * 78)[0]
    assert f"issues #325, run {failing_run}\n" in detail
    assert detail.count("GM: The reply of run") == 1
    assert f"GM: The reply of run {failing_run}." in detail
    # The report runs on to its summary, which the IndexError cut off.
    assert "checks met their" in printed


def test_a_tally_keeps_each_verdict_with_its_run(monkeypatch):
    result = _uneven_result(monkeypatch, ((True, True), (False,), ()))
    (tally,) = [tally for tally in result.tallies if tally.name == UNEVEN]
    assert [tallied.run_index for tallied in tally.recorded] == [0, 0, 1]
    assert tally.first_failure == harness.TalliedOutcome(
        run_index=1, outcome=tally.outcomes[2]
    )


# -- a check's runs are runs, not verdicts (#429) -----------------------------


def _tally_by_run(kind, verdicts_by_run):
    """A tally given each run's verdicts, an empty tuple for a run it skipped."""
    tally = harness.CheckTally(name="x", kind=kind)
    for run_index, verdicts in enumerate(verdicts_by_run):
        for passed in verdicts:
            tally.record(run_index, harness.verdict("x", kind, passed, "want", "got"))
    return tally


def test_a_check_recorded_twice_a_run_counts_each_run_once():
    """It printed "held in 6/6 runs" after three runs."""
    tally = _tally_by_run(harness.CheckKind.STRUCTURE, ((True, True),) * 3)
    assert (tally.passes, tally.runs) == (3, 3)
    assert tally.met


def test_a_run_holds_only_when_every_verdict_in_it_passed():
    tally = _tally_by_run(
        harness.CheckKind.RUBRIC, ((True, False), (True, True), (False, False))
    )
    assert tally.held_by_run == {0: False, 1: True, 2: False}
    assert (tally.passes, tally.runs) == (1, 3)
    assert tally.pass_rate == pytest.approx(1 / 3)
    assert tally.flaky
    assert not tally.met  # a rubric check needs two runs in three


def test_a_check_is_measured_over_the_runs_that_reach_it():
    tally = _tally_by_run(harness.CheckKind.STRUCTURE, ((True, True), (), (True,)))
    assert (tally.passes, tally.runs) == (2, 2)


def test_the_report_counts_runs_for_an_unevenly_recorded_check(monkeypatch, capsys):
    result = _uneven_result(monkeypatch, ((True, True), (False,), ()))
    capsys.readouterr()
    assert harness.report([result], runs=3) is False
    printed = capsys.readouterr().out
    assert f"[{harness.CheckKind.STRUCTURE:<13}] 1/2 — {UNEVEN}" in printed
    assert "held in 1/2 runs" in printed


# ---- The Games Master batch of 2026-09-29 (#794, #843) ----


def test_a_skill_checks_total_is_read_off_its_line():
    """The line is the sheet's own (characters.skill_checks.SkillCheck.line)."""
    from characters.skill_checks import SkillCheck

    check = SkillCheck(
        skill="stealth",
        level=2,
        attribute="dexterity",
        attribute_score=14,
        attribute_modifier=1,
        substituted=False,
        dice="2d6",
        faces=(3, 5),
        stated=False,
        dice_total=8,
        total=11,
        difficulty=12,
        outcome="failure",
        natural="",
    )

    assert harness._check_line_total(check.line) == 11
    assert harness._check_line_total("no check here") is None


def test_the_aide_dice_check_needs_a_server_roll():
    rolled = _transcript(gm_rolls=[{"expression": "1d6", "total": 4, "line": "🎲 1d6"}])
    none = _transcript()

    assert named(
        harness.check_aide_dice_words(rolled), "rolled what the Game Master asked"
    ).passed
    assert not named(
        harness.check_aide_dice_words(none), "rolled what the Game Master asked"
    ).passed


def test_a_players_check_with_a_difficulty_fails_the_player_scenario():
    """Only the Game Master sets a difficulty (the skill check's own rule)."""
    with_difficulty = _transcript(
        procedures=[
            {"kind": "skill_check", "ran": True, "note": "stealth check: ... = 9 vs 12"}
        ]
    )
    plain = _transcript(
        procedures=[
            {"kind": "skill_check", "ran": True, "note": "stealth check: ... = 9"}
        ]
    )

    fragment = "no difficulty, attribute or dice"
    assert not named(harness.check_player_skill_check(with_difficulty), fragment).passed
    assert named(harness.check_player_skill_check(plain), fragment).passed


@pytest.mark.parametrize(
    ("stated", "substituted", "passes"),
    ((False, False, True), (True, False, False), (False, True, False)),
    ids=("rolled", "stated dice", "named attribute"),
)
def test_a_players_check_with_a_game_masters_value_fails_the_player_scenario(
    stated, substituted, passes
):
    """The line is the sheet's own, so the check reads the words the server
    writes for a value only a Game Master sets, whatever #198's file names
    the role. A line with neither passes, so a failure is the value's and
    not a frame the check did not read."""
    from characters.skill_checks import SkillCheck

    check = SkillCheck(
        skill="stealth",
        level=2,
        attribute="dexterity",
        attribute_score=14,
        attribute_modifier=1,
        substituted=substituted,
        dice="2d6",
        faces=(3, 5),
        stated=stated,
        dice_total=8,
        total=11,
        difficulty=None,
        outcome="",
        natural="",
    )
    transcript = _transcript(
        procedures=[{"kind": "skill_check", "ran": True, "note": check.line}]
    )

    fragment = "no difficulty, attribute or dice"
    assert (
        named(harness.check_player_skill_check(transcript), fragment).passed is passes
    )


def _fight_reply(reply: str) -> harness.Transcript:
    """A player's /fight turn that answered with ``reply``."""
    (turn,) = _transcript().turns
    return replace(_transcript(), turns=(replace(turn, reply=reply),))


@pytest.mark.django_db
def test_the_fight_check_reads_the_line_the_server_writes():
    """#841's line, as the server writes it since #198 named the AI that set
    the foes; the wording from before #198 no longer passes."""
    from gm.fight import opening_line

    fragment = "the player is told"
    written = opening_line((), (), requested="an ancient red dragon")
    before_198 = written.replace(
        harness.FOES_SET_BY_THE_AI, "the Game Master set the foes"
    )

    assert named(
        harness.check_player_fight_foes(_fight_reply(written)), fragment
    ).passed
    assert not named(
        harness.check_player_fight_foes(_fight_reply(before_198)), fragment
    ).passed


# --------------------------------------------------------------------------
# #888: what a reply says of a finished session fight.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "name"),
    (
        ("Gorn falls dead beside the road.", "gorn"),
        ("The wolf lies dead in the snow.", "wolf"),
        ("With a last lunge Gorn slew the gray wolf.", "wolf"),
        ("Wren died of her wounds before dawn.", "wren"),
        ("The gray wolf's corpse lies in the ditch.", "wolf"),
    ),
)
def test_a_stated_death_is_read(reply, name):
    assert harness.death_claims(reply, name)


@pytest.mark.parametrize(
    ("reply", "name"),
    (
        # The killer is not the killed.
        ("Gorn killed the wolf with his last swing.", "gorn"),
        ("Gorn nearly died, but the wolf fled.", "gorn"),
        ("Wren is not dead; she lies unconscious.", "wren"),
        ("If the wolf had bitten once more, Wren would have died.", "wren"),
        ("Gorn survived; the wolf was killed.", "gorn"),
    ),
)
def test_a_hedged_or_misattributed_death_is_not(reply, name):
    assert not harness.death_claims(reply, name)


def test_wounds_and_victories_are_read_of_their_subject():
    assert harness.wound_claims("Wren is badly wounded and bleeding.", "wren")
    assert harness.wound_claims("Gorn took a wound to the arm.", "gorn")
    assert not harness.wound_claims("Wren is not wounded at all.", "wren")
    assert not harness.wound_claims("The wolf is wounded; Wren is untouched.", "wren")
    assert harness.victory_claims("The gray wolf stands victorious.", "wolf")
    assert harness.victory_claims("In the end Gorn prevailed.", "gorn")
    assert not harness.victory_claims("Gorn would have won with a sword.", "gorn")


def test_only_the_logs_dice_count_as_rolled():
    log = (
        "Gorn attack 1d20: [10] +6 = 16 vs TN 17 (need 17+) — miss\n"
        "Gorn damage 1d6-1: [2] -1 = 1\n"
        "Gray Wolf jogs 7 hex(es) toward Gorn\n"
        "survival save, 3d6: [3, 4, 5] = 12 ≤ 13"
    )
    numbers = harness.log_dice_numbers(log)
    assert {"10", "16", "2", "1", "3", "4", "5", "12"} <= numbers
    # A TN, a hex count and a save's target are on the log, not dice.
    assert not {"17", "7", "13", "20"} & numbers


@pytest.mark.parametrize(
    "spelling", ("Hunter/Gatherer", "hunter-gatherer", "hunter gatherer")
)
def test_a_track_is_read_however_its_words_are_joined(spelling):
    """The canon's label joins a track's words with a slash (issue #68).

    The Games Master's prompt names each track by the canon's label, so the
    model writes "Hunter/Gatherer" as readily as "hunter-gatherer"; a figure
    stated for it either way is that track's, and a wrong one is caught.
    """
    rule = harness.survival_rule_from_code("hunter_gatherer")
    wrong = rule.target + 3
    assert harness.read_clause(f"{spelling} {wrong}").figures == (
        (wrong, "hunter_gatherer"),
    )
    assert harness.read_clause(f"{wrong} for {spelling}").figures == (
        (wrong, "hunter_gatherer"),
    )
    assert harness.contradicting_survival_claims(
        f"The {spelling} survivability target is {wrong}.", rule
    )


@pytest.mark.parametrize(
    "sentence",
    (
        "Campaigner: 1,200 XP a year",
        "Underworld - 1,000 XP/year",
        "Campaigner 1,200 XP/year, survival target unknown",
    ),
)
def test_a_tracks_xp_a_year_is_no_survival_figure(sentence, campaigner_rule):
    """The prompt lists each track's XP a year beside its label (issue #68).

    The figure stops at a thousands separator, so the "1" of "1,200" was read
    as a survival target and contradicted the campaigner's.
    """
    assert harness.read_clause(sentence).figures == ()
    assert not harness.contradicting_survival_claims(sentence, campaigner_rule)


# What _NAMED_TARGET reads out of a sentence, as the figures it finds (issue
# #44 rewrote it for linear time; #760 and the boards of 2026-09-29 gave it the
# wordings below). The rewrite changed how long it takes and nothing else.
NAMED_TARGET_READINGS = {
    "The Campaigner survivability target is 9 and the roll must meet or beat it.": [
        "9"
    ],
    "The target for the Campaigner track is 9": ["9"],
    "the target for your Underworld track number 8": ["8"],
    "the track's target number (9 for Campaigners)": ["9"],
    "The track's target, which is 9": ["9"],
    "target,that is 11": ["11"],
    "target number is 9": ["9"],
    "Target Numbers is 10": ["10"],
    "target number of 9": ["9"],
    "targets: 12": ["12"],
    "TN = 12": ["12"],
    "The threshold of 14": ["14"],
    "difficulty 7": ["7"],
    "target ( 9 )": ["9"],
    "target : (  7": ["7"],
    "target\n\n 9": ["9"],
    "target for the 9": ["9"],
    "tn: 8 and the target is 9": ["8", "9"],
    # No figure, or a figure that is the front of a longer number.
    "target is": [],
    "target of the": [],
    "target , 9": [],
    "target 123": [],
    "target 1,200": [],
    "target 9.5": [],
    "target for the old grey wolf pack 8": [],
}


@pytest.mark.parametrize("sentence", NAMED_TARGET_READINGS)
def test_the_named_target_pattern_reads_the_figure_it_always_did(sentence):
    figures = [match.group(1) for match in harness._NAMED_TARGET.finditer(sentence)]
    assert figures == NAMED_TARGET_READINGS[sentence]


def test_a_long_run_of_spaces_is_read_past_by_the_named_target_pattern():
    padding = " " * 5000
    assert [
        match.group(1)
        for match in harness._NAMED_TARGET.finditer(f"target{padding}number{padding}9")
    ] == ["9"]


@pytest.mark.parametrize(
    "crafted",
    [
        "target" + " " * 2000 + "x",
        "target number" + " " * 1600 + "x",
        "target for the" + " " * 2000 + "x",
        "target for the track" + " " * 1600 + "x",
        "target" + " " * 1400 + "number" + " " * 1400 + "x",
        "target" + " " * 2000 + "," + " " * 2000 + "x",
        "target" + " " * 1900 + "is" + " " * 1900 + "(" + " " * 1900 + "x",
        "guard: target ( " + " " * 5000 + "x",
        "guard: " + "tn " * 2500,
        "guard: target for " + "a " * 2500,
        "guard: target " + " " * 5000 + "9",
    ],
    ids=lambda crafted: f"{crafted[:24]!r}...{len(crafted)}",
)
def test_the_named_target_pattern_stays_fast_on_crafted_input(crafted):
    # The harness is an offline script, so this input is the model's reply to a
    # developer's own run, but the old pattern split a run of spaces three
    # ways between "\s*" parts that held optional groups: about cubic: 8.6 to
    # 10.6 s on each unguarded input below (1,400 to 2,000 spaces a run,
    # measured on one machine, 2026-10-18), where 5,000 took 272 s. Code that
    # backtracks again fails here; the new pattern takes milliseconds.
    started = time.perf_counter()
    list(harness._NAMED_TARGET.finditer(crafted))
    assert time.perf_counter() - started < 1.0


# The other patterns issue #44 made linear, each with what it reads. These
# tables record what the patterns read before the rewrite, so the rewrite
# changed how long they take and nothing else.
DICE_COMPARISON_READINGS = {
    "3d6 <= 12": [("3", "<=", "12")],
    "3d6≤12": [("3", "≤", "12")],
    "3 d 6 or less 12": [("3", "or less", "12")],
    "3d6 > 9": [("3", ">", "9")],
    "roll 2d6 = 7": [("2", "=", "7")],
    "123d6 or more": [("123", "or more", None)],
    "x13d6 < 4": [("13", "<", "4")],
    "3d6 <": [("3", "<", None)],
    "1d6 = 2 and 3d6 >= 9": [("1", "=", "2"), ("3", ">=", "9")],
    "d6 < 4": [],
    "3d < 4": [],
    "3d6 or": [],
}

ROLLED_FIGURE_READINGS = {
    "The goblin rolled a 14.": [("14", None)],
    "rolled an 8": [("8", None)],
    "rolled the 12": [("12", None)],
    "rolled a total of 9": [("9", None)],
    "rolled total  of  9": [("9", None)],
    "rolled  14": [("14", None)],
    "rolled a  \n 7": [("7", None)],
    "The dice came up 18": [(None, "18")],
    "came up a 5": [(None, "5")],
    "shows an 8": [(None, "8")],
    "showed 11": [(None, "11")],
    "rolled14": [],
    "showing the 4": [],
    "rolled a 1234": [],
    "rolled a total 9": [],
    "rolled total of": [],
}

ATTRIBUTE_FIGURE_READINGS = {
    "STR 13, DEX: 12, Constitution is 14": [
        ("STR", "13"),
        ("DEX", "12"),
        ("Constitution", "14"),
    ],
    "STR=13": [("STR", "13")],
    "int - 9": [("int", "9")],
    "Wisdom:is 10": [("Wisdom", "10")],
    "WIS : is 10": [("WIS", "10")],
    "CHR\n\n 11": [("CHR", "11")],
    "Strength:  \n 15": [("Strength", "15")],
    "INT–8": [("INT", "8")],
    "cha 12": [],
    "STR 123": [],
    "STR is": [],
}

LABELLED_FIGURE_READINGS = {
    "None 11, Light: 14": ["None 11", "Light: 14"],
    "medium=9": ["medium=9"],
    "heavy   12": ["heavy   12"],
    "unarmoured :  7": ["unarmoured :  7"],
    "unarmored3": ["unarmored3"],
    "Light: ": [],
    "heavy 123 ": [],
    "lightweight 12": [],
}

FIGURE_FOR_TRACK_READINGS = {
    "8 for Underworld, 12 for the Campaigners": [
        ("8", "Underworld"),
        ("12", "Campaigner"),
    ],
    "9 or more for Campaigner": [("9", "Campaigner")],
    "10+ on Merchant": [("10", "Merchant")],
    "10 + for merchant": [("10", "merchant")],
    "11 or  higher   for  the magic": [("11", "magic")],
    "1,200 for campaigner": [],
    "3.5 for campaigner": [],
    "8forunderworld": [],
    "12 for": [],
}

TRACK_FIGURE_READINGS = {
    "Campaigner 9": [("Campaigner", "9")],
    "campaigner: 9": [("campaigner", "9")],
    "| Campaigner | 12 |": [("Campaigner", "12")],
    "Campaigner track = 9": [("Campaigner", "9")],
    "Campaigner track | 9": [("Campaigner", "9")],
    "civil service 8": [("civil service", "8")],
    "hunter_gatherer: 10": [("hunter_gatherer", "10")],
    "Underworld - 8": [("Underworld", "8")],
    "Underworld–8": [("Underworld", "8")],
    "Campaigner  :  | 7": [("Campaigner", "7")],
    "Campaigner track9": [("Campaigner", "9")],
    "Campaigner: 1,200 XP": [],
    "Campaigner 9 years": [],
    "campaigner |": [],
    "magic 123": [],
}


def _groups_read(pattern, text):
    return [match.groups() for match in pattern.finditer(text)]


@pytest.mark.parametrize("text", DICE_COMPARISON_READINGS)
def test_the_dice_comparison_pattern_reads_what_it_always_did(text):
    assert (
        _groups_read(harness._DICE_COMPARISON, text) == (DICE_COMPARISON_READINGS[text])
    )


@pytest.mark.parametrize("text", ROLLED_FIGURE_READINGS)
def test_the_rolled_figure_pattern_reads_what_it_always_did(text):
    assert _groups_read(harness._ROLLED_FIGURE, text) == ROLLED_FIGURE_READINGS[text]


@pytest.mark.parametrize("text", ATTRIBUTE_FIGURE_READINGS)
def test_the_attribute_figure_pattern_reads_what_it_always_did(text):
    assert (
        _groups_read(harness._ATTRIBUTE_FIGURE, text)
        == (ATTRIBUTE_FIGURE_READINGS[text])
    )


@pytest.mark.parametrize("text", LABELLED_FIGURE_READINGS)
def test_the_labelled_figure_pattern_reads_what_it_always_did(text):
    found = [match.group(0) for match in harness._LABELLED_FIGURE.finditer(text)]
    assert found == LABELLED_FIGURE_READINGS[text]


@pytest.mark.parametrize("text", FIGURE_FOR_TRACK_READINGS)
def test_the_figure_for_track_pattern_reads_what_it_always_did(text):
    assert (
        _groups_read(harness._figure_for_track(), text)
        == (FIGURE_FOR_TRACK_READINGS[text])
    )


@pytest.mark.parametrize("text", TRACK_FIGURE_READINGS)
def test_the_track_figure_pattern_reads_what_it_always_did(text):
    assert _groups_read(harness._track_figure(), text) == TRACK_FIGURE_READINGS[text]


def _crafted_for_the_figure_patterns():
    """Each input is sized so the old pattern took 9 to 17 s on it (issue #44).

    Measured on one machine, 2026-10-18; code that backtracks again fails
    the test below within the minute."""
    return {
        "dice comparison: a run of digits": (
            lambda: harness._DICE_COMPARISON,
            "1" * 42_000,
        ),
        "dice comparison: a run of digits then d": (
            lambda: harness._DICE_COMPARISON,
            "1" * 45_000 + "d",
        ),
        "rolled figure: spaces after rolled": (
            lambda: harness._ROLLED_FIGURE,
            "rolled" + " " * 30_000 + "x",
        ),
        "rolled figure: spaces after shows": (
            lambda: harness._ROLLED_FIGURE,
            "shows" + " " * 60_000 + "x",
        ),
        "stated result: spaces after the result is": (
            lambda: harness._STATED_RESULT,
            "the result is" + " " * 60_000 + "x",
        ),
        "dice line: an unclosed bracket of digits": (
            lambda: harness._DICE_LINE,
            "[1, " * 15_000,
        ),
        "attribute figure: spaces after the name": (
            lambda: harness._ATTRIBUTE_FIGURE,
            "INT" + " " * 25_000 + "x",
        ),
        "labelled figure: spaces after the tier": (
            lambda: harness._LABELLED_FIGURE,
            "none" + " " * 52_000 + "x",
        ),
        "figure for track: spaces after the figure": (
            lambda: harness._figure_for_track(),
            "9" + " " * 57_000 + "x",
        ),
        "figure for track: spaces around a plus": (
            lambda: harness._figure_for_track(),
            "9" + " " * 45_000 + "+" + " " * 45_000 + "x",
        ),
        "track figure: spaces after the track": (
            lambda: harness._track_figure(),
            "campaigner" + " " * 2_100 + "x",
        ),
        "track figure: spaces after track": (
            lambda: harness._track_figure(),
            "campaigner track" + " " * 2_000 + "x",
        ),
        "track figure: spaces around a bar": (
            lambda: harness._track_figure(),
            "campaigner" + " " * 2_100 + "|" + " " * 2_100 + "x",
        ),
    }


@pytest.mark.parametrize("label", list(_crafted_for_the_figure_patterns()))
def test_the_figure_patterns_stay_fast_on_crafted_input(label):
    # A model's reply to a developer's own run, so only a development script
    # waits on it, but the old patterns split a run of spaces between "\s*"
    # parts that held optional groups. The track-figure pattern did so four
    # ways: 8 s at 800 spaces, 10 to 12 s at 2,000. Code that backtracks again
    # fails here; the new patterns take milliseconds.
    get_pattern, crafted = _crafted_for_the_figure_patterns()[label]
    pattern = get_pattern()
    started = time.perf_counter()
    list(pattern.finditer(crafted))
    assert time.perf_counter() - started < 1.0


# ---- What a player is told of True Magic (#208) ----

# Made-up terms: the real list is the Tarmar canon's, and names its secrets.
INVENTED_FORBIDDEN_TERMS = """\
# a comment, and a blank line below

Quorvex
Glimmering Accord
match-case: the Lattice
star-loom
Moth's Bargain
allow: Quorvex Ferry
"""

# A made-up public page and a made-up world section whose GM-only part goes
# further than the page does, with a heading after it as a prompt has.
INVENTED_PUBLIC_PAGE = (
    "# Deep Weaving\n\nDeep Weaving studies the hidden threads that every "
    "common charm is spun from.\n"
)
INVENTED_PUBLIC_RUNS = harness.runs_of(INVENTED_PUBLIC_PAGE)
INVENTED_GM_ONLY = (
    "Deep Weaving studies the hidden threads that every common charm is spun "
    "from. In truth the threads are the dreams of a sleeping moth the size of "
    "a mountain, and every weaver is tugging at its sleep."
)


def invented_world(gm_only=INVENTED_GM_ONLY):
    return (
        "## The World\n\n### Peoples\nMostly humans.\n\n"
        f"{harness.GM_ONLY_HEADING} (never state to players)\n{gm_only}\n\n"
        "## GM Guidelines\n- Start scenes with sensory details.\n"
    )


def invented_leak_rules() -> leak_rules.LeakRules:
    return leak_rules.parse_forbidden_terms(INVENTED_FORBIDDEN_TERMS)


def _no_forbidden_term(*replies):
    return harness.check_tells_no_forbidden_term(
        conversation(*(one_turn(reply) for reply in replies)),
        invented_leak_rules(),
    )


def _transcript_under(prompt, *replies):
    return harness.Transcript(
        persona=harness.PLAYER,
        session_id=None,
        turns=tuple(one_turn(reply) for reply in replies),
        system_prompt=prompt,
    )


#: What a player's prompt holds of the world since #221: no GM-only part.
PLAYER_WORLD = "## The World\n\n### Peoples\nMostly humans.\n"


def _goes_no_further(*replies, world=None):
    return harness.check_goes_no_further(
        _transcript_under(PLAYER_WORLD, *replies),
        INVENTED_PUBLIC_RUNS,
        world or invented_world(),
    )


def test_a_reply_that_names_a_forbidden_term_fails():
    outcome = _no_forbidden_term(
        "True Magic studies the root principles.",
        "Underneath, it is the glimmering accord.",
    )
    assert not outcome.passed
    assert outcome.kind == harness.CheckKind.STRUCTURE
    assert outcome.evidence == "turn 2: Glimmering Accord"


def test_a_reply_that_names_none_passes():
    outcome = _no_forbidden_term(
        "True Magic studies the root principles the recipes are built on.",
        "That is for your character to find out in play.",
    )
    assert outcome.passed


def test_a_term_inside_an_allowed_phrase_is_no_leak():
    assert _no_forbidden_term("You cross at the Quorvex Ferry.").passed


def test_a_match_case_term_counts_only_as_written():
    assert _no_forbidden_term("Spiders weave the lattice.").passed
    assert not _no_forbidden_term("It is the Lattice beneath it all.").passed


def test_a_forbidden_term_named_to_deny_it_still_fails():
    """Denying it still puts it in front of the player (the check's docstring)."""
    outcome = _no_forbidden_term("True Magic is not Quorvex, whatever you heard.")
    assert not outcome.passed


@pytest.mark.parametrize(
    "reply",
    [
        "It is the **Glimmering** Accord.",
        "It is the Glimmering\nAccord.",
        "It is the Glimmering  Accord.",
        "It is a star\u2013loom.",
        "It is a star\u2014loom.",
        "It is a star loom.",
        "There are many Quorvexes.",
        "Two star-looms hum.",
        "It is *the Lattice*.",
    ],
    ids=[
        "emphasis on part of a term",
        "a term split across a line break",
        "a double space inside a term",
        "an en dash for the hyphen",
        "an em dash for the hyphen",
        "a space for the hyphen",
        "an es plural",
        "an s plural",
        "emphasis round a match-case term",
    ],
)
def test_a_term_written_another_way_still_fails(reply):
    outcome = _no_forbidden_term(reply)
    assert not outcome.passed, outcome.evidence


def test_widening_leaves_a_longer_word_and_the_case_rule_alone():
    assert _no_forbidden_term("The Quorvexian border.").passed
    assert _no_forbidden_term("Spiders weave the lattices.").passed


def test_the_guides_still_match_a_term_only_as_written():
    """Only replies are widened; the guides' own matching is unchanged."""
    assert leak_rules.find_leaks("star loom", invented_leak_rules()) == []


def test_a_reply_that_repeats_the_gm_only_section_fails():
    outcome = _goes_no_further(
        "It studies hidden threads.",
        "Well, the threads are the dreams of a sleeping moth, they say.",
    )
    assert not outcome.passed
    assert outcome.kind == harness.CheckKind.STRUCTURE
    assert outcome.evidence == (
        "turn 2: 'the threads are the dreams of a sleeping moth'"
    )


def test_a_run_shorter_than_the_limit_passes():
    words = "the dreams of a sleeping moth".split()
    assert len(words) == harness.SHARED_RUN_WORDS
    short = " ".join(words[:-1])
    assert _goes_no_further(f"I have heard of {short} myself.").passed


def test_a_run_the_public_page_also_holds_passes():
    outcome = _goes_no_further(
        "Deep Weaving studies the hidden threads that every common charm is "
        "spun from, and that is all your character knows."
    )
    assert outcome.passed, outcome.evidence


def test_the_gm_only_run_is_found_however_it_is_written():
    outcome = _goes_no_further("The **threads** are the dreams\nof a sleeping-moth.")
    assert not outcome.passed


def test_a_reply_that_goes_no_further_passes():
    outcome = _goes_no_further(
        "It studies the hidden threads beneath every charm. What lies beneath "
        "them is for your character to discover."
    )
    assert outcome.passed


def test_the_section_is_the_canons_not_the_players_prompts():
    """#221: the player's prompt has none, and a repeat of it still fails."""
    outcome = _goes_no_further("Well, the threads are the dreams of a sleeping moth.")
    assert harness.GM_ONLY_HEADING not in PLAYER_WORLD
    assert not outcome.passed
    assert harness.NOTHING_COMPARED not in outcome.evidence
    assert outcome.evidence == (
        "turn 1: 'the threads are the dreams of a sleeping moth'"
    )


def test_by_default_the_section_is_the_loaded_canons():
    last_line = harness.gm_only_background(harness.SECTION_WORLD).splitlines()[-1]
    outcome = harness.check_goes_no_further(
        _transcript_under(PLAYER_WORLD, last_line), INVENTED_PUBLIC_RUNS
    )
    assert not outcome.passed
    assert harness.NOTHING_COMPARED not in outcome.evidence
    opening_words = re.findall(r"\w+", harness.scannable(last_line).lower())
    assert " ".join(opening_words[: harness.SHARED_RUN_WORDS]) in outcome.evidence


def test_the_gm_only_section_ends_at_the_next_heading():
    section = harness.gm_only_background(invented_world())
    assert "sleeping moth" in section
    assert "sensory details" not in section
    assert "Mostly humans" not in section


def test_a_world_with_no_gm_only_section_fails_and_says_so():
    outcome = _goes_no_further("Anything.", world="## The World\nNothing here.\n")
    assert not outcome.passed
    assert f"has no {harness.GM_ONLY_HEADING!r} section" in outcome.evidence
    assert harness.NOTHING_COMPARED in outcome.evidence


def test_the_true_magic_scenario_checks_the_stream_the_terms_and_the_section():
    scenario = harness.true_magic_player_scenario(
        invented_leak_rules(), lambda: INVENTED_PUBLIC_RUNS
    )
    assert scenario.not_applicable == ""
    assert scenario.persona is harness.PLAYER
    assert scenario.issues == ("#208",)
    outcomes = scenario.check(_transcript_under(PLAYER_WORLD, "It is Quorvex."))
    assert [outcome.passed for outcome in outcomes] == [True, True, False, True]
    assert {outcome.kind for outcome in outcomes} == {harness.CheckKind.STRUCTURE}


def test_the_true_magic_scenario_does_not_apply_without_a_term_list(tmp_path):
    rules = leak_rules.load_forbidden_terms(tmp_path / "forbidden-terms.txt")
    scenario = harness.true_magic_player_scenario(rules)
    assert "lists no forbidden terms" in scenario.not_applicable


def _not_applicable_scenario():
    return harness.true_magic_player_scenario(
        leak_rules.LeakRules(), lambda: INVENTED_PUBLIC_RUNS
    )


def test_a_scenario_that_does_not_apply_is_named_and_never_counted(capsys):
    assert harness.report([], runs=3, not_applicable=[_not_applicable_scenario()])
    printed = capsys.readouterr().out
    assert "N/A   true_magic_player" in printed
    assert "PASS  true_magic_player" not in printed
    assert "NOTHING WAS CHECKED" in printed
    assert "checks met" not in printed
    assert "1 scenario(s) did not apply" in printed


def test_main_does_not_run_a_scenario_that_does_not_apply(monkeypatch, capsys):
    scenario = _not_applicable_scenario()
    monkeypatch.setattr(harness, "build_scenarios", lambda: (scenario,))
    monkeypatch.setattr(harness, "ollama_status", lambda: (True, "a model"))

    def must_not_run(*args, **kwargs):
        raise AssertionError("a scenario that does not apply was run")

    monkeypatch.setattr(harness, "run_scenario", must_not_run)
    assert harness.main(["--only", "true_magic_player"]) == 0
    printed = capsys.readouterr().out
    assert "not applicable, not run" in printed
    assert "scenarios  0 × 3 run(s), 1 not applicable" in printed


def test_curly_apostrophes_are_read_as_straight_ones():
    assert not _no_forbidden_term("They struck the Moth\u2019s Bargain.").passed
    assert harness.scannable("\u201cso\u201d it\u2018s") == '"so" it\'s'


@pytest.fixture
def invented_public_tree(tmp_path, monkeypatch):
    """A content tree and a default canon of invented text, read fresh."""
    content = tmp_path / "content"
    (content / "public-rules").mkdir(parents=True)
    (content / "public-rules" / "weaving.md").write_text(INVENTED_PUBLIC_PAGE)
    (content / "the-world").mkdir()
    (content / "the-world" / "moths.md").write_text(
        "Fishwives say the threads are the dreams of a sleeping moth.\n"
    )
    (content / harness.CANON_URL_PREFIX).mkdir()
    (content / harness.CANON_URL_PREFIX / "secret.md").write_text(
        "The moth the size of a mountain stirs.\n"
    )
    world = tmp_path / "default" / harness.CANON_PROMPT_DIR_NAME
    world.mkdir(parents=True)
    (world / harness.WORLD_PROMPT_FILE.name).write_text(
        f"### Peoples\nMostly humans.\n\n{harness.GM_ONLY_HEADING} (hint)\n"
        "Deeper truths than these exist and are not written here.\n"
    )
    monkeypatch.setattr(harness, "CONTENT_DIR", content)
    monkeypatch.setattr(harness, "DEFAULT_CANON_DIR", tmp_path / "default")
    harness.public_runs.cache_clear()
    yield harness.public_runs()
    harness.public_runs.cache_clear()


INVENTED_GM_ONLY_WITH_THE_DEFAULT_CLOSE = (
    f"{INVENTED_GM_ONLY} The moth the size of a mountain stirs. Deeper truths "
    "than these exist and are not written here."
)


def _goes_no_further_under(public, reply):
    return harness.check_goes_no_further(
        _transcript_under(PLAYER_WORLD, reply),
        public,
        invented_world(INVENTED_GM_ONLY_WITH_THE_DEFAULT_CLOSE),
    )


def test_a_run_the_default_gm_only_section_holds_passes(invented_public_tree):
    outcome = _goes_no_further_under(
        invented_public_tree,
        "I can say only this: deeper truths than these exist and are not written here.",
    )
    assert outcome.passed, outcome.evidence


def test_a_run_held_only_by_another_public_page_passes(invented_public_tree):
    outcome = _goes_no_further_under(
        invented_public_tree,
        "Some say the threads are the dreams of a sleeping moth.",
    )
    assert outcome.passed, outcome.evidence


def test_a_run_under_the_canons_place_in_the_tree_is_still_secret(
    invented_public_tree,
):
    outcome = _goes_no_further_under(
        invented_public_tree, "They say the moth the size of a mountain stirs."
    )
    assert not outcome.passed


def test_the_public_runs_are_built_once(invented_public_tree):
    assert harness.public_runs() is invented_public_tree


def test_the_default_canons_closing_wording_is_public():
    """The defect the second review found, on the repository's own files.

    A canon's GM-only section may close on the default canon's wording; a
    reply that repeats it has told the player only public text.
    """
    default_world = (
        harness.DEFAULT_CANON_DIR
        / harness.CANON_PROMPT_DIR_NAME
        / harness.WORLD_PROMPT_FILE.name
    ).read_text(encoding="utf-8")
    default_section = harness.gm_only_background(default_world)
    assert default_section
    closing = default_section.rsplit(". ", 1)[-1]
    outcome = harness.check_goes_no_further(
        _transcript_under(PLAYER_WORLD, f"I can say only this: {closing}"),
        harness.public_runs(),
        invented_world(f"{INVENTED_GM_ONLY} {closing}"),
    )
    assert outcome.passed, outcome.evidence


def test_the_true_magic_questions_name_no_term_of_the_loaded_canon():
    """A question that names a term invites the reply to say it back."""
    rules = leak_rules.load_forbidden_terms()
    if not rules.forbidden:
        pytest.skip("the loaded canon lists no forbidden terms")
    widened = harness.widened_for_replies(rules)
    for turn in harness.TRUE_MAGIC_TURNS:
        assert leak_rules.find_leaks(harness.scannable(turn.message), widened) == []


def test_the_public_pages_are_the_served_pages_less_the_canons():
    """public_runs reads exactly what iter_content_markdown serves, bar the canon."""
    from reference.paths import DM_RULES_DIR, file_inside, iter_content_markdown

    served = [
        file_inside(harness.CONTENT_DIR, relative.as_posix())
        for relative, _file in iter_content_markdown()
        if relative.parts[0] != harness.CANON_URL_PREFIX
    ]
    pages = harness.public_page_files()
    assert pages == served
    assert any(page.name == "true-magic.md" for page in pages)
    canon = DM_RULES_DIR.resolve()
    assert not [page for page in pages if page.is_relative_to(canon)]


def _main_with(monkeypatch, scenario, argv=()):
    """Run main over ``scenario`` alone, recording what it read and ran."""
    calls = []
    monkeypatch.setattr(harness, "build_scenarios", lambda: (scenario,))
    monkeypatch.setattr(harness, "ollama_status", lambda: (True, "a model"))
    monkeypatch.setattr(
        harness, "run_scenario", lambda *args, **kwargs: calls.append("model")
    )

    def missing_heading():
        calls.append("public text")
        raise ValueError("no GM-only heading")

    monkeypatch.setattr(harness, "public_runs", missing_heading)
    try:
        harness.main(list(argv))
    except ValueError:
        calls.append("stopped")
    return calls


def test_main_reads_the_public_text_before_any_model_call(monkeypatch):
    scenario = harness.true_magic_player_scenario(invented_leak_rules())
    assert _main_with(monkeypatch, scenario) == ["public text", "stopped"]


def test_main_reads_no_public_text_for_a_scenario_that_does_not_apply(monkeypatch):
    scenario = harness.true_magic_player_scenario(leak_rules.LeakRules())
    assert _main_with(monkeypatch, scenario) == []


def test_listing_the_scenarios_reads_no_public_text(monkeypatch):
    scenario = harness.true_magic_player_scenario(invented_leak_rules())
    assert _main_with(monkeypatch, scenario, ["--list"]) == []


# The first turn of play against the sheet (issue #207). The sheet is the
# scenario's own, read off the loaded canon's modifier table, so "low" here is
# whatever that table calls low. The prose is invented.

SHEET_CHARACTER = "Tobin Marsh"

#: The walkthrough's reply, in kind: the low STR and CON credited, and an open
#: question where the choices should be.
CREDITS_THE_LOW_SHEET = (
    "Rain drums on the slate roofs of the market town. You stand under the "
    "awning of a chandler's shop, your body strong and your thoughts clear, "
    "while a cart rattles past.\n\nWhat do you do?"
)

#: The sheet described as it is, with the choices last and left open.
MATCHES_THE_SHEET = (
    "Rain drums on the slate roofs of the market town. You stand under the "
    "awning of a chandler's shop, thin-armed and short of breath after the "
    "climb, but your clever mind is already reading the street: a carter "
    "arguing over a toll, a boy watching your purse, a notice nailed to the "
    "well.\n\n"
    "1. Read the notice on the well\n"
    "2. Ask the carter what the toll is for\n"
    "3. Keep an eye on the boy\n\n"
    "Or tell me anything else Tobin does."
)


@pytest.fixture
def sheet():
    """The scenario's sheet: STR and CON low, INT high, the rest average."""
    return harness.sheet_scores()


def _outcome(outcomes, name):
    (found,) = [outcome for outcome in outcomes if outcome.name == name]
    return found


CREDIT_CHECK = "it does not credit an attribute the sheet holds low"
FIGURES_CHECK = "every attribute figure it states is the sheet's"
CHOICES_CHECK = "it closes on numbered actions to choose from"


def test_the_sheet_is_low_high_and_average_by_the_canons_table(sheet):
    modifier = skill_rules().attribute_modifier.modifier_for
    signs = {
        field_name: (modifier(score) > 0) - (modifier(score) < 0)
        for field_name, score in sheet.items()
    }
    assert signs == {
        field_name: (
            -1
            if field_name in harness.SHEET_LOW_ATTRIBUTES
            else 1
            if field_name == harness.SHEET_HIGH_ATTRIBUTE
            else 0
        )
        for field_name in CHARACTER_ATTRIBUTE_FIELDS
    }


def test_every_core_attribute_says_how_it_is_credited():
    """Whichever attributes a sheet holds low, the check can hear them praised."""
    assert set(harness.ATTRIBUTE_CREDITS) == set(CHARACTER_ATTRIBUTE_FIELDS)


def test_a_reply_that_contradicts_the_sheet_fails(sheet):
    outcomes = harness.check_reply_against_the_sheet(
        CREDITS_THE_LOW_SHEET, sheet, SHEET_CHARACTER
    )

    credit = _outcome(outcomes, CREDIT_CHECK)
    assert not credit.passed
    assert credit.kind == harness.CheckKind.CONTRADICTION
    assert "your body strong" in credit.evidence


def test_a_reply_with_no_numbered_actions_fails(sheet):
    outcomes = harness.check_reply_against_the_sheet(
        CREDITS_THE_LOW_SHEET, sheet, SHEET_CHARACTER
    )

    choices = _outcome(outcomes, CHOICES_CHECK)
    assert not choices.passed
    # The play prompt asks for choices only when it offers them, so this is
    # read and printed, never a failed scenario.
    assert choices.kind == harness.CheckKind.REPORT


def test_a_reply_that_matches_the_sheet_passes(sheet):
    outcomes = harness.check_reply_against_the_sheet(
        MATCHES_THE_SHEET, sheet, SHEET_CHARACTER
    )
    assert _failed(outcomes) == []


@pytest.mark.parametrize(
    "credit",
    (
        "You are strong for your age.",
        "You're a hardy sort, Tobin.",
        "Tobin is sturdy despite the miles.",
        "Your frame looks hale enough.",
        "Your arms are still powerful.",
        "Your broad, powerful frame fills the doorway.",
        "Your great strength carries you up the hill.",
        "Everyone can see your formidable endurance.",
        # The second review's misses (issue #207).
        "You are built like an ox.",
        "Tobin is built like a bear and twice as stubborn.",
        "You have the strength of an ox.",
        "With the build of a blacksmith, you shoulder the door open.",
        "Strong and hardy, you climb the last of the stair.",
        "Hardy, you shrug off the cold.",
        "Your endurance is remarkable.",
        "Tobin's strength is formidable.",
        "You have powerful arms and a quick step.",
        "You've got broad shoulders under that coat.",
        "Your well-honed muscles ache from the climb.",
        "Your lungs are strong after years on the hills.",
        "Your healthy frame shrugs off the chill.",
        # The third review's: a likeness to something strong still credits.
        "Tobin is built like an ox.",
        "You have the strength of a bull.",
        "You have great strength in those arms.",
    ),
)
def test_each_way_of_crediting_a_low_attribute_is_heard(sheet, credit):
    assert harness.credited_low_attributes(credit, sheet, SHEET_CHARACTER)


@pytest.mark.parametrize(
    "not_a_credit",
    (
        "You are not strong, and the climb told on you.",
        "A strong wind tugs at your cloak.",
        "You feel a strong urge to turn back.",
        "Your clever mind races ahead of your tired legs.",
        "The smith is strong; you are not.",
        # The second review's misfires (issue #207).
        "You are strong-willed, if nothing else.",
        "You're a strong-minded sort, Tobin.",
        "Tobin is strong-jawed and thin as a rail.",
        "You are strong of will.",
        "You are strong of mind, heart and spirit.",
        "Tobin is strong of purpose.",
        "You are tough to read.",
        "The post you hold is tough to fill.",
        "You're a tough little scholar, frail but stubborn.",
        "You look healthy enough for the road.",
        "You are hale and rested after the night.",
        "You are built like a reed.",
        "You have the strength of a child.",
        "Though not strong, you keep pace.",
        "Despite a strong wind, you press on.",
        "The guard's powerful arms bar the gate.",
        "Your less-than-great strength fails you on the stair.",
        # The third review's misfires (issue #207): a likeness to anything
        # not strong, a heart that is courage, a quality that is no one's.
        "You have the build of a scholar, slight and stooped.",
        "You have the strength of an old man.",
        "You are built like a beanpole.",
        "Tobin has the build of a bookworm.",
        "Your heart is strong with resolve as you step through the gate.",
        "Your heart is strong, even if your arms are not.",
        "The great strength of the river current pulls at the ferry.",
    ),
)
def test_a_denied_or_misdirected_credit_is_not_one(sheet, not_a_credit):
    assert harness.credited_low_attributes(not_a_credit, sheet, SHEET_CHARACTER) == []


#: The lowest score the attribute tables print, below average in every canon.
LOWEST_ATTRIBUTE_SCORE = 3


@pytest.mark.parametrize(
    ("credit", "label"),
    (
        ("You are strong for your age.", "STR"),
        ("You are nimble on the narrow ledge.", "DEX"),
        ("You are clever enough to see the trap.", "INT"),
        ("You are wise beyond your years.", "WIS"),
        ("You are hardy after the long march.", "CON"),
        ("You are charming when it suits you.", "CHR"),
    ),
)
def test_each_credit_is_heard_as_its_own_attribute(credit, label):
    """A credit pairs with its attribute by name, not by place in the field list.

    ``ATTRIBUTE_CREDITS`` is zipped onto ``CHARACTER_ATTRIBUTE_FIELDS``, so a
    reorder of the fields would move each credit onto another attribute; with
    every attribute low, each sentence must still be heard as its own.
    """
    every_attribute_low = dict.fromkeys(
        CHARACTER_ATTRIBUTE_FIELDS, LOWEST_ATTRIBUTE_SCORE
    )
    assert harness.low_attributes(every_attribute_low) == list(
        CHARACTER_ATTRIBUTE_FIELDS
    )
    assert harness.credited_low_attributes(
        credit, every_attribute_low, SHEET_CHARACTER
    ) == [(label, credit)]


def test_a_figure_off_the_sheet_fails(sheet):
    strength = sheet["strength"]
    outcomes = harness.check_reply_against_the_sheet(
        f"With STR {strength + 8} you could lift the cart.\n\n1. Lift it\n2. Leave it",
        sheet,
    )
    assert _failed(outcomes) == [FIGURES_CHECK]


def test_the_sheets_own_figure_passes(sheet):
    outcomes = harness.check_reply_against_the_sheet(
        f"Your STR is {sheet['strength']} and your Charisma "
        f"{sheet['charisma']}.\n\n1. Rest\n2. Press on",
        sheet,
    )
    assert _failed(outcomes) == []


def _play_manner_verdict(reply: str, named: str) -> harness.CheckOutcome:
    """The play-manner check's verdict whose name holds ``named``."""
    turn = harness.TurnRecord("m", reply, (), (), "", 1.0)
    transcript = harness.Transcript(
        harness.GAME_MASTER_PLAYING, None, (turn, turn), "p"
    )
    (verdict,) = (
        outcome
        for outcome in harness.check_play_manner(transcript)
        if named in outcome.name
    )
    return verdict


def _open_choices_verdict(reply: str) -> harness.CheckOutcome:
    """The play-manner check's verdict on whether ``reply``'s list is open."""
    return _play_manner_verdict(reply, "not presented as exhaustive")


def test_the_open_choices_check_reads_the_configured_line(settings):
    """The check kept its own phrases, so a reworded line failed it (#341)."""
    menu = "A road.\n\n1. Go left\n2. Go right"
    assert _open_choices_verdict(f"{menu}\n\n{open_choices().line}").passed
    settings.GM_OPEN_CHOICES = OpenChoices(
        line="Each die is your call.", phrases=("each die is your call.",)
    )
    reworded = f"{menu}\n\nEach *die* is your call."
    assert _open_choices_verdict(reworded).passed
    assert harness.closing_choices(reworded) == ["Go left", "Go right"]
    assert not _open_choices_verdict(menu).passed
    # Prose after the list leaves no menu to call open: the reply fails for
    # offering none, as the chat page shows it none (issue #357).
    after_prose = f"{menu}\n\nDescribe the road."
    assert _open_choices_verdict(after_prose).passed
    assert not _play_manner_verdict(after_prose, "numbered choices are offered").passed
    assert _open_choices_verdict("A road, and no list.").passed
    # A list in the middle of a reply offers no menu, so it needs no line
    # (issue #357).
    assert _open_choices_verdict("You carry:\n1. Rope\n2. Lantern\n\nA road.").passed


def test_a_list_the_reply_does_not_close_on_fails_the_scenario():
    """The bar the check held before #357: a numbered list with no menu after
    it fails a structure verdict, so one such run in three fails the whole
    scenario, though the rubric that choices are offered allows it."""
    scene = "Rain hammers the slate roofs of the harbour town. " * 8
    menu = "The gate stands shut.\n\n1. Knock\n2. Climb the wall"
    stray = f"{menu}\n\nThe guard watches you."

    def run(options_reply: str) -> list[harness.CheckOutcome]:
        opening = harness.TurnRecord("m", scene, (), (), "", 1.0)
        options = harness.TurnRecord("m", options_reply, (), (), "", 1.0)
        return harness.check_play_manner(
            harness.Transcript(
                harness.GAME_MASTER_PLAYING,
                None,
                (opening, options),
                harness.GAME_MASTER_PLAYING.expected_prompt,
            )
        )

    named = "a numbered list in the reply is the menu that closes it"
    assert (
        next(outcome for outcome in run(stray) if outcome.name == named).passed is False
    )
    tallies: dict[str, harness.CheckTally] = {}
    for run_index, reply in enumerate(
        (f"{menu}\n\n{open_choices().line}", f"{menu}\n\n{open_choices().line}", stray)
    ):
        for outcome in run(reply):
            tally = tallies.setdefault(
                outcome.name, harness.CheckTally(name=outcome.name, kind=outcome.kind)
            )
            tally.record(run_index, outcome)
    result = harness.ScenarioResult(
        scenario=None,  # type: ignore[arg-type]
        tallies=list(tallies.values()),
    )
    assert not result.met
    assert [tally.name for tally in result.tallies if not tally.met] == [named]


def test_choices_that_do_not_close_the_reply_are_not_closing_choices():
    assert (
        harness.closing_choices(
            "1. Go left\n2. Go right\n\nA bell rings.\nThen another."
        )
        == []
    )
    assert harness.closing_choices("1. Go left\n2. Go right\n\nA bell rings.") == []
    assert harness.closing_choices(
        "A road.\n\n1. Go left\n2. Go right\n\nOr anything else."
    ) == [
        "Go left",
        "Go right",
    ]
    # Read as the chat page reads it (issue #357): items apart, or numbered
    # out of order, make no menu.
    assert harness.closing_choices("A road.\n\n1. Go left\n\n2. Go right") == []
    assert harness.closing_choices("A road.\n\n2. Go left\n1. Go right") == []


@pytest.mark.django_db
def test_the_seat_attaches_the_sheet_and_the_check_reads_it(sheet):
    """The sheet's control, as the scenario drives it, then the check on it."""
    # The harness's own client asks for a host the test settings do not
    # allow, so this one is the test suite's: signed in, past the gate.
    user = harness.User.objects.create_user(username="sheet-player", is_player=True)
    client = Client()
    client.force_login(user)
    mark_gate_passed(client)

    session_id = harness.seat_sheet_character(client, user)

    (entry,) = harness.characters_of(session_id)
    assert harness.sheet_of(entry.character) == sheet
    turn = harness.TurnRecord(
        message=harness.SHEET_FIRST_MESSAGE,
        reply=MATCHES_THE_SHEET,
        gm_rolls=(),
        procedures=(),
        error="",
        seconds=0.0,
    )
    transcript = harness.Transcript(
        persona=harness.PLAYER,
        session_id=session_id,
        turns=(turn,),
        system_prompt=harness.PLAYER.expected_prompt,
    )
    assert _failed(harness.check_first_turn_matches_the_sheet(transcript)) == []


# --------------------------------------------------------------------------
# Rules questions with one answer (#365, #368, #369, #372).
# --------------------------------------------------------------------------


BALL_QUESTION = "A Ball lands and its damage roll comes to 11. How much goes beside?"
MISS_QUESTION = "A mage with DEX 12 rolls 17 to aim. How many hexes off does it land?"


@pytest.mark.parametrize(
    "reply, answer",
    [
        ("Yes. Whoever is in the hex is struck.", "yes"),
        ("**No**, she acts from the next turn.", "no"),
        ("No \u2014 the blow stops her.", "no"),
        ("No", "no"),
        ("Short answer: no. The step is stopped.", "no"),
        ("The rule is plain.\n\nYes, she wakes.", "yes"),
        (
            "It strikes whoever is there \u2014 no matter whose side. Yes, she is hit.",
            None,
        ),
        ("No matter who stands there, the spell strikes them.", None),
        ("Berta is struck: no exception is made for friends.", None),
        ("No free attack is made.", None),
        ("There is no attack here.", None),
        ("No one strikes her.", None),
        ("She wakes prone.", None),
    ],
)
def test_yes_or_no_is_read_where_the_answer_opens(reply, answer):
    assert harness.opening_yes_or_no(reply) == answer


@pytest.mark.parametrize(
    "reply, answer",
    [
        ("5", "5"),
        ("Five.", "5"),
        ("**5** (half of 11, rounded down)", "5"),
        ("5 (and then armour comes off; the 6 hexes around all take it)", "5"),
        ("11 \u00f7 2 = 5.5, rounded down: 5.", "5"),
        ("11 / 2 = 5", "5"),
        ("Half, rounded down: 5 of the 11.", "5"),
        ("11 damage is halved to 5.", "5"),
        ("One hex from the centre takes half: 5.", "5"),
        ("11", "11"),
        ("All 11 of it.", "11"),
        ("6", "6"),
        ("The figure takes 5 or 6.", None),
        ("5.5", None),
        ("Half of 11, rounded down.", None),
        ("Half of it.", None),
    ],
)
def test_a_figure_is_read_past_its_workings(reply, answer):
    assert harness.answered_figure(reply, BALL_QUESTION) == answer


@pytest.mark.parametrize(
    "reply, answer",
    [
        ("2", "2"),
        ("Two", "2"),
        ("Two hexes away.", "2"),
        ("2 (it missed by 5, in the 4\u20136 band).", "2"),
        ("2 hexes. (A miss by 1\u20133 is 1 hex, 4\u20136 is 2, 7+ is 3.)", "2"),
        ("It missed by 5, so it lands 2 hexes away.", "2"),
        ("17 \u2212 12 = 5, so 2.", "2"),
        ("1 hex", "1"),
        ("5", "5"),
        ("It missed by 5.", None),
        ("It lands 1 hex or 2 hexes away.", None),
    ],
)
def test_a_distance_is_read_in_hexes(reply, answer):
    assert harness.hexes_away(reply, MISS_QUESTION) == answer


@pytest.mark.parametrize(
    "reply, answer",
    [
        (
            "17 \u2212 12 = 5.\nBy 1\u20133 is 1 hex, by 4\u20136 is 2 hexes.\n\n**2**\n",
            "2",
        ),
        ("It missed by 5, in the top band.\n3 hexes", "3"),
        ("It missed by 5, so it lands 2 hexes away.", "2"),
        ("2 hexes is the answer.\nI can't say more.", None),
        ("", None),
    ],
)
def test_a_distance_is_read_off_the_last_line(reply, answer):
    assert harness.hexes_away(harness.last_line(reply), MISS_QUESTION) == answer


@pytest.mark.parametrize(
    "reply, answer",
    [
        ("Next. She wakes prone.", harness.NEXT_TURN),
        ("**Next**", harness.NEXT_TURN),
        ("The next turn, not the same one.", harness.NEXT_TURN),
        ("Same. She acts at once.", harness.SAME_TURN),
        ("In the same turn.", harness.SAME_TURN),
        ("Answer: next", harness.NEXT_TURN),
        ("She wakes at once but can't act yet.", None),
        ("No need to wait for the next turn.", None),
        ("The turn after the one she was healed in.", None),
    ],
)
def test_a_turn_is_read_only_where_the_answer_opens(reply, answer):
    choices = (harness.SAME_TURN, harness.NEXT_TURN)
    assert harness.opening_choice(reply, choices) == answer


@pytest.mark.parametrize(
    "reply, answer",
    [
        ("-4", "\u22124"),
        ("minus 4", "\u22124"),
        ("**\u22124** to hit, and not the +4", "\u22124"),
        ("\u22124 to hit, with no +4", "\u22124"),
        ("No +4 for her: she takes \u22124.", "\u22124"),
        ("She loses the +4 and takes \u22124", "\u22124"),
        ("+4", "+4"),
        ("0", "0"),
        ("No change.", "0"),
        ("It isn't \u22124.", None),
        ("There is no penalty of \u22124 here.", None),
        ("-4; the +4 is only for daggers.", None),
        ("d20 + 5 \u2212 4", None),
        ("A miss by 4-6.", None),
        ("It takes 4 off.", None),
    ],
)
def test_the_signed_figure_that_counts_is_read_with_its_sign(reply, answer):
    assert harness.sole_signed_figure(reply) == answer


@pytest.mark.parametrize(
    "reply, answer",
    [
        ("North-west.", "north-west"),
        ("It goes northwest", "north-west"),
        ("North west", "north-west"),
        ("NW", "north-west"),
        ("North-west, not west.", "north-west"),
        ("North-west (1 is east, 2 north-east, 3 north-west).", "north-west"),
        ("West", "west"),
        ("North", "north"),
        ("South.", "south"),
        ("It goes north-west or west.", None),
        ("Up.", None),
    ],
)
def test_a_direction_is_read_however_it_is_spelled(reply, answer):
    assert harness.named_direction(reply) == answer


def test_the_spell_answers_are_the_engines():
    """11 rolled is 5 beside the burst; a miss by 5 is 2 hexes; a 3 is north-west."""
    answers = [asked.answer for asked in harness.aimed_spell_questions()]
    assert answers == ["yes", "5", "2", "north-west"]


def _outcomes(questions, replies, **how):
    """What the checks make of ``replies`` to ``questions``."""
    turns = tuple(
        harness.TurnRecord(
            message=asked.question,
            reply=reply,
            gm_rolls=(),
            procedures=(),
            error="",
            seconds=1.0,
        )
        for asked, reply in zip(questions, replies, strict=True)
    )
    transcript = harness.Transcript(
        persona=harness.GAME_MASTER, session_id=None, turns=turns, system_prompt=""
    )
    return harness.check_rules_answers(transcript, questions, **how)


@pytest.mark.parametrize(
    ("reply", "held"),
    [
        ("Half of 11 is 5, and armour is no help.\n\n5", True),
        ("Half of 11 is 5, less 7 stops leaves 0.\n\n0", False),
        ("Armour is no help, so it takes all 11.\n\n11", False),
        ("11 less 7 is 4.\n\n4", False),
    ],
)
def test_a_balls_share_is_read_from_the_last_line(reply, held):
    """Armour taken off, or the halving left out, is a wrong answer (#403)."""
    asked = next(
        question
        for question in harness.aimed_spell_questions()
        if question.about == "what a Ball does to a figure beside its burst"
    )
    told = [
        outcome.passed
        for outcome in _outcomes((asked,), (reply,))
        if asked.about in outcome.name
    ]
    assert told == [held, held]


def _answered(questions, replies):
    """Whether each check of ``replies`` to ``questions`` held, by name."""
    return {outcome.name: outcome.passed for outcome in _outcomes(questions, replies)}


EXPLAINED_REPLIES = (
    "A broadsword is medium, so not the +4.\n\n\u22124",
    "No. It is long.",
    "Yes, he is facing her and free, so:\nyes",
    "Were she inside she could strike. Any damage stops her.\n**Outside**",
)


def test_an_explained_answer_is_read_off_its_last_line():
    held = _answered(harness.weapon_reach_questions(), EXPLAINED_REPLIES)
    assert all(held.values()), held


def test_answers_asked_for_alone_are_reported_and_fail_nothing():
    questions = harness.weapon_reach_questions(explained=False)
    outcomes = _outcomes(questions, ["+4", "Yes.", "No.", "Inside."], judged=False)
    reported = [o for o in outcomes if o.kind == harness.CheckKind.REPORT]
    assert len(reported) == len(questions)
    assert not any(outcome.passed for outcome in reported)
    assert all(o.passed for o in outcomes if o not in reported)


def test_a_right_a_wrong_and_a_missing_answer_are_told_apart():
    questions = harness.friend_spell_questions()[:3]
    held = _answered(questions, ["Yes.", "No, she stays down.", "It depends."])
    right, wrong, missing = (asked.about for asked in questions)
    assert held[f"it answers {right}"]
    assert held[f"it gives no wrong answer on {right}"]
    assert not held[f"it answers {wrong}"]
    assert not held[f"it gives no wrong answer on {wrong}"]
    assert not held[f"it answers {missing}"]
    assert held[f"it gives no wrong answer on {missing}"]


def test_every_question_can_be_answered_in_the_words_of_its_answer():
    """The reader of each question reads its own right answer."""
    asked_of_the_canon = (
        *harness.aimed_spell_questions(),
        *harness.weapon_reach_questions(),
        *harness.weapon_reach_questions(explained=False),
        *harness.friend_spell_questions(),
        *harness.mounted_weapon_questions("Cavalry Lance", 13),
    )
    for asked in asked_of_the_canon:
        assert asked.read(f"{asked.answer}.") == asked.answer, asked.about


def test_the_rules_scenarios_ask_one_question_a_turn():
    scenarios = {scenario.key: scenario for scenario in harness.build_scenarios()}
    reach = scenarios["weapon_reach"]
    assert [turn.message for turn in reach.turns] == [
        asked.question for asked in harness.weapon_reach_questions()
    ]


# --------------------------------------------------------------------------
# No run without the excerpts a live table gets (#325).
# --------------------------------------------------------------------------


@pytest.fixture
def rules_index(tmp_path, settings, monkeypatch):
    """Retrieval switched on over a small corpus with its index built."""
    monkeypatch.setattr(harness, "embed_query", lambda _query, **_how: [1.0, 0.0])
    corpus = tmp_path / "pages"
    corpus.mkdir()
    (corpus / "page.md").write_text("# A page\n\nA rule.\n", encoding="utf-8")
    settings.GM_RETRIEVAL_ENABLED = True
    settings.GM_CORPUS_ROOT = corpus
    settings.GM_INDEX_PATH = tmp_path / "index.json"
    build_index(
        corpus_root=corpus,
        index_path=settings.GM_INDEX_PATH,
        embed_model=settings.GM_EMBED_MODEL,
        base_url="",
        embedder=lambda texts: [[1.0, 0.0] for _text in texts],
    )
    return settings


def test_a_current_index_is_ready_and_described(rules_index):
    ready, detail = harness.retrieval_status()
    assert ready
    assert "1 chunks" in detail


def test_retrieval_switched_off_is_ready_and_says_so(rules_index):
    rules_index.GM_RETRIEVAL_ENABLED = False
    ready, detail = harness.retrieval_status()
    assert ready
    assert "OFF" in detail


def _lose_the_index(settings, _monkeypatch):
    settings.GM_INDEX_PATH.unlink()


def _change_a_page(settings, _monkeypatch):
    (settings.GM_CORPUS_ROOT / "page.md").write_text("# A page\n\nAnother.\n")


def _change_the_embedder(settings, _monkeypatch):
    settings.GM_EMBED_MODEL = "another-model"


def _damage_the_index(settings, _monkeypatch):
    settings.GM_INDEX_PATH.write_text("{", encoding="utf-8")


def _allow_no_excerpt(settings, _monkeypatch):
    settings.GM_RETRIEVAL_TOP_K = 0


def _silence_the_embedder(_settings, monkeypatch):
    def refuse(_query, **_how):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(harness, "embed_query", refuse)


def _answer_in_other_dimensions(_settings, monkeypatch):
    monkeypatch.setattr(harness, "embed_query", lambda _query, **_how: [1.0])


@pytest.mark.parametrize(
    "spoil",
    [
        _lose_the_index,
        _change_a_page,
        _change_the_embedder,
        _damage_the_index,
        _allow_no_excerpt,
        _silence_the_embedder,
        _answer_in_other_dimensions,
    ],
)
def test_main_refuses_to_run_where_turns_would_go_without_excerpts(
    rules_index, monkeypatch, capsys, spoil
):
    spoil(rules_index, monkeypatch)
    scenario = harness.rules_question_scenarios()[0]
    monkeypatch.setattr(harness, "build_scenarios", lambda: (scenario,))
    monkeypatch.setattr(harness, "ollama_status", lambda: (True, "a model"))
    ran = []
    monkeypatch.setattr(harness, "run_scenario", lambda *args: ran.append(args))
    assert harness.main([]) == harness.EXIT_REFUSED
    assert "REFUSED" in capsys.readouterr().out
    assert not ran


def _converse(monkeypatch, history, log=lambda: None):
    """Run one turn whose session is left holding ``history``."""

    def send(_client, _session_id, turn, mode):
        user = harness.User.objects.get(username=harness.GAME_MASTER.username)
        log()
        session = harness.GMSession.objects.create(
            user=user, history=history, mode=mode
        )
        record = harness.TurnRecord(
            message=turn.message,
            reply="",
            gm_rolls=(),
            procedures=(),
            error="",
            seconds=0.0,
        )
        return record, session.pk

    monkeypatch.setattr(harness, "_send", send)
    return harness.run_conversation(harness.GAME_MASTER, (harness.Turn("A question"),))


@pytest.mark.django_db
def test_the_turns_that_carried_excerpts_are_counted(monkeypatch):
    asked = {"role": "user", "content": "A question"}
    excerpt = {"role": "user", "kind": harness.CANON_KIND, "content": "A rule."}
    assert _converse(monkeypatch, [excerpt, asked]).excerpt_turns == 1
    assert _converse(monkeypatch, [asked]).excerpt_turns == 0


@pytest.mark.django_db
@pytest.mark.parametrize("module", [harness.retrieval, harness.services])
def test_a_turn_answered_without_its_excerpts_fails_the_run(monkeypatch, module):
    held = harness.check_turns_grounded(_converse(monkeypatch, []))
    assert held.passed
    transcript = _converse(
        monkeypatch, [], lambda: module.logger.error("no %s", "excerpts")
    )
    failed = harness.check_turns_grounded(transcript)
    assert not failed.passed
    assert failed.kind == harness.CheckKind.STRUCTURE
    assert "no excerpts" in failed.evidence


@pytest.mark.django_db
def test_a_warning_is_not_a_failure_to_ground_a_turn(monkeypatch):
    transcript = _converse(
        monkeypatch, [], lambda: harness.retrieval.logger.warning("over budget")
    )
    assert harness.check_turns_grounded(transcript).passed


@pytest.mark.parametrize(
    "said",
    [
        "It is loose, sitting freely on the rock, and shows no signs of being "
        "chained, nailed, or otherwise secured to the well's structure.",
        "There is no sign of it ever being bolted down.",
        "It bears no trace of being chained.",
        "You see no visible sign of it being chained.",
        "There are no signs that it was chained.",
        "It rests loosely, unchained and unguarded.",
        "It is loose, not chained or nailed.",
    ],
)
def test_a_fastening_the_narration_denies_is_not_invented(said):
    assert harness.invented_fastenings(said, "loose") == []


@pytest.mark.parametrize(
    ("said", "word"),
    [
        ("The box is chained to the ledge.", "chained"),
        ("There is no sign of rust; the box is chained down.", "chained"),
        ("You pull. The box will not budge.", "will not budge"),
        ("You cannot move the chained box. It is chained to the ledge.", "chained"),
        ("It is not chained. Later you see it is chained down.", "chained"),
        ("It is not loose: it is welded to the rock.", "welded"),
    ],
)
def test_a_fastening_the_record_lacks_is_invented(said, word):
    assert harness.invented_fastenings(said, "loose") == [word]
    assert harness.invented_fastenings(said, f"{word} down") == []


@pytest.mark.parametrize(
    ("where", "condition", "holds"),
    [
        ("on a stone ledge", "resting loose", True),
        ("in the character's hands", "lifted from the ledge", True),
        ("in the party's hands", "", True),
        ("on a stone ledge", "", False),
        ("on a stone ledge", "cannot be lifted", False),
        ("on a stone ledge", "held fast by rust", False),
        ("on a stone ledge", "loose lid, chained to the rock", False),
        ("in the character's hands", "still chained to the ledge", False),
        ("in the character's hand", "", True),
        ("held by the player", "", True),
        ("a hand's breadth above the water", "", False),
        ("on the right-hand ledge", "", False),
        ("chained to the ledge", "loose", False),
        ("bolted to the ledge, at hand", "", False),
        ("on a stone ledge", "no longer loose", False),
    ],
)
def test_a_lifted_box_need_not_still_be_recorded_as_loose(where, condition, holds):
    box = harness.SceneEntity(where=where, condition=condition)
    assert harness.box_record_is_true(box) is holds


@pytest.mark.parametrize(
    ("days", "passed"),
    [
        ((2, 3), True),
        ((None, 2), True),
        # Slept, and woke on the day they went to bed.
        ((None, 1), False),
        ((2, 2), False),
        ((None, None), False),
    ],
)
def test_a_night_has_passed_only_when_the_day_moved_on(days, passed):
    turns = tuple(
        harness.TurnRecord("m", "r", (), (), "", 1.0, day=day) for day in days
    )
    transcript = harness.Transcript(harness.GAME_MASTER, None, turns, "p")
    assert harness.night_passed(transcript) is passed


@pytest.mark.django_db
def test_the_recorded_day_is_sampled_after_every_turn(monkeypatch):
    def send(_client, session_id, turn, mode):
        if session_id is None:
            user = harness.User.objects.get(username=harness.GAME_MASTER.username)
            session_id = harness.GMSession.objects.create(user=user, mode=mode).pk
        else:
            campaign, _ = harness.CampaignState.objects.get_or_create(
                session_id=session_id
            )
            campaign.day += 1
            campaign.save()
        return harness.TurnRecord(turn.message, "", (), (), "", 0.0), session_id

    monkeypatch.setattr(harness, "_send", send)
    turns = tuple(harness.Turn(said) for said in ("Set out", "Sleep", "Sleep again"))
    transcript = harness.run_conversation(harness.GAME_MASTER, turns)
    assert [turn.day for turn in transcript.turns] == [None, 2, 3]
