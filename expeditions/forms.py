"""The expedition's forms: the one that starts it, and the one behind autosave."""

from django import forms

from .models import Expedition


class ExpeditionForm(forms.ModelForm):
    """The expedition's name; its party is chosen beside it, by a picker."""

    class Meta:
        model = Expedition
        fields = ["name"]


class ExpeditionFieldsForm(forms.ModelForm):
    """The fields the dashboard saves one at a time: the name and the notes.

    A field's new value is checked here together with the other's current
    one (:func:`expeditions.services.update_field`), so a rename is held to
    what the form that starts an expedition holds a name to.
    """

    class Meta:
        model = Expedition
        fields = ["name", "notes"]
