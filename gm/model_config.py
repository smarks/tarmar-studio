"""GM settings, read from the environment by both the web GM and the CLI.

Django's ``tarmar_studio/settings.py`` and the standalone ``cli/gm.py`` both
need the model name, context window and temperature the GM talks to Ollama
with (:class:`GMModelConfig`), and both need the canon-retrieval knobs that
ground each turn (:class:`GMRetrievalConfig`). This module is the single
source of truth for those variable names and their defaults; it must stay
free of Django imports because the CLI runs without one.

Issue #324 replaced the custom ``tarmar-gm`` Ollama model (whose Modelfile
carried these as ``PARAMETER`` lines) with plain environment settings, so
switching models is an env change rather than an ``ollama create`` step on
the LLM host. Issue #337 brought the retrieval knobs in alongside them: the
CLI had been re-reading the same five variables with the same five defaults
written out a second time.
"""

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from gm.retrieval import (
    DEFAULT_CORPUS_ROOT,
    DEFAULT_EMBED_BUDGET_SECONDS,
    DEFAULT_EMBED_MODEL,
    DEFAULT_INDEX_PATH,
    DEFAULT_MAX_EXCERPT_TOKENS,
    DEFAULT_TOP_K,
)

GM_MODEL_ENV = "GM_MODEL"
GM_NUM_CTX_ENV = "GM_NUM_CTX"
GM_TEMPERATURE_ENV = "GM_TEMPERATURE"
GM_RECAP_NUM_PREDICT_ENV = "GM_RECAP_NUM_PREDICT"
GM_PLAN_NUM_PREDICT_ENV = "GM_PLAN_NUM_PREDICT"
GM_NARRATE_NUM_PREDICT_ENV = "GM_NARRATE_NUM_PREDICT"
GM_FORMAT_REFUSAL_SECONDS_ENV = "GM_FORMAT_REFUSAL_SECONDS"

# The model production runs (datahorde's .env sets the same name). It is the
# default so that a development server, which has no .env, asks the shared
# Ollama host for the model already loaded there: any other name makes Ollama
# load a second GM-sized model and evict the one live turns depend on (issue
# #65; an eviction on 2026-09-16 failed a live turn). Every other copy of this
# name (README, CLAUDE.md, .env.example, docs) is pinned to this constant by
# ``GMModelDefaultSingleSourceTest`` in gm/tests.py.
DEFAULT_GM_MODEL = "qwen3.6:27b-mlx"
# The GM model that was the default before issue #65 and is still on the Mac
# Studio's disk. It is a fallback: select it by setting GM_MODEL on purpose,
# never by default, and mention it in prose only as the fallback.
FALLBACK_GM_MODEL = "qwen3:32b"
# Production's window (issue #907). The default was 32768 while the prompt was
# under 7k tokens; at about 12k tokens for the longest of the four prompts, a
# 32k window would give the prompt over a third of the context, and a quarter
# of it (SYSTEM_PROMPT_CONTEXT_SHARE) is less than either canon's prompt.
# It must equal production's window for the same reason DEFAULT_GM_MODEL must
# equal production's model: every request carries ``options.num_ctx``, and
# Ollama reloads a resident model when a request asks for a different context
# size, which forces a reload of production's model, about a minute, before
# its next turn can run (issue #65).
DEFAULT_GM_NUM_CTX = 65536
DEFAULT_GM_TEMPERATURE = 0.8
# The most tokens a session recap may run to (tarmar-studio #324). The recap
# call had neither a cap nor ``think: false``, so the model thought before
# writing: on 2026-12-08 a fold generated 2,058 to 3,023 tokens for a saved
# recap of 780 to 1,050 characters, and took 112 to 124 s on an idle Mac Studio.
# The recap is kept to ``gm.summary.MAX_SUMMARY_CHARS`` (2,000 characters,
# about 500 tokens), so 512 leaves the length ``gm.summary.SUMMARY_REQUEST``
# asks for room to overrun without letting a runaway reply hold the model
# server. ``gm.services.write_session_recap`` sends it with ``think: false``.
DEFAULT_GM_RECAP_NUM_PREDICT = 512
# The most tokens a turn's plan and its narration may run to (tarmar-studio
# #251). They save no time on an ordinary turn; they stop a runaway reply from
# holding the one model server. Measured 2026-12-08 and reported on #251
# (its 2026-12-09 comment): in the 115 of 132 production turns from
# 2026-09-17 to 2026-12-04 whose token counts were recorded, the longest plan
# was 225 tokens and the longest narration 398; in the behaviour check's 512
# baseline calls the longest narration was 1,384 tokens, once, in the
# ledger_numbers scenario.
# A plan cut at its cap is asked for again, and a narration cut at its cap is
# kept with a notice to the player (``[views] narration_cut``).
DEFAULT_GM_PLAN_NUM_PREDICT = 512
DEFAULT_GM_NARRATE_NUM_PREDICT = 1024
# How long a runner's refusal of ``format`` (Ollama's 501) is trusted before
# the GM asks with ``format`` again (tarmar-studio #251). Ollama runs on
# another host than the app, so an upgrade there that brings structured
# output restarts nothing here; for this long after a refusal each structured
# call sends the schema in the prompt at once, then one call tries ``format``
# again. An hour costs a refusing runner one refused request per worker an
# hour, and an upgraded one an hour at most before it is used.
DEFAULT_GM_FORMAT_REFUSAL_SECONDS = 3600

#: The largest share of ``GM_NUM_CTX`` the GM system prompt may take (issue
#: #907). The ceiling is in estimated tokens -- characters divided by four,
#: plus the per-message framing, by :func:`gm.retrieval.estimate_message_tokens`
#: -- which run about 6% under Ollama's own count. It replaced a 40,000-character cap that was raised by hand three
#: times, each time a batch needed room, and that a batch near the line was
#: tempted to meet by cutting content.
#:
#: What the share protects is the rest of the window. The system prompt goes
#: first on every call; behind it come the conversation (player and GM turns,
#: the recap, canon excerpt blocks of at most ``GM_RETRIEVAL_MAX_TOKENS`` --
#: 900 by default -- and the state block), and at the end
#: :data:`gm.retrieval.REPLY_RESERVE_TOKENS` (2,048) is kept for the reply.
#: A session's history, system prompt included, is folded into a recap once it
#: passes :data:`gm.summary.FOLD_AT_FRACTION` (0.6) of the window less that
#: reserve: 38,093 tokens at production's 65,536. A quarter of the window is
#: 16,384 tokens, so the prompt plus one turn's excerpts (17,284) stays under
#: half of the history a session may carry before it folds, and more than half
#: of it is always conversation. The fold runs between turns. What keeps
#: prompt, excerpts and conversation inside the window on each call is the
#: context guard (:func:`gm.retrieval.model_messages`): it drops the oldest
#: excerpt blocks whenever what is sent would pass the window less the reply
#: reserve (63,488 tokens at 65,536), and logs a warning when only player and
#: GM turns are left. Much past a quarter, the conversation a session may
#: carry before it folds becomes smaller than the prompt itself (at 0.3,
#: 18,432 tokens against a 19,660-token prompt), and the fold comes round
#: sooner each time the prompt grows.
#:
#: Reference figures, 2026-10-09: under the Tarmar canon the shortest prompt
#: (``system_prompt()``) estimates at 9,685 tokens, and the deploy warm-up's
#: probe, which sends it with a one-line question, measured 10,280 prompt
#: tokens from Ollama -- the four-characters-per-token estimate runs about 6%
#: under the model's tokenizer. The longest of the four prompts (a DM consulting
#: the aide) estimates at 11,985 tokens under the Tarmar canon and 11,124 under
#: the default one: 73% of the ceiling at 65,536. With Spencer's rulings of
#: 2026-12-15 in it (#365, #368, #369, #372), the longest estimates at 14,222
#: tokens under the Tarmar canon, 87% of the ceiling, and 13,266 under the
#: default one; nothing was measured on the model that day.
SYSTEM_PROMPT_CONTEXT_SHARE = 0.25


def system_prompt_token_ceiling(num_ctx: int) -> int:
    """The most tokens the GM system prompt may take in a ``num_ctx`` window.

    Args:
        num_ctx: The model's context window in tokens (``GM_NUM_CTX``).

    Returns:
        :data:`SYSTEM_PROMPT_CONTEXT_SHARE` of ``num_ctx``, rounded down.
    """
    return int(num_ctx * SYSTEM_PROMPT_CONTEXT_SHARE)


@dataclass(frozen=True)
class GMModelConfig:
    """What the GM sends to Ollama on its ``/api/chat`` calls.

    Attributes:
        model: The model every call names.
        num_ctx: The context window every call asks for.
        temperature: The sampling temperature every call asks for.
        recap_num_predict: The reply cap on a session recap's call only.
        plan_num_predict: The reply cap on a turn's plan and replan calls.
        narrate_num_predict: The reply cap on a turn's narration calls.
        format_refusal_seconds: How long a refusal of ``format`` is trusted.
    """

    model: str = DEFAULT_GM_MODEL
    num_ctx: int = DEFAULT_GM_NUM_CTX
    temperature: float = DEFAULT_GM_TEMPERATURE
    recap_num_predict: int = DEFAULT_GM_RECAP_NUM_PREDICT
    plan_num_predict: int = DEFAULT_GM_PLAN_NUM_PREDICT
    narrate_num_predict: int = DEFAULT_GM_NARRATE_NUM_PREDICT
    format_refusal_seconds: int = DEFAULT_GM_FORMAT_REFUSAL_SECONDS

    @classmethod
    def from_environ(cls, environ: Mapping[str, str] | None = None) -> "GMModelConfig":
        """Build the config from ``environ`` (default ``os.environ``).

        Unset or blank variables fall back to the defaults. A variable that is
        set but not parseable (``GM_NUM_CTX=lots``) raises ``ValueError`` naming
        the variable rather than silently using the default, so a typo in a
        deploy environment fails at boot instead of at the first GM turn. A
        reply cap below 1 is refused the same way: 0 would ask for an empty
        reply, and Ollama takes -1 as no cap at all.
        """
        source = os.environ if environ is None else environ
        model = source.get(GM_MODEL_ENV, "").strip() or DEFAULT_GM_MODEL
        num_ctx = _parse_env_number(source, GM_NUM_CTX_ENV, DEFAULT_GM_NUM_CTX, int)
        temperature = _parse_env_number(
            source, GM_TEMPERATURE_ENV, DEFAULT_GM_TEMPERATURE, float
        )
        return cls(
            model=model,
            num_ctx=num_ctx,
            temperature=temperature,
            recap_num_predict=_parse_env_positive_int(
                source, GM_RECAP_NUM_PREDICT_ENV, DEFAULT_GM_RECAP_NUM_PREDICT
            ),
            plan_num_predict=_parse_env_positive_int(
                source, GM_PLAN_NUM_PREDICT_ENV, DEFAULT_GM_PLAN_NUM_PREDICT
            ),
            narrate_num_predict=_parse_env_positive_int(
                source, GM_NARRATE_NUM_PREDICT_ENV, DEFAULT_GM_NARRATE_NUM_PREDICT
            ),
            format_refusal_seconds=_parse_env_positive_int(
                source,
                GM_FORMAT_REFUSAL_SECONDS_ENV,
                DEFAULT_GM_FORMAT_REFUSAL_SECONDS,
            ),
        )

    def options(self) -> dict[str, int | float]:
        """The ``options`` object for an uncapped Ollama ``/api/chat`` call."""
        return {"num_ctx": self.num_ctx, "temperature": self.temperature}

    def recap_options(self) -> dict[str, int | float]:
        """The ``options`` for a session recap's call (tarmar-studio #324)."""
        return self._capped(self.recap_num_predict)

    def plan_options(self) -> dict[str, int | float]:
        """The ``options`` for a turn's plan and replan calls (tarmar-studio #251)."""
        return self._capped(self.plan_num_predict)

    def narrate_options(self) -> dict[str, int | float]:
        """The ``options`` for a turn's narration calls (tarmar-studio #251)."""
        return self._capped(self.narrate_num_predict)

    def _capped(self, num_predict: int) -> dict[str, int | float]:
        """:meth:`options` with the reply capped at ``num_predict`` tokens.

        ``num_predict`` is a per-request option, not one Ollama loads the model
        with as it does ``num_ctx``: the cache warmer (:mod:`gm.warmup`) already
        sends its own ``num_predict`` to warm the prompt cache that uncapped
        turns then reuse.
        """
        return {**self.options(), "num_predict": num_predict}


GM_RETRIEVAL_ENABLED_ENV = "GM_RETRIEVAL_ENABLED"
GM_EMBED_MODEL_ENV = "GM_EMBED_MODEL"
GM_RETRIEVAL_TOP_K_ENV = "GM_RETRIEVAL_TOP_K"
GM_RETRIEVAL_MAX_TOKENS_ENV = "GM_RETRIEVAL_MAX_TOKENS"
GM_INDEX_PATH_ENV = "GM_INDEX_PATH"
GM_CORPUS_ROOT_ENV = "GM_CORPUS_ROOT"
GM_EMBED_BUDGET_SECONDS_ENV = "GM_EMBED_BUDGET_SECONDS"


@dataclass(frozen=True)
class GMRetrievalConfig:
    """The canon-retrieval knobs that ground each GM turn (issue #325).

    Defaults come from :mod:`gm.retrieval`, which owns the retrieval
    behaviour itself; this class only says how the environment names them.

    Attributes:
        enabled: Whether a turn is grounded in retrieved canon at all. The
            web GM additionally forces this off under pytest -- that is a
            property of the test run, not of the environment, so it stays in
            ``settings.py``.
        embed_model: Ollama embedding model the index was built with.
        top_k: Canon chunks retrieved per turn.
        max_excerpt_tokens: Cap on one turn's excerpt block, in estimated
            tokens.
        index_path: Where ``manage.py build_gm_index`` writes the index.
        corpus_root: The canon tree the index is built from.
        embed_budget_seconds: The longest a turn waits to embed the player's
            message (issue #315).
    """

    enabled: bool = True
    embed_model: str = DEFAULT_EMBED_MODEL
    top_k: int = DEFAULT_TOP_K
    max_excerpt_tokens: int = DEFAULT_MAX_EXCERPT_TOKENS
    index_path: Path = DEFAULT_INDEX_PATH
    corpus_root: Path = DEFAULT_CORPUS_ROOT
    embed_budget_seconds: float = DEFAULT_EMBED_BUDGET_SECONDS

    @classmethod
    def from_environ(
        cls, environ: Mapping[str, str] | None = None
    ) -> "GMRetrievalConfig":
        """Build the config from ``environ`` (default ``os.environ``).

        Unset or blank variables fall back to the defaults; a set but
        unparseable number raises ``ValueError`` naming the variable, the
        same way :meth:`GMModelConfig.from_environ` does.
        """
        source = os.environ if environ is None else environ
        return cls(
            enabled=_parse_env_flag(source, GM_RETRIEVAL_ENABLED_ENV, True),
            embed_model=source.get(GM_EMBED_MODEL_ENV, "").strip()
            or DEFAULT_EMBED_MODEL,
            top_k=_parse_env_number(source, GM_RETRIEVAL_TOP_K_ENV, DEFAULT_TOP_K, int),
            max_excerpt_tokens=_parse_env_number(
                source,
                GM_RETRIEVAL_MAX_TOKENS_ENV,
                DEFAULT_MAX_EXCERPT_TOKENS,
                int,
            ),
            index_path=_parse_env_path(source, GM_INDEX_PATH_ENV, DEFAULT_INDEX_PATH),
            corpus_root=_parse_env_path(
                source, GM_CORPUS_ROOT_ENV, DEFAULT_CORPUS_ROOT
            ),
            embed_budget_seconds=positive_seconds_from_environ(
                source, GM_EMBED_BUDGET_SECONDS_ENV, DEFAULT_EMBED_BUDGET_SECONDS
            ),
        )


def _parse_env_flag(
    source: Mapping[str, str], variable_name: str, default: bool
) -> bool:
    """Read a boolean variable, spelled the way ``settings.DEBUG`` reads its own.

    Anything other than a case-insensitive ``"true"`` is false; unset or
    blank falls back to ``default``.
    """
    raw_value = source.get(variable_name, "").strip()
    if not raw_value:
        return default
    return raw_value.lower() == "true"


def _parse_env_path(
    source: Mapping[str, str], variable_name: str, default: Path
) -> Path:
    """Read a filesystem path variable, falling back to ``default`` when blank."""
    raw_value = source.get(variable_name, "").strip()
    return Path(raw_value) if raw_value else default


def _parse_env_number[NumberType: (int, float)](
    source: Mapping[str, str],
    variable_name: str,
    default: NumberType,
    parser: type[NumberType],
) -> NumberType:
    raw_value = source.get(variable_name, "").strip()
    if not raw_value:
        return default
    try:
        return parser(raw_value)
    except ValueError as error:
        raise ValueError(
            f"{variable_name} must be a {parser.__name__}, got {raw_value!r}"
        ) from error


def positive_seconds_from_environ(
    source: Mapping[str, str], variable_name: str, default: float
) -> float:
    """Read a budget in seconds that must be a finite number above 0.

    A budget of 0 or less gives every call it bounds no time at all, so the
    work it bounds is skipped on every turn, and ``nan`` or ``inf`` passes
    through ``min()`` and the clock arithmetic into the timeouts and the
    turn's recorded events, where Postgres's jsonb refuses ``NaN``. Each
    stops startup instead. Shared by this module and ``settings.py``, which
    reads the turn budgets with it.

    Args:
        source: The environment to read.
        variable_name: The variable's name, used in the error.
        default: The value when the variable is unset or blank.

    Returns:
        The variable's value, or ``default``.

    Raises:
        ValueError: The value is not a number, or is not finite and above 0.
    """
    value = _parse_env_number(source, variable_name, default, float)
    if not (math.isfinite(value) and value > 0):
        raise ValueError(
            f"{variable_name} must be a number of seconds above 0, got {value}"
        )
    return value


def _parse_env_positive_int(
    source: Mapping[str, str], variable_name: str, default: int
) -> int:
    """Read a whole-number variable that must be 1 or more.

    Args:
        source: The environment to read.
        variable_name: The variable's name, used in the error.
        default: The value when the variable is unset or blank.

    Returns:
        The variable's value, or ``default``.

    Raises:
        ValueError: The value is not a whole number, or is below 1.
    """
    value = _parse_env_number(source, variable_name, default, int)
    if value < 1:
        raise ValueError(f"{variable_name} must be 1 or more, got {value}")
    return value
