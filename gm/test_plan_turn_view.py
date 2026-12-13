"""The stream view running turns through the plan engine (issue #590)."""

import json
import threading
import time
from contextlib import ExitStack
from unittest.mock import Mock, patch

import httpx
from django.test import override_settings
from django.utils.html import escape

from common.roles import AI_DM
from common.services import ollama_client
from common.services.ollama_client import (
    DONE_REASON_LENGTH,
    STRUCTURED_OUTPUT_UNAVAILABLE_STATUS,
    StreamReportedError,
)
from common.test_helpers import (
    BaseTestCase,
    held_until,
    logged_exception,
    mark_gate_passed,
)

from .engine import system_prompt_for
from .messages import build_interrupted_turn_message
from .models import GMEvent, GMSession, GMTurnRecord
from .refusal_words import refusal_words
from .retrieval import (
    LEDGER_KIND,
    PROCEDURE_KIND,
    ROLL_KIND,
    SESSION_NOTICE_KIND,
    SHEET_KIND,
)
from .testing import (
    FIXED_GM_REFUSALS,
    a_mapped_place,
    add_character,
    recorded,
    watching_the_line,
    with_fixed_gm_refusals,
)
from .tests import FakeMonotonicClock, turn_clock
from .turn_engine import events as turn_events
from .turn_engine.messages import PLAN_CUT_OFF
from .turn_engine.model import Cut, Paused
from .turn_engine.plan import PLAN_SCHEMA
from .views import SSE_KEEPALIVE

STREAM_URL = "/tarmar/gm/stream/"
CHAT_URL = "/tarmar/gm/"

TWINS_PLAN = json.dumps(
    {
        "actions": [
            {
                "action": "record_attributes",
                "new_character": {"name": "Twain", "label": "the brother"},
                "all": 18,
            },
            {
                "action": "record_attributes",
                "new_character": {"name": "Thread"},
                "all": 18,
            },
        ]
    }
)


def frames(body: str) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for line in body.splitlines()
        if line.startswith("data: ")
    ]


def scripted(*replies, clock: FakeMonotonicClock | None = None):
    """A ``stream_chat`` stand-in answering each call with the next reply.

    Args:
        replies: One reply per model call, in order. A :class:`Paused` reply
            takes its stated time before answering; a :class:`Cut` reply
            ends at its cap, as Ollama's ``done_reason: "length"`` says
            (tarmar-studio #251).
        clock: A fake clock for a test that measures the turn. With one, a
            ``Paused`` reply moves that clock forward instead of sleeping,
            so the turn takes the time the fake model says it took rather
            than whatever a loaded machine allowed (issue #723).

    Returns:
        The ``stream_chat`` stand-in and the list its calls are recorded in.
    """
    calls = []

    def stream(model, messages, *, on_done=None, **kwargs):
        calls.append(messages)
        reply = replies[len(calls) - 1]
        if isinstance(reply, BaseException):
            raise reply
        pause = reply.seconds if isinstance(reply, Paused) else 0.0
        text = reply.reply if isinstance(reply, (Paused, Cut)) else reply
        done_reason = DONE_REASON_LENGTH if isinstance(reply, Cut) else "stop"

        def tokens():
            if clock is not None:
                clock.advance(pause)
            else:
                time.sleep(pause)
            yield from [text] if isinstance(text, str) else text
            if on_done is not None:
                on_done(done_reason)

        return tokens()

    return stream, calls


def refused_before_any_token():
    """A stream the runner refuses for its ``format``, as ``stream_chat``
    raises it: on the first read, before any token (tarmar-studio #251)."""
    raise httpx.HTTPStatusError(
        "structured output is unavailable",
        request=Mock(),
        response=Mock(status_code=STRUCTURED_OUTPUT_UNAVAILABLE_STATUS),
    )
    yield ""  # pragma: no cover - a generator that refuses on its first read


class PlanTurnTestCase(BaseTestCase):
    """A signed-in Game Master and a way to play a turn with scripted replies."""

    def setUp(self):
        super().setUp()
        self.user = self.create_dm()
        self.login_as(self.user)

    def post(self, body: dict) -> tuple[str, list[dict]]:
        response = self.client.post(
            STREAM_URL, json.dumps(body), content_type="application/json"
        )
        self.assertTrue(response.streaming, getattr(response, "content", b""))
        text = b"".join(response.streaming_content).decode()
        return text, frames(text)

    def play(self, *replies, body=None, clock: FakeMonotonicClock | None = None):
        """Play one turn against ``replies``.

        Args:
            replies: What the model answers each call with.
            body: The request body, when the default opening message will
                not do.
            clock: A fake clock, for a test about how long the turn took.
                Given one, the view and the engine read it instead of
                ``time.monotonic``, so the only time that passes is the time
                a ``Paused`` reply says passed (issue #723).

        Returns:
            The raw SSE text, its frames, and the model calls made.
        """
        stream, calls = scripted(*replies, clock=clock)
        with ExitStack() as patches:
            patches.enter_context(
                patch(
                    "gm.turn_engine.model.ollama_client.stream_chat", side_effect=stream
                )
            )
            if clock is not None:
                patches.enter_context(turn_clock(clock))
            text, sent = self.post(
                body or {"message": "Twins called Twain and Thread, all 18s"}
            )
        return text, sent, calls


class PlanTurnViewTest(PlanTurnTestCase):
    @with_fixed_gm_refusals
    def test_the_page_is_told_reading_then_deciding_before_the_narration(self):
        """The plan's first token reaches the page as a status (tarmar-studio #251)."""
        _text, sent, _calls = self.play('{"actions": []}', ["The door ", "opens."])

        shown = [
            frame.get("status") or frame.get("token")
            for frame in sent
            if "status" in frame or "token" in frame
        ]
        self.assertEqual(
            shown,
            [
                FIXED_GM_REFUSALS.turn_status.reading,
                FIXED_GM_REFUSALS.turn_status.deciding,
                FIXED_GM_REFUSALS.turn_status.writing,
                "The door ",
                "opens.",
            ],
        )

    def test_twins_are_planned_run_and_narrated(self):
        _text, sent, calls = self.play(TWINS_PLAN, ["Two figures ", "step forward."])

        statuses = [frame["status"] for frame in sent if "status" in frame]
        self.assertEqual(statuses[0], refusal_words().turn_status.reading)
        self.assertIn("recording attributes for Twain", statuses)
        self.assertEqual(statuses[-1], refusal_words().turn_status.writing)
        procedures = [frame["procedure"] for frame in sent if "procedure" in frame]
        self.assertEqual(len(procedures), 2)
        self.assertTrue(all(frame["ran"] for frame in procedures))
        done = sent[-1]
        self.assertTrue(done["done"])
        self.assertEqual(done["full_response"], "Two figures step forward.")
        self.assertEqual(len(done["procedures"]), 2)

        session = GMSession.objects.get(pk=done["session_id"])
        self.assertEqual(
            [character.name for character in session.attached_characters()],
            ["Twain", "Thread"],
        )
        self.assertEqual(
            [entry.get("kind") for entry in session.history],
            [None, PROCEDURE_KIND, PROCEDURE_KIND, None],
        )
        self.assertEqual(session.history[-1]["content"], "Two figures step forward.")

        plan_call, narrate_call = calls
        self.assertEqual(plan_call[0]["content"], system_prompt_for(True, session.mode))
        self.assertEqual(plan_call[:-1], narrate_call[:-1])
        self.assertTrue(
            plan_call[-1]["content"].endswith(
                "Latest message: Twins called Twain and Thread, all 18s"
            )
        )

        record = GMTurnRecord.objects.get(session=session)
        self.assertEqual(record.outcome, GMTurnRecord.OUTCOME_OK)
        self.assertEqual(len(record.ledger_applied), 2)
        self.assertEqual(record.history_end, 4)
        kinds = list(GMEvent.objects.filter(turn=record).values_list("kind", flat=True))
        self.assertEqual(kinds.count("model_request"), 2)
        self.assertIn("narration", kinds)

    def test_the_model_reads_the_conversation_but_not_hidden_state_blocks(self):
        session = GMSession.objects.create(user=self.user, name="s", mode="play")
        session.history = [
            {"role": "user", "content": "Hello"},
            {"role": "user", "content": "SHEET", "kind": SHEET_KIND},
            {"role": "user", "content": "LEDGER", "kind": LEDGER_KIND},
            {
                "role": "user",
                "content": "chip",
                "kind": ROLL_KIND,
                "roll": {"line": "🎲"},
            },
            {"role": "assistant", "content": "Well met."},
        ]
        session.save()
        character = add_character(session, recorded("Gorn"))

        _text, sent, calls = self.play(
            '{"actions": []}',
            "Onward.",
            body={"session_id": session.pk, "message": "We ride"},
        )

        prefix = calls[0][:-1]
        self.assertEqual(
            [message["content"] for message in prefix[1:]], ["Hello", "Well met."]
        )
        self.assertIn(f"- id {character.pk}: Gorn", calls[0][-1]["content"])
        self.assertEqual(calls[1][:-1], prefix)
        self.assertNotIn("procedures", sent[-1])

    def test_a_player_is_refused_stated_scores_and_told_why(self):
        player = self.create_user(username="player")
        self.logout()
        self.login_as(player)

        _text, sent, calls = self.play(
            json.dumps(
                {
                    "actions": [
                        {
                            "action": "record_attributes",
                            "new_character": {"name": "Bob"},
                            "all": 18,
                        }
                    ]
                }
            ),
            "Bob must roll.",
        )

        (procedure,) = [frame["procedure"] for frame in sent if "procedure" in frame]
        self.assertFalse(procedure["ran"])
        self.assertIn(
            refusal_words().policy.player_stated_scores, calls[1][-1]["content"]
        )
        session = GMSession.objects.get(pk=sent[-1]["session_id"])
        self.assertEqual(list(session.attached_characters()), [])
        record = GMTurnRecord.objects.get(session=session)
        self.assertEqual(len(record.ledger_refused), 1)

    def test_dice_are_rolled_and_kept_as_chips(self):
        plan = json.dumps(
            {
                "actions": [
                    {
                        "action": "roll",
                        "dice": "2d6",
                        "purpose": "the patrol's reaction",
                    }
                ]
            }
        )

        _text, sent, _calls = self.play(
            plan,
            "The patrol shrugs.",
            body={"message": "Roll 2d6 for the patrol's reaction"},
        )

        rolls = [frame["gm_roll"] for frame in sent if "gm_roll" in frame]
        self.assertEqual(len(rolls), 1)
        self.assertTrue(
            rolls[0]["line"].startswith(
                f"🎲 {AI_DM} rolls 2d6 for the patrol's reaction"
            )
        )
        self.assertEqual(sent[-1]["gm_rolls"], rolls)
        session = GMSession.objects.get(pk=sent[-1]["session_id"])
        self.assertEqual(session.history[1]["kind"], ROLL_KIND)

    def test_an_aide_roll_for_a_table_fact_is_refused_not_run(self):
        """Issue #598: dice never decide what happened at the Game Master's table."""
        plan = json.dumps(
            {"actions": [{"action": "roll", "dice": "2d6", "purpose": "the guard"}]}
        )
        question = (
            "Last night my players killed the innkeeper at the Broken Wheel. "
            "Did the town guard see them do it?"
        )

        _text, sent, calls = self.play(
            plan, "I do not know; that is yours to say.", body={"message": question}
        )

        self.assertEqual([frame for frame in sent if "gm_roll" in frame], [])
        (procedure,) = [frame["procedure"] for frame in sent if "procedure" in frame]
        self.assertFalse(procedure["ran"])
        plan_call, narrate_call = calls
        session = GMSession.objects.get(pk=sent[-1]["session_id"])
        self.assertEqual(session.mode, "aide")
        self.assertEqual(plan_call[0]["content"], system_prompt_for(True, "aide"))
        self.assertEqual(plan_call[:-1], narrate_call[:-1])
        self.assertIn("Never plan a roll, or record anything", plan_call[-1]["content"])
        narrate = narrate_call[-1]["content"]
        self.assertIn("Not done: rolling dice, because", narrate)
        self.assertIn(refusal_words().policy.aide_unasked_roll, narrate)
        self.assertIn("say plainly that you do not know it", narrate)

    def test_a_play_turn_still_rolls_without_being_asked(self):
        session = GMSession.objects.create(user=self.user, name="s", mode="play")
        plan = json.dumps(
            {"actions": [{"action": "roll", "dice": "2d6", "purpose": "the guard"}]}
        )

        _text, sent, calls = self.play(
            plan,
            "The guard turns.",
            body={"message": "I slip past the guard", "session_id": session.pk},
        )

        self.assertEqual(len([frame for frame in sent if "gm_roll" in frame]), 1)
        plan_call, narrate_call = calls
        self.assertEqual(plan_call[0]["content"], system_prompt_for(True, "play"))
        self.assertEqual(plan_call[:-1], narrate_call[:-1])
        self.assertNotIn("Never plan a roll", plan_call[-1]["content"])
        self.assertNotIn("house rule", narrate_call[-1]["content"])

    def test_an_unreadable_plan_twice_runs_nothing_and_says_so(self):
        _text, sent, calls = self.play(
            "I will do it.", "Still prose.", "Say that again?"
        )

        self.assertEqual(len(calls), 3)
        self.assertIn(refusal_words().views.plan_unreadable, sent[-1]["notices"])
        self.assertFalse(any("procedure" in frame for frame in sent))

    def test_a_narration_cut_at_its_cap_is_kept_with_a_notice_that_stays(self):
        """The notice goes in the done frame, the turn record and the
        session's own history, which the page renders on every load and the
        model never reads (tarmar-studio #251)."""
        cut_off = refusal_words().views.narration_cut

        _text, sent, _calls = self.play('{"actions": []}', Cut(["The door ", "opens"]))

        self.assertIn(cut_off, sent[-1]["notices"])
        session = GMSession.objects.get(pk=sent[-1]["session_id"])
        self.assertEqual(
            [(entry.get("kind"), entry["content"]) for entry in session.history[-2:]],
            [(None, "The door opens"), (SESSION_NOTICE_KIND, cut_off)],
        )
        record = GMTurnRecord.objects.get(session=session)
        self.assertIn(cut_off, record.notices)
        narration = GMEvent.objects.get(turn=record, kind=turn_events.NARRATION)
        self.assertIs(narration.payload["cut"], True)
        page = self.client.get(f"{CHAT_URL}?session={session.pk}").content.decode()
        at = page.index(escape(cut_off))
        shown = page[at - 300 : at]
        self.assertIn('<div class="message-role">Notice</div>', shown)

        # The next turn's model reads the reply but not the notice.
        _text, _sent, calls = self.play(
            '{"actions": []}',
            "The hall beyond is dark.",
            body={"session_id": session.pk, "message": "We go in"},
        )
        read = [message["content"] for message in calls[0]]
        self.assertIn("The door opens", read)
        self.assertNotIn(cut_off, read)

    def test_a_narration_under_its_cap_has_no_notice(self):
        _text, sent, _calls = self.play('{"actions": []}', "The door opens.")

        self.assertNotIn("notices", sent[-1])
        session = GMSession.objects.get(pk=sent[-1]["session_id"])
        self.assertNotIn(
            SESSION_NOTICE_KIND, [entry.get("kind") for entry in session.history]
        )
        record = GMTurnRecord.objects.get(session=session)
        narration = GMEvent.objects.get(turn=record, kind=turn_events.NARRATION)
        self.assertIs(narration.payload["cut"], False)

    def test_a_plan_cut_at_its_cap_is_asked_for_again_and_recorded(self):
        _text, sent, calls = self.play(Cut(TWINS_PLAN), TWINS_PLAN, "Two step up.")

        self.assertEqual(len(calls), 3)
        self.assertIn(PLAN_CUT_OFF, calls[1][-1]["content"])
        self.assertNotIn("notices", sent[-1])
        record = GMTurnRecord.objects.get(session_id=sent[-1]["session_id"])
        rejected = GMEvent.objects.get(turn=record, kind=turn_events.PLAN_REJECTED)
        self.assertEqual(rejected.payload["errors"], [PLAN_CUT_OFF])
        self.assertIs(rejected.payload["cut"], True)
        replies = {
            event.payload["call"]: event.payload["done_reason"]
            for event in GMEvent.objects.filter(
                turn=record, kind=turn_events.MODEL_RESPONSE
            )
        }
        self.assertEqual(
            replies,
            {"plan": DONE_REASON_LENGTH, "replan": "stop", "narrate": "stop"},
        )
        transcript = self.client.get(
            f"/tarmar/gm/sessions/{record.session_id}/transcript/"
        ).content.decode()
        self.assertIn("model reply to plan (cut at its reply cap):", transcript)
        self.assertIn("model reply to replan:", transcript)

    @override_settings(GM_PLAN_NUM_PREDICT=33, GM_NARRATE_NUM_PREDICT=44)
    def test_each_call_sends_its_own_cap(self):
        sent_options = []
        stream, _calls = scripted('{"actions": []}', "The door opens.")

        def recording(model, messages, **kwargs):
            sent_options.append(kwargs["options"].get("num_predict"))
            return stream(model, messages, **kwargs)

        with patch(
            "gm.turn_engine.model.ollama_client.stream_chat", side_effect=recording
        ):
            self.post({"message": "We walk on"})

        self.assertEqual(sent_options, [33, 44])

    def test_the_plan_is_asked_for_held_to_its_schema(self):
        """The plan and replan send the schema as ``format``; the narration
        sends none (tarmar-studio #251)."""
        formats = []
        stream, _calls = scripted("no plan here", TWINS_PLAN, "Two step up.")

        def recording(model, messages, **call):
            formats.append(call.get("response_format"))
            return stream(model, messages, **call)

        with patch(
            "gm.turn_engine.model.ollama_client.stream_chat", side_effect=recording
        ):
            self.post({"message": "Twins called Twain and Thread, all 18s"})

        self.assertEqual(formats, [PLAN_SCHEMA, PLAN_SCHEMA, None])

    def test_a_runner_refusing_format_costs_one_refused_request_per_process(self):
        """As production's MLX runner did before it had xgrammar (tarmar-studio
        #251): the first plan is asked again without ``format`` before any
        token, and every later plan is asked without it at once."""
        formats = []
        stream, _calls = scripted('{"actions": []}', "Done.", '{"actions": []}', "On.")

        def refusing(model, messages, **call):
            formats.append(call.get("response_format"))
            if call.get("response_format") is None:
                return stream(model, messages, **call)
            return refused_before_any_token()

        with patch(
            "gm.turn_engine.model.ollama_client.stream_chat", side_effect=refusing
        ):
            _text, sent = self.post({"message": "We look around"})
            self.assertNotIn("error", sent[-1])
            session_id = sent[-1]["session_id"]
            _text, sent = self.post({"session_id": session_id, "message": "On"})

        self.assertNotIn("error", sent[-1])
        self.assertEqual(formats, [PLAN_SCHEMA, None, None, None, None])

    @override_settings(GM_FORMAT_REFUSAL_SECONDS=5)
    def test_a_refusal_is_trusted_for_gm_format_refusal_seconds(self):
        """Ollama is on another host, and an upgrade there restarts nothing
        here: after the setting's time the plan asks with ``format`` again
        (tarmar-studio #251)."""
        formats = []
        stream, _calls = scripted('{"actions": []}', "Done.", '{"actions": []}', "On.")

        def refusing(model, messages, **call):
            formats.append(call.get("response_format"))
            if call.get("response_format") is None:
                return stream(model, messages, **call)
            return refused_before_any_token()

        refused_at = 1000.0
        # Read when the refusal is noted, then by the next turn's plan, whose
        # own refusal is noted after.
        clock = Mock(side_effect=[refused_at, refused_at + 5, refused_at + 5])
        with (
            patch(
                "gm.turn_engine.model.ollama_client.stream_chat", side_effect=refusing
            ),
            patch.object(ollama_client, "_now", clock),
        ):
            _text, sent = self.post({"message": "We look around"})
            session_id = sent[-1]["session_id"]
            _text, sent = self.post({"session_id": session_id, "message": "On"})

        self.assertNotIn("error", sent[-1])
        self.assertEqual(formats, [PLAN_SCHEMA, None, None, PLAN_SCHEMA, None, None])

    def test_a_slash_roll_is_narrated_without_planning(self):
        _text, sent, calls = self.play(
            "Seven it is.", body={"message": "2d6", "command": "roll"}
        )

        self.assertEqual(len(calls), 1)
        self.assertIn("The player rolled 2d6: [", calls[0][-1]["content"])
        self.assertEqual(sent[-1]["roll"]["expression"], "2d6")

    def test_a_retry_after_a_break_narrates_what_already_ran(self):
        session = GMSession.objects.create(user=self.user, name="s", mode="aide")
        session.history = [
            {"role": "user", "content": "Roll Fatigue."},
            {
                "role": "user",
                "content": "Gorn: Fatigue roll (2d6) rolled 3 and 4 = 7.",
                "kind": PROCEDURE_KIND,
                "procedure": {"lines": ["⚙️ x"]},
            },
            build_interrupted_turn_message(),
        ]
        session.save()

        _text, sent, calls = self.play(
            "Seven.",
            body={"session_id": session.pk, "message": "Roll Fatigue.", "retry": True},
        )

        self.assertEqual(len(calls), 1)
        self.assertIn(
            "Already done when this message was first sent: Gorn: Fatigue roll",
            calls[0][-1]["content"],
        )
        self.assertEqual(
            calls[0][-1]["content"].count("Latest message: Roll Fatigue."), 1
        )
        session.refresh_from_db()
        self.assertEqual(
            session.history[-1], {"role": "assistant", "content": "Seven."}
        )

    @patch("gm.views.GM_STREAM_KEEPALIVE_SECONDS", 0.05)
    def test_a_slow_plan_keeps_the_page_talking(self):
        # The plan comes once the turn has looked at the line in its
        # silence, as it tells the page: a fixed pause could pass before a
        # loaded machine let the turn wait at all (the sweep of issue #155).
        looked = threading.Event()
        with watching_the_line(looked):
            text, sent, _calls = self.play(
                held_until(looked, ['{"actions": []}']), "Fine."
            )

        self.assertIn(SSE_KEEPALIVE, text)
        waiting = [frame for frame in sent if "elapsed" in frame]
        self.assertEqual(waiting[0]["status"], refusal_words().turn_status.reading)

    @override_settings(GM_STREAM_BUDGET_SECONDS=0.1)
    @patch("gm.views.GM_STREAM_KEEPALIVE_SECONDS", 0.02)
    def test_a_turn_out_of_time_keeps_what_ran_and_says_so(self):
        # The clock moves only when the fake model says it has, so both
        # twins are recorded before the narrate call spends the budget
        # however busy the machine is. Racing a real time.monotonic() here
        # made the assertion below fail as 1 != 2 under load (issue #723).
        _text, sent, _calls = self.play(
            TWINS_PLAN, Paused(0.4, "Too late."), clock=FakeMonotonicClock()
        )

        last = sent[-1]
        self.assertIn("error", last)
        self.assertIn("all six attributes recorded as 18", " ".join(last["notices"]))
        session = GMSession.objects.get(pk=last["session_id"])
        self.assertEqual(session.history[-1]["kind"], "interrupted")
        self.assertEqual(len(list(session.attached_characters())), 2)
        record = GMTurnRecord.objects.get(session=session)
        self.assertEqual(record.outcome, GMTurnRecord.OUTCOME_TOO_SLOW)
        self.assertIn(
            "failed", GMEvent.objects.filter(turn=record).values_list("kind", flat=True)
        )

    def test_a_model_failure_is_reported(self):
        with self.assertLogs("gm.views", "ERROR"):
            _text, sent, _calls = self.play(ConnectionError("model gone"))

        self.assertEqual(sent[-1], {"error": refusal_words().views.server_error})
        record = GMTurnRecord.objects.get(user=self.user)
        self.assertEqual(record.outcome, GMTurnRecord.OUTCOME_ERROR)
        self.assertIsNone(record.history_end)

    def test_an_error_ollama_sends_inside_the_stream_is_reported(self):
        """Not a quiet, empty reply (tarmar-studio #251): the player is told
        the turn failed, and the log keeps Ollama's words."""
        with self.assertLogs("gm.views", "ERROR") as logged:
            _text, sent, _calls = self.play(StreamReportedError("runner crashed"))

        self.assertEqual(sent[-1], {"error": refusal_words().views.server_error})
        self.assertIn("runner crashed", "\n".join(logged.output))
        record = GMTurnRecord.objects.get(user=self.user)
        self.assertEqual(record.outcome, GMTurnRecord.OUTCOME_ERROR)

    def test_a_grounding_step_that_fails_is_told_not_fatal(self):
        with (
            patch(
                "gm.services.pending_battle_entries", side_effect=RuntimeError("boom")
            ),
            self.assertLogs("gm.services", "ERROR") as logs,
        ):
            _text, sent, _calls = self.play(
                '{"actions": []}',
                "Onward.",
                body={
                    "session_id": GMSession.objects.create(user=self.user, name="s").pk,
                    "message": "go",
                },
            )
        self.assertIn("battle log could not be attached", sent[-1]["notices"][0])
        self.assertIn("RuntimeError", "\n".join(logs.output))

    def test_a_narration_naming_a_place_moves_the_map(self):
        _text, sent, _calls = self.play(
            '{"actions": []}', f"You reach {a_mapped_place()} at dusk."
        )
        self.assertIn("map", sent[-1])


class PlanTurnTranscriptTest(PlanTurnTestCase):
    """A plan turn's events are in its transcript, text and JSON (issue #590)."""

    def test_the_transcript_lists_the_turns_events(self):
        _text, sent, _calls = self.play(TWINS_PLAN, "Two figures step forward.")
        session_id = sent[-1]["session_id"]
        url = f"/tarmar/gm/sessions/{session_id}/transcript/"

        text = self.client.get(url).content.decode()
        self.assertIn("  events:", text)
        self.assertIn("state: planning", text)
        self.assertIn("model call plan: 1 messages before the last", text)
        self.assertIn(
            "model call narrate: 1 messages before the last (unchanged)", text
        )
        self.assertIn('model reply to plan:\n    | {"actions"', text)
        self.assertIn("action: Twain (the brother) is a new character", text)
        self.assertIn("narration saved (25 characters)", text)
        self.assertIn('plan: {"actions"', text)

        payload = json.loads(self.client.get(url, {"format": "json"}).content)
        events = payload["turns"][0]["events"]
        request = next(event for event in events if event["kind"] == "model_request")
        self.assertEqual(
            set(request["payload"]),
            {"call", "model", "prefix_messages", "last_message"},
        )
        self.assertTrue(
            request["payload"]["last_message"]["content"].endswith("all 18s")
        )

    def test_a_roll_event_reads_as_its_dice_line(self):
        plan = json.dumps({"actions": [{"action": "roll", "dice": "1d6"}]})
        _text, sent, _calls = self.play(plan, "Fine.", body={"message": "Roll 1d6"})
        text = self.client.get(
            f"/tarmar/gm/sessions/{sent[-1]['session_id']}/transcript/"
        ).content.decode()
        self.assertIn(f"roll: 🎲 {AI_DM} rolls 1d6: [", text)


class AFailureWithNoMessageTest(PlanTurnTestCase):
    """A failure says something, however the exception was raised (#663).

    ``str()`` of an exception raised with no arguments is ``""``. The view
    streamed that verbatim, chat.js guarded its whole failure path behind
    ``if (data.error)``, and no done frame follows a failure -- so the stream
    ended, the thinking line stayed, and the player watched it for good while
    the server had the turn recorded as failed. Since #13 the reason is a
    fixed sentence, which is never empty.
    """

    def test_the_stream_says_what_went_wrong(self):
        with self.assertLogs("gm.views", "ERROR"):
            _text, sent, _calls = self.play(RuntimeError())

        self.assertEqual(sent[-1].get("error"), refusal_words().views.server_error)

    def test_the_record_keeps_the_same_reason(self):
        with self.assertLogs("gm.views", "ERROR"):
            self.play(RuntimeError())

        record = GMTurnRecord.objects.latest("pk")
        self.assertEqual(record.outcome, GMTurnRecord.OUTCOME_ERROR)
        self.assertEqual(record.error, refusal_words().views.server_error)


class ExceptionTextIsNotShownToThePlayerTest(PlanTurnTestCase):
    """A failed turn tells a player a fixed sentence, not the exception (#13).

    The exception's text can carry file paths, SQL or the model host's
    address. It goes to the log with its traceback; the stream frame, the
    turn's record and the ``gm:turn`` answer a page reads it back from all
    carry the fixed sentence.
    """

    SECRET = "OLLAMA_TOKEN=s3cr3t-7f2a at http://10.0.0.9:11434/api/chat"

    def setUp(self):
        super().setUp()
        self.user = self.create_player()
        self.login_as(self.user)
        # Signing in as someone else flushed the session, gate flag and all.
        mark_gate_passed(self.client)

    def test_the_stream_record_and_turn_state_carry_the_fixed_sentence(self):
        with self.assertLogs("gm.views", "ERROR") as logs:
            text, sent, _calls = self.play(ConnectionError(self.SECRET))

        self.assertNotIn("s3cr3t", text)
        self.assertEqual(sent[-1], {"error": refusal_words().views.server_error})
        record = GMTurnRecord.objects.get(user=self.user)
        self.assertEqual(record.error, refusal_words().views.server_error)
        state = self.client.get(f"/tarmar/gm/turns/{record.pk}/")
        self.assertNotIn("s3cr3t", state.content.decode())
        self.assertEqual(state.json()["error"], refusal_words().views.server_error)
        self.assertIn(self.SECRET, str(logged_exception(logs.records[0])))
