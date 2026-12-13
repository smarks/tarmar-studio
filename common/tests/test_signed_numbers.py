"""``common.signed_numbers.signed``: the one modifier formatter the Games
Master's prompt and the battle turn menu share."""

from django.test import SimpleTestCase

from common.signed_numbers import signed


class SignedTest(SimpleTestCase):
    def test_a_positive_number_gains_a_plus(self) -> None:
        self.assertEqual(signed(2), "+2")

    def test_zero_has_no_sign(self) -> None:
        self.assertEqual(signed(0), "0")

    def test_a_negative_number_takes_the_typographic_minus(self) -> None:
        self.assertEqual(signed(-3), "−3")
        self.assertNotIn("-", signed(-3))
