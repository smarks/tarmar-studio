"""The form that starts an expedition: its name."""

from django import forms

from .models import Expedition


class ExpeditionForm(forms.ModelForm):
    """The expedition's name; its party is chosen beside it, by a picker."""

    class Meta:
        model = Expedition
        fields = ["name"]
