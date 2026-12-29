"""Player-facing messages the environment may reword (issue #64)."""

from django.test import SimpleTestCase

from common.message_templates import (
    MessageTemplateError,
    message_template_from_environment,
    require_bare_fields,
)

DEFAULT = "Waited {seconds}s"


class MessageTemplateFromEnvironmentTest(SimpleTestCase):
    def test_unset_or_empty_means_the_default(self):
        for environ in ({}, {"GM_EXAMPLE": ""}):
            with self.subTest(environ=environ):
                self.assertEqual(
                    message_template_from_environment(
                        environ, "GM_EXAMPLE", DEFAULT, "seconds"
                    ),
                    DEFAULT,
                )

    def test_the_environment_s_template_is_taken(self):
        cases = {
            "the environment rewords it": "Held {seconds} seconds",
            "a template may leave a field out": "Held a while",
        }
        for label, template in cases.items():
            with self.subTest(label):
                self.assertEqual(
                    message_template_from_environment(
                        {"GM_EXAMPLE": template}, "GM_EXAMPLE", DEFAULT, "seconds"
                    ),
                    template,
                )

    def test_a_template_that_cannot_serve_is_refused(self):
        cases = {
            "a field it may not use": (
                "Held {minutes} minutes",
                "GM_EXAMPLE names {minutes}; the fields it may use are {seconds}.",
            ),
            "a stray brace": ("Held {seconds", "not a valid template"),
            "a spec a number cannot take": ("Held {seconds:q}", "cannot be filled in"),
            "a conversion a number cannot take": (
                "Held {seconds!z}",
                "cannot be filled in",
            ),
            "a field nested in a spec it may not use": (
                "Held {seconds:{minutes}}",
                "cannot be filled in",
            ),
        }
        for label, (template, refusal) in cases.items():
            with (
                self.subTest(label),
                self.assertRaisesMessage(MessageTemplateError, refusal),
            ):
                message_template_from_environment(
                    {"GM_EXAMPLE": template}, "GM_EXAMPLE", DEFAULT, "seconds"
                )

    def test_a_message_with_no_fields_refuses_any(self):
        with self.assertRaisesMessage(
            MessageTemplateError, "the fields it may use are none."
        ):
            message_template_from_environment({}, "GM_EXAMPLE", "Held {seconds}")

    def test_a_doubled_brace_is_a_brace(self):
        environ = {"GM_EXAMPLE": "Held {{a while}}"}

        configured = message_template_from_environment(environ, "GM_EXAMPLE", DEFAULT)

        self.assertEqual(configured.format(), "Held {a while}")


class RequireBareFieldsTest(SimpleTestCase):
    """A message the page fills in takes bare fields only (#94)."""

    def test_bare_fields_and_doubled_braces_pass(self):
        template = "HTTP {status} {{literally}}"
        self.assertEqual(require_bare_fields("GM_EXAMPLE", template), template)

    def test_a_spec_or_conversion_is_refused(self):
        for template in ("HTTP {status:>5}", "HTTP {status!r}", "HTTP {status.real}"):
            with (
                self.subTest(template=template),
                self.assertRaisesMessage(MessageTemplateError, "not a bare name"),
            ):
                require_bare_fields("GM_EXAMPLE", template)
