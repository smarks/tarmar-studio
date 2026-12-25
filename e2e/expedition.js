/**
 * What the adventure dashboard's specs share (tarmar-studio #427): starting
 * an expedition, adding a member, finding a member's row, and removing what a
 * spec made.
 *
 * The dashboard's words are configuration (config/expeditions.toml), which
 * Spencer edits with no spec, so nothing here finds a control by what it
 * says: every selector is an id, a class or the address a control posts to.
 */

const { expect, searchPicker, untilAnswered } = require('./fixtures');
const { runDjangoShell, readDjangoJson, readDjangoJsonOnce } = require('./django');

/** Where the pages live. */
const EXPEDITIONS_PATH = '/tarmar/gm/expeditions/';
/** The posts the dashboard's controls make, by the end of the path. */
const EXPEDITION_POSTS = {
    add: '/party/add/',
    createCharacter: '/party/create-character/',
    remove: '/remove/',
    pools: '/pools/',
    survivalSave: '/survival-save/',
    markDead: '/mark-dead/',
    revive: '/revive/',
    days: '/days/',
    // Encounters and monsters.
    encounterRoll: '/encounters/roll/',
    beastsAdd: '/encounters/add/',
    beastsAddRandom: '/encounters/add-random/',
    peopleAdd: '/encounters/add-people/',
    encounterClear: /\/encounters\/\d+\/clear\/$/,
    figurePools: /\/figures\/\d+\/pools\/$/,
    figureRename: /\/figures\/\d+\/rename\/$/,
    figureVary: /\/figures\/\d+\/vary\/$/,
    figureRefine: /\/figures\/\d+\/refine\/$/,
    figureTables: /\/figures\/\d+\/tables\/$/,
    // The combat panel.
    pair: '/combat/pair/',
    pairingFacts: /\/combat\/pairings\/\d+\/facts\/$/,
    unpair: /\/combat\/pairings\/\d+\/unpair\/$/,
    stance: '/combat/stance/',
    nextTurn: '/combat/next-turn/',
    rollInitiative: '/combat/roll-initiative/',
    setInitiative: '/combat/set-initiative/',
    workbenchChoose: '/combat/workbench/',
    workbenchNextActor: '/combat/workbench/next-actor/',
    workbenchState: '/combat/workbench/state/',
    workbenchRoll: '/combat/workbench/roll/',
    workbenchResolve: '/combat/workbench/resolve/',
    workbenchSetDamage: '/combat/workbench/damage/',
    resolve: /\/combat\/pairings\/\d+\/resolve\/$/,
    ready: '/combat/ready/',
    state: /\/combat\/pairings\/\d+\/state\/$/,
    startOver: /\/combat\/pairings\/\d+\/start-over\/$/,
    resolveAll: '/combat/resolve-all/',
    rolledHere: '/combat/rolled-here/',
    endCombat: '/combat/end/',
    // Who has fallen: the save a fighter owes, a death and a return.
    fighterSave: '/combat/save/',
    fighterMarkDead: '/combat/mark-dead/',
    fighterRevive: '/combat/revive/',
    undo: /\/expeditions\/\d+\/undo\/$/,
    figureRemove: /\/figures\/\d+\/remove\/$/,
    // The name and the notes, each saved when its box is left (autosave.js).
    field: /\/expeditions\/\d+\/update-field\/$/,
};

/** The log's lines, newest first, and the lines under one of them. */
const LOG_ENTRY = '#expedition-log .expedition-log-entry';
const LOG_UNDER = '.expedition-log-under li';
/**
 * One of the dashboard's panels, by the name it carries.
 * @param {string} name
 */
const panel = (name) => `[data-expedition-panel="${name}"]`;
const PARTY_PANEL = panel('party');
const DAYS_PANEL = panel('days');
const MONSTERS_PANEL = panel('monsters');
/**
 * The combat panel, and in it each pairing's row, the row's line and its box
 * for a die stated at the table.
 */
const COMBAT = panel('combat');
const EXCHANGE = '.expedition-exchange';
const LINE = '.expedition-exchange-line';
const STATE_FORM = 'form[action$="/state/"]';
/**
 * A fighter's name as a button that sets them against another; the attribute
 * holds how the page names the fighter.
 */
const PICK_ATTRIBUTE = 'data-expedition-pick';
const PICK = `[${PICK_ATTRIBUTE}]`;
/**
 * The combat panel's two sides, the party's cards and everyone else's, and a
 * fighter's card.
 */
const PARTY_SIDE = '[data-combat-side="party"]';
const OTHERS_SIDE = '[data-combat-side="others"]';
const FIGHTER_CARD = '.expedition-fighter';
const OTHERS_CARD = `${OTHERS_SIDE} ${FIGHTER_CARD}`;

/**
 * The expedition's id in a dashboard's path.
 * @param {string} dashboard - the dashboard's path, as startExpedition returns it
 * @returns {number}
 */
function expeditionIdOf(dashboard) {
    return Number(dashboard.match(/(\d+)\/$/)[1]);
}

/**
 * A member's name button on the combat panel.
 * @param {import('@playwright/test').Page} page
 * @param {string} member - the member's name
 */
const memberButton = (page, member) => page.locator(`${COMBAT} ${PICK}`, { hasText: member });
/** The party's name buttons on the combat panel. */
const partyButtons = (page) => page.locator(`${COMBAT} ${PARTY_SIDE} ${PICK}`);
/** Everyone else's name buttons on the combat panel: monsters and people. */
const othersButtons = (page) => page.locator(`${COMBAT} ${OTHERS_SIDE} ${PICK}`);

/** The button that says yes in the page's confirm panel. */
const CONFIRM_YES = '.notice-confirm .confirm-actions button:not(.secondary)';

/**
 * Start an expedition; ends on its dashboard.
 * @param {import('@playwright/test').Page} page - a Game Master's page
 * @param {string} name - a name no other test shares (e2e/unique-name.js)
 * @param {{party?: string}} [options] - the name of a party that stands, to
 *     take it; without one the expedition forms a new party of its own name
 * @returns {Promise<string>} the dashboard's path
 */
async function startExpedition(page, name, { party = '' } = {}) {
    await page.goto(`${EXPEDITIONS_PATH}create/`);
    await page.fill('#id_name', name);
    if (party) await choosePartyNamed(page, party);
    await page.click('.expedition-form button[type="submit"]');
    await page.waitForURL(/\/tarmar\/gm\/expeditions\/\d+\/$/);
    await expect(page.locator('h1')).toHaveText(name);
    return new URL(page.url()).pathname;
}

/**
 * Choose a party by name in an expedition's party picker: search for it, as
 * a Game Master with more parties than one page would, then select it.
 * @param {import('@playwright/test').Page} page - on a page with the picker
 * @param {string} partyName
 */
async function choosePartyNamed(page, partyName) {
    await searchPicker(page, '#expedition-party-picker-search', partyName);
    const option = page.locator('#expedition-party-select option', { hasText: partyName });
    await page.selectOption('#expedition-party-select', await option.getAttribute('value'));
}

/**
 * Set a member's current Fatigue through the card's own control.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} characterName
 * @param {number|string} fatigue
 * @param {{expectStatus?: number}} [options] - the status a refusal under
 *     test answers with
 */
async function setFatigue(page, characterName, fatigue, options = {}) {
    const row = memberRow(page, characterName);
    const pools = row.locator('details.expedition-control').first();
    if (!await pools.evaluate((details) => details.open)) await pools.locator('summary').click();
    await row.locator('input[name="fatigue"]').fill(String(fatigue));
    await untilAnswered(page, EXPEDITION_POSTS.pools, () => (
        row.locator('form[action$="/pools/"] button[type="submit"]').click()
    ), options);
}

/**
 * A member's current Fatigue and its maximum, read off the card: "44/44".
 * @param {import('@playwright/test').Locator} row
 * @returns {Promise<{current: number, maximum: number}>}
 */
async function fatigueOf(row) {
    const figure = await row.locator('.expedition-pool-fatigue .expedition-pool-figure').textContent();
    const [current, maximum] = figure.trim().split('/').map(Number);
    return { current, maximum };
}

/**
 * Run a few lines of Python against the suite's database, for what a spec
 * needs done that no page does (a party's owner deleting their account).
 * @param {string} script
 */
function inTheDatabase(script) {
    runDjangoShell(script);
}

/**
 * A member's row on the dashboard.
 * @param {import('@playwright/test').Page} page
 * @param {string} characterName
 */
function memberRow(page, characterName) {
    return page.locator('.expedition-member', { hasText: characterName });
}

/**
 * Add a character to the expedition's party through the dashboard's picker.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} characterName
 */
async function addMember(page, characterName) {
    await searchPicker(page, '#expedition-character-filter', characterName);
    const shelfRow = page.locator('.party-addable-row', { hasText: characterName });
    await untilAnswered(page, EXPEDITION_POSTS.add, () => shelfRow.locator('button').click());
    await expect(memberRow(page, characterName)).toBeVisible();
}

/**
 * Dice for an encounter that is a band of people the loaded canon's group
 * tables split, with what the tables make of the same dice; or null when the
 * loaded canon has no such tables. Asked of the server's own code, so no row
 * of any canon is written in a spec. The tables do not change under a
 * running server, so this is read once for the worker.
 * @returns {{terrain: string, seed: number, entry: string, count: number,
 *     strength: string, roles: string[], people: number, beasts: number}|null}
 */
function pinnedBand() {
    return readDjangoJsonOnce(`
import json
from common.rolling import Roller
from encounters.generation import TERRAINS, generate_encounter
from expeditions.groups import compose_group, load_groups

def found():
    split = load_groups()
    for terrain in TERRAINS:
        for seed in range(1, 300):
            roller = Roller(seed=seed)
            rolled = generate_encounter(terrain, roller=roller)
            if rolled.entry.name in split and 3 <= (rolled.count or 0) <= 6:
                band = compose_group(rolled.entry.name, rolled.count, roller)
                people = [m for m in band.members if m.fights_as.archetype]
                if len(people) >= 2:
                    return {
                        "terrain": terrain,
                        "seed": seed,
                        "entry": rolled.entry.name,
                        "count": rolled.count,
                        "strength": band.strength,
                        "roles": [m.role for m in band.members],
                        "people": len(people),
                        "beasts": len(band.members) - len(people),
                    }
    return None

print("PINNED_BAND " + json.dumps(found()))
`, 'PINNED_BAND');
}

/**
 * Every monster's card on the dashboard.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @returns {import('@playwright/test').Locator}
 */
function figureCards(page) {
    return page.locator('.expedition-figure');
}

/**
 * Add a catalog beast by name through the encounters panel's own form.
 *
 * A name the box's list lacks leaves Add switched off (#490), so a spec that
 * wants the server's own refusal of one says sentAnyway: the form is sent
 * past its switched-off button, as a stale or scripted page would send it.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} beastName - a name the bestiary has, unless sentAnyway
 * @param {number} [count]
 * @param {{expectStatus?: number, sentAnyway?: boolean}} [options] - the
 *     status a refusal under test answers with, and whether to send the
 *     form with its Add switched off
 */
async function addBeastNamed(page, beastName, count = 1, { sentAnyway = false, ...options } = {}) {
    const form = page.locator('#expedition-beast-by-name');
    await form.locator('input[name="beast"]').fill(beastName);
    await form.locator('input[name="count"]').fill(String(count));
    await untilAnswered(page, EXPEDITION_POSTS.beastsAdd, () => (
        sentAnyway
            ? form.evaluate((sent) => sent.requestSubmit())
            : form.locator('button[type="submit"]').click()
    ), options);
}

/**
 * Add people by hand through the encounters panel's own form.
 *
 * Someone the server says it cannot build leaves Add switched off (#493), so
 * a spec that wants the add's own refusal says sentAnyway, as for a beast.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} calling - who: an archetype's name or a calling
 * @param {number} [count]
 * @param {{expectStatus?: number, sentAnyway?: boolean}} [options] - the
 *     status a refusal under test answers with, and whether to send the
 *     form with its Add switched off
 */
async function addPeople(page, calling, count = 1, { sentAnyway = false, ...options } = {}) {
    const form = page.locator('#expedition-people-by-hand');
    await form.locator('input[name="person"]').fill(calling);
    await form.locator('input[name="count"]').fill(String(count));
    await untilAnswered(page, EXPEDITION_POSTS.peopleAdd, () => (
        sentAnyway
            ? form.evaluate((sent) => sent.requestSubmit())
            : form.locator('button[type="submit"]').click()
    ), options);
}

/**
 * The day count as the dashboard shows it.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @returns {import('@playwright/test').Locator}
 */
function daysCount(page) {
    return page.locator('#expedition-days-count');
}

/**
 * Type in one of the dashboard's self-saving boxes and leave it, coming back
 * once the server has answered the save.
 * @param {import('@playwright/test').Page} page - on the dashboard
 * @param {string} box - the box's selector: '#expedition-notes' or '#expedition-name'
 * @param {string} text
 * @param {{expectStatus?: number}} [options] - the status a refusal under
 *     test answers with
 */
async function saveBox(page, box, text, options = {}) {
    await page.locator(box).fill(text);
    await untilAnswered(page, EXPEDITION_POSTS.field, () => page.locator(box).blur(), options);
}

/**
 * Delete the expeditions a spec made, and the people their dashboards
 * generated. An expedition outlives the account that started it (its log is
 * kept), so the teardown's account delete does not reach it. A generated
 * person is a character of the account that rolled, which a spec shares with
 * every other, so each is deleted here: the ones a figure still names, and
 * the ones whose figure was removed, which carry the expedition's name before
 * their own (battle.generation.generate_character). Fails if one is left.
 * @param {string} name - the exact name the spec gave it, one no other
 *     record's name starts with (e2e/unique-name.js)
 */
function deleteExpeditionsNamed(name) {
    runDjangoShell(`
from characters.constants import name_within_rule
from characters.models import Character
from expeditions.models import Expedition, ExpeditionFigure

name = ${JSON.stringify(name)}
expeditions = Expedition.objects.filter(name=name)
named = name_within_rule(name, fallback=name) + " "
linked = ExpeditionFigure.objects.filter(
    expedition__in=expeditions, character__isnull=False
).values_list("character_id", flat=True)
Character.objects.filter(pk__in=list(linked)).delete()
Character.objects.filter(name__startswith=named, is_played=False).delete()
expeditions.delete()
assert not Character.objects.filter(name__startswith=named).exists(), "a generated character was left behind"
`);
}

/**
 * Put one weapon in the hands of the characters a Django filter names, and
 * give them the same attributes and pools every run. The weapon replaces
 * their whole kit: armour, shield, arrows and anything else they carried
 * go. A character's attributes are rolled, and what a row needs, who may
 * close with whom, how long a crossbow takes to load and how much a wound
 * leaves all turn on them: left to the draw, a spec here could pass for one
 * character and fail for the next. Fails if the filter names nobody.
 * @param {string} filter - the arguments of a `Character.objects.filter`
 * @param {string} itemId - the weapon's item id in the loaded canon
 * @param {{trainedInItAlone?: boolean}} [options] - set their skills to the
 *     weapon's own Weapon skill at level 1 and nothing else (a location's
 *     skill goes too, and the record of where it came from), for a
 *     character whose skills were rolled with a weapon of its own
 */
function armCharacters(filter, itemId, { trainedInItAlone = false } = {}) {
    runDjangoShell(`
from characters.models import Character
from characters.skills import points_for_level
from characters.weapon_skill import weapon_skill_name

item_id = ${JSON.stringify(itemId)}
fixed = dict(
    equipment=[{"item_id": item_id, "quantity": 1}],
    strength=14, dexterity=12, intelligence=10, wisdom=13, constitution=15, charisma=8,
    fatigue_roll=7, fatigue_damage=0, body_damage=0,
)
if ${trainedInItAlone ? 'True' : 'False'}:
    fixed["skills"] = {weapon_skill_name(item_id): points_for_level(1)}
    fixed["origin_skill"] = ""
updated = Character.objects.filter(${filter}).update(**fixed)
assert updated >= 1, "no character was armed"
`);
}

/**
 * Put one weapon in a character's hand, with the same numbers every run
 * ({@link armCharacters}).
 * @param {string} characterName - the exact name the spec gave them
 * @param {string} itemId - the weapon's item id in the loaded canon
 */
function armWith(characterName, itemId) {
    armCharacters(`name=${JSON.stringify(characterName)}`, itemId);
}

/**
 * Put one weapon in the hand of every person a dashboard has generated,
 * trained in it alone, with the same numbers every run
 * ({@link armCharacters}). A person's weapon and its Weapon skill were
 * rolled with the rest of them, so the skill goes with the weapon. The
 * figures read their characters afresh, so the dashboard's next answer
 * shows them armed.
 * @param {string} dashboard - the dashboard's path
 * @param {string} itemId - the weapon's item id in the loaded canon
 */
function armPeopleWith(dashboard, itemId) {
    const id = expeditionIdOf(dashboard);
    const people = readDjangoJson(`
import json
from expeditions.models import ExpeditionFigure

ids = list(
    ExpeditionFigure.objects.filter(expedition_id=${id}, character__isnull=False)
    .values_list("character_id", flat=True)
)
print("PEOPLE " + json.dumps(ids))
`, 'PEOPLE');
    armCharacters(`pk__in=${JSON.stringify(people)}`, itemId, { trainedInItAlone: true });
}

/**
 * Put a broadsword in a character's hand, with the same numbers every run
 * ({@link armWith}).
 * @param {string} characterName - the exact name the spec gave them
 */
function armWithASword(characterName) {
    armWith(characterName, 'broadsword');
}

/**
 * The lowest face of the d20 that hits, by the rules: the roll and its bonus
 * must reach the Target Number, a natural 20 always hits and a natural 1
 * never does.
 * @param {{target_number: number, bonus: number}} exchange
 */
const faceNeeded = (exchange) => Math.min(20, Math.max(2, exchange.target_number - exchange.bonus));

/**
 * What the server reads for each pairing of the expedition a dashboard path
 * names (with the engine's name for the attack each priced row resolves),
 * each fighter's card, and what the engine says each fact is worth.
 * @param {string} dashboard - the dashboard's path
 */
function onTheRecord(dashboard) {
    const id = expeditionIdOf(dashboard);
    return readDjangoJson(`
import json
from tarmar_engine import hexes
from expeditions.combat import ATTACKER_ID, TARGET_ID, combat_table, lay_pairing, menu_for, paired_attack
from expeditions.models import Expedition
from expeditions.seating import seated
from expeditions.wording import words

expedition = Expedition.objects.get(pk=${id})
table = combat_table(expedition)

def attack_named(pairing):
    """The engine's name for the attack a priced row resolves."""
    attacker = seated(pairing.attacker, ATTACKER_ID)
    laid = lay_pairing(pairing, attacker, seated(pairing.target, TARGET_ID))
    return paired_attack(pairing, menu_for(laid, attacker)).name
print("COMBAT_RECORD " + json.dumps({
    "turn": table.turn,
    "kinds": list(expedition.events.values_list("kind", flat=True)),
    "exchanges": [
        {
            "attacker": exchange.attacker,
            "target": exchange.target,
            "arc": exchange.pairing.arc,
            "range": exchange.pairing.range_hexes,
            "modifier": exchange.pairing.modifier,
            "line": exchange.line,
            # A priced row has both its fighters seated.
            "attack": attack_named(exchange.pairing) if exchange.line else None,
            "why_not": exchange.why_not,
            "face": exchange.face,
            "target_number": exchange.target_number,
            "bonus": exchange.bonus,
            "options": [option.letter for option in exchange.options],
        }
        for exchange in table.exchanges
    ],
    "stances": {seat.pk: seat.table_state for seat in expedition.seats.all()},
    "cards": {
        card.ref: {
            "chips": list(card.chips),
            "ready": card.ready is not None,
            "reload": card.figure.weapon.reload_turns_left if card.figure else None,
            "last_shot_spent": card.figure.last_shot_spent if card.figure else None,
        }
        for card in (*table.party, *table.others)
    },
    "pairings": expedition.pairings.count(),
    "held": [pairing.stated for pairing in expedition.pairings.order_by("pk")],
    "figures": [
        {"fatigue_damage": figure.fatigue_damage, "body_damage": figure.body_damage}
        for figure in expedition.figures.order_by("pk")
    ],
    "newest_action_rolls": [
        {"purpose": roll["purpose"], "stated": roll["stated"]}
        for roll in (
            expedition.events.filter(kind="action").order_by("-sequence").values_list("payload", flat=True).first()
            or {"rolls": []}
        )["rolls"]
    ],
    "members": [
        {
            "name": membership.character.name,
            "fatigue": membership.character.current_fatigue,
            "fatigue_maximum": membership.character.pools()[0],
            "fatigue_damage": membership.character.fatigue_damage,
            "body_damage": membership.character.body_damage,
            "fight_lines": sum(
                expedition.name in str(entry.get("new", ""))
                for entry in membership.character.history or []
            ),
        }
        for membership in (expedition.party.memberships.select_related("character") if expedition.party else [])
    ],
    "side_bonus": hexes.arc_to_hit_bonus("side"),
    "rear_bonus": hexes.arc_to_hit_bonus("rear"),
    "defend_bonus": hexes.DEFEND_DODGE_TN_BONUS,
    "resolve_words": {
        "resolved_all": words().combat_panel.resolved_all,
        "no_monster_set": words().combat_panel.no_monster_set,
    },
}))
`, 'COMBAT_RECORD');
}

/**
 * Seeds for the pinned dice, found by asking the engine and not by knowing
 * any beast's dice. Each seed is played on the pairings' own tables with a
 * roller seeded as the pin seeds one (common.rolling.pinned_dice), and
 * nothing is written.
 *   hit: the first pairing's attack lands and wounds;
 *   miss: it misses, with no fumble;
 *   allMiss: every monster's pairing, played in order off one roller as
 *     "Resolve every monster's attack" plays them, misses with no fumble.
 * @param {string} dashboard - the dashboard's path
 * @param {'monsters'|'members'|'rolled-here'} [whose] - whose pairings are
 *   played: every monster's and person's (as before a member is set to be
 *   rolled here), the party members' own, or everyone "resolve every attack"
 *   takes in
 * @returns {{hit: number, miss: number, allMiss: number}}
 */
function seedsFor(dashboard, whose = 'monsters') {
    const id = expeditionIdOf(dashboard);
    const played = {
        monsters: 'Q(attacker__member__isnull=True)',
        members: 'Q(attacker__member__isnull=False)',
        'rolled-here': 'Q(attacker__member__isnull=True) | Q(attacker__member_id__in=expedition.rolled_here)',
    }[whose];
    return readDjangoJson(`
import json
from tarmar_engine.engine import TurnRunner
from battle.profiles import tarmar_engine_profile
from django.db.models import Q
from common.rolling import Roller
from expeditions.combat import ATTACKER_ID, TARGET_ID, lay_pairing, menu_for, paired_attack
from expeditions.models import Expedition
from expeditions.seating import seated

expedition = Expedition.objects.get(pk=${id})
pairings = list(expedition.pairings.filter(${played}).order_by("pk"))

def played(pairing, roller, rolls):
    """The attack's d20, what the blow took and how many rolls it made."""
    attacker = seated(pairing.attacker, ATTACKER_ID)
    target = seated(pairing.target, TARGET_ID)
    laid = lay_pairing(pairing, attacker, target)
    option = paired_attack(pairing, menu_for(laid, attacker))
    attacker.chosen_letter, attacker.chosen_target = option.letter, option.target_id
    before = (target.fatigue, target.body)
    made = len(rolls)
    TurnRunner(laid.state, roller, lambda event: None, tarmar_engine_profile()).execute_action(attacker)
    took = before[0] - target.fatigue + before[1] - target.body
    return rolls[made].faces[0], took, len(rolls) - made

def a_clean_miss(d20, took, thrown):
    return took == 0 and thrown == 1 and d20 > 1

seeds = {}
for seed in range(1, 2000):
    rolls = []
    roller = Roller(seed=seed, on_roll=rolls.append)
    first = played(pairings[0], roller, rolls)
    if "hit" not in seeds and first[1] > 0:
        seeds["hit"] = seed
    if "miss" not in seeds and a_clean_miss(*first):
        seeds["miss"] = seed
    # A miss changes no record, so the rest are played as they will be.
    if "allMiss" not in seeds and a_clean_miss(*first) and all(
        a_clean_miss(*played(pairing, roller, rolls)) for pairing in pairings[1:]
    ):
        seeds["allMiss"] = seed
    if len(seeds) == 3:
        break
print("COMBAT_SEEDS " + json.dumps(seeds))
`, 'COMBAT_SEEDS');
}

/** The first word of the line daysThatMeetNothing's read prints. */
const QUIET_DAYS_TAG = 'QUIET_DAYS';

/**
 * A seed under which the days one request adds each meet nothing: every
 * day's check by day and check in the evening come up "no encounter" on the
 * loaded canon's page for `terrain` (by default the plains a new expedition
 * starts on, #490), so none calls for a follow-up or stands an encounter.
 * The seed holds for one request of up to `days` days: pinned on the days
 * address (dice.js pinDice) it is sent afresh with every request, whose
 * rolls start again from it, so every "+1 day", and every count set no more
 * than `days` higher, meets nothing; Undo stays one press and no figure
 * stands by chance. With what the days panel says of the terrain's checks,
 * and the two lines the first day's checks write.
 * @param {{terrain?: string, days?: number}} [options]
 * @returns {{terrain: string, seed: number, note: string, lines: string[]}}
 */
function daysThatMeetNothing({ terrain, days = 1 } = {}) {
    return readDjangoJsonOnce(`
import json
from common.rolling import Roller, pinned_dice
from expeditions import days as day_count
from expeditions.encounter_checks import load_checks
from expeditions.models import STARTING_TERRAIN, Expedition
from expeditions.wording import words

def found(terrain, days):
    said = words().day_encounters
    here = (load_checks() or {}).get(terrain)
    if here is None:
        raise SystemExit(f"the loaded canon does not check the {terrain}")
    checks = ((here.by_day, said.check_by_day), (here.in_the_evening, said.check_in_the_evening))
    for seed in range(1, 5000):
        with pinned_dice(seed):
            faces = [
                Roller().roll(check.dice, purpose=day_count.CHECK_PURPOSES[check.kind]).total
                for _day in range(days)
                for check, _name in checks
            ]
        if not any(check.meets(face) for (check, _name), face in zip(checks * days, faces)):
            return {
                "terrain": terrain,
                "seed": seed,
                "note": day_count.check_note(Expedition(terrain=terrain)),
                "lines": [
                    said.log_none.format(day=1, check=name, dice=check.dice, roll=face)
                    for (check, name), face in zip(checks, faces)
                ],
            }
    raise SystemExit(f"no seed under 5000 meets nothing for {days} days on the {terrain}")

print("${QUIET_DAYS_TAG} " + json.dumps(found(${terrain ? JSON.stringify(terrain) : 'STARTING_TERRAIN'}, ${Number(days)})))
`, QUIET_DAYS_TAG);
}

module.exports = {
    daysThatMeetNothing,
    EXPEDITIONS_PATH,
    EXPEDITION_POSTS,
    CONFIRM_YES,
    LOG_ENTRY,
    COMBAT,
    EXCHANGE,
    LINE,
    PICK,
    PARTY_SIDE,
    OTHERS_SIDE,
    memberButton,
    partyButtons,
    othersButtons,
    expeditionIdOf,
    MONSTERS_PANEL,
    PARTY_PANEL,
    DAYS_PANEL,
    FIGHTER_CARD,
    OTHERS_CARD,
    LOG_UNDER,
    STATE_FORM,
    PICK_ATTRIBUTE,
    startExpedition,
    choosePartyNamed,
    memberRow,
    addMember,
    setFatigue,
    fatigueOf,
    daysCount,
    saveBox,
    figureCards,
    pinnedBand,
    addBeastNamed,
    addPeople,
    inTheDatabase,
    deleteExpeditionsNamed,
    armWith,
    armPeopleWith,
    armWithASword,
    faceNeeded,
    onTheRecord,
    seedsFor,
};
