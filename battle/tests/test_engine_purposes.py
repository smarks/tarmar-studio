"""The scan of the engine's source for what it rolls dice for."""

from types import ModuleType
from unittest import mock

from django.test import SimpleTestCase

from . import engine_purposes as scan
from .engine_purposes import engine_purposes

SOURCE = """
roll("1d6", purpose="fumble")
roll("1d20", purpose=ATTACK_PURPOSE)
roll("1d20", purpose=words.ESCAPE)
roll("1d20", purpose=purpose)
drop(figure, purpose="cast", payload_key=DROPPED)
"""


class EnginePurposesTest(SimpleTestCase):
    def setUp(self) -> None:
        self.module = ModuleType("engine")
        self.module.__dict__["ATTACK_PURPOSE"] = "attack"
        self.module.__dict__["words"] = ModuleType("words")
        self.module.__dict__["words"].__dict__["ESCAPE"] = "escape"

    def scanned(self, source: str, **options: tuple[str, ...]) -> set[str]:
        with mock.patch.object(scan.inspect, "getsource", return_value=source):
            return engine_purposes(self.module, **options)

    def test_a_purpose_is_read_quoted_or_by_its_constant(self) -> None:
        self.assertEqual(self.scanned(SOURCE), {"fumble", "attack", "escape", "cast"})

    def test_a_call_with_a_keyword_passed_over_is_left_out(self) -> None:
        self.assertEqual(
            self.scanned(SOURCE, without=("payload_key",)),
            {"fumble", "attack", "escape"},
        )

    def test_a_constant_that_is_not_there_is_an_error(self) -> None:
        with self.assertRaises(AttributeError):
            self.scanned("roll(purpose=GONE)")
