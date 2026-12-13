"""The names a plan is spelled with, kept where any module can import them.

:mod:`gm.turn_engine.plan` reads and constrains plans by these names, and the
prompts (:mod:`gm.engine`, :mod:`gm.turn_engine.messages`) show the model the
same outline. They live in a module that imports nothing, because
:mod:`gm.engine` is itself imported by the plan reader's policy, so it cannot
import the reader (tarmar-studio #251).
"""

#: A plan's list of actions, and the field naming each action's kind: the
#: keys :func:`gm.turn_engine.plan.read_plan` reads and
#: :data:`gm.turn_engine.plan.PLAN_SCHEMA` constrains.
ACTIONS_KEY = "actions"
ACTION_KEY = "action"

#: A plan's outline, as the prompts and the errors that send a plan back
#: spell it.
PLAN_OUTLINE = f'{{"{ACTIONS_KEY}": [...]}}'

#: The plan of a turn that needs no actions.
EMPTY_PLAN = f'{{"{ACTIONS_KEY}": []}}'
