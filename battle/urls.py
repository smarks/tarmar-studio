from django.urls import path

from .views import (
    BattleDetailView,
    BattleListView,
    battle_act,
    battle_advance,
    battle_claim_picker,
    battle_delete,
    battle_hth_agreement,
    battle_magic_bounds,
    battle_quick_start,
    battle_rename,
    battle_resnapshot,
    battle_restart,
    battle_restore,
    battle_setup,
    battle_setup_add,
    battle_setup_create,
    battle_setup_discard,
    battle_setup_entry_player,
    battle_setup_entry_team,
    battle_setup_import_party,
    battle_setup_picker,
    battle_setup_remove,
    battle_setup_start,
    battle_setup_team_add,
    battle_setup_team_remove,
    battle_setup_update,
    battle_start,
    battle_state,
    battle_working_grants,
    combatant_control,
    combatant_surrender,
    seat_claim,
    seat_ready,
    seat_release,
    seat_return,
    seat_take,
    seat_take_up,
)

app_name = "battle"

urlpatterns = [
    path("", BattleListView.as_view(), name="list"),
    # The staged setup flow (#270/#271): a draft with its own page replaces
    # the old inline creation form.
    # One of your characters against one beast, begun (tarmar-studio #202).
    path("quick-start/", battle_quick_start, name="quick-start"),
    path("setup/", battle_setup_create, name="setup-create"),
    path("setup/<int:pk>/", battle_setup, name="setup"),
    path("setup/<int:pk>/update/", battle_setup_update, name="setup-update"),
    path("setup/<int:pk>/add/", battle_setup_add, name="setup-add"),
    # The shelf's and the party select's search (#864).
    path(
        "setup/<int:pk>/pickers/<str:kind>/",
        battle_setup_picker,
        name="setup-picker",
    ),
    path("setup/<int:pk>/remove/", battle_setup_remove, name="setup-remove"),
    # Teams on the muster (#275): import a party as one, name or disband
    # one, move an entry between them.
    path(
        "setup/<int:pk>/import-party/",
        battle_setup_import_party,
        name="setup-import-party",
    ),
    path("setup/<int:pk>/teams/add/", battle_setup_team_add, name="setup-team-add"),
    path(
        "setup/<int:pk>/teams/remove/",
        battle_setup_team_remove,
        name="setup-team-remove",
    ),
    path(
        "setup/<int:pk>/entry-team/",
        battle_setup_entry_team,
        name="setup-entry-team",
    ),
    path(
        "setup/<int:pk>/entry-player/",
        battle_setup_entry_player,
        name="setup-entry-player",
    ),
    path("setup/<int:pk>/start/", battle_setup_start, name="setup-start"),
    path("setup/<int:pk>/discard/", battle_setup_discard, name="setup-discard"),
    path("<int:pk>/", BattleDetailView.as_view(), name="detail"),
    path("<int:pk>/advance/", battle_advance, name="advance"),
    # A lobby seat's claim picker's search (#864).
    path("<int:pk>/claim-picker/", battle_claim_picker, name="claim-picker"),
    path("<int:pk>/rename/", battle_rename, name="rename"),
    path("<int:pk>/restart/", battle_restart, name="restart"),
    path("<int:pk>/resnapshot/", battle_resnapshot, name="resnapshot"),
    # Soft delete and its way back (#339, item 5), the shape characters
    # already use: the row and its event log survive a delete.
    path("<int:pk>/delete/", battle_delete, name="delete"),
    path("<int:pk>/restore/", battle_restore, name="restore"),
    path("<int:pk>/start/", battle_start, name="start"),
    path("<int:pk>/act/", battle_act, name="act"),
    path("<int:pk>/state/", battle_state, name="state"),
    # A Game Master's "HTH by agreement" ruling (#867).
    path("<int:pk>/hth-agreement/", battle_hth_agreement, name="hth-agreement"),
    # A Game Master's ruling lifting a figure's magic bounds (#37).
    path("<int:pk>/magic-bounds/", battle_magic_bounds, name="magic-bounds"),
    # A Game Master's grant of a working to a figure (tarmar-studio #208).
    path("<int:pk>/working-grants/", battle_working_grants, name="working-grants"),
    # Who plays one figure, a person or the AI (#308, #337).
    path(
        "<int:pk>/combatants/<int:combatant_id>/control/",
        combatant_control,
        name="combatant-control",
    ),
    path(
        "<int:pk>/combatants/<int:combatant_id>/surrender/",
        combatant_surrender,
        name="combatant-surrender",
    ),
    path("<int:pk>/seats/<int:combatant_id>/claim/", seat_claim, name="seat-claim"),
    path(
        "<int:pk>/seats/<int:combatant_id>/release/",
        seat_release,
        name="seat-release",
    ),
    path("<int:pk>/seats/<int:combatant_id>/ready/", seat_ready, name="seat-ready"),
    # A Game Master stands in for an absent owner, and the seat goes back
    # (#853).
    path("<int:pk>/seats/<int:combatant_id>/take/", seat_take, name="seat-take"),
    path(
        "<int:pk>/seats/<int:combatant_id>/return/",
        seat_return,
        name="seat-return",
    ),
    # A character nobody plays goes to its owner when they come (#316).
    path(
        "<int:pk>/seats/<int:combatant_id>/take-up/",
        seat_take_up,
        name="seat-take-up",
    ),
]
