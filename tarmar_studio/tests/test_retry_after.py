"""Every 429 the site sends names the wait that is left (issue #322).

The account limiters and the gate answered ``Retry-After`` with their whole
window however much of it had passed, and the 429 page's minutes came from
the same number: a client refused 290 s into a 300 s window was told 300.
The guest-battle refusal sent no ``Retry-After`` at all. Each limiter is
driven here on a still clock to a point between two whole seconds, so a
wait that is the whole window, or one rounded down, is caught; and a client
that waits as long as it was told is then served.
"""

import math
import re
from datetime import timedelta
from unittest.mock import Mock, patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.login_limit import FAILED_LOGIN_MAX_ATTEMPTS, FAILED_LOGIN_WINDOW_SECONDS
from accounts.tests.test_email_change import EmailChangeTestCase
from accounts.views import EmailChangeView, PasswordResetView
from battle.limits import (
    GUEST_BATTLE_WINDOW_SECONDS,
    GUEST_BATTLES_PER_WINDOW,
    GUEST_LIVE_BATTLE_CAP,
    GUEST_LIVE_WINDOW_HOURS,
    charge_guest_creation,
)
from battle.models import Battle, BattleDraft
from battle.tests.test_guest_play import GuestClientMixin
from common.middleware import GateRateLimitMiddleware
from common.rate_limit import RETRY_AFTER_HEADER
from common.test_helpers import (
    TEST_PASSWORD,
    BaseTestCase,
    FakeWallClock,
    limiter_clock,
    mark_gate_passed,
)

#: How far into its window each refusal below lands: past the first minute
#: and between two whole seconds, so the seconds left round up and the
#: minutes differ from the whole window's.
SECONDS_INTO_THE_WINDOW = 179.5
WRONG_PASSWORD = "not-the-password"
WRONG_PASSPHRASE = "gandalf"
#: An address no account has, so the reset form sends nothing.
NOBODYS_ADDRESS = "nobody@example.com"
#: How long a guest's battle counts against the live cap.
LIVE_WINDOW_SECONDS = GUEST_LIVE_WINDOW_HOURS * 3600


def seconds_left(window_seconds: int, seconds_into_it: float) -> int:
    """What a refusal ``seconds_into_it`` a window must say: rounded up."""
    return math.ceil(window_seconds - seconds_into_it)


def assert_refused_for(test: TestCase, response, wait_seconds: int) -> None:
    """``response`` is a 429 whose ``Retry-After`` is ``wait_seconds``.

    Args:
        test: The test asserting it.
        response: The refusal.
        wait_seconds: What ``Retry-After`` must say.
    """
    test.assertEqual(response.status_code, 429)
    test.assertEqual(response[RETRY_AFTER_HEADER], str(wait_seconds))


def assert_lockout_page_waits(test: TestCase, response, wait_seconds: int) -> None:
    """The 429 page says ``wait_seconds`` in its header and in its minutes.

    Args:
        test: The test asserting it.
        response: The rendered 429.
        wait_seconds: What ``Retry-After`` must say; the page's minutes are
            the same wait, rounded up, and the only minutes it names.
    """
    assert_refused_for(test, response, wait_seconds)
    page_minutes = re.findall(r"(\d+) minutes?\b", response.content.decode())
    test.assertEqual(page_minutes, [str(math.ceil(wait_seconds / 60))])


class LockoutPageNamesTheWaitLeftTest(BaseTestCase):
    """The gate, the sign-ins and the password reset: one page."""

    def setUp(self) -> None:
        super().setUp()
        self.clock = FakeWallClock()
        self.enterContext(limiter_clock(self.clock))

    def refuse_then_serve(self, attempt, spend, max_attempts, window_seconds):
        """Spend a budget, be refused partway through its window, wait as
        told, and be let through.

        Args:
            attempt: Makes one request and returns its response.
            spend: Makes one request that counts against the budget.
            max_attempts: The budget.
            window_seconds: The limiter's window.
        """
        for _ in range(max_attempts):
            self.assertNotEqual(spend().status_code, 429)
        self.clock.advance(SECONDS_INTO_THE_WINDOW)
        wait_seconds = seconds_left(window_seconds, SECONDS_INTO_THE_WINDOW)
        assert_lockout_page_waits(self, attempt(), wait_seconds)

        self.clock.advance(wait_seconds)
        self.assertNotEqual(attempt().status_code, 429)

    def test_the_gate(self) -> None:
        def guess():
            return self.client.post("/gate/", {"passphrase": WRONG_PASSPHRASE})

        self.refuse_then_serve(
            guess,
            guess,
            GateRateLimitMiddleware.MAX_ATTEMPTS,
            GateRateLimitMiddleware.WINDOW_SECONDS,
        )

    def _sign_in_at(self, url: str):
        user = self.create_user()
        mark_gate_passed(self.client)

        def sign_in(password: str = WRONG_PASSWORD):
            return self.client.post(
                url, {"username": user.username, "password": password}
            )

        self.refuse_then_serve(
            sign_in,
            sign_in,
            FAILED_LOGIN_MAX_ATTEMPTS,
            FAILED_LOGIN_WINDOW_SECONDS,
        )

    def test_the_sign_in(self) -> None:
        self._sign_in_at(reverse("login"))

    def test_the_admin_sign_in(self) -> None:
        self._sign_in_at(reverse("admin:login"))

    def test_the_password_reset(self) -> None:
        def ask():
            return self.client.post(
                reverse("password_reset"), {"email": NOBODYS_ADDRESS}
            )

        self.refuse_then_serve(
            ask,
            ask,
            PasswordResetView.RESET_MAX_REQUESTS,
            PasswordResetView.RESET_WINDOW_SECONDS,
        )


class EmailChangeNamesTheWaitLeftTest(EmailChangeTestCase):
    """The email change form's 429, on the same page as the lockouts."""

    def test_the_email_change(self) -> None:
        clock = FakeWallClock()
        self.enterContext(limiter_clock(clock))
        for _ in range(EmailChangeView.CHANGE_MAX_REQUESTS):
            self.assertEqual(self.request_change(password="wrong").status_code, 200)
        clock.advance(SECONDS_INTO_THE_WINDOW)
        wait_seconds = seconds_left(
            EmailChangeView.CHANGE_WINDOW_SECONDS, SECONDS_INTO_THE_WINDOW
        )

        assert_lockout_page_waits(self, self.request_change(), wait_seconds)

        clock.advance(wait_seconds)
        self.assertNotEqual(
            self.request_change(password=TEST_PASSWORD).status_code, 429
        )


class GuestBattleRefusalNamesTheWaitTest(GuestClientMixin):
    """The guest-battle 429 sends ``Retry-After``, and says it in its body."""

    def setUp(self) -> None:
        super().setUp()
        self.clock = FakeWallClock()
        self.enterContext(limiter_clock(self.clock))
        # The live cap counts back from battle.limits' own clock.
        self.enterContext(
            patch(
                "battle.limits.timezone",
                Mock(wraps=timezone, now=self.clock.aware),
            )
        )

    def create(self):
        return self.client.post(reverse("battle:setup-create"))

    def assert_waits(self, response, wait_seconds: int) -> None:
        assert_refused_for(self, response, wait_seconds)
        self.assertEqual(response.json()["retry_after"], wait_seconds)

    def test_the_rate_names_what_is_left_of_its_window(self) -> None:
        opened = self.create()
        self.assertEqual(opened.status_code, 302)
        for _ in range(GUEST_BATTLES_PER_WINDOW):
            charge_guest_creation(opened.wsgi_request)
        BattleDraft.objects.all().delete()
        self.clock.advance(SECONDS_INTO_THE_WINDOW)
        wait_seconds = seconds_left(
            GUEST_BATTLE_WINDOW_SECONDS, SECONDS_INTO_THE_WINDOW
        )

        self.assert_waits(self.create(), wait_seconds)

        self.clock.advance(wait_seconds)
        self.assertEqual(self.create().status_code, 302)

    def _hold_battles_opened(self, *seconds_ago: float):
        """Hold one counted draft per entry, opened that many seconds ago.

        Returns:
            The request that opened the guest's session, which the rate
            limit counts against.
        """
        opened = self.create()
        self.assertEqual(opened.status_code, 302)
        guest_key = self.guest_key()
        BattleDraft.objects.all().delete()
        for ago in seconds_ago:
            draft = BattleDraft.objects.create(guest_key=guest_key)
            BattleDraft.objects.filter(pk=draft.pk).update(
                created_at=self.clock.aware() - timedelta(seconds=ago)
            )
        return opened.wsgi_request

    def _hold_the_cap_leaving_in(self, seconds: float):
        """Hold the cap's worth of battles, the oldest leaving in ``seconds``
        and the rest an hour apart after it."""
        return self._hold_battles_opened(
            *(
                LIVE_WINDOW_SECONDS - seconds - hours * 3600
                for hours in range(GUEST_LIVE_BATTLE_CAP)
            )
        )

    def test_the_cap_names_when_the_oldest_battle_stops_counting(self) -> None:
        oldest_ago = LIVE_WINDOW_SECONDS - 600.5
        self._hold_the_cap_leaving_in(600.5)
        wait_seconds = seconds_left(LIVE_WINDOW_SECONDS, oldest_ago)

        self.assert_waits(self.create(), wait_seconds)

        self.clock.advance(wait_seconds)
        self.assertEqual(self.create().status_code, 302)

    def test_past_the_cap_the_wait_is_until_enough_stop_counting(self) -> None:
        """One battle over the cap: the oldest leaving is not enough, so the
        wait runs to the second-oldest."""
        opened_ago = [
            LIVE_WINDOW_SECONDS - 60.5 - hours * 3600
            for hours in range(GUEST_LIVE_BATTLE_CAP + 1)
        ]
        self._hold_battles_opened(*opened_ago)

        self.assert_waits(
            self.create(), seconds_left(LIVE_WINDOW_SECONDS, opened_ago[1])
        )

    def test_the_cap_frees_its_place_on_the_second_it_names(self) -> None:
        """A whole-second wait: at its end the oldest battle is exactly one
        live window old, and has stopped counting."""
        wait_seconds = 600
        self._hold_the_cap_leaving_in(wait_seconds)

        self.assert_waits(self.create(), wait_seconds)

        self.clock.advance(wait_seconds)
        self.assertEqual(self.create().status_code, 302)

    def refusal_sentence(self, wait_seconds: int) -> str:
        """Create, expect a refusal naming ``wait_seconds``, return its words."""
        response = self.create()
        self.assert_waits(response, wait_seconds)
        return response.json()["error"]

    def test_when_both_limits_refuse_the_rates_longer_wait_is_named(self) -> None:
        cap_wait = 11
        opened = self._hold_the_cap_leaving_in(cap_wait)
        cap_sentence = self.refusal_sentence(cap_wait)
        for _ in range(GUEST_BATTLES_PER_WINDOW):
            charge_guest_creation(opened)
        rate_wait = seconds_left(GUEST_BATTLE_WINDOW_SECONDS, 0)
        self.assertGreater(rate_wait, cap_wait)

        both_sentence = self.refusal_sentence(rate_wait)

        # The cap's place is free, but the rate still refuses, in the same
        # words the refusal under both used: the wait and the sentence came
        # from one limit.
        self.clock.advance(cap_wait)
        rate_sentence = self.refusal_sentence(rate_wait - cap_wait)
        self.assertEqual(both_sentence, rate_sentence)
        self.assertNotEqual(rate_sentence, cap_sentence)
        self.clock.advance(rate_wait - cap_wait)
        self.assertEqual(self.create().status_code, 302)

    def test_when_both_limits_refuse_the_caps_longer_wait_is_named(self) -> None:
        cap_wait = GUEST_BATTLE_WINDOW_SECONDS * 2
        opened = self._hold_the_cap_leaving_in(cap_wait)
        cap_sentence = self.refusal_sentence(cap_wait)
        for _ in range(GUEST_BATTLES_PER_WINDOW):
            charge_guest_creation(opened)
        rate_wait = seconds_left(GUEST_BATTLE_WINDOW_SECONDS, 0)
        self.assertGreater(cap_wait, rate_wait)

        self.assertEqual(self.refusal_sentence(cap_wait), cap_sentence)

        # Free the cap: what refuses now is the rate, in other words.
        BattleDraft.objects.all().delete()
        self.assertNotEqual(self.refusal_sentence(rate_wait), cap_sentence)

    def test_finishing_a_battle_frees_a_place_at_once(self) -> None:
        """The wait is what a guest can count on doing nothing; finishing a
        battle does not wait for it."""
        battles = [
            self.start_draft_as_guest(name=f"Bout {index}")
            for index in range(GUEST_LIVE_BATTLE_CAP)
        ]
        hour_ago = 3600
        Battle.objects.filter(pk__in=[battle.pk for battle in battles]).update(
            created_at=self.clock.aware() - timedelta(seconds=hour_ago)
        )
        self.assert_waits(self.create(), seconds_left(LIVE_WINDOW_SECONDS, hour_ago))

        battles[0].status = Battle.STATUS_FINISHED
        battles[0].save(update_fields=["status"])
        self.assertEqual(self.create().status_code, 302)
