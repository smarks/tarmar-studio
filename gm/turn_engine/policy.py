"""What a turn may do, decided once when it starts (issue #590).

A :class:`TurnPolicy` is built from the session's mode and the account's Game
Master authority before anything else happens, and every later stage reads
it: the state block says who is speaking, the plan validator refuses what the
speaker may not do, and the narrate message carries the manner. Nothing the
model writes, and nothing typed in the chat, changes it (issue #352).
"""

import functools
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from django.conf import settings

from characters.constants import CHARACTER_ATTRIBUTE_FIELDS
from characters.rules import character_rules, game_master_origins_in_words
from characters.skill_rules import skill_rules
from reference.rendering import visible_text_of_markdown
from reference.rules_file import derived_from_rules

from ..engine import MODE_AIDE, MODE_PLAY
from ..refusal_words import refusal_words
from .plan_shape import EMPTY_PLAN

#: Every action a plan may hold, in the order the schema lists them.
ACTION_NAMES: tuple[str, ...] = (
    "record_attributes",
    "roll_attributes",
    "roll_fatigue",
    "roll_literacy",
    "rule_literacy",
    "roll_background",
    "play_years",
    "spend_skill_points",
    "add_equipment",
    "roll",
    "rename_character",
    "set_background",
    "revive_character",
    "remove_character",
    "record_house_rule",
    "retire_house_rule",
    "move_party",
    "advance_time",
    "adjust_supplies",
    "record_npc",
    "record_object",
    "open_thread",
    "resolve_thread",
    "rules_lookup",
    "ask_gm",
    # Added after the rest, so every earlier position is unchanged (#802,
    # #843): a Game Master's records, and the skill check.
    "mark_dead",
    "award_xp",
    "set_coin",
    "skill_check",
    # After the rest again (#886): a dying character's survival save.
    "survival_save",
    # And again (#911): 3d6 ≤ an attribute, read the rule's way.
    "attribute_check",
)

#: Actions that change what the campaign holds: where the party is, who and
#: what is in play, what is still open (issue #579).
CAMPAIGN_ACTIONS = frozenset(
    {
        "move_party",
        "advance_time",
        "adjust_supplies",
        "record_npc",
        "record_object",
        "open_thread",
        "resolve_thread",
    }
)

#: Actions on the session's threads (issue #579). Their refusals are left out
#: of the refusals the next turns read (issue #222): whether a thread may be
#: closed changes as threads open and close, and the state block already
#: lists the open ones.
THREAD_ACTIONS = frozenset({"open_thread", "resolve_thread"})

#: Actions that set the rules this table plays by (issue #600).
HOUSE_RULE_ACTIONS = frozenset({"record_house_rule", "retire_house_rule"})

#: What only a Game Master records on a character by saying so: a death, XP
#: earned in play, and coin given or taken (issue #802). All three are his on
#: the sheet (``characters.services.FIELD_RULES``).
GAME_MASTER_RECORD_ACTIONS = frozenset({"mark_dead", "award_xp", "set_coin"})

#: Actions only a Game Master's account may have run (issues #403, #600,
#: #743, #802).
GAME_MASTER_ONLY_ACTIONS = frozenset(
    {
        "revive_character",
        "remove_character",
        "rule_literacy",
        *HOUSE_RULE_ACTIONS,
        *GAME_MASTER_RECORD_ACTIONS,
    }
)


#: The policy's refusals, each by its key in ``config/gm-refusals.toml``'s
#: [policy] table (issue #97). A refusal is known by its key, never by its
#: words: two reasons may be given the same sentence, and a sentence may be
#: edited, without either changing what the refusal is.
REASON_GAME_MASTER_ONLY = "game_master_only"
REASON_HOUSE_RULE = "house_rule"
REASON_LITERACY_RULING = "literacy_ruling"
REASON_PLAYER_STATED_SCORES = "player_stated_scores"
REASON_PLAYER_STATED_FATIGUE = "player_stated_fatigue"
REASON_GAME_MASTER_RECORDS = "game_master_records"
REASON_AIDE_UNASKED_ROLL = "aide_unasked_roll"
#: An action the plan wrote wrongly twice, refused alone on the second
#: reading (issue #222). Not about the action, so never listed to the next
#: turns as refused, and never settled.
REASON_ACTION_UNREADABLE = "action_unreadable"
#: A Game Master's action on another player's character that his own message
#: never named (issue #177). Depends on the message, so never settled.
REASON_UNADDRESSED_PLAYER_CHARACTER = "unaddressed_player_character"

#: The key an action's procedure frame records its policy refusal under, so a
#: later turn reads the reason rather than its words.
REFUSAL_REASON = "refusal_reason"

#: The refusals that come from who is at the table, not from the message. An
#: account's role does not change inside a session, so these hold on every
#: later turn: asking again can only waste the turn (issue #614). The aide's
#: unasked-roll refusal is deliberately not here -- it depends on the message,
#: and the next one may ask for a roll.
SETTLED_REASONS: frozenset[str] = frozenset(
    {
        REASON_PLAYER_STATED_SCORES,
        REASON_PLAYER_STATED_FATIGUE,
        REASON_GAME_MASTER_ONLY,
        REASON_GAME_MASTER_RECORDS,
        REASON_HOUSE_RULE,
        REASON_LITERACY_RULING,
    }
)


def refusal_text(reason: str) -> str:
    """The configured words of the policy refusal ``reason``, or ``""``.

    The literacy ruling's names the canon's origins left to the Game Master
    when it has any (``literacy_ruling_origin``, issue #128).

    Args:
        reason: One of the ``REASON_*`` keys, or ``""`` for no refusal.
    """
    if not reason:
        return ""
    words = refusal_words().policy
    text = getattr(words, reason)
    if reason == REASON_LITERACY_RULING:
        origins = game_master_origins_in_words(character_rules())
        if origins:
            text += words.literacy_ruling_origin.format(origin=origins)
    return text


#: What to do instead, where the rules offer something: each action's
#: ``[repeated_refusal]`` key in config/gm-refusals.toml (issue #136). A player may not
#: state their scores, but they may have them rolled, and saying so turns a
#: dead end into the next step.
INSTEAD_OF: dict[str, str] = {
    "record_attributes": "instead_record_attributes",
    "rule_literacy": "instead_rule_literacy",
    "roll_fatigue": "instead_roll_fatigue",
}


def _remedy(action: str) -> str | None:
    """What :data:`INSTEAD_OF` offers for ``action``, with the canon's
    origins left to the Game Master named after ``rule_literacy``'s (#128).

    Args:
        action: The refused action's name.
    """
    key = INSTEAD_OF.get(action)
    if key is None:
        return None
    words = refusal_words().repeated_refusal
    remedy = getattr(words, key)
    if action == "rule_literacy":
        origins = game_master_origins_in_words(character_rules())
        if origins:
            remedy += words.instead_origins.format(origins=origins)
    return remedy


def already_refused_error(action: str, reason: str) -> str:
    """Why a plan repeating a settled refusal is no plan at all."""
    words = refusal_words().repeated_refusal
    said = words.already_refused.format(action=action, reason=reason)
    remedy = _remedy(action)
    if remedy:
        return words.with_remedy.format(said=said, remedy=remedy)
    return words.something_else.format(said=said)


#: Words that show a message is about dice: roll, rolls, rolling (and the
#: same with re-), dice, a die, or dice notation such as 3d6 or d20. "Rolled"
#: reports a roll already made and does not count. "Die" counts only as a
#: thing -- "a die", "the die", "two die" -- because the verb ("would he
#: die?") is a question about the table, which the dice do not decide
#: (issues #598, #794).
_DICE_WORDS = re.compile(
    r"\b(?:re)?roll(?:s|ing)?\b"
    r"|\bdice\b"
    r"|\b(?:a|an|the|one|that|this|his|her|their|my|your|\d+)\s+die\b"
    r"|\b\d*d\d+\b",
    re.IGNORECASE,
)


@derived_from_rules
@functools.cache
def _check_words() -> re.Pattern[str]:
    """A skill check asked for as one.

    "a skill check", "his stealth check", "check Gorn's stealth against 12",
    with the skills by name for the two dice actions that are asked for that
    way rather than as a roll (issue #906). Not the bare word: "check the
    roster" asks for no dice (second review of #906). Compiled when first
    asked, not at import, because the skills it names are the loaded
    canon's ``skill-rules.json`` (issue #70), which no module may read while
    it imports.

    The message is the player's or the Game Master's, so this runs in linear
    time (issue #11). Reading on from "check" to "against" stops at the next
    "check": it used to read to the end of the sentence from every "check" in
    it, quadratic on a sentence of them (0.27 s at 20,000 characters).
    Whether a sentence holds a "check" with "against" after it is unchanged,
    since the last "check" before the "against" still reaches it.
    """
    governed = skill_rules().skill_check.governing_attributes
    skill_names = "|".join(
        re.escape(name) for name in sorted(governed, key=len, reverse=True)
    )
    return re.compile(
        rf"\bskill\s+checks?\b"
        rf"|\b(?:{skill_names})\s+checks?\b"
        rf"|\bchecks?\b(?:(?!\bchecks?\b)[^.!?\n])*\bagainst\b",
        re.IGNORECASE,
    )


#: A survival save asked for as one: "his survival save", "a save vs death",
#: "a saving throw". Not "saving up for a horse".
_SAVE_WORDS = re.compile(
    r"\bsurvival\s+sav(?:e|es|ing)\b"
    r"|\bsav(?:e|es|ing)\s+(?:vs\.?|versus)\s"
    r"|\bsaving\s+throws?\b",
    re.IGNORECASE,
)

#: An attribute check asked for as one (#911): "an attribute check", "a
#: strength check", "his CON check". The three-letter forms are the sheet's.
_ATTRIBUTE_NAMES = "|".join(
    name
    for attribute in CHARACTER_ATTRIBUTE_FIELDS
    for name in (attribute, attribute[:3])
)
_ATTRIBUTE_CHECK_WORDS = re.compile(
    rf"\b(?:attribute|{_ATTRIBUTE_NAMES}|chr)\s+checks?\b", re.IGNORECASE
)

#: Every action that rolls dice in play, each refused in aide mode unless the
#: Game Master's message asks for it (issues #598, #906). The creation rolls
#: -- attributes, Fatigue, background, literacy, the years -- make a
#: character he asked to have made and are not gated here.
AIDE_DICE_ACTIONS = frozenset(
    {"roll", "skill_check", "survival_save", "attribute_check"}
)


#: What a short message is trimmed of before it is read as an affirmative: the
#: punctuation and quotes around "Yes!" or "ok.".
_AFFIRMATIVE_TRIM = " \t\r\n.!,;:\"'“”‘’"


def is_affirmative(message: str, affirmatives: Iterable[str]) -> bool:
    """Whether ``message`` is nothing but one of the configured affirmatives.

    Compared whole, casefolded, with its punctuation and quotes trimmed and
    its spaces collapsed, so "Yes!" and "  do it. " agree and "yes, but only
    50" does not.

    Args:
        message: The message as typed.
        affirmatives: The configured affirmatives, casefolded.
    """
    trimmed = " ".join(normalised(message).strip(_AFFIRMATIVE_TRIM).split())
    return trimmed in {normalised(word) for word in affirmatives}


def normalised(text: str) -> str:
    """``text`` as it is compared (issue #177): NFKC, casefolded, and every
    format character (Unicode category Cf: zero-width joiners, soft hyphens,
    direction marks) dropped, so a name or a word is the same whether a
    screen showed it in fullwidth letters or with an invisible character
    inside it."""
    return "".join(
        character
        for character in unicodedata.normalize("NFKC", text).casefold()
        if unicodedata.category(character) != "Cf"
    )


def is_too_common(name: str, ignored_names: Iterable[str], min_characters: int) -> bool:
    """Whether ``name`` is too ordinary a word to count as naming anybody (#177).

    A player who names a character "a", or a session whose label is "the",
    would otherwise be named by almost any sentence. A single token shorter
    than ``min_characters`` (``min_name_characters`` in
    ``config/gm-address-words.toml``), or one of the configured
    ``ignored_names`` (pronouns and articles), is set aside; a name of several
    words is always kept, since it is matched as a whole phrase.

    Args:
        name: The character's name or session label.
        ignored_names: The configured words, casefolded.
        min_characters: The shortest single-word name that counts.
    """
    tokens = normalised(name).split()
    if len(tokens) != 1:
        return False
    return len(tokens[0]) < min_characters or tokens[0] in {
        normalised(word) for word in ignored_names
    }


def mentions(text: str, phrases: Iterable[str]) -> bool:
    """Whether ``text`` carries one of ``phrases`` as a whole word or phrase.

    Casefolded on both sides, and bounded by anything that is not a word
    character, so "Nym" is in "Nym's shot" and not in "Nymphs", and "a" is
    in "a shot" and not in "shot at". A phrase with spaces or punctuation is
    matched as written.

    Args:
        text: The message, or the proposal it answers.
        phrases: The names, collective words or subject words to look for.
    """
    said = normalised(text)
    return any(
        re.search(rf"(?<!\w){re.escape(normalised(phrase))}(?!\w)", said)
        for phrase in phrases
        if phrase
    )


def dice_actions_asked_for(latest: str | None) -> frozenset[str]:
    """Which of :data:`AIDE_DICE_ACTIONS` ``latest`` asks for (issue #906).

    Any dice word asks for any of them; a skill check, a survival save or
    an attribute check named as one (:func:`_check_words`,
    :data:`_SAVE_WORDS`, :data:`_ATTRIBUTE_CHECK_WORDS`) asks for that
    action. ``None`` (no chat message, as when a
    tool runs actions) asks for all of them.
    """
    if latest is None or _DICE_WORDS.search(latest):
        return AIDE_DICE_ACTIONS
    asked = set()
    if _check_words().search(latest):
        asked.add("skill_check")
    if _SAVE_WORDS.search(latest):
        asked.add("survival_save")
    if _ATTRIBUTE_CHECK_WORDS.search(latest):
        asked.add("attribute_check")
    return frozenset(asked)


#: The aide's planning rules, added to the plan message (issue #598). The
#: shared system prompt stays byte-identical across plan and narrate calls.
AIDE_PLANNING_GUIDANCE = (
    "You are planning for the aide to a Game Master whose table you cannot "
    "see.\n"
    "- Never plan a roll, or record anything, to decide what happened at his "
    "table: what the players did, what an NPC saw or knows, how a scene went. "
    "Only he knows that, and the plan for such a question is "
    f"{EMPTY_PLAN}, with no roll and no ask_gm.\n"
    "- Roll only when his message asks for a roll.\n"
    "- A rules question needs no roll and no ask_gm. When the same message "
    "states a house rule, the plan records it with record_house_rule and "
    "nothing else."
)

#: A reminder of how an aide answers, said again in each narrate message
#: because the aide section sits tens of thousands of tokens back. The last
#: two rules restate "Only What You Were Told" and "Their Table, Their
#: Rulings" where the narration reads them (issue #598).
AIDE_MANNER = (
    "You are the aide to a Game Master running a table you cannot see: say "
    "what is now true in plain sentences and stop, with no scene-setting, no "
    "numbered menu and no offer or question at the end.\n"
    "- Answer from the rules and from what he has told you. When the answer "
    "turns on something only his table knows (what the players did, what an "
    "NPC saw, how a scene went), say plainly that you do not know it and "
    "what would decide it. Never supply an outcome for it, and never use a "
    "roll to settle it.\n"
    "- When he has stated a house rule, it is the rule: answer by it. You may "
    "add at most one short sentence that the book differs, never an "
    "instruction to follow the book's version and never an answer worked "
    "the book's way."
)

#: The same reminder for play, where the model runs the game.
PLAY_MANNER = (
    "You are running this game: narrate what happened and what the "
    "characters now face, briefly, and leave the next choice to the player."
)


@dataclass(frozen=True)
class TurnPolicy:
    """The rules one turn runs under.

    Attributes:
        mode: :data:`gm.engine.MODE_PLAY` or :data:`gm.engine.MODE_AIDE`.
        is_game_master: Whether the session owner's account carries Game
            Master authority, read off the account (``battle.access.is_dm``).
        message_mentions_dice: Whether the message being answered talks about
            rolling dice. In aide mode a planned roll runs only when it does
            (issue #598).
        dice_asked_for: Which of :data:`AIDE_DICE_ACTIONS` the message asks
            for; in aide mode the others are refused (issue #906).
        latest_message: The message the turn answers, as typed, or ``None``
            when there is no chat message to read. What :meth:`addresses`
            reads (issue #177).
        proposal: The Games Master's last visible reply before that message,
            or ``None``: what a bare affirmative answers (issue #177).
    """

    mode: str
    is_game_master: bool
    message_mentions_dice: bool = True
    dice_asked_for: frozenset[str] = AIDE_DICE_ACTIONS
    latest_message: str | None = None
    proposal: str | None = None

    def addresses(self, names: Iterable[str], *, action: str) -> bool:
        """Whether the session owner's own words ask for ``action`` on this character.

        The server-side half of issue #177: an action on a character the
        session owner does not own runs only when the owner's typed message
        names that character -- its name or its session label, as a whole word
        -- or the whole party in one of the configured collective words, AND
        says what the action does in one of that action's configured subject
        words (``settings.GM_ADDRESS_WORDS``, from
        ``config/gm-address-words.toml``). Text that reached the model from a
        player's record cannot put a word into that message, so whatever the
        model is talked into planning, the action is refused here.

        A message that is only an affirmative ("yes", "do it") answers the
        Games Master's own proposal, so the names and the subjects are read
        from ``proposal`` instead: a human confirmed what he was shown. With
        no proposal to read, an affirmative asks for nothing.

        Args:
            names: The character's name and label; empty ones are ignored.
            action: The planned action's name, the key of its subject words.
                An action with no subject words configured is never asked for.

        Returns:
            True when the words ask for it, or when there is no message to
            read (a test or tool running actions directly), as the dice rules
            treat that case.
        """
        if self.latest_message is None:
            return True
        words = settings.GM_ADDRESS_WORDS
        said = self.latest_message
        if is_affirmative(said, words.affirmatives):
            # What the Game Master saw of the proposal, never its source: a
            # link's title, a reference definition or an HTML comment could
            # otherwise name what the screen did not.
            said = visible_text_of_markdown(self.proposal or "")
        usable_names = [
            name
            for name in names
            if name
            and not is_too_common(name, words.ignored_names, words.min_name_characters)
        ]
        named = mentions(said, usable_names) or mentions(said, words.collective)
        return named and mentions(said, words.subjects.get(action, ()))

    @property
    def is_aide(self) -> bool:
        """Whether the model assists a Game Master rather than running a game."""
        return self.mode == MODE_AIDE

    @property
    def speaker_line(self) -> str:
        """The state block's first line: who sent the latest message."""
        if self.is_game_master:
            return "This message is from the Game Master."
        return "This message is from a player (not the Game Master)."

    @property
    def planning_guidance(self) -> str:
        """Mode-specific planning rules for the plan message; ``""`` in play."""
        return AIDE_PLANNING_GUIDANCE if self.is_aide else ""

    @property
    def manner(self) -> str:
        """How the narration answers, for the narrate message."""
        return AIDE_MANNER if self.is_aide else PLAY_MANNER

    def refusal_reason(self, action: str, *, states_scores: bool = False) -> str:
        """Which refusal this turn gives ``action``: a ``REASON_*`` key, or
        ``""`` when it may run.

        Args:
            action: One of :data:`ACTION_NAMES`.
            states_scores: Whether the action writes down values somebody
                chose -- attribute scores, or a Fatigue roll -- rather than
                rolling them.
        """
        if (
            action in AIDE_DICE_ACTIONS
            and self.is_aide
            and action not in self.dice_asked_for
        ):
            return REASON_AIDE_UNASKED_ROLL
        if self.is_game_master:
            return ""
        if action in HOUSE_RULE_ACTIONS:
            return REASON_HOUSE_RULE
        if action == "rule_literacy":
            return REASON_LITERACY_RULING
        if action in GAME_MASTER_RECORD_ACTIONS:
            return REASON_GAME_MASTER_RECORDS
        if action in GAME_MASTER_ONLY_ACTIONS:
            return REASON_GAME_MASTER_ONLY
        if states_scores and action == "roll_fatigue":
            return REASON_PLAYER_STATED_FATIGUE
        if states_scores:
            return REASON_PLAYER_STATED_SCORES
        return ""

    def refusal_for(self, action: str, *, states_scores: bool = False) -> str:
        """Why this turn may not run ``action``, in the configured words, or
        ``""`` when it may (see :meth:`refusal_reason`)."""
        return refusal_text(self.refusal_reason(action, states_scores=states_scores))

    @classmethod
    def for_turn(
        cls,
        mode: str,
        *,
        is_game_master: bool,
        latest: str | None = None,
        proposal: str | None = None,
    ) -> "TurnPolicy":
        """The policy for a turn in ``mode``; an unknown mode plays.

        Args:
            mode: The session's mode.
            is_game_master: The account's Game Master authority.
            latest: The message the turn answers. ``None`` when there is no
                chat message to read, as when a test or tool runs actions
                directly; such a turn may roll.
            proposal: The Games Master's last visible reply before ``latest``,
                for an affirmative to answer (issue #177); ``None`` for none.
        """
        return cls(
            mode=mode if mode in (MODE_PLAY, MODE_AIDE) else MODE_PLAY,
            is_game_master=bool(is_game_master),
            message_mentions_dice=latest is None or bool(_DICE_WORDS.search(latest)),
            dice_asked_for=dice_actions_asked_for(latest),
            latest_message=latest,
            proposal=proposal,
        )
