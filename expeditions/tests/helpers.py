"""What the expedition tests share: a Game Master, a party and an expedition."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from common.test_helpers import BaseTestCase, create_character
from common.wording import fixed_wording
from expeditions import services
from expeditions.models import Expedition
from expeditions.wording import ExpeditionsWording
from parties.models import Party, PartyMembership

#: Run under words in which each sentence is its own table and key, since the
#: shipped file is Spencer's to edit and no test pins its sentences.
with_fixed_wording = override_settings(
    EXPEDITIONS_WORDING=fixed_wording(ExpeditionsWording)
)


class ExpeditionTestCase(BaseTestCase):
    """A Game Master, a player with two characters in a party, an expedition."""

    def setUp(self):
        super().setUp()
        self.game_master = self.create_dm(username="table-gm")
        self.player = self.create_player(username="table-player")
        self.party = Party.objects.create(name="The Grey Company", owner=self.player)
        self.kael = create_character(self.player, name="Kael")
        self.mira = create_character(self.player, name="Mira")
        for character in (self.kael, self.mira):
            PartyMembership.objects.create(party=self.party, character=character)
        # Kael's pool maxima, known because the factory's character is complete.
        self.fatigue, self.body = self.kael.pools()
        self.expedition = services.create_expedition(
            self.game_master, "Into the Hills", self.party
        )

    def url(self, name: str, *args: int, expedition: Expedition | None = None) -> str:
        """An expedition URL by its short name, for this expedition by default."""
        target = expedition or self.expedition
        return reverse(f"expeditions:{name}", args=[target.pk, *args])

    def kinds(self, expedition: Expedition | None = None) -> list[str]:
        """The kinds in an expedition's log, oldest first."""
        target = expedition or self.expedition
        return list(target.events.values_list("kind", flat=True))
