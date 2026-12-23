"""Values for ``common.tests.test_refusal_scan`` to import (#261).

The scan resolves a name imported from another project module by loading it,
so its tests need a module of the project's whose values they control.
"""

SENTENCE = "a sentence kept in another module"
SENTENCES = ("one sentence kept here", "another sentence kept here")
REASON_CODE = "reason_code"
NUMBERS = (1, 2)
