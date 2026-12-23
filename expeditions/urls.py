from django.urls import path

from .views import (
    ExpeditionCreateView,
    ExpeditionDashboardView,
    ExpeditionListView,
    ExpeditionPartyPickerView,
    addable_picker_page,
    days,
    expedition_delete,
    expedition_end,
    expedition_reopen,
    expedition_restore,
    member_mark_dead,
    member_pools,
    member_revive,
    member_sheet,
    member_survival_save,
    party_add,
    party_add_return,
    party_choose,
    party_remove,
    update_field,
)

app_name = "expeditions"

urlpatterns = [
    path("", ExpeditionListView.as_view(), name="list"),
    path("create/", ExpeditionCreateView.as_view(), name="create"),
    # The create form's party picker, and the dashboard's when a party is gone.
    path("create/parties/", ExpeditionPartyPickerView.as_view(), name="party_picker"),
    path("<int:pk>/", ExpeditionDashboardView.as_view(), name="dashboard"),
    path("<int:pk>/end/", expedition_end, name="end"),
    path("<int:pk>/reopen/", expedition_reopen, name="reopen"),
    path("<int:pk>/delete/", expedition_delete, name="delete"),
    path("<int:pk>/restore/", expedition_restore, name="restore"),
    # The name and the notes, each saved when its box is left (autosave.js).
    path("<int:pk>/update-field/", update_field, name="update_field"),
    # The day count: one step, or the count outright.
    path("<int:pk>/days/", days, name="days"),
    # The party panel. A roster change is a real party change.
    path("<int:pk>/party/choose/", party_choose, name="party_choose"),
    path("<int:pk>/party/addable/", addable_picker_page, name="addable_picker"),
    path("<int:pk>/party/add/", party_add, name="party_add"),
    # Where the way back from a new character's sheet posts it (a form post).
    path(
        "<int:pk>/party/add-and-return/",
        party_add_return,
        name="party_add_return",
    ),
    path(
        "<int:pk>/party/<int:character_id>/remove/",
        party_remove,
        name="party_remove",
    ),
    # A member's row: each calls the character's own service and writes a
    # log line, and each is a 404 for a character that is not a member.
    path(
        "<int:pk>/party/<int:character_id>/pools/",
        member_pools,
        name="member_pools",
    ),
    path(
        "<int:pk>/party/<int:character_id>/survival-save/",
        member_survival_save,
        name="member_survival_save",
    ),
    path(
        "<int:pk>/party/<int:character_id>/mark-dead/",
        member_mark_dead,
        name="member_mark_dead",
    ),
    path(
        "<int:pk>/party/<int:character_id>/revive/",
        member_revive,
        name="member_revive",
    ),
    path(
        "<int:pk>/sheet/<int:character_id>/",
        member_sheet,
        name="member_sheet",
    ),
]
