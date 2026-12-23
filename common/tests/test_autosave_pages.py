"""Autosave pages go out with ``Cache-Control: no-store`` (issue #289).

A browser stepping back to an autosave page showed it from its HTTP cache, as
it was first sent, so a value saved since read as the old one. The page's
template loads autosave.js through ``{% autosave_script %}``, which marks the
request, and AutosavePageNoStoreMiddleware sends ``no-store`` for it.
"""

from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse
from django.template import Context, Template
from django.templatetags.static import static
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from common.middleware import AutosavePageNoStoreMiddleware
from common.templatetags.autosave_page import AUTOSAVE_PAGE_ATTRIBUTE, AUTOSAVE_SCRIPT
from common.test_helpers import BaseTestCase, create_character

PROJECT_TEMPLATES = sorted(
    path
    for path in Path(settings.BASE_DIR).rglob("templates/**/*.html")
    if ".venv" not in path.parts and "node_modules" not in path.parts
)
#: The directive that sends a browser back to the server for the page.
NO_STORE = "no-store"
#: How a page's template asks for autosave.js.
AUTOSAVE_TAG = "{% autosave_script %}"


class AutosaveScriptTagTest(SimpleTestCase):
    """The tag loads the script and marks the request it renders for."""

    def test_it_renders_the_script_and_marks_the_request(self):
        request = RequestFactory().get("/")
        html = Template("{% load autosave_page %}{% autosave_script %}").render(
            Context({"request": request})
        )

        self.assertHTMLEqual(html, f'<script src="{static(AUTOSAVE_SCRIPT)}"></script>')
        self.assertIs(getattr(request, AUTOSAVE_PAGE_ATTRIBUTE), True)

    def test_without_a_request_it_refuses_to_render(self):
        """A page it could not mark would go out without no-store."""
        with self.assertRaises(ImproperlyConfigured):
            Template("{% load autosave_page %}{% autosave_script %}").render(Context())

    def test_every_template_loads_autosave_through_the_tag(self):
        """A template that loaded the script by hand would miss the header."""
        loaded_by_hand = [
            str(path.relative_to(settings.BASE_DIR))
            for path in PROJECT_TEMPLATES
            if AUTOSAVE_SCRIPT in path.read_text()
        ]

        self.assertEqual(loaded_by_hand, [])


class AutosavePageNoStoreMiddlewareTest(SimpleTestCase):
    """no-store goes out only with a page the tag marked."""

    def answer_for(self, marked: bool) -> HttpResponse:
        request = RequestFactory().get("/")
        if marked:
            setattr(request, AUTOSAVE_PAGE_ATTRIBUTE, True)
        return AutosavePageNoStoreMiddleware(lambda _request: HttpResponse("page"))(
            request
        )

    def test_a_marked_page_is_not_stored(self):
        self.assertIn(NO_STORE, self.answer_for(marked=True)["Cache-Control"])

    def test_an_unmarked_page_keeps_its_caching(self):
        self.assertFalse(self.answer_for(marked=False).has_header("Cache-Control"))


class AutosavePagesTest(BaseTestCase):
    """Through the whole stack: each autosave page is not stored, a list is."""

    def setUp(self):
        super().setUp()
        # A Game Master, who can open every one of them: the adventure
        # dashboard is a Game Master's alone.
        self.user = self.create_dm(username="nostoreuser")
        self.login_as(self.user)

    def autosave_page_urls(self) -> dict[str, str]:
        """Every page whose template uses ``{% autosave_script %}``, by name."""
        from battle.models import BattleDraft
        from expeditions.services import create_expedition
        from parties.models import Party

        character = create_character(self.user, name="Nostore Wren")
        party = Party.objects.create(name="The Nostore Band", owner=self.user)
        draft = BattleDraft.objects.create(created_by=self.user, name="Nostore Setup")
        expedition = create_expedition(self.user, "The Nostore Road", party)
        return {
            "profile": reverse("profile"),
            "character sheet": reverse("characters:edit", args=[character.pk]),
            "party": reverse("parties:edit", kwargs={"pk": party.pk}),
            "battle setup": reverse("battle:setup", args=[draft.pk]),
            "Games Master chat": reverse("gm:chat"),
            "adventure dashboard": reverse(
                "expeditions:dashboard", args=[expedition.pk]
            ),
        }

    def test_every_autosave_page_is_not_stored(self):
        for page, url in self.autosave_page_urls().items():
            with self.subTest(page=page):
                response = self.client.get(url)

                self.assertEqual(response.status_code, 200)
                self.assertIn(NO_STORE, response["Cache-Control"])

    def test_the_pages_named_are_every_template_using_the_tag(self):
        """A new autosave page is added to the walk above, or this fails.

        Each page named renders one template that uses the tag, and together
        they are every such template: a page named twice, or one naming a
        page that does not autosave, cannot stand in for one left out.
        """
        using_the_tag = {
            path.resolve()
            for path in PROJECT_TEMPLATES
            if AUTOSAVE_TAG in path.read_text()
        }
        template_by_page = {}
        for page, url in self.autosave_page_urls().items():
            rendered = {
                Path(template.origin.name).resolve()
                for template in self.client.get(url).templates
                if template.origin is not None and template.origin.name
            }
            template_by_page[page] = rendered & using_the_tag

        for page, templates in template_by_page.items():
            with self.subTest(page=page):
                self.assertEqual(len(templates), 1, templates)
        self.assertEqual(set().union(*template_by_page.values()), using_the_tag)

    def test_the_character_list_keeps_its_caching(self):
        response = self.client.get("/tarmar/characters/")

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(NO_STORE, response.get("Cache-Control", ""))
