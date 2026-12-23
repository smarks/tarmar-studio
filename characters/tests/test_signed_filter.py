"""|signed: a modifier as the character sheet's tiles show it (#338 item 22).

The sheet's filter is the site's one rule for a signed number (#342): the
template tag library ``signed_numbers`` hands ``common.signed_numbers.signed``
to the templates, so a tile and every other page sign a number alike.
"""

from django.template import Context, Template
from django.test import SimpleTestCase

from common.signed_numbers import MINUS_SIGN, PLUS_SIGN, signed


class SignedFilterTest(SimpleTestCase):
    def test_it_signs_positive_zero_and_negative_values(self):
        self.assertEqual(signed(3), f"{PLUS_SIGN}3")
        self.assertEqual(signed(0), f"{PLUS_SIGN}0")
        self.assertEqual(signed(-2), f"{MINUS_SIGN}2")

    def test_the_template_filter_is_the_shared_helper(self):
        through_filter = Template("{% load signed_numbers %}{{ value|signed }}")
        for value in (-12, -6, -1, 0, 1, 2, 12):
            with self.subTest(value=value):
                self.assertEqual(
                    through_filter.render(Context({"value": value})), signed(value)
                )
