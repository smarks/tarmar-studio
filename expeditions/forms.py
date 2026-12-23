"""The expedition's forms: the one that starts it, and the one behind autosave.

Both refuse in the configured words (``config/expeditions.toml``), never in
the framework's own, so what a Game Master reads beside a box is Spencer's
to edit like every other sentence of the dashboard.
"""

from django import forms

from characters.constants import CONTROL_CHARACTERS_PATTERN

from .models import NOTES_MAX_LENGTH, Expedition
from .wording import words


class ExpeditionForm(forms.ModelForm):
    """The expedition's name; its party is chosen beside it, by a picker."""

    class Meta:
        model = Expedition
        fields = ["name"]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # Read here, not as the class is made: the words are settings, and a
        # test may run under other words.
        refusals = words().refusals
        name = self.fields["name"]
        name.error_messages["required"] = refusals.name_required
        name.error_messages["max_length"] = refusals.name_too_long.format(
            maximum=name.max_length
        )

    def clean_name(self) -> str:
        """The name, held to one line.

        The name is written into characters' histories and drawn in headings
        and lists, where a line break or another control character has no
        place; a trimmed name may still hold one in its middle.

        Raises:
            ValidationError: The name holds a line break or another control
                character.
        """
        name = self.cleaned_data["name"]
        if CONTROL_CHARACTERS_PATTERN.search(name):
            raise forms.ValidationError(words().refusals.name_one_line)
        return name


class ExpeditionFieldsForm(ExpeditionForm):
    """The fields the dashboard saves one at a time: the name and the notes.

    A field's new value is checked here together with the other's current
    one (:func:`expeditions.services.update_field`), so a rename is held to
    what the form that starts an expedition holds a name to.
    """

    # As they were typed: a first line left blank, or a space at the end of
    # the last, is the Game Master's to keep.
    notes = forms.CharField(
        required=False,
        strip=False,
        max_length=NOTES_MAX_LENGTH,
        widget=forms.Textarea,
    )

    class Meta(ExpeditionForm.Meta):
        fields = ["name", "notes"]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fields["notes"].error_messages["max_length"] = (
            words().refusals.notes_too_long.format(maximum=NOTES_MAX_LENGTH)
        )
