from django.urls import path

from .combat_views import (
    action_accept,
    action_change,
    action_roll,
    action_throw,
    end_combat,
    end_turn,
    fighter_mark_dead,
    fighter_revive,
    fighter_save,
    next_turn,
    page_from_before,
    reroll,
    roll_initiative,
    set_initiative,
    undo,
    unpair,
    workbench_choose,
    workbench_next_actor,
)
from .encounter_views import (
    beasts_add,
    beasts_add_random,
    encounter_clear,
    encounter_roll,
    figure_pools,
    figure_refine,
    figure_remove,
    figure_rename,
    figure_sheet_changed,
    figure_tables_roll,
    people_add,
    person_check,
)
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
    member_sheet_changed,
    party_add,
    party_choose,
    party_create_character,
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
    # One press makes a character at random and puts it in the party.
    path(
        "<int:pk>/party/create-character/",
        party_create_character,
        name="expedition_create_character",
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
        "<int:pk>/party/<int:character_id>/mark-dead/",
        member_mark_dead,
        name="member_mark_dead",
    ),
    path(
        "<int:pk>/party/<int:character_id>/revive/",
        member_revive,
        name="member_revive",
    ),
    # Encounters and monsters: rolled on the tables or copied from the
    # bestiary, never typed. Each is a 404 for an encounter or a figure that
    # does not stand on this expedition's dashboard.
    path("<int:pk>/encounters/roll/", encounter_roll, name="encounter_roll"),
    path("<int:pk>/encounters/add/", beasts_add, name="beasts_add"),
    path(
        "<int:pk>/encounters/add-random/",
        beasts_add_random,
        name="beasts_add_random",
    ),
    path("<int:pk>/encounters/add-people/", people_add, name="people_add"),
    path("<int:pk>/encounters/person-check/", person_check, name="person_check"),
    path(
        "<int:pk>/encounters/<int:encounter_id>/clear/",
        encounter_clear,
        name="encounter_clear",
    ),
    path(
        "<int:pk>/figures/<int:figure_id>/sheet/changed/",
        figure_sheet_changed,
        name="figure_sheet_changed",
    ),
    path(
        "<int:pk>/figures/<int:figure_id>/rename/",
        figure_rename,
        name="figure_rename",
    ),
    path(
        "<int:pk>/figures/<int:figure_id>/pools/",
        figure_pools,
        name="figure_pools",
    ),
    path(
        "<int:pk>/figures/<int:figure_id>/refine/",
        figure_refine,
        name="figure_refine",
    ),
    path(
        "<int:pk>/figures/<int:figure_id>/tables/",
        figure_tables_roll,
        name="figure_tables_roll",
    ),
    path(
        "<int:pk>/figures/<int:figure_id>/remove/",
        figure_remove,
        name="figure_remove",
    ),
    # The combat panel: parting a pairing, the turn and the
    # workbench. A 404 for a pairing that is not this expedition's.
    path(
        "<int:pk>/combat/pairings/<int:pairing_id>/unpair/",
        unpair,
        name="unpair",
    ),
    path("<int:pk>/combat/end/", end_combat, name="end_combat"),
    path("<int:pk>/undo/", undo, name="undo"),
    path("<int:pk>/combat/save/", fighter_save, name="fighter_save"),
    path("<int:pk>/combat/mark-dead/", fighter_mark_dead, name="fighter_mark_dead"),
    path("<int:pk>/combat/revive/", fighter_revive, name="fighter_revive"),
    path("<int:pk>/combat/next-turn/", next_turn, name="next_turn"),
    path("<int:pk>/combat/end-turn/", end_turn, name="end_turn"),
    path("<int:pk>/combat/roll-initiative/", roll_initiative, name="roll_initiative"),
    path("<int:pk>/combat/set-initiative/", set_initiative, name="set_initiative"),
    path("<int:pk>/combat/workbench/", workbench_choose, name="workbench_choose"),
    path(
        "<int:pk>/combat/workbench/next-actor/",
        workbench_next_actor,
        name="workbench_next_actor",
    ),
    # The Action Resolution panel: a number typed, a die or all of them thrown
    # again, the dice still owed thrown, and the action accepted.
    path("<int:pk>/combat/action/change/", action_change, name="action_change"),
    path("<int:pk>/combat/action/roll/", action_roll, name="action_roll"),
    path("<int:pk>/combat/action/throw/", action_throw, name="action_throw"),
    path("<int:pk>/combat/action/accept/", action_accept, name="action_accept"),
    # A roll for initiative or a survival save, thrown again.
    path("<int:pk>/rolls/reroll/", reroll, name="reroll"),
    # The dice box the Action Resolution panel replaced (#594), and the buttons a
    # fighter's card had (#597). A page left open since before that deploy still
    # posts here, and is told to reload. These may go with the release after it,
    # when the old held dice do (expeditions.models.Pairing.stated).
    path(
        "<int:pk>/combat/workbench/state/",
        page_from_before,
        name="before_state",
    ),
    path(
        "<int:pk>/combat/workbench/roll/",
        page_from_before,
        name="before_roll",
    ),
    path(
        "<int:pk>/combat/workbench/resolve/",
        page_from_before,
        name="before_resolve",
    ),
    path(
        "<int:pk>/combat/workbench/damage/",
        page_from_before,
        name="before_damage",
    ),
    path(
        "<int:pk>/combat/pairings/<int:pairing_id>/start-over/",
        page_from_before,
        name="before_start_over",
    ),
    path("<int:pk>/combat/stance/", page_from_before, name="before_stance"),
    path("<int:pk>/combat/ready/", page_from_before, name="before_ready"),
    path(
        "<int:pk>/sheet/<int:character_id>/changed/",
        member_sheet_changed,
        name="member_sheet_changed",
    ),
]
