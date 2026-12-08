"""Tests extracted from monolithic root tests.py (issue #17), and the
fixed window the views' limiter keeps (issue #320)."""

import json
from collections.abc import Callable
from datetime import timedelta

from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory
from django.utils import timezone

from characters.models import Character
from common.decorators import rate_limit, signed_in_rate_limit_key
from common.models import RateLimitCounter
from common.refusal_words import refusal_words
from common.test_helpers import BaseTestCase, FakeWallClock, limiter_clock


class RateLimitTest(BaseTestCase):
    """Tests for rate limiting functionality."""

    def setUp(self):
        super().setUp()
        self.user = self.create_user("player")

    def test_rate_limit_allows_normal_requests(self):
        """Normal request rate is allowed."""
        self.login_as(self.user)

        # Create a character to update
        char = Character.objects.create(
            user=self.user,
            name="Test",
            strength=10,
            dexterity=10,
            intelligence=10,
            wisdom=10,
            constitution=10,
            charisma=10,
            appearance_roll="3",
            height_roll="3",
            weight_roll="3",
            fatigue_roll=7,
        )

        # First request should succeed
        response = self.post_json(
            f"/tarmar/characters/{char.pk}/update-field/",
            {"field": "name", "value": "NewName"},
        )
        self.assertEqual(response.status_code, 200)

    def test_rate_limit_blocks_excessive_requests(self):
        """Excessive requests are blocked with 429."""
        self.login_as(self.user)

        char = Character.objects.create(
            user=self.user,
            name="Test",
            strength=10,
            dexterity=10,
            intelligence=10,
            wisdom=10,
            constitution=10,
            charisma=10,
            appearance_roll="3",
            height_roll="3",
            weight_roll="3",
            fatigue_roll=7,
        )

        # The account has spent the endpoint's allowance in this window.
        RateLimitCounter.objects.create(
            key=signed_in_rate_limit_key("character_update", self.user.pk),
            count=60,
            expires_at=timezone.now() + timedelta(seconds=60),
        )

        # Next request should be rate limited
        response = self.post_json(
            f"/tarmar/characters/{char.pk}/update-field/",
            {"field": "name", "value": "AnotherName"},
        )
        self.assertEqual(response.status_code, 429)
        self.assertEqual(
            response.json()["error"], refusal_words().decorators.rate_limited
        )

    def test_rate_limit_decorator_increments_then_blocks(self):
        """The decorator allows up to max_requests, then 429s with Retry-After.

        Drives the real increment logic (rather than pre-seeding the counter) so
        a broken increment/window would be caught.
        """

        @rate_limit("unit_test_rl", max_requests=3, window_seconds=60)
        def view(request):
            return HttpResponse("ok")

        factory = RequestFactory()
        clock = FakeWallClock()

        def call():
            request = factory.post("/unit-test-rl/")
            request.user = self.user
            with limiter_clock(clock):
                return view(request)

        for _ in range(3):
            self.assertEqual(call().status_code, 200)
        blocked = call()
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked["Retry-After"], "60")


class SteadyUseUnderTheLimitTest(BaseTestCase):
    """Use below a ``@rate_limit`` view's limit is never refused (issue #320).

    The origami-common decorator the views used renewed the count's expiry on
    every request, so the window rolled: a player spending skill points every
    few seconds was refused once the total passed the limit, however slowly
    the requests came, until a whole window passed with none. Its first fix
    (0.2.1) still rolled on this site's DatabaseCache, five minutes at a time.
    These drive ``common.decorators.rate_limit`` on a clock the test moves.
    """

    LIMIT = 5
    WINDOW_SECONDS = 60

    def setUp(self) -> None:
        super().setUp()
        self.user = self.create_user("steady")
        self.clock = FakeWallClock()

        @rate_limit(
            "steady_use", max_requests=self.LIMIT, window_seconds=self.WINDOW_SECONDS
        )
        def view(_request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        self.view: Callable[[HttpRequest], HttpResponse] = view

    def call(self) -> HttpResponse:
        """One request to the limited view, as the signed-in user."""
        request = RequestFactory().post("/steady-use/")
        request.user = self.user
        with limiter_clock(self.clock):
            return self.view(request)

    def test_steady_use_below_the_limit_is_never_refused(self):
        # One fewer request than the limit in every window, evenly spaced, for
        # five windows: four times the limit in all.
        per_window = self.LIMIT - 1
        spacing = self.WINDOW_SECONDS // per_window
        for request_number in range(1, 5 * per_window + 1):
            self.assertEqual(
                self.call().status_code,
                200,
                f"request {request_number}, one every {spacing} s, was refused",
            )
            self.clock.advance(spacing)

    def test_a_burst_is_refused_until_its_window_ends(self):
        for _ in range(self.LIMIT):
            self.assertEqual(self.call().status_code, 200)
        refused = self.call()
        self.assertEqual(refused.status_code, 429)
        self.assertEqual(refused["Retry-After"], str(self.WINDOW_SECONDS))

        # Retry-After counts down to the window's close, and says the truth:
        # a client that waits that long is served.
        self.clock.advance(self.WINDOW_SECONDS - 1)
        refused = self.call()
        self.assertEqual(refused.status_code, 429)
        self.assertEqual(refused["Retry-After"], "1")
        self.assertEqual(json.loads(refused.content)["retry_after"], 1)

        self.clock.advance(1)
        self.assertEqual(self.call().status_code, 200)
