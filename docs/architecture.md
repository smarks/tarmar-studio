# Architecture

How Tarmar Studio is put together, from the machines it runs on down to the
Games Master's turn engine. Every claim here names a path you can open. Where a
diagram simplifies, the prose beside it says what it left out.

`docs/project-structure.md` is the map of *what lives where*. This document is
the map of *how the parts reach each other*.

Contents:

1. [System context](#1-system-context)
2. [Application map](#2-application-map)
3. [Request and auth flow](#3-request-and-auth-flow)
4. [The character generator](#4-the-character-generator)
5. [The battle engine](#5-the-battle-engine)
6. [The Games Master](#6-the-games-master)
7. [Data model overview](#7-data-model-overview)
8. [Testing and quality gates](#8-testing-and-quality-gates)
9. [Deployment and operations](#9-deployment-and-operations)
10. [Where to look](#10-where-to-look)

---

## 1. System context

One Django project, `tarmar_studio`, serves every feature. In production it runs
on the host **datahorde** behind nginx, in two interchangeable colours; the
language model it talks to runs on a separate Mac Studio reached by the name
`tarmar-llm`.

```mermaid
graph TB
    subgraph people["People"]
        player["Player<br/>rolls characters, plays a GM session"]
        gm["Game Master<br/>is_dm - overrides rules, sends reviews"]
        admin["Admin<br/>is_role_admin - manages users"]
        spectator["Spectator<br/>signed in, watches a battle"]
        guest["Guest<br/>anonymous, arena only"]
    end

    browser["Browser<br/>templates + static/js, no framework"]

    subgraph datahorde["datahorde - roots.origamisoftware.com"]
        nginx["nginx<br/>nginx/tarmar.conf<br/>TLS, /static/, scanner block"]
        upstream["upstream tarmar_backend<br/>nginx/tarmar-upstream.conf"]
        blue["gunicorn tarmar-blue<br/>127.0.0.1:9066<br/>~/dev/tarmar-studio-blue"]
        green["gunicorn tarmar-green<br/>127.0.0.1:9067<br/>~/dev/tarmar-studio-green"]
        main["main checkout ~/dev/tarmar-studio<br/>deploy.sh, .env, .deploy-state<br/>staticfiles/ logs/ var/"]
        pg[("PostgreSQL<br/>DATABASE_URL")]
    end

    subgraph mac["Mac Studio - QuantumFoamRedux"]
        ollama["Ollama 11434<br/>GM_MODEL, nomic-embed-text"]
        ready["tarmar-llm-ready agent<br/>scripts/llm-host/"]
        review["tarmar-gm-review agent<br/>scripts/llm-host/"]
    end

    gh["GitHub smarks/tarmar-studio<br/>origin/main + refs/notes/gate"]

    player --> browser
    gm --> browser
    admin --> browser
    spectator --> browser
    guest --> browser
    browser -->|"HTTPS"| nginx
    nginx --> upstream
    upstream -->|"active colour"| blue
    upstream -.->|"standby"| green
    blue --> pg
    green --> pg
    blue -->|"OLLAMA_BASE_URL<br/>http://tarmar-llm:11434"| ollama
    green --> ollama
    main -->|"symlinks staticfiles logs var"| blue
    main --> green
    gh -->|"git worktree of origin/main"| main
    ready -->|"publishes en0 as tarmar-llm<br/>runs manage.py warm_gm over ssh"| main
    review -->|"manage.py gm_review claim/complete"| main
```

Checkable points:

- The two units and their ports are rendered from one file,
  `tarmar.service.template` (`__COLOUR__`, `__PORT__`, `__RELEASE_DIR__`,
  `__APP_DIR__`), by `deploy.sh install_unit`. Ports are `BLUE_PORT=9066` /
  `GREEN_PORT=9067` in `deploy.sh`.
- The switch is a one-line file: `switch_to` rewrites
  `/etc/nginx/conf.d/tarmar-upstream.conf` with
  `upstream tarmar_backend { server 127.0.0.1:$port; }`, then `nginx -t` and
  `systemctl reload nginx`. The repo copy is `nginx/tarmar-upstream.conf`.
- `staticfiles/`, `logs/` and `var/` are symlinked from each release checkout
  back to the main checkout (`SHARED_DIRS` in `deploy.sh`), so nginx serves one
  `staticfiles/` and both colours read one `var/gm-index.json`.
- The model host is reached by name, not address: `.env` carries
  `OLLAMA_BASE_URL=http://tarmar-llm:11434`, and
  `scripts/llm-host/tarmar-llm-ready.sh` rewrites datahorde's `/etc/hosts`
  entry when the Mac's DHCP lease changes. The one HTTP client is
  `common/services/ollama_client.py`.
- `/health/` is `tarmar_studio/urls.py::health_check`; it runs `SELECT 1`, so a
  200 proves Django and the database together. `scripts/health_check.py` probes
  it per port during a deploy.

### Who the users are

Roles are three boolean fields on the user row plus one derived property
(`accounts/models.py` subclasses `origami_auth.base.AbstractOrigamiUser`):

| Role | Field | What it unlocks |
| --- | --- | --- |
| Player | `is_player` (default `True`) | own characters, parties, battles, GM sessions |
| Game Master | `is_dm` | DM-only reference pages, bestiary/encounters/ruins tools, GM authority in a session, "Send to Claude" reviews, control of any battle |
| Admin | `is_role_admin` | user administration; with `is_dm` it forms `can_manage_users` |
| Spectator | none | not a role — a signed-in viewer with no seat; `battle/views.py` sets `is_spectator` |
| Guest | none | anonymous; may create and play arena battles only, bounded by `battle/limits.py` |

`can_manage_users` is a property, `is_role_admin or is_dm`. GM authority is read
from the account, never from the request body:
`gm/services.py::get_system_message` calls `battle.access.is_dm(user)`.

### The passphrase gate

`common/middleware.py::PublicPathPassphraseMiddleware` subclasses
`speak_friend.middleware.PassphraseMiddleware` and sits between CSRF and
authentication in `settings.MIDDLEWARE`. A `POST /gate/` (the path is
`common/gate.py::GATE_PATH`) is intercepted by the middleware — there is no
`/gate/` route in `tarmar_studio/urls.py`. Because it never reaches a view,
`CsrfViewMiddleware.process_view` never sees it; `GateRateLimitMiddleware`,
listed just before the gate, runs Django's CSRF check on it itself and counts
only a POST to that path as a guess (#175). The answer is compared as a SHA-256
of the normalised string (`common/gate.py::normalize_passphrase`,
`strip().lower()`), and a pass sets the session flag `passphrase_authenticated`.
`XFrameOptionsMiddleware` is listed before both, since a response the gate
answers itself passes back only through what precedes it (#176);
`common/middleware.py::require_gate_middleware_order` refuses to start otherwise.

The gate is not in front of *quite* everything. `common/public_paths.py` carves
out `PUBLIC_PATH_PREFIXES = ("/tarmar/battles/", "/tarmar/accounts/login/",
"/tarmar/accounts/logout/", "/tarmar/accounts/register/")` and
`PUBLIC_PATHS_EXACT = ("/",)`, plus `/health/` from speak_friend's own
`EXEMPT_PATHS`. Registration being public is deliberate: the gate is a doorway,
not an invite code. The subclass exists because `login()` and `logout()` cycle
the session — it re-plants the flag on a public path when the response dropped
it.

Wrong guesses are counted per client address by
`common/middleware.py::GateRateLimitMiddleware`, which sits outside the gate in
`settings.MIDDLEWARE`. From `settings.GATE_HINT_AFTER_WRONG_GUESSES` wrong
guesses on, the refusal carries a hint, and so does the 429 once the guessing
budget is spent; each is drawn at random (`common/gate.py::choose_gate_hint`)
from `settings.GATE_HINTS`, which `load_gate_hints` reads at startup from
`config/gate-hints.txt` (the `GATE_HINTS_FILE` environment variable names
another file). The hints are configuration, not code (issues #55, #77).

Which door a host shows is its theme's `door_picture` (`common/theme.py`,
issue #312). Tarmar Studio has the pictured door: the picture above a card
that holds the mark, the name, the lines saying what the site is, the riddle
and the field, and a signed-in visitor is shown the same door as anyone else.
A static image a page draws at a stated size is a `Picture` (path, width,
height), declared once: the door's is its theme's `door_picture`, the picture
that led the home page until #312 moved it to the door; and `Theme.logo` is a
`Picture` as well, so the header and the door's card draw the mark at one
size.
Wherever the limiter attaches a hint it also attaches that door's line naming
where to write (`common/gate.py::gate_help_line`; `request.gate_help_line`
beside the hint, `help_line` on the 429), so the hint's threshold is the only
one. The arena host keeps the plain door, with the note that acknowledges a
signed-in visitor (issue #694) and no such line. What the pictured door says
of its own is `[gate]` in `config/common-refusals.toml`.

Past the door, the home page (`accounts.views.HomeView`, issue #312) says what
the game is, offers two paths and lists every part of the site. The first
path opens the Introduction. The second invites a visitor who is not signed
in to log in or create an account (`accounts/partials/play_invitation.html`,
whose words are `[invitation]`), and leads one who is to their journal. The
guide's rows are `accounts/home_guide.py::GUIDE_ENTRIES`: each names the page
it opens and which of four answers about an account it carries, and a unit
test asks each page whether the answer is true. The reference pages the page
opens are named once, in `reference/nav.py`, which publishes them. Under the
guide a line names the parts of the studio menu it has no row for
(`ALSO_IN_MENU`); a unit test reads the rendered menu and fails if a link in
it is neither a row, nor named in that line, nor one of two declared
exceptions, and the line is left out on the arena host, whose menu holds none
of them. Every word of the page is in `config/accounts-pages.toml`; the
Battles row says what the battle list says
(`battle.wording.battle_list_lede`).

The second path ends at the journal (`accounts.views.JournalView`,
`/tarmar/journal/`), where a sign-in on the studio host lands. Since #312 the
player's characters lead it: each on a card with its status, whether it is
public, its six scores (`Character.core_attribute_scores`), its created date
and the Play button, with a button beside the heading that opens the creation
page. Under them stand the player's latest sessions, the parties they formed
or their characters are in, and their battles. The parties come from
`parties/models.py::parties_of`, which narrows `listed_parties`, the query the
party list reads, to the parties the reader formed or whose roster holds a
character of theirs: one query, with each party's roster counted in it. Which
parties anyone may open is the same for every signed-in account whatever its
role, every party not disbanded: `live_parties` states it for the lists, and
the party pages apply the same test to the party they fetch. So the box lists
nothing its reader cannot open, and a Game Master's journal lists the parties
they formed or their own characters are in, as a player's does. Every word of
the page is `[journal]` in `config/accounts-pages.toml`;
`accounts/views.py::journal_lines` fills the
sentences that count something, name a role or end on a link, and the
templates spell nothing out, which a unit test holds them to. The page's
buttons stand in `.path-actions`, as the home page's do.

The first path leads into the reference, and every page the reference serves
to a visitor who is not signed in ends with the same invitation
(`ReferenceView._invitation`, issue #312): the home page's partial and its
`[invitation]` words, in a box at the foot of the article
(`reference/reference.html`), so the two pages cannot say different things.
Its buttons carry no `next`, so a sign-in from there lands where every plain
sign-in does (`signed_in_landing_url`): on the studio host the journal, where
characters are made, and on the arena host, which serves the reference too,
the battle list. A signed-in visitor gets no box; nor does a visitor
refused a Game Master's page or told a page is not there, under which it would
read as the way to that page; nor the search page, which is passed through and
not read to its foot. The buttons' rules (`.path-actions`) are in `base.css`,
shared by both pages.

---

## 2. Application map

Seventeen entries in `INSTALLED_APPS` (`tarmar_studio/settings.py`), eleven of
them local, plus the shared frontend.

| App | One line |
| --- | --- |
| `tarmar_studio` | Project config: settings, root URLconf, `health_check`, wsgi/asgi. |
| `accounts` | The `User` model (`db_table = "accounts_user"`) and the auth pages, thin subclasses of `origami_auth.views`. |
| `common` | Everything shared: gate and public paths, rate limiting, dice rolling, the Ollama client, SSE helpers, mixins, breadcrumbs, themes, guest keys. |
| `characters` | The `Character` record and the whole rules engine — attributes, skills, experience, equipment, movement, attack resolution. |
| `character_export` | Read-only Markdown / JSON / PDF export; no models. |
| `parties` | `Party` + `PartyMembership` — a named group of characters. |
| `battle` | The hex arena: setup drafts, seats, control modes, turn advance, event log, spectating. |
| `encounters` | DM encounter generator, d20 main table plus d10 subtables per terrain; no models. |
| `ruins` | DM ruin and adventure-hook generators, parsed out of the reference markdown; no models. |
| `bestiary` | The `Beast` catalog, TFT-to-Tarmar stat translation, variant generation, SVG plates. |
| `gm` | The Games Master: sessions, the plan/run/narrate turn engine, campaign records, canon retrieval, transcripts, reviews. |
| `reference` | The rules wiki: a markdown tree under `reference/content/` with a hand-kept nav and an in-memory search index. |
| `cli` | Offline terminal GM (`tarmar play`); shares the prompt, the dice and the retrieval index with the web GM, not the turn engine. |
| `static/js` | Plain ES5-ish browser modules, no build step: `api.js` underneath everything, then the arena, the sheet and the chat. |
| `templates` | `base.html`, `landing.html`, `gate.html`, error pages; per-app templates live in each app. |

### Dependencies

```mermaid
graph TD
    tarmar_studio["tarmar_studio<br/>settings, root urls"]
    accounts["accounts"]
    common["common"]
    characters["characters"]
    character_export["character_export"]
    parties["parties"]
    battle["battle"]
    encounters["encounters"]
    ruins["ruins"]
    bestiary["bestiary"]
    gm["gm"]
    reference["reference"]
    cli["cli"]
    js["static/js"]
    templates["templates"]

    engine_pkg["tarmar_engine / tarmar_rules / hexarena<br/>pinned packages"]
    origami["origami_auth / origami_common / speak_friend"]

    tarmar_studio --> accounts
    tarmar_studio --> common
    tarmar_studio --> characters
    tarmar_studio --> reference
    tarmar_studio --> character_export
    tarmar_studio --> gm
    tarmar_studio --> battle
    tarmar_studio --> bestiary
    tarmar_studio --> encounters
    tarmar_studio --> ruins
    tarmar_studio --> parties

    accounts --> common
    accounts --> origami
    accounts --> characters
    accounts --> gm
    accounts --> parties
    accounts --> battle
    accounts --> reference
    common --> origami
    common --> engine_pkg
    characters --> common
    characters --> engine_pkg
    character_export --> characters
    parties --> characters
    parties --> common
    battle --> characters
    battle --> bestiary
    battle --> parties
    battle --> common
    battle --> engine_pkg
    encounters --> bestiary
    encounters --> common
    ruins --> parties
    ruins --> reference
    ruins --> common
    bestiary --> characters
    bestiary --> common
    gm --> characters
    gm --> battle
    gm --> bestiary
    gm --> reference
    gm --> common
    reference --> common
    cli --> gm
    cli --> common
    js --> templates
```

Notes on the edges, each checkable:

- `characters` and `common` import nothing from `battle`, `parties`, `ruins`
  or `encounters` at module level. The rules engine does not know the arena
  exists. `accounts` reads the other apps for two pages only: the journal
  (`accounts/views.py::player_journal` lists the player's characters,
  sessions, parties and battles, each through its own app's query) and the
  home page's guide (`reference.nav`, `battle.wording`).
- `gm` is the widest consumer: `gm/fight.py` and `gm/views.py` import
  `battle.profiles`, `battle.models`, `battle.services.create_battle`,
  `battle.access.is_dm` and `battle.views.arena_context`; `gm/roster.py` and
  `gm/turn_engine/executor.py` drive `characters.services`.
- `battle` reaches `parties` only through deferred imports
  (`battle/services.py`, `battle/views.py`) for party import into a setup draft.
- `battle/engine/*.py`, `battle/policy.py` and `battle/spells.py` are pure
  re-exports of the pinned `tarmar_engine` package; `characters/combat.py` is
  mostly a re-export of `tarmar_rules` through `tarmar_engine.resolution`. The
  classic *Melee* adapter (`battle/classic_adaptation.py`) imports its
  subpackage lazily, inside each call, to keep that code quarantined.
- `ruins/tables.py` and `ruins/hooks.py` parse the loaded canon's
  `gm-tools/*.md` (`reference.paths.GM_TOOLS_DIR`) at load, so the generators
  cannot drift from the published tables. `gm/maps.py` builds its place
  registry from the gazetteer the canon's `maps.json` names for the same
  reason.
- `battle/magic_rules.py` reads the canon's `magic-rules.json`
  (`reference.paths.MAGIC_RULES_FILE`) into the engine's `MagicRules`: the
  casting success tiers, Push, Channel, Borrowing, Runaway, Counterspell,
  casting failure and True Magic numbers. It is the only path that sets them.
  `loaded_spell()` is the one lookup for a spell key read from a battle's
  state or a menu candidate, since a True Magic working is built from those
  rules and is in no catalog. It also reads
  the file's `schools` block, which the engine takes nothing from, into a
  `SchoolTable` (`magic_schools()`): the percentile table a caster's school of
  magic is rolled on, which `characters.services.apply_school_roll`,
  `characters.magic` (the choice and the gate on learning a new spell) and the
  record's validator read (issue #18).
- `characters/rules.py` reads the canon's `character-rules.json`
  (`reference.paths.CHARACTER_RULES_FILE`) into `CharacterRules`: every number
  character creation uses (the attribute ceiling and point buy, the starting
  age and aging stage, the attribute, Fatigue and literacy dice, the height
  and weight tables, the provenance, location and wealth tables, and under
  `defaults` the row of each table a character holds until it is rolled or
  set, which the `Character` model's background defaults, its validation of
  those fields and the Games Master's blank draft read; issue #66). Callers
  read it through the cached `character_rules()` when they run, never at
  import, so the offline CLI's import chain stays free of Django and a canon
  whose file is refused is reported by the `characters.E001` system check.
  The Games Master's prompt sentences that state these numbers are built from
  it and cached as the skill values below are (issue #68). So are the sheet's:
  `characters.help_text.help_text()` (cached and registered), the refusals
  and reasons in `characters/services.py` (built when a refusal is made), the
  creation page's and the sheet's own sentences (passed in the view's
  context), the workbench's aging note (`characters.skills.aging_escalation_note`,
  rendered and handed to the script in the page config), the extraction
  schema's default coin and the Characters pane's Fatigue note.
- `characters/skill_rules.py` reads the canon's `skill-rules.json`
  (`reference.paths.SKILL_RULES_FILE`) into `SkillRules`: every number skills,
  prior experience and the checks use (the tracks and their d20 tables, the
  experience ladder, the skill cost multipliers, the survival roll, the aging
  table, the attribute modifier table, and the skill and attribute checks'
  dice, naturals, focused-field bonus, governing attributes and Game Master's
  modifier limit). Callers read it through the cached `skill_rules()` when
  they run, never at import, and a refused file, or a skill name that is no
  glossary skill in its own right (`characters.skills.validate_skill_names`),
  is reported by `characters.E002`. Its `game_master_started` list names the
  skills a player never starts and a Game Master does (Arcane, on the public
  pages): `characters.services.allocation_refusal` holds a player to it
  wherever a free point is spent, and `characters.E006` refuses a canon whose
  track tables or Origin rows would grant such a skill unasked
  (tarmar-studio #208). A value built from it and cached (the
  Games Master's prompts, the patterns naming its skills and tracks)
  registers with `reference.rules_file.derived_from_rules`, so a test seating
  other rules clears it.
- `characters/equipment_rules.py` reads the canon's `equipment.json`
  (`reference.paths.EQUIPMENT_CATALOG_FILE`) into `EquipmentCatalog`: every
  weapon, armour, shield and piece of gear a character may buy. Callers read
  it through the cached `equipment_catalog()` when they run, never at import,
  mostly by way of `characters/equipment.py`'s `get_item` and its siblings, and
  a refused file, an armour restriction code the equipment rules do not give,
  a weapon class or armour tier the combat matrix lacks, or a melee weapon left
  without a `length` in a canon that gives them (a canon may give none,
  tarmar-studio #369) is reported by `characters.E003`. The same module reads `equipment-rules.json` into
  `EquipmentRules` (`characters.E004`): the encumbrance levels, the armour
  restriction codes, the gaits and their base distances, the Missile classes
  Archery covers and the defender's dodge bounds, read through the cached
  `equipment_rules()` by `characters/equipment.py`, `movement.py`,
  `weapon_skill.py`, `attack.py`, the sheet and the battle seating. The code
  reads a level or a gait by its place, never its name; the battle engine's
  four gaits are matched to the canon's by place, so a canon must name four
  (`battle.E003`) until stage 6 seats the engine's own rules. The values built
  from the catalog or the rules and cached (the sheet's catalog payload, the
  Weapon-skill spellings, the Games Master's item names and its prompt's
  weapon, armour and encumbrance sentences, a beast's gait proportions)
  register with `derived_from_rules` as the skill values do.
  The rules files are read by the one strict reader in
  `reference/rules_file.py`.

### Frontend layering

`templates/base.html` loads `static/js/api.js` in `<head>`; everything else
builds on it. `api.js` exports `csrfToken`, `postWithCsrf`, `postJson`,
`postForSuccess`, `bindCommitKeys`, `formatSigned`, `uiNotify`, `uiConfirm`,
`uiPrompt`, `showFieldError`, `clearFieldError`. The CSRF token is read from a
`<meta name="csrf-token">` tag, never templated into a script.

```mermaid
graph LR
    api["api.js<br/>csrf, post helpers, notify"]
    autosave["autosave.js<br/>blur/change field saves"]
    rosterf["roster-filter.js"]

    subgraph sheet["Character sheet"]
        cedit["character-edit.js"]
        pbuy["point-buy.js"]
        apanel["attack-panel.js"]
        clist["character-list.js"]
    end
    subgraph arena["Arena"]
        battlejs["battle.js<br/>initBattlePage, initLobbyPage"]
        bsetup["battle-setup.js"]
    end
    subgraph chat["GM chat"]
        chatjs["chat.js<br/>SSE client, choices, retry"]
        panel["gm-panel.js<br/>registerTab"]
        layout["gm-panel-layout.js"]
        ptabs["gm-panel-characters.js<br/>gm-panel-map.js<br/>gm-panel-battle.js"]
        reviews["gm-reviews.js"]
    end

    api --> autosave
    api --> cedit
    api --> clist
    api --> apanel
    api --> battlejs
    api --> chatjs
    autosave --> cedit
    autosave --> bsetup
    rosterf --> bsetup
    pbuy --> sheet
    panel --> ptabs
    layout --> panel
    battlejs --> ptabs
```

`battle.js` is loaded by both the arena page and the GM chat page: the chat's
Battle tab calls the same `initBattlePage(scope)` against its own container, and
`gm/views.py` imports `battle.views.arena_context` so both render the same
partials.

---

## 3. Request and auth flow

Middleware order matters and is fixed in `tarmar_studio/settings.py`:

1. `common.middleware.TrustedProxyClientIPMiddleware` — first, so everything
   downstream reading `REMOTE_ADDR` agrees on the client.
2. `SecurityMiddleware`
3. `django.middleware.csp.ContentSecurityPolicyMiddleware` — the
   Content-Security-Policy header (#178), outside the gate for the same reason
   as the next one
4. `XFrameOptionsMiddleware` — outside the gate, so the gate's own pages carry
   the header too (#176)
5. `WhiteNoiseMiddleware`
6. `SessionMiddleware` (database-backed; no `SESSION_ENGINE` is set anywhere, so
   Django's default applies)
7. `CommonMiddleware`
8. `CsrfViewMiddleware`
9. `common.middleware.GateRateLimitMiddleware` — the gate POST's CSRF check and
   guess count (#175)
10. `common.middleware.PublicPathPassphraseMiddleware`
11. `AuthenticationMiddleware`
12. `common.middleware.RenderedMethodNotAllowedMiddleware`
13. `MessageMiddleware`

### Content-Security-Policy (issue #178)

`settings.CONTENT_SECURITY_POLICY` is sent on every response by Django's own
middleware, enforced (`SECURE_CSP`) unless `CSP_ENFORCED=false` moves the same
policy to the Report-Only header. Every source is `'self'`: the site serves its
own scripts, styles, images and fonts and uses no CDN. `script-src` admits no
`'unsafe-inline'`; the few inline `<script>` blocks (`base.html`'s menu,
`404.html`'s stars, the create, profile, register, party-edit and reference
pages) carry `nonce="{{ csp_nonce }}"` from the `csp` context processor, and
`common/tests/test_no_inline_scripts.py` sweeps every template for a block
without one or an `on*=` handler, so the GM chat's controls are wired by
`chat.js` from `data-action`, `data-command` and `data-delete-session`
attributes. `style-src` keeps `'unsafe-inline'` for the `style="..."`
attributes the templates and scripts still write. `img-src 'self'` is what
closes #177's image leak; `frame-ancestors 'none'`, `object-src 'none'`,
`base-uri 'self'` and `form-action 'self'` close the rest. The Playwright
`page` fixture and the auto fixture that watches every context a test opens
(`e2e/fixtures.js`) fail any test whose page logs a policy violation, so a
missed source is caught by the suite rather than in production. Should one
reach production anyway, `CSP_ENFORCED=false` in `.env` and a restart is the
one-line rollback: the same policy goes out as Report-Only (DEPLOY.md).

```mermaid
sequenceDiagram
    actor V as Visitor
    participant N as nginx
    participant IP as TrustedProxyClientIP
    participant GR as GateRateLimit
    participant PG as PublicPathPassphrase
    participant AU as Authentication
    participant LV as accounts LoginView
    participant RL as common.rate_limit counter
    participant DB as Postgres

    V->>N: GET /tarmar/characters/
    N->>IP: proxied, X-Real-IP set
    IP->>IP: believe header only if<br/>TRUST_PROXY_IP_HEADER and peer in<br/>TRUSTED_PROXY_IPS and shared secret matches
    IP->>GR: request
    GR->>GR: no passphrase field, pass through
    GR->>PG: request
    alt path is public
        PG->>AU: skip the gate, remember the flag
    else session lacks passphrase_authenticated
        PG-->>V: 200 gate.html "Speak, friend"
        V->>PG: POST /gate/ passphrase
        PG->>PG: sha256 of normalised answer
        alt wrong
            GR->>RL: charge rate_limit:gate:IP
            RL-->>V: 429 after 10 tries in 300s
        else right
            PG->>PG: session passphrase_authenticated = true
        end
    end
    AU->>AU: resolve request.user from session
    alt anonymous and view is login-required
        AU-->>V: 302 to /tarmar/accounts/login/
        V->>LV: POST username and password
        LV->>RL: current_count rate_limit:login_failures:ip_X
        alt 10 or more failures in 300s
            RL-->>V: 429 page, Retry-After the seconds left in the window
        else
            LV->>RL: charge before checking the password
            LV->>DB: authenticate
            alt success
                LV->>RL: release, refund the charge
                LV-->>V: 302 to "/" then FrontDoorView by host theme
            else failure
                LV-->>V: 200 login page with errors, charge stands
            end
        end
    end
    AU->>DB: view runs, role checks applied
```

Role checks are applied in three shapes, all server-side:

- **Mixins** — `common/mixins.py` exports `ActivePageMixin`,
  `AdminOrDMRequiredMixin` (`test_func` returns `user.can_manage_users`) and
  `DMToolsAccessMixin`, which combines the two with `LoginRequiredMixin`. The
  DM tools all use it: `bestiary/views.py` (`CatalogView`, `BeastDetailView`,
  `GenerateBeastView`, `DeleteGeneratedBeastView`), `encounters/views.py`
  (`EncounterGeneratorView`), `ruins/views.py` (`GeneratorFormView`).
- **Per-object predicates** — `battle/access.py` (`readable_battles`,
  `can_control`, `decides_for`, `Actor.holds_seat`),
  `characters/models.py::characters_visible_to`, `parties/models.py::
  can_manage_party`, `common/helpers.py::is_owner_or_manager`.
- **Inline reads of the flags** — `reference/views.py` computes
  `is_dm = user.is_authenticated and (user.is_dm or user.is_role_admin)` at both
  the page and the search path, and gates on
  `path.startswith("dm-rules") or path in collect_dm_only_paths(REFERENCE_NAV)`.

Two counters back the rate limits.

The project's own limiters count in `common/rate_limit.py`, a fixed-window
counter on the `common.models.RateLimitCounter` table: one atomic `UPDATE` per
charge, a window opened by its first charge and closed `window_seconds` later.
The JSON endpoints use it through `common/decorators.py::rate_limit`, which keys
on the signed-in account (or, signed out, the client address) and answers 429
JSON with the seconds left in the window — `gm_stream` at 30 per 60s, character
import at 10 per 60s, equipment edits, skill allocation and the rest. Login and
the gate call it directly, because they must be refundable:
`accounts/views.py::LoginView.post` charges *before* checking the password and
calls `release()` on success.

origami-common's `rate_limit` decorator counts in Django's cache, configured as
`DatabaseCache` on `tarmar_cache_table`. origami-auth applies it to the views
the studio calls into, `origami_auth.views.profile_update_field` and
`delete_user`, and `accounts/views.py::PROFILE_UPDATE_LIMIT` applies it on
purpose, so the profile answers given there count in the library's
`profile_update` bucket. Its windows are numbered from the clock, one key each,
since origami-common 0.2.2; before that its window rolled forward with every
request on `DatabaseCache` (issue #320, origami-common #3). Its count there is a
read and a write rather than one atomic update (origami-common #1). The cache
has to stay shared across workers for these limits to hold (issue #139).
`common/decorators.py::rate_limit` used to be this decorator, re-exported.

---

## 4. The character generator

A character is one row, `characters.Character`, kept at db_table
`accounts_character` because it was moved out of `accounts` without a table
rename (see the comment in `characters/models.py`). Almost nothing is stored
twice: the six rolled attributes, a handful of roll strings and five JSON blobs
are the state, and everything a sheet displays is a derived property.

### Creation

```mermaid
flowchart TD
    start(["POST /tarmar/characters/create/"]) --> which{"method"}
    which -->|"roll"| name
    which -->|"point-buy"| parse["_parse_point_buy_attributes<br/>the canon's point buy<br/>can_manage_users may exceed"]
    parse --> name["_creation_name<br/>Character.clean_field_value('name')<br/>blank: refused, or the account name<br/>for can_manage_users"]
    name -->|"roll"| rollall["dice.roll_all_character_stats<br/>the canon's attribute dice"]
    name -->|"point-buy"| build["dice.build_point_buy_character_stats"]
    rollall --> sec
    build --> sec["dice.roll_secondary_character_stats"]
    sec --> feat["roll_physical_features<br/>appearance, height, weight demon dice"]
    sec --> fat["roll_fatigue_logged -> fatigue_roll"]
    sec --> prov["roll_provenance_logged<br/>class then detail table"]
    sec --> loc["roll_location_logged + location_effects<br/>grants a starting skill"]
    sec --> wealth["roll_wealth_logged<br/>starting_coin_for_wealth"]
    feat --> create
    fat --> create
    prov --> create
    loc --> create
    wealth --> create["_create_character_from_stats<br/>services.create_character"]
    create --> row[("Character row<br/>dice_log holds every roll")]
    row --> edit(["redirect to characters:edit"])
```

`static/js/point-buy.js` (`initPointBuy`, `tallyPointBuy`) only greys out the
submit button; the server re-parses every value. The name (issue #786) is
checked after the buy and before any dice, by the rule the sheet's rename and
the import use; a refused buy or name re-renders the page with the reason and
creates nothing. Every number the flow uses (the point buy's budget and
bounds, the attribute ceiling, the dice, the tables) lives once, in the loaded
canon's `character-rules.json`, read through `characters.rules.character_rules()`
(issue #59). The default canon's file states the public pages' numbers, which
the drift tests in `characters/tests/test_rules_consistency.py` and
`test_dice_fidelity.py` hold to the pages; `characters/tests/test_rules_seated.py`
seats invented rules to prove every caller reads them.

### The derived-stat pipeline

Nothing below is a column. Each arrow is a property on `Character` delegating to
a rules module.

```mermaid
flowchart TD
    base["strength dexterity intelligence<br/>wisdom constitution charisma"]
    aging["aging_str_penalty ... aging_con_penalty<br/>written by apply_experience_run"]
    eff["effective_strength ... effective_constitution<br/>max of 0 and base minus penalty"]
    base --> eff
    aging --> eff

    fatroll["fatigue_roll - the canon's Fatigue dice"]
    fat["fatigue<br/>FatigueRollRules.total: the canon's attributes,<br/>the best of its best_of, and the roll"]
    body["body = ceil of fatigue times 2 over 3"]
    inj["injury_thresholds<br/>minus_one_at, unconscious_at,<br/>survival_save_at, survival_save_target"]
    eff --> fat
    fatroll --> fat
    fat --> body
    fat --> inj
    body --> inj

    phys["physical = ceil of eff STR+DEX+CON over 2"]
    ment["mental = ceil of eff WIS+INT+ raw CHA over 2"]
    eff --> phys
    eff --> ment

    mod["skills.calculate_attribute_modifier<br/>7 or less: value-8; 8 to 13: 0; else value-13"]
    eff --> mod
    mmod["movement.movement_modifier<br/>CON + STR + DEX modifiers"]
    mod --> mmod

    equip["equipment JSON"]
    carried["carried_weight<br/>equipment.get_item, pack_dropped"]
    equip --> carried
    enc["EncumbranceRules.level_for<br/>the canon's levels, lightest first"]
    carried --> enc
    eff --> enc
    pen["EncumbranceRules.penalty<br/>default canon: 0, -1, -2, -4"]
    enc --> pen
    restr["EncumbranceRules.restrictions +<br/>get_armor_movement_restrictions<br/>combined by combine_movement_restrictions"]
    enc --> restr
    equip --> restr
    gaits["movement.compute_gaits<br/>the canon's gaits; default sprint 18 run 12 jog 7 walk 4"]
    mmod --> gaits
    pen --> gaits
    restr --> gaits

    armor["armor_dex_penalty, armor_stops<br/>equipped armour plus every shield"]
    equip --> armor
    cdex["combat_dexterity"]
    eff --> cdex
    armor --> cdex
    tohit["combat.dex_modifier / dodge_modifier<br/>the shared STR/DEX attribute ladder"]
    cdex --> tohit
```

Two details the diagram flattens, both worth knowing before changing anything:

- `_sum_armor_field` counts armour only when the item is `equipped`, but counts
  every shield. `_sum_weapon_mod` counts **every** weapon in the inventory,
  which is why `Character.weapon_to_hit_mod` and friends are the *display* tiles
  only. `characters/attack.py::resolve` deliberately uses the selected item's
  own `to_hit_mod`/`damage_mod` instead; its module docstring calls the summed
  properties a pre-existing display bug.
- Four derived values are memoised on the instance and cleared in `save()`:
  `_CACHED_DERIVED = ("total_allocated_skill_points", "total_equipment_weight",
  "pack_weight", "carried_weight")`.

### Unplayed years, experience and skill points

An unplayed character buys its past in "runs" of years on a track. One run is
one entry in `experience_log`.

```mermaid
flowchart TD
    post(["POST characters:add_years<br/>30 per 60s"]) --> guard{"attributes recorded?"}
    guard -->|"no"| refuse1["CharacterChangeError<br/>REFUSAL_ATTRIBUTES_NOT_RECORDED"]
    guard -->|"yes"| alive{"is_alive?"}
    alive -->|"no"| refuse2["Character is deceased"]
    alive -->|"yes"| sim["skills.simulate_experience_years<br/>up to MAX_EXPERIENCE_YEARS_PER_RUN = 20"]
    sim --> peryear["per year: get_skill_for_year on the canon's track table<br/>d20 face to a skill, special result or attribute bonus"]
    peryear --> surv["survival check: the canon's dice vs the track's target<br/>its automatic death and survival totals"]
    surv --> age["age plus one; aging_stage_for_age<br/>the canon's cumulative aging penalties"]
    age --> xp["the track's xp_per_year<br/>money_multiplier for coin"]
    xp --> pts["calculate_skill_points_in_range<br/>XP bracket thresholds"]
    pts --> apply["Character.apply_experience_run<br/>writes experience_log, skills,<br/>free_skill_points, free_spell_points,<br/>aging penalties, total_xp, age"]
    apply --> resp["_build_add_years_response<br/>renders _skills_list.html and _term_entry.html<br/>server-side, plus movement"]

    spend(["POST characters:allocate_skill"]) --> budget{"free_skill_points"}
    budget -->|"player over budget"| refuse3["Only N free skill point(s) available"]
    budget -->|"Game Master over budget"| granted["surplus recorded as granted"]
    budget -->|"within budget"| store["skills JSON: name to points<br/>level derived by get_skill_level<br/>triangular cost, times the canon's multiplier"]
```

`skills` is a flat `{normalised_name: points}` map; a *level* is never stored —
`skills.get_skill_level(points, name)` derives it, and `skill_cost_multiplier`
multiplies the ladder by the canon's `skill_cost.multipliers` (Arcane's, on the
public pages). Every number in this flow (the tracks, the ladder, the costs, the
survival roll, the aging table, the modifiers) lives once, in the loaded canon's
`skill-rules.json`, read through `characters.skill_rules.skill_rules()` (issue
#70); the procedures stay in `characters/skills.py`. The default canon's file
states the public pages' numbers, which the drift tests in
`characters/tests/test_rules_consistency.py` and `test_dice_fidelity.py` hold to
the pages; `characters/tests/test_skill_rules_seated.py` seats invented rules to
prove every caller reads them, and the e2e specs read them through the Django
shell (`e2e/skill-rules.js`) rather than typing a number.

`is_played` is a separate thing from having years: it flips only through
`Character.mark_played_by(user)`, which no-ops unless the actor owns the
character, so a DM editing someone else's sheet does not mark it played.

Every mutation goes through `characters/services.py`, not through the ORM
directly. `services.changing(pk, actor, authorize=...)` yields a `Change` under a
row lock and returns a `ChangeResult`; the write helpers (`record_attributes`,
`roll_attributes`, `roll_fatigue`, `roll_literacy`, `rule_literacy`,
`add_experience_years`, `allocate_skill_points`, `add_equipment`, `rename`,
`revive`, `set_background`, `update_field`, `create_character`) are the
single API shared
by the HTTP views and the GM's executor. Rule refusals raise
`CharacterChangeError`.

### Equipment and attacks

The catalog is the loaded canon's `equipment.json`, read through
`characters.equipment_rules.equipment_catalog()` the first time a reader asks
(issue #75), and answered for the rest of the app by `characters/equipment.py`
— there is no table. The numbers encumbrance and movement read (the levels,
the armour restriction codes, the gaits and their base distances), the Missile
classes (which Archery covers and the battle seats as missile weapons) and the
bounds on the dodge the attack panel takes are
the loaded canon's `equipment-rules.json`, read through
`characters.equipment_rules.equipment_rules()`; the code reads a level or a
gait by its place, never its name. The default canon's two files state the
public pages' items and numbers, which the drift tests in
`characters/tests/test_rules_consistency.py` and `test_dice_fidelity.py` hold
to the pages; `characters/tests/test_catalog_follows_the_canon.py` and
`test_equipment_rules_follow_the_canon.py` seat an invented catalog and
invented rules to prove every caller reads them, and the e2e specs read them
through the Django shell (`e2e/equipment-rules.js`) rather than typing an item
or a number.
The six equipment endpoints (`equipment_add`, `equipment_update`,
`equipment_remove`, `equipment_bulk_remove`, `equipment_toggle_pack`, plus the
read-only `equipment_catalog`) all funnel through `_change_equipment` and answer
with `_get_equipment_response`, which recomputes the whole derived block —
weights, encumbrance, movement, armour, and the weapon list for the attack
panel — in one response.

Attack resolution is `characters/attack.py::resolve`, backed by
`characters/combat.py` (`MATRIX`, `target_number`, `resolve_attack`,
`damage_after_armour`, `fumble_result`, re-exported from `tarmar_rules`). The
endpoint is `characters:attack`, which appends `attack.log_entry(...)` to
`combat_log` (capped at `MAX_COMBAT_LOG_ENTRIES`).
`static/js/attack-panel.js` reads every number off the response and computes
nothing.

### Import and export

`character_export/export_utils.py::EXPORTABLE_FIELDS` is the round-trippable
field set, and both directions use it: `generate_character_json` emits
`{"_format", "_version", "data"}`, and `characters/import_service.py::
validate_import_payload` projects an uploaded file onto the same list, dropping
extras and re-running `Character.clean_field_value` so an import cannot grant
what the edit endpoint would refuse. `user`, `created_at`, `is_public`, the soft-
delete pair, `history`, `combat_log` and `import_notice` are deliberately
excluded.

Who imports decides what is kept (issue #744). The import view hands the
validated file to `held_to_player`, the one place the rule lives. A Game
Master's import (`can_manage_users`) is verbatim. Every player's import is a
new character, whatever file it came from, since a file the site wrote is
still someone's character as it once stood: it keeps only
`PLAYER_KEPT_FIELDS` (the exported fields `services.FIELD_RULES` lets a player
set), less `PLAYER_IMPORT_NEVER_KEPT` (skills, life and death, played, the
Mana Pool, spells and coin), and every other exportable field arrives at a
fresh character's value (`fresh_player_fields`: nothing rolled, the Origin's
granted skill, the background unrolled). Nothing is bought, since the wealth
is unrolled; each thing carried is named in `left_out`. The file is validated
as it stands first, so an impossible value is refused rather than dropped.
What was dropped is stored on `Character.import_notice`, shown on the sheet
until dismissed, and returned under `import_notice` in the import response.

### The edit right comes before the body (issue #182)

Every `<pk>` endpoint that writes a character is wrapped in
`characters/views/access.py::edit_right_first`, which answers a missing
character with the view's own 404 shape and a stranger with the usual 403 from
one read of the row, before the view parses or validates anything; the view's
own lock-and-authorize inside `services.changing` stays the authoritative
check. `characters/tests/test_edit_right_first.py` reads every such endpoint
off `characters.urls` and posts a malformed body as a stranger, so an endpoint
added without the decorator fails there. The same order holds elsewhere by
hand where the id is in the URL or has to be read first: `battle_act` judges
`decides_for` on the awaited seat before the body, `profile_update_field`
refuses a non-manager another account's profile before parsing, and `gm_save`
looks the session up before judging the name.

### Incomplete characters

Since issue #571 the six attributes and `fatigue_roll` are nullable, and
completeness is derived, never stored:

- `Character.missing_parts` returns `NEEDS_ATTRIBUTES` and/or
  `NEEDS_FATIGUE_ROLL`; `Character.is_complete` is `not missing_parts`.
- `Character.pools()` raises `ValueError` naming what is missing; `fatigue`,
  `body`, `physical`, `mental`, `weight_lbs` and `injury_thresholds` return
  `None` rather than inventing a number.
- `CharacterQuerySet.playable()` is the one filter for "may be used", and every
  consumer calls it: `battle/services.py`, `parties/models.py::
  addable_characters`, `gm/views.py`, `gm/fight.py`, `gm/roster.py`,
  `gm/turn_engine/state.py`.
- The three exports refuse with HTTP 409 via
  `character_export/views.py::_incomplete_refusal`.
- The UI marker is one partial, `characters/templates/characters/
  _incomplete_marks.html`, reused by the character list, the sheet and the GM's
  Characters pane. `Character.status` reports `"Incomplete"`.

### Auto-save

`static/js/autosave.js` is edge-triggered, not debounced — there is no
`setTimeout` in `character-edit.js`. Text and number inputs save on `blur` and
only when the value differs from the recorded original; selects and checkboxes
save on `change`; Enter commits by blurring (`api.js::bindCommitKeys`, which
skips textareas). The sheet's whole configuration arrives as one
`|json_script` block, `#character-edit-config`, built by
`CharacterEditView.get_context_data`; the attack panel has its own,
`#attack-panel-config`.

### Character models

```mermaid
erDiagram
    USER ||--o{ CHARACTER : owns
    USER {
        int id PK
        string username
        bool is_player
        bool is_dm
        bool is_role_admin
    }
    CHARACTER {
        int id PK
        int user_id FK
        string name
        int strength "nullable until rolled"
        int dexterity "nullable"
        int intelligence "nullable"
        int wisdom "nullable"
        int constitution "nullable"
        int charisma "nullable"
        int fatigue_roll "nullable, the canon's dice"
        string appearance_roll "demon die"
        string height_roll "demon die"
        string weight_roll "demon die"
        string provenance_class "nobility merchant commoner"
        string provenance_detail
        string location "City Village Rural"
        string wealth_level
        int starting_coin
        text dice_log
        json skills "name to points, max 200"
        json equipment "max 500 items"
        json experience_log "one entry per run, max 200"
        json history "field changes, max 50"
        json combat_log "max 20"
        int free_skill_points
        int free_spell_points
        int total_xp
        int age "starts at 16"
        int experience_terms
        int money_earned
        int aging_str_penalty "and dex int wis con"
        bool pack_dropped
        bool is_alive
        string death_cause
        bool is_played
        bool is_public
        bool is_deleted
        datetime deleted_at
        datetime created_at
    }
    EQUIPMENT_CATALOG {
        string name "the canon's equipment.json, not a table"
        string category "weapons armor shields gear"
        string subcategory "weapon family"
        string damage
        int str_req
        int weight
        int stops "armour"
        int dex_penalty "armour"
    }
    CHARACTER }o..o{ EQUIPMENT_CATALOG : "equipment JSON names items"
```

---

## 5. The battle engine

The arena is a hex board with a six-phase turn. The rules live in the pinned
`tarmar_engine` package; `battle/` owns persistence, permissions, seating and
the browser contract. A second rules profile, classic *Melee*, plugs into the
same seam.

### Setup

Since issues #270 and #271 setup is its own page backed by a server-side
`BattleDraft` row, in three stages (`battle/templates/battle/battle_setup.html`:
`stage-terms`, `stage-muster`, `stage-march`).

```mermaid
flowchart TD
    list(["/tarmar/battles/"]) -->|"POST setup/"| create["battle_setup_create<br/>the one unauthenticated write<br/>guests bounded by battle/limits.py"]
    create --> draft[("BattleDraft<br/>name seed rules_profile<br/>auto_start<br/>roster_json teams_json")]
    draft --> terms["I The terms<br/>battle_setup_update autosaves one field<br/>DRAFT_FIELD_CLEANERS"]
    draft --> muster["II The muster<br/>battle_setup_add / _remove<br/>fighter, beast, random_beast,<br/>character, open_seat<br/>import_party, team add/remove"]
    terms --> march["III The march"]
    muster --> march
    march -->|"POST setup-start"| startd["services.start_draft<br/>draft_create_kwargs folds roster_json"]
    startd --> cb["services.create_battle"]
    cb --> decide{"player_seats greater than 0?"}
    decide -->|"yes"| lobby["status = lobby<br/>seats claimed and readied"]
    decide -->|"no"| setup["status = setup<br/>state_json and initial_state_json written"]
    lobby -->|"battle_start, or auto_start<br/>when every seat is ready"| setup
    startd --> discard["draft.delete"]
```

Saved characters are offered only to signed-in users; a guest asking for
`kind: "character"` is refused 403 with a note. Entries that have become
unusable (a deleted or now-incomplete character) show as `stale` and block the
march until struck.

### Rules profiles

`battle/persistence.py` defines `PROFILE_CHOICES = [(TARMAR_PROFILE, "Tarmar"),
(CLASSIC_PROFILE, "Classic Melee")]` and the load/dump pair;
`battle/profiles.py` defines the seam itself — an abstract `BattleProfile` with
`TarmarProfile` and `ClassicProfile`, looked up by
`profiles.for_battle(battle)`. The profile decides the roller, the turn runner,
how a combatant is identified, how events are sequenced, what "still standing"
means, which view model is built (pointy-top vs flat-top hexes) and how a
caster's hand is read. Everything else in `battle/` is profile-neutral.

### Seats and control modes

Issue #308 replaced an arrangement with a setting, and #337 made it one
setting per figure: every combatant has exactly one designated player, a
person or the AI. `battle/control.py`:

- `AUTOMATIC = "automatic"` — the AI decides.
- `MANUAL = "manual"` — the combatant's owner decides.

`BattleCombatant.control_mode` holds one of the two;
`control.effective_mode(battle, combatant)` reads it, the one place the rule
lives. There is no battle-wide mode: `Battle.control_mode` and
`BattleDraft.control_mode` are deprecated columns no new code writes, kept
one release for the old release of a blue/green deploy (migration 0023 gave
every row that followed its battle the battle's mode, and a manual draft's
fighters and beasts to its runner). For that release `effective_mode` reads
the battle's mode behind an empty row the old release may still write; the
release that drops the columns removes that fallback and re-runs the fill. A
setup roster entry names its player under `"plays"` (`ai`, `runner`,
`owner`; `services.offered_plays` says which the maker may choose and
`default_plays` what an entry starts with), and `draft_create_kwargs`
compiles them into `create_battle`'s seats and manual lists. A player's
battle fights another player's character as a copy and never seats its
owner (#252 ruling 3): that line offers the AI, its default, or the maker,
and `create_battle` refuses a player's battle that would seat another
account. A Game Master's battle gives his player's character to its owner by
default, which seats the owner when the battle starts: Spencer's choice of
2026-12-15 (#252). The setup page draws each entry's choices as
its "Played by" menu (#338), an autosave field posted to `setup-update` as
`{"field": "plays", "index": n, "value": ...}` and held to the same
`set_draft_entry_player` as the no-script form's `setup-entry-player`; an
open place has no menu, since whoever takes it plays it. Who may
act for a figure is `battle/access.py::decides_for`, the one statement every
writing path asks (#180, Spencer's decision of 2026-11-10): a seat that
someone has actually taken (`player_id` or `guest_key` set) belongs to its
holder, and only a Game Master account overrides — the battle's maker may not
take over, rename or otherwise act for it; everything else belongs to whoever
commands the foes (`commands_foes`: the runner, or in a session fight a Game
Master). The paths: the choice on a paused turn and handing it to the AI
(`record_player_action`), the control mode (`combatant_control`), the name
(`battle_rename`). The page offers each control on exactly the figures `decides_for`
admits (`seat_summaries.can_set_control`/`can_rename`), and the awaited menu
reaches only whoever acts for the figure (`pending_payload`). Claiming a seat
sets it to `MANUAL`; releasing resets it to `AUTOMATIC`. Hiding buttons is never
the enforcement — every endpoint re-checks, and `battle_act` does so before it
reads the body (#182). A lobby seat is renamed on its row and snapshot alone,
since the lobby has no state yet (#181). Two override surfaces, deliberately
different: `decides_for` lets *any* Game Master account act for a held seat
(Spencer's 2026-11-10 decision on #180), while the seat hand-offs `take_seat`
and `return_seat` are the battle's runner's alone, and only while that account
is a Game Master (`runs_the_seats`, #853). A character nobody plays in a started
battle goes to its owner with `take_up_seat` (#316): the owner presses for it in
a player's battle, and in a Game Master's battle, where he chose who plays it,
only that runner hands it over (`take_up_refusal`, which the page's button reads
too). The seat row is locked with the battle's, so it moves once.

### A Game Master's rulings on a battle

Three rulings let a Game Master lift what players are held to, each stored on
the battle and changed only by the fight's runner while a Game Master
(`battle/services.py::runs_the_seats`): hand-to-hand by agreement
(`Battle.hth_agreement_json`, `battle/agreement.py`, #867), a figure's lifted
magic bounds (`Battle.magic_bounds_lifted_json`, `battle/magic_bounds.py`, #37)
and a working granted to a figure (`Battle.workings_granted_json`,
`battle/working_grants.py`, tarmar-studio #208). The second offers only the
bounds the loaded canon imposes (Channel, the push cap, the counter's
commitment bounds) and records who lifted each and when; the Tarmar profile
writes it onto each figure's `lifted_magic_bounds` every turn (tarmar-engine
v0.9.17), so the engine's menu offers that figure the wider amounts and a cast
or counter past a lifted bound is narrated as such. The third names one
working, an effect at a tier, that only a granted figure may craft (the
canon's `true_magic.effects[].needs_grant`), for a figure with a level in the
True skill; the profile writes it onto each figure's `granted_workings`
likewise (tarmar-engine v0.9.22), leaving off any grant the loaded canon no
longer builds, and the engine's menu offers that figure the craft. A grant
past the figure's tier cap is recorded and waits on Channel being lifted for
it: `working_grants.past_tier_cap` and `waits_on_channel` put the question to
the engine (`MagicRules.past_tier_cap`, `tier_cap`) for the figure as the
engine reads it, the battle's lifted bounds on it
(`working_grants.engine_figures`), and restate no rule of the engine's. A
grant names a figure, so a seat released in the lobby loses its grants
(`release_seat`), and the next character to claim it starts with none.

The last two keep one record, written once
(`battle/figure_rulings.py::FigureRulings`): one thing ruled for one figure,
with who and when. The steps every ruling takes are written once too
(`battle/services.py::_record_ruling`): lock the battle, hold the ruling to
the fight's Game Master, refuse a classic battle and a figure not in the
battle, write the record, clear a pause on a person's move, file one log line
and save; `set_hth_agreement`, `set_magic_bounds_lifted` and
`set_working_granted` each keep only their own refusals and record. The
battle payload carries the three records and their panels (`rulings`,
`rulings_html`), which `battle.js` repaints when a panel's `data-record`
changes. Each panel is a partial the battle page and the GM chat's Battle tab
both include, with the forms for the fight's Game Master alone, and each has
one endpoint (`battle:hth-agreement`, `battle:magic-bounds`,
`battle:working-grants`) that refuses anyone else. The three endpoints take
the same steps, written once (`battle/views.py::_game_masters_ruling`): each
hands it only how its own fields are read and which service is called. The two
panels for single figures draw a recorded entry with one partial
(`battle/_recorded_ruling.html`): the line, when it was ruled, and the form
that undoes it, whose button a screen reader hears by the entry's own line
(`common.undo_named`), so two buttons with the same word are told apart. The
grant form names a working by its effect and its tier, and the key is the
engine's for them (`working_grants.working_asked_for`); a withdrawal names the
key the record holds, and the form offers only the figures the service would
not refuse (`working_grants.crafts_workings`). The rulings' words (headings,
buttons, log lines, refusals) are configuration: `config/battle-rulings.toml`,
read and checked at startup by `battle/wording.py::load_rulings_wording` into
`settings.BATTLE_RULINGS_WORDING` (`BATTLE_RULINGS_WORDING_FILE` names another
file).

The rest of the battle app's refusals -- the setup, muster, lobby, seat and
choice services, the views' answers to who may act and to malformed requests,
the control modes, and the notes a guest reads beside a control -- are
configuration the same way: `config/battle-refusals.toml`, one table per
module, read by `battle/refusal_words.py` into `settings.BATTLE_REFUSAL_WORDS`
(issues #97, #86). The Games Master app's refusals (its views, hand edits,
fights, Luck, withdrawals, the plan policy and the executor), with the
notes a player's transcript download prints in place of what it withholds
(issue #225), are `config/gm-refusals.toml`, read by `gm/refusal_words.py`
into `settings.GM_REFUSAL_WORDS`. The characters app's field-table reasons for the
values only a Game Master sets, and the phrase that marks a Game Master's call
on a history line, a check's line and the skill check's options, are
`config/characters-refusals.toml`, read by `characters/refusal_words.py` into
`settings.CHARACTERS_REFUSAL_WORDS` (issue #85); every sentence of the sheet's
help (`characters/help_text.py`, which writes none of its own) is that file's
`[help_text]` table, the canon's numbers and the role names filled in (issue
#230); the sheet's script gets the check's call note in the skill check's
answer. The words of choosing a school, learning a spell, granting mana and
casting off the board are its `[magic]` table, and the refusals and marks every
roll off the board shares (a dead or unconscious character, an unrecorded
attribute, a stated total the dice cannot make, the dice a Game Master stated,
the attribute he named, the modifier he set) its `[skill_checks]` table
(tarmar-studio #194); `characters/tests/test_magic_words.py` fails when
`characters/magic.py` writes a word of its own. The one sentence every app's
JSON endpoints answer a server failure in is `config/common-refusals.toml`,
read by `common/refusal_words.py` into `settings.COMMON_REFUSAL_WORDS`: the
endpoints of `battle`, `characters`, `gm` (its views, records and Luck),
`parties` and `accounts` share `common/decorators.py::internal_errors_logged`, which answers
a script caller in it and logs the error with its traceback (issues #113,
#139). The same file holds the refusals every app gives alike: a free-text
field past its length (`characters.constants.too_long`), a seed that is not a
number, a character named by anything but its number (issue #136), and a
request body that cannot be parsed (malformed, not UTF-8, nested too deeply) or
is not a JSON object, which `common/helpers.py::_parse_json_body` answers with
400 (`[requests] invalid_json`, issue #212). The
characters file also holds the purse's lines and refusals, the point-buy note
and the unnamed character's name; the parties app's refusals are
`config/parties-refusals.toml` (`parties/refusal_words.py`,
`settings.PARTIES_REFUSAL_WORDS`); and the battle log's own lines, the roster's
notes and who decides for a figure are the `[services]` and `[control]` tables
of `config/battle-rulings.toml` (issue #136). All these files go through one
loader,
`common/wording.py::load_wording`, which refuses a missing or unknown key, a
blank value or a `{name}` a sentence may not use at startup. Tests run under
`common.wording.fixed_wording`, never the shipped sentences.

The two roles' names are declared once, in `config/role-names.toml` (issue
#198): the person running the table (Game Master, informally DM) and the AI,
whose names are the same with the file's `AI-` prefix. Formal names go in
headings and explanations, informal ones in compact labels.
`common/role_names.py` reads the file without Django (the CLI's import chain
reaches sentences that name a role) into `settings.ROLE_NAMES`; templates name
a role with the builtin `{% role_name "ai" "formal" %}` tag, scripts with
api.js's `roleName('ai', 'formal')` from base.html's `role-names` block, and
Python sentences with the constants in `common/roles.py`. The wording files and
the reference pages under `reference/content/` may spell the names, but only
ones the file declares. The one exception is listed in the test: a canon
table row's `former_labels`, the labels it carried before a rename (the location table's
"Consult GM", now "Consult DM", issue #234), which only old records and
exported files hold: a migration moved the stored ones, and an import reads
a former label as the row's label now.
`common/tests/test_role_names.py` fails when a template, a script or a sentence
built in Python spells one; model prompts keep their own words, and are
listed there by name.

### True Magic on the battle board

A figure with a level in the True skill may True cast a catalog spell and
craft a working over several turns (tarmar-engine v0.9.22, tarmar-studio
#208). The engine's menu offers both, and a seated player records only what it
offered: `true_cast` is one of the things that set an option apart
(`battle/services.py::option_variant`), and a craft is the engine's craft
option with the working's key, its push, its borrowing and the figure it names.
The cast stage's payload (`caster_magic`, `pending.magic`) restates none of the
engine's filters for them: the casts marked `true_cast` and `craft.workings`
are rows read off the pending menu's own options, `craft.standing` is the craft that stands, and
`craft.granted` the workings a Game Master granted this figure, with whether
each waits on Channel. Every number they print is the engine's count
(`battle/workings.py`).

`static/js/battle.js` pairs those rows with the menu's options and keeps the
three kinds of casting apart (`splitCastCandidates`): a True cast has a row of
its own beside the same spell's recipe cast and is sent with `true_cast`; the
workings to begin sit in the stage's craft control, a card per tier under each
effect, with the figure, the push and the borrowing the menu gives the tier
picked; and a craft that stands is one option of the menu, naming first the
figure its latest craft action named, or a line saying why where the menu
withholds it. An option is known for a craft by its key being one of the
payload's workings, so the page spells no letter of the engine's. The roster
card carries the standing craft's line (`battle/viewmodel.py::_tarmar_craft`).
True Magic's events are reworded from `[true_magic_log]` when the turn is
stored (`battle/true_magic_narration.py`), so the board log, the battle JSON
and the GM battle report print one line.

### A battle's life

```mermaid
stateDiagram-v2
    [*] --> lobby : create_battle with player_seats
    [*] --> setup : create_battle without seats
    lobby --> setup : start_battle, or auto_start<br/>when every seat is claimed and ready
    setup --> paused : advance_turn, two or more teams left
    paused --> paused : advance_turn
    setup --> awaiting : PlayerInputNeeded
    paused --> awaiting : PlayerInputNeeded
    awaiting --> paused : record_player_action replays the turn
    awaiting --> paused : control change hands the seat to the AI
    awaiting --> finished : the replayed turn ends it
    paused --> finished : one team left, victory event at phase 6
    setup --> finished : one team left
    paused --> stalemate : 50 turns without progress
    finished --> setup : restart_battle from initial_state_json
    stalemate --> setup : restart_battle
    finished --> [*]
    stalemate --> [*]

    note right of awaiting
        pending_input_json holds
        combatant_id, turn, candidates
    end note
    note right of lobby
        advance_turn raises
        "still in its lobby"
    end note
```

Soft delete is orthogonal: `battle_delete` / `battle_restore` toggle
`is_deleted` without touching the status, and the event log survives.

### One turn, one attack

```mermaid
sequenceDiagram
    actor P as Seat holder
    participant JS as battle.js
    participant V as battle/views.py
    participant S as battle/services.py
    participant PR as BattleProfile
    participant E as tarmar_engine run_turn
    participant DB as Postgres

    JS->>V: POST battle:act {combatant_id, turn,<br/>letter, target_id, spell_key}
    V->>S: record_player_action
    S->>S: refuse a combatant_id/turn that is not<br/>the pending pause, then decides_for, then match<br/>the choice against pending candidates
    S->>DB: turn_inputs_json[combatant_pk] = choice<br/>("pk:push" for a push)
    S->>S: advance_turn(battle_id)
    S->>DB: select_for_update inside transaction.atomic
    S->>PR: roller() seeded with seed + turn_number
    S->>PR: load(state_json)
    S->>E: run_turn(state, roller, decide, choose_retreat)
    E->>E: phase 1 initiative, 1d6 + adjusted DEX
    E->>E: phase 2 renew spells
    E->>E: phase 3 initial movement, policy picks the option
    E->>E: phase 4 final movement, kite step
    E->>E: phase 5 actions
    E->>E: attack_numbers, then roll unlogged:<br/>1d20 attack, 1d20 confirm, 1d6 fumble
    E->>E: combat.resolve_attack from tarmar_rules
    E-->>S: emit_roll each die with its verdict
    E-->>S: action event, then apply_damage<br/>fatigue first, body when it reaches
    E->>E: phase 6 forced retreat and survival saves
    E-->>S: event dicts numbered off state.next_sequence
    alt a manual combatant had no recorded action or push
        S-->>V: PlayerInputNeeded, roll back,<br/>status awaiting, store candidates
    else turn completed
        S->>DB: bulk_create BattleEvent rows
        S->>DB: state_json, turn_number, clear inputs
        S->>S: victory, stalemate at 50, or paused
    end
    V->>V: battle_payload: view, events,<br/>turns_html rendered server-side, seats,<br/>pending, advance
    V-->>JS: JSON
    JS->>JS: applyBattleResponse, insertTurns
    loop every 2000 ms while not terminal
        JS->>V: GET battle:state?after=lastSequence
        V-->>JS: the same payload shape
    end
```

The arena polls; it does not stream. `POLL_INTERVAL_MS = 2000` in
`static/js/battle.js`, and `TERMINAL_STATUSES = ['finished','stalemate']` stops
it. SSE in this repo belongs to the GM chat alone. New log markup is rendered
server-side by `views.rendered_turns` into `battle/_turn_group.html` and
put in place by `insertTurns` — the browser does not build event HTML. The log
reads newest first, on the battle page and in the Game Master page's Battle tab
alike: `views.event_turns` and `log_lines.phases_newest_first` order it, a turn
that gains a line is sent whole, and `holdReadersPlace` keeps a reader partway
down where they were. Only that display is reversed; the stored events, the
battle report, transcripts and exports run oldest first.

A human's choice does not bypass the AI: `services._human_decider` lets the
policy build the menu and then replaces the chosen option, rewriting the
rationale as "chosen by <owner>". A choice that is no longer on the menu pauses
again as `stale`.

A turn can stop for the same figure twice. One that hurt an enemy and came
through unhurt may push it back as the turn ends, and `services._human_retreat`
asks its player the same way: push and follow, push and stand still, or let the
enemy be (`battle/push_menu.py`, tarmar-studio #385). The answer is stored under
a key of its own, so the resumed turn replays the action and then the push. The
pause carries `panel_words`, which take the place of the turn panel's own.

### Spectating

There is no spectator view, URL or template. `BattleDetailView` sets
`context["is_spectator"]` when the viewer cannot control and holds no seat, and
the page renders the same arena, roster and full event log — a finished battle
replays for free because every line is a `BattleEvent` row. What a spectator
does not get: `pending_payload` returns `candidates: []` and no caster hand,
`advance_control` returns `None`, and `detail_visible_ids` withholds attribute
panels for combatants they do not own. Reading a battle is open to every
signed-in user; an anonymous viewer is redirected to login rather than 404 when
the battle holds a non-public character.

---

## 6. The Games Master

The GM is the largest subsystem. Its governing idea, stated in
`gm/engine.py::SECTION_RECORDS` and enforced by the engine: **the model narrates
and the code owns every number**. A turn is three steps — plan, run, narrate —
and only the middle one may change a record.

### One turn

```mermaid
sequenceDiagram
    actor P as Player or Game Master
    participant C as chat.js
    participant V as gm/views.py gm_stream
    participant R as TurnRecorder
    participant EN as TurnEngine
    participant M as Ollama
    participant X as RecordsExecutor
    participant CS as characters/services.py
    participant DB as Postgres

    C->>V: POST /tarmar/gm/stream/ {message, session_id}
    V->>V: get_system_message: system_prompt_for(is_dm(user), mode)
    V->>R: claim_turn - 409 if a turn is already running
    R->>DB: GMTurnRecord outcome=running, GMPromptSnapshot by hash
    V->>V: in the stream - fold_needed, write_fold (bounded by the budget), save_fold under the row lock
    V->>V: ground_turn_in_canon - retrieval.canon_entry_for_turn
    V->>V: ground_turn_in_battle - battle_report.pending_battle_entries
    V->>EN: TurnEngine.run(TurnRequest)

    EN->>X: roster / rulings / campaign / refused
    X->>DB: SessionCharacter, TableRuling, CampaignState,<br/>SupplyItem, SceneEntity, StoryThread
    EN->>EN: state.state_block(...)
    EN-->>C: status [turn_status] reading

    EN->>M: plan call - prefix + messages.plan_message
    M-->>EN: first token
    EN-->>C: status [turn_status] deciding
    M-->>EN: JSON, not streamed to the browser
    EN->>EN: plan.read_plan against roster_ids, policy, settled
    alt unreadable
        EN-->>C: plan_rejected
        EN-->>C: status [turn_status] reading
        EN->>M: replan with the errors
        M-->>EN: first token, then status deciding, then JSON
    end
    EN-->>C: status per action label

    loop each planned action
        EN->>X: run(action, record)
        alt refused by policy or by the rules
            X-->>EN: "Not done: X, because Y." chip
        else
            X->>CS: record_attributes / play_years /<br/>spend_skill_points / add_equipment / ...
            CS->>DB: inside transaction.atomic
            X-->>EN: result frame, rolls, note
        end
        EN-->>C: {"procedure": frame} or {"gm_roll": frame}
    end

    EN-->>C: status [turn_status] writing
    EN->>M: narrate call - state block + server results
    loop tokens
        M-->>EN: token
        EN->>EN: PlanLeakFilter withholds a leaked plan
        EN-->>C: {"token": "..."}
    end
    EN->>EN: narration.with_record_figure - issue 622
    EN->>EN: narration.with_open_choices - issue 342, play mode
    EN->>V: commit(Narration(text, cut)) - _persist_turns
    V->>DB: history_json, GMTurnRecord outcome=ok, GMEvent rows
    EN-->>C: {"done": true, full_response, session_id, notices}
```

Each call sends its own reply cap as `options.num_predict`: the plan and replan
`GM_PLAN_NUM_PREDICT`, the narration `GM_NARRATE_NUM_PREDICT`
(`GMModelConfig.plan_options` / `narrate_options`, tarmar-studio #251).
`ollama_client.stream_chat` hands the reply's `done_reason` to an `on_done`
callback, and every `model_response` event records it. A narration that stops
at its cap is kept: the `narration` event and the turn's `notices` say so, and
the view files the `[views] narration_cut` sentence after the reply as a
`session_notice` entry, which the page draws on every load and the model never
reads.

The plan and replan are also held to `gm/turn_engine/plan.py::PLAN_SCHEMA`,
sent as Ollama's `format` on the same streamed call, so the first-token status
and the cap work as before (tarmar-studio #251). The schema holds the shape
`read_plan` reads first, built from its own names: an object with an `actions`
list whose entries each name one of `ACTION_NAMES`. Each action's own fields
stay open and `read_plan` still checks them. The key names and the outline the
prompts show (`PLAN_OUTLINE`, `EMPTY_PLAN`) live in
`gm/turn_engine/plan_shape.py`, which imports nothing, so `gm/engine.py` can
spell the plan from them without importing the reader. The call goes through
`ollama_client.stream_chat_structured`, which shares `_constrained` with
`chat_structured`: a runner that answers 501 to `format` is asked again without
it before any token (the plan with the same messages, which already describe
the plan), and the refusal is remembered per Ollama URL and model, so calls
send one request. The memory lasts `GM_FORMAT_REFUSAL_SECONDS` (default an
hour), after which `format` is asked again: Ollama runs on another host than
the app, so an upgrade there restarts nothing here. Each refusal is logged at
WARNING. A resent request takes `HangUp.renewed()`, which the turn's own
hang-up still reaches. The `model_request` event of a held call says
`"constrained": true`.

An error Ollama reports after a stream has begun, as an `{"error": ...}` line
behind its 200, raises `ollama_client.StreamReportedError` from `stream_chat`
rather than ending the reply short. The turn fails as any model error does
(the player reads the fixed server-error sentence; the log and the engine's
`failed` event keep Ollama's words); a recap that fails keeps the history whole
or carries the fold recap, as before; the CLI prints the error.

Checkable anchors: the view is `gm/views.py::gm_stream` then `_plan_turn`; the
state machine is `gm/turn_engine/engine.py::TurnEngine` with
`TurnState = GROUNDING, PLANNING, EXECUTING, NARRATING, COMMITTING, DONE,
FAILED`; the model port is `gm/turn_engine/model.py::OllamaModel`.

### Actions, not markers

The older `[[procedure: ...]]` marker loop is gone — deleted in commit
`8acb461` ("Delete the marker turn loop now that the plan engine runs every
turn", issue #590). The model now answers the planning call with JSON, read by
`gm/turn_engine/plan.py::read_plan` and executed by
`gm/turn_engine/executor.py::RecordsExecutor.run`. The word "procedure" survives
as the name of the chip frame a record-changing action produces
(`ActionResult.procedure`, `GMTurnRecord.procedures`, the SSE key `procedure`).

The 24 action names live once, in `gm/turn_engine/policy.py::ACTION_NAMES`, and
are declared to the model by `gm/engine.py::section_plan_schema`:

| Group | Actions |
| --- | --- |
| Character records | `record_attributes`, `roll_attributes`, `roll_fatigue`, `roll_literacy`, `rule_literacy`, `play_years`, `spend_skill_points`, `add_equipment`, `rename_character`, `set_background`, `revive_character`, `remove_character` |
| Campaign records | `move_party`, `advance_time`, `adjust_supplies`, `record_npc`, `record_object`, `open_thread`, `resolve_thread` |
| Table rulings | `record_house_rule`, `retire_house_rule` |
| Other | `roll`, `rules_lookup`, `ask_gm` |

`GAME_MASTER_ONLY_ACTIONS` is `{revive_character, remove_character,
rule_literacy}` plus the two house-rule actions. Refusals come in three layers, which is worth keeping
straight when debugging:

1. **Schema errors** — not a refusal. `read_plan` returns errors, the engine
   emits `PLAN_REJECTED`, sends `replan_message(errors)` and re-reads once,
   with `second_reading=True` (#222). On that reading an error belonging to
   one action costs only that action: one the schema let through (a held
   name, a player's check override, an unknown thread, a settled refusal) is
   left to the refusal the server gives it, one the schema did not is
   refused (by the policy's reason when its kind alone has one, else
   `REASON_ACTION_UNREADABLE`, never listed to later turns), and an entry naming no action is
   dropped; each is noted in the `plan` event's `set_aside`. An error in the
   reply as a whole (not JSON, no `actions` list, too many actions) sets
   `plan_unreadable`. Closing a thread that is already closed is dropped on
   either reading, with only a `set_aside` note. A planning reply whose call
   stopped at its `GM_PLAN_NUM_PREDICT` cap (Ollama's `done_reason:
   "length"`) is no plan however much of it parses: it reads as the one
   error `PLAN_CUT_OFF` and takes the same re-ask, and its `PLAN_REJECTED`
   event carries `"cut": true` (tarmar-studio #251).
2. **Policy refusals** — `TurnPolicy.refusal_reason` names the reason, a
   `REASON_*` key of the `[policy]` table in `config/gm-refusals.toml`
   (`game_master_only`, `house_rule`, `player_stated_scores`,
   `aide_unasked_roll` and the rest), and `refusal_for` gives its configured
   words. The action is marked refused but left in order; the executor raises
   `_Refused` and produces `"Not done: X, because Y."`, recording the key in
   the action's frame as `refusal_reason`. A `character_id` outside the roster
   is refused too, with no policy reason.
3. **Settled refusals** (issues #614, #97) — `state.settled_refusals` scans the
   last `REFUSAL_LOOKBACK = 80` action events and holds those whose frame's
   `refusal_reason` is in `policy.SETTLED_REASONS`, by key, never by the
   sentence, so two reasons given one sentence stay apart and an edited
   sentence keeps its stored refusals settled; asking again becomes a *schema error*
   via `policy.already_refused_error`, which forces a replan instead of a second
   identical refusal.

Rules refusals raised at run time (`CharacterChangeError`, `ValidationError`,
`Character.DoesNotExist`) are caught in `RecordsExecutor.run` and given the same
shape.

### The state block

Built fresh from the rows every turn by
`gm/turn_engine/state.py::state_block(policy, lines, rulings, campaign,
refused)` and placed at the head of the last message of *both* model calls. It
is never saved into history. Sections, each omitted when empty:

1. `policy.speaker_line` — whether this message is from the Game Master.
2. `Session characters:` — one `RosterLine` per character, carrying
   `key_figures`: the six attributes or "not recorded", Fatigue and Body or what
   they still wait for, age, years of experience, XP and level, free skill
   points, alive or dead, and `missing_parts`.
3. `Rulings at this table:` — active `TableRuling` lines.
4. `Where the party is:` — `CampaignState.lines`.
5. `Carried between them:` — `SupplyItem` lines.
6. `People met:` and `Things in play:` — `SceneEntity` lines by kind.
7. `Still open:` — unresolved `StoryThread` lines.
8. `Already refused in this session, do not plan again:` — up to
   `MAX_REFUSALS_LISTED = 5`.

Character sheets and the old ledger block are **no longer sent to the model at
all**: `gm/turn_engine/history.py::NOT_FOR_THE_MODEL` filters out `sheet`,
`ledger`, `roll`, `procedure` and `interrupted` entries. Those figures reach the
model only through the roster lines.

### Campaign state (issue #579)

`CampaignState` is one-to-one with the session (place, `place_key`, day, time of
day); `SupplyItem`, `SceneEntity` and `StoryThread` hang off it. Only
`RecordsExecutor` writes them — `_campaign_state`, `_supplies`, `_scene_entity`,
`_resolve_thread` — each inside `transaction.atomic()` with `select_for_update()`
for updates. Three readers: `state.CampaignBlock.of(session)` for the prompt,
`gm/views.py::_campaign_panel_context` for the Campaign tab, and
`_party_map_payload` → `gm/maps.py::party_place` for the map, which beats
guessing a place out of the narration.

### How the prompt is assembled

```mermaid
graph TD
    subgraph prefix["TurnRequest.prefix - byte-identical on both calls"]
        sys["1. System prompt<br/>gm/engine.py system_prompt_for(is_dm, mode)"]
        recap["2. Session recap, when folded<br/>summary.summary_message"]
        hist["3. The conversation<br/>history.model_history then services.messages_for_model"]
        canon["canon excerpts - hidden kind canon<br/>retrieval.canon_entry_for_turn"]
        battlelog["battle log - hidden kind battle<br/>battle_report.pending_battle_entries"]
        modenote["mode switch note - hidden kind mode"]
        hist --> canon
        hist --> battlelog
        hist --> modenote
    end

    subgraph sections["The 13 system-prompt sections, in order"]
        s1["ROLE, PHILOSOPHY, NOT_DND, CORE"]
        s2["CHARACTER_CREATION"]
        s3["RECORDS - you do not do arithmetic"]
        s4["COMBAT - matrix, crit and fumble<br/>rendered from characters/combat.py;<br/>shields and encumbrance from the canon"]
        s5["MAGIC, EQUIPMENT, WORLD, GUIDELINES"]
        s6["OUTCOMES - dice come to you as results"]
        s7["PLAN_SCHEMA - last, so it stays in the prefix cache"]
        addenda["plus section_dm_authority() and/or section_dm_aide()<br/>four cached strings, 2 by 2 selector"]
    end
    sys --> sections

    subgraph last["The one changing last message"]
        sb["state_block"]
        planm["plan call: PLANNING_GUIDANCE, planning_rules(),<br/>PLAN_ONLY, Latest message"]
        narrm["narrate call: Server results, Latest message,<br/>NARRATE plus policy.manner"]
        sb --> planm
        sb --> narrm
    end

    prefix --> last
    last --> ollama["ollama_client.stream_chat<br/>think false, GM_MODEL, GM_NUM_CTX"]
```

The prompt is one of four cached builders, each assembled the first time a
turn asks and the same string for the life of the process, never per request:
`system_prompt()`, `aide_system_prompt()`, `dm_play_system_prompt()`,
`dm_system_prompt()`, selected by
`system_prompts_by_authority_and_mode()[(is_game_master, mode)]`. They are
built on first use rather than at import because six of the sections and
the authority addendum state numbers from the loaded canon's rules files
(issues #68, #70, #48), which no module may read while it imports. The schema
section is last on purpose so the growing prefix stays cacheable on the Ollama
side.

Each sentence that states a number a canon rules file holds is built from the
rules object that holds it, by a cached builder registered with
`derived_from_rules` (issue #68):

| Section builder | Built from |
|---|---|
| `section_core()` | `skill_rules()`: the attribute and skill checks' dice and naturals, the modifier table. `character_rules()`: the attribute dice and point buy, the height and weight bands, the Fatigue sum (`FatigueRollRules.formula`, the one rendering the sheet uses too). `magic_rules()`: both Anchor rolls during a Runaway, from `runaway` (issue #150), and whether a Runaway can keep a healed figure unconscious (issue #372) |
| `section_character_creation()` | `character_rules()`: the attribute, Fatigue and literacy dice, the point buy, the provenance bands, the starting age. `skill_rules()`: each track's label and XP a year, whether weapon skills lead most tracks, the experience ladder |
| `section_combat()` | `skill_rules()`: the skill and attribute checks' dice. `equipment_catalog()`: each shield's Target Number bonus. `equipment_rules()`: every encumbrance level, its band of STR, its penalty and the gaits it forbids or caps |
| `section_magic()` | The loaded canon's `gm-prompt/magic.md`, with six subsections built from `magic_rules()` (`GENERATED_MAGIC_SUBSECTIONS`; issues #48, #127): Special Casting Results from `casting_success_tiers` (each tier's naturals, effect bonus and refund) and `casting_failure` (the floor, the totals that spend the mana, the Runaway total); Push (Boosting) from `push` (the bonus each pushed mana adds and which spells may take one, issue #150; the Control Roll's dice, attribute and penalty, what counts as invested, the failure bands, the totals always a Runaway); Channel from `channel` (each kind of magic's derivation, with a source skill's cost multiple from `skill_rules()`); Borrowing from `borrowing` (the debt cap, the Debt Roll's dice, attributes and penalty, each failure band with the pool and cost per Debt it takes, its automatic failures and the band they land in, whether refunds pay the Debt first; issue #190); Runaway from `runaway` (the drain, the growth per turn, the overflow pool and death line, both anchor rolls, the helper's cost and whether a failure catches the helper); Counterspell from `counterspell` (the commitment bounds, the opposed dice and attribute, the mana per bonus, the tie). A null block gets its own sentence. The file leaves each heading empty; a body under one is refused (`MagicSectionError`) |
| `section_equipment()` | `equipment_catalog()`: every weapon (damage, STR, class, length, whether it takes both hands, notes), armour (stops, DEX, tier) and shield; `equipment_rules()`: the gaits each armour's restriction code forbids |
| `section_plan_schema()` | `skill_rules()`: the tracks it lists and the first one, named in two examples, and the attribute check's dice. `character_rules()`: the attribute, Fatigue and literacy dice |
| `section_dm_authority()` | `character_rules()`: the attribute dice and the point buy's total and top |

The plan call's rules line (`gm.turn_engine.messages.planning_rules()`, cached
and registered the same way) states the canon's attribute and Fatigue dice.
One sentence states canon content by hand: `TRACK_YIELDS_SENTENCE`, what the
Magic, Underworld, Craft and Laborer tracks yield. No rules file says what a
track is known for, and the behaviour check's scenarios assume these tracks;
it is to be revisited if a canon changes its tracks. Left as code, among them
(`gm/engine.py`'s module docstring lists them all): the engine's own numbers for
stages 6 and 7 (initiative, crits and fumbles, the matrix, the survival save,
the injury bands, the casting dice, the megahex, hand-to-hand's 4d6, the
defender dodge), Movement Speeds' base distances (the canon holds them, but not
each gait's prose), and the plan format's illustrative values.

### Canon retrieval (rules lookup, issues #605 and #333)

Three distinct things share the name "rules":

- **`gm/rules_lookup.py`** answers a *rules number* from code, not from memory:
  `RULES = {"survival": ..., "survival_targets": ..., "combat": ...}`, every
  sentence built from the loaded canon's rules files (`characters/skill_rules.py`,
  `characters/rules.py`) and `characters/combat.py::MATRIX`. The `rules_lookup` action calls `look_up`;
  an unknown subject raises `UnknownRule` listing what exists and reminding the
  model that a character's figure is a record, not a rule.
- **`gm/retrieval.py`** is the semantic index over `reference/content/`.
  `manage.py build_gm_index` chunks the markdown (300 to 600 tokens), embeds it
  with `nomic-embed-text` and writes `var/gm-index.json` via a `.partial` file
  and an atomic replace. At turn time `canon_entry_for_turn` embeds the query,
  retrieves top-k within a token budget, skips chunks already shown, and files
  the result as a hidden `kind: "canon"` history entry with a `user` role — so
  it persists and the prompt prefix keeps its cache across turns. A missing
  index or a failed embedding logs and returns nothing; the turn continues.
  The query's embedding waits no longer than `GM_EMBED_BUDGET_SECONDS`, nor
  than the turn's budget has left, since it runs before the turn's first
  frame. The bound is the whole call's: it goes through the Ollama client's
  `post_within`, which hangs the connection up at the deadline wherever the
  call is, where httpx's timeouts would bound each phase on its own. Past it,
  or with no time left to give it, the turn answers without excerpts, and a
  `retrieval` turn event records the outcome, the seconds taken and the bound
  (issue #315).
  The index covers the whole tree, DM-only pages included. A page any chunk
  of which names a term from the canon's forbidden-terms list
  (`reference/leak_rules.py`, the list the guides are leak-checked against)
  is secret, worked out once per index load; retrieval for a player's session
  leaves out every chunk of a secret page before ranking, so only a Game
  Master's session is grounded in the deep secrets (#223). Every other page,
  DM-only ones included, stays open to a player's Games Master.
- **`gm/rules_pages.py`** is what the `/rules` command sends: pages of the
  public rules tree (`settings.RULES_DIR`), never the canon or the index. The
  tree is sent whole when it fits; otherwise the pages that bear most on the
  question, ranked by Okapi BM25 over their words with no model call, as many
  as fit `rules_room(num_ctx)`, the room the fold always leaves less the
  narrate call's own words. That room depends on the window alone, so a
  question gets the same pages on a session's first turn and its hundredth,
  and the message names every page it leaves out (tarmar-studio #374). The
  offline CLI folds nothing and keeps each `/rules` message in its history, so
  its pages fit `unfolded_rules_room(num_ctx, history)`: what the window still
  leaves beside the session, never more than `rules_room`.

### The session fold

`gm/summary.py` keeps a long session inside the context window.
`should_fold(history, num_ctx)` is true when a fold point exists and the history
exceeds `FOLD_AT_FRACTION = 0.6` of the usable budget
(`num_ctx - REPLY_RESERVE_TOKENS`). `fold_point` keeps the last
`KEEP_RECENT_ENTRIES = 24` entries verbatim and asks the model for a short
recap of the story in plain prose, no figures (`SUMMARY_REQUEST` sets the
length). The call sends `think: false` and caps the reply at
`GM_RECAP_NUM_PREDICT` tokens (`GMModelConfig.recap_options`, tarmar-studio
#324). A recap that stops at the cap is kept, logged as a warning, and the
turn's `fold` event records `"cut": true`. The result lands in
`GMSession.summary` with `summary_covers` counting the entries it replaces, and
`folded_history` splices it in as a marked (`RECAP_KIND`) user message where the
folded entries were. It is deliberately not a system message: a stored history
holds none, so the recap would lead the list and `gm_stream`'s guard would read
it as the GM's prompt already being in place (issue #631).

### Turn records and the resume path (issues #389 and #515)

Every turn leaves a `GMTurnRecord` beside the history, including turns that
failed, ran out of budget, were refused or whose page went away — none of which
write history. The system prompt is stored once per distinct text in
`GMPromptSnapshot`, keyed by hash. Within a turn, each engine event becomes an
append-only `GMEvent` row (`save()` raises `ValueError("GM events are
append-only")` on update).

```mermaid
stateDiagram-v2
    [*] --> running : claim_turn under a row lock
    running --> ok : commit, history persisted
    running --> too_slow : GM_STREAM_BUDGET_SECONDS exceeded
    running --> error : model or server failure
    running --> rejected : already answered
    running --> running : browser disconnects
    note right of running
        _RunToCompletion.close drains
        the generator instead of closing it,
        so the turn finishes server-side
    end note
    ok --> [*]
    too_slow --> [*]
    error --> [*]
    rejected --> [*]
```

The client half: a lost view calls `awaitRunningTurn(turnId)` in `chat.js`,
polling `gm:turn` (`turns/<int:turn_id>/`) for `running | finished | failed`.
`expire_stale_running_turns()` clears anything running longer than
`GM_RECAP_BUDGET_SECONDS + GM_STREAM_BUDGET_SECONDS + RUNNING_TURN_GRACE_SECONDS`
(the grace is 180 s; the recap budget counts because a continued session's
first turn spends it before its own, issue #936). A genuine retry
(`data["retry"]` plus `resumes_interrupted_turn`) sets `TurnRequest.plan =
False` and feeds the already-filed results back as `known_results`, so the turn
is **narrated, not re-run** — nothing is applied twice.

### Caps on running turns (issue #174)

A turn holds its request thread for as long as it runs — up to
`GM_STREAM_BUDGET_SECONDS`, and on after its page leaves, by #515's design —
and a message sent with no `session_id` starts a fresh turn every time, so one
account could hold every thread gunicorn has (3 workers × 4 threads in
`tarmar.service.template`). `gm.turn_record.claim_turn` therefore refuses, in
this order: a session whose turn is still running (409, `running_turn` named,
#515); an account with `GM_MAX_RUNNING_TURNS_PER_PLAYER` (or, for a Game
Master, `GM_MAX_RUNNING_TURNS_PER_GAME_MASTER`) turns running across all its
sessions (429); and a site with `GM_MAX_RUNNING_TURNS_SITE_WIDE` running (429),
which is what keeps threads free for other pages when the accounts are many,
since registration is open. The counts are the `GMTurnRecord` rows with
`outcome=running` started within the recap and stream budgets plus the grace —
the same bound `turns_ahead_of` uses — so a slot a dead worker left is held no
longer than a turn can run. The per-account count is serialised by the `FOR
UPDATE` on the user's row; the site-wide one by a PostgreSQL transaction
advisory lock (`TURN_CLAIM_LOCK_KEY`), skipped on SQLite. The refusals' words
are `[views]` in `config/gm-refusals.toml`; `chat.js` shows them as it shows
any refused send, a notice that stays with the message back in the box. The
fight command claims through the same function and is capped the same way. A
disconnected turn still runs to its end (#515) and keeps its slot until it
finishes or its budget ends it; that is the bound on it.

`character_export.views.export_pdf`, the one export that renders on the
request thread, is limited to `CHARACTER_EXPORT_PDF_MAX_PER_MINUTE` an account
through `common.decorators.rate_limit`.

### Player-written text in a Game Master's prompt (issue #177)

A Game Master's session lists every attached character in its state block, and
some of that text a player wrote: the name, the items, the skills. The model
can be talked into an action by what it reads there. The hard containment is
the executor's (`RecordsExecutor._require_addressed`): every action on a
character the session owner does not own (`CHARACTER_ACTIONS`: XP, coin, a
death, stated scores, but equally a gift of equipment, a reroll, a rename or a
year of experience) runs only when the owner's own typed message names that
character (its name or its session label, as a whole word) or the party in a
collective word, *and* says what the action does in one of that action's
subject words; the words are configuration, `config/gm-address-words.toml`
(`GM_ADDRESS_WORDS_FILE`). A message that is only an affirmative ("yes", "do
it") answers the Games Master's own proposal, so the names and subjects are
read from the last visible reply instead (`TurnPolicy.proposal`); with no
proposal, an affirmative asks for nothing. The refusal is `[policy]
unaddressed_player_character` and, since it depends on the message, is never
settled. The owner's own characters are not held, and a player's session is
unchanged. The softer containment is the prompt's: `RosterLine.line` keeps
each record's text on its own line (`record_text` collapses newlines, so no
record can forge a heading or the speaker line), and the block ends its roster
with `RECORDS_ARE_DATA_NOTE`. Model-written markdown — a reply in `chat.js`, a
review's findings through `reference.rendering.render_model_markdown` — emits no
image and links only to this site, whatever the page's policy.

### Streaming

`gm:stream` answers a `StreamingHttpResponse` of `text/event-stream` with
`X-Accel-Buffering: no` and an `X-GM-Turn` header naming the turn. There are no
SSE `event:` names — every frame is an unnamed `data:` line and `chat.js`
dispatches on the JSON keys: `token`, `status` (with `elapsed`, and `busy` for
a turn waiting behind others), `procedure`, `gm_roll`, `done`, `error`. Keepalive is two layers: `KeepAliveTokens` yields a `None` every
`GM_STREAM_KEEPALIVE_SECONDS = 10` of model silence, which becomes a `WAITING`
event, and a literal `": keep-alive"` comment goes out ahead of it so a proxy
does not close an idle connection.
Every model call a turn makes is given the turn's deadline as `stop_at`, which
hangs up its connection there even while a read waits on a stream that stalled,
and `KeepAliveTokens.close()` hangs up a call the turn has given up on (issues
#887, #904). The hang-up needs the response's socket, which httpx exposes only
once the headers arrive, and Ollama sends its headers with the first token: a
hang-up asked for before then runs when they arrive. So during prefill, or
while the call is queued behind another turn, the model is held until the first
token or the turn's deadline, whichever comes first; the read timeout is held to
that deadline.

#### A turn waiting for the model

Ollama on the production host answers one request at a time
(`OLLAMA_NUM_PARALLEL=1`), so a turn sent while other turns are being answered
waits, silent, until its turn comes (issue #64). The app cannot see Ollama's
line; its own view of it is `turns_ahead_of(record_id)` in `gm/turn_record.py`:
the turns and fights claimed before this one and still running, every player's,
stale ones left out. The engine is handed a `ModelQueueWait`
(`gm/turn_engine/model_queue.py`); at each `WAITING` silence before a call's
first token it asks that count, and while it is above zero the time is counted
as waiting and the `waiting` frame carries `busy`, the whole line the page shows
instead of "The Game Master is working": `GM_QUEUE_STATUS_ONE_AHEAD` or
`GM_QUEUE_STATUS_MANY_AHEAD`. A silence after the first token is the model
working and is never counted. The count is per turn while Ollama's line is per
call (a turn whose call is being answered is still counted), so the wording
says how many turns started earlier are still running, not a place in the
line. The fold's recap call runs on the turn's clock and is not streamed, so
it has no first token: the whole call is looked at the same way, and its wait
counts toward the turn's.

A turn that runs out of budget is told `GM_STREAM_QUEUED_TOO_LONG_MESSAGE`,
which names the queue and says not to resend straight away, when it was still
waiting behind other turns as the budget ran out or had spent at least half the
budget (`QUEUE_BLAMED_SHARE`) waiting; otherwise `GM_STREAM_TOO_SLOW_MESSAGE`.
`/fight`'s foe call is one blocking request on a 50 s budget with no
keep-alives to look at the line from, so its cut (`GM_FIGHT_TOO_SLOW_MESSAGE`)
says the Game Master is often busy with other tables then and asks for a minute
before trying again, rather than inviting a retry at once. When nginx's own
60 s cut answers first with an HTML 504, or another error page arrives, the
Battle tab says `GM_FIGHT_GATEWAY_TIMEOUT_MESSAGE` or
`GM_FIGHT_ERROR_PAGE_MESSAGE` (its `{status}` the HTTP status), which reach the
page in its `#gm-panel-config` block (#94); that cut needs time outside the
model's line, so these do invite a retry.

All seven are settings with their defaults in `settings.py`, overridable from the
environment (`common/message_templates.py`). Each is a `str.format` template
filled in with whole numbers, even one with no fields, so a literal brace is
written doubled; a template naming a field it may not use, or one a trial
fill-in refuses (a bad format spec or conversion), stops startup. The two the
page fills in itself (`filledWords` in `static/js/api.js`) must use bare
fields only, with no format spec or conversion at all.

Queue time counts against `GM_STREAM_BUDGET_SECONDS`. Leaving it out was
weighed and refused. Each call is handed the turn's deadline as `stop_at` when
it is sent, and the port hangs up there (#904), so a clock that paused while
queued would need a deadline that moves under a call in flight. From inside the
call a queued request and a model loading or reading its prompt look the same
(no headers until the first token), so a budget that skipped the queue would in
practice have to skip everything before the first token, leaving a model that
never answers unbounded. And `expire_stale_running_turns` takes a turn running
longer than the budgets plus a grace to have died, opening its session to a new
message; a turn allowed unbounded queue time could be declared dead while
alive.

The calls made outside a turn's clock carry deadlines of their own (issue
#936). A continued session's catch-up recap, written before the turn starts,
is given `GM_RECAP_BUDGET_SECONDS` (default 300) as `stop_at`; a recap cut
there is carried as the last session's fold recap, labelled as one, as when the
model fails; the view hands its worker a hang-up and waits at most
`CATCH_UP_GRACE_SECONDS` (1 s) past the deadline for it to hand back what it
has. A page that leaves does not end the call (`_RunToCompletion` drains the
stream), so the deadline is what bounds it.
`/fight`'s foe calls are non-streaming `chat` calls, which take `stop_at` too:
Ollama sends a non-streaming answer's headers only once the answer is written,
so the read timeout held to the time left ends the wait, and the body is read
over a streamed response that is hung up at the deadline. `chat_structured`
gives its call and its no-`format` fallback one deadline (after one refusal a
process sends only the fallback; see the turn's held plan above), and `/fight` gives
all of its foe calls, the second ask included, one deadline of
`GM_FIGHT_BUDGET_SECONDS` (default 50); a cut is answered with a 504 in words
and the turn record marked too slow. That budget is below nginx's 60 s
`proxy_read_timeout`; raise the two together. `/fight` is a plain JSON POST
that sends nothing until it answers, so a longer budget alone lets nginx cut
the request with an HTML 504 while the server still holds the model;
`gm-panel-battle.js` reports such a non-JSON answer with its status.
Connect, write and pool timeouts (10 s each) are not held to a deadline, so a
call can outlive its `stop_at` by about 10 s before any bytes arrive.

### The side panel

`static/js/gm-panel.js` is a registry: `window.gmPanel.registerTab(name, button,
container)`, with `discoverTabs` picking up every `[data-panel-tab]`. Four tabs
are declared in `gm/templates/gm/chat.html`:

| Tab | Partial | Driver |
| --- | --- | --- |
| Characters | `_panel_characters.html` | `gm-panel-characters.js` — full sheets of the attached characters |
| Campaign | `_panel_campaign.html` | refetched from `gm:campaign_panel` |
| Map | `_panel_map.html` | `gm-panel-map.js`, place names from `gm/maps.py` |
| Battle | `_panel_battle.html` | `gm-panel-battle.js` + `battle.js`, a real battle via `/fight` |

`gm-panel-layout.js` takes over the display when loaded: panes stack, collapse,
resize and pop out.

While a turn runs, `gm-panel-characters.js` refetches the Characters and Campaign
tabs whole. `gm-panel-drafts.js` carries what the reader has open or typed in
them through each refetch, by each form's `data-draft-key`, and the keyboard focus
by each control's `data-focus-key` (issue #16).

### Narration guarantees

Both are applied server-side in `TurnEngine.run`, after narration and before the
text is committed — #622 first, so the answer and the record it comes from stay
together.

- **Issue #342, the open-choices line.**
  `narration.with_open_choices(text)` appends the configured line saying the
  choices are not the only ones when three checks pass: the text is non-empty,
  `offers_a_menu` finds a numbered list closing it, and the text does not
  already say so. A closing list is read once on the server
  (`narration._closing_list`, which `offers_a_menu`, `closing_list_items`,
  the record-figure line's placement and the behaviour check's
  `closing_choices` all use) and once on the page (`parseChoicePrompt`), and
  both are held to one table of cases,
  `static/js/__tests__/fixtures/closing-list-cases.json`, read by pytest and
  Jest: a list in the middle of a reply is no menu to either, nor is one
  whose last item only offers something else and leaves fewer than two
  choices, and both spell out JavaScript's whitespace set, since Python's
  `\s` is another (issue #357). It is skipped in aide mode. The line and the phrases that
  already say it are `config/gm-open-choices.toml` (`GM_OPEN_CHOICES_FILE`,
  `gm.open_choices`). The client half turns the closing run of numbered lines
  into buttons with "Something else…" last (`parseChoicePrompt`,
  `offerChoices` in `chat.js`); it is sent the same phrases in `chat_config`
  and reads past lines that hold one, so neither the server's line nor the
  model's own hides the buttons (issue #341).
- **Issue #622, the record figure line.** `figures_raised(message, actions)`
  decides which topics the turn is about — skill points, XP, level, years of
  experience, age, Fatigue, Body — from the question's wording or from a
  `spend_skill_points` action having been planned.
  `with_record_figure(text, topics, lines, message)` then adds at most one
  line, `"<name>'s record: <phrase>."`, at the end or above the numbered
  choices the reply closes on and their lead-in (issue #341), taking the value
  straight off `state.ledger_figures(character)`. It stays silent when the message does not
  identify exactly one character, when the topic has no figure, or when the text
  already states the number. Since issue #727 "already states" means the number
  stands within a few words of the topic's own wording, in the same sentence,
  and is not signed: the digit matched anywhere used to count, so "+1 to her
  attacks" passed for a balance of one free skill point and the line never
  fired.
- Related: **issue #603**, `PlanLeakFilter` withholds a plan that leaks into the
  narration stream; `TurnEngine._leaked_plan` re-reads it, runs it once, and
  narrates again. An action identical to one the turn's first plan held is
  an echo, dropped before any check and noted in the plan's `set_aside`
  (`read_plan(earlier=...)`, issues #229 and #232): a narration that repeats
  its plan awards, spends and rolls nothing twice, and an echo of an action
  the first reading would send back (a start of a held name, an action
  refused for a reason that cannot change, a player's check with an
  override, a close of a thread just closed) no longer makes the narrated
  plan an error that loses a real follow-up beside it. A refused action echoed is dropped, never run. A
  character the first plan started is compared by the id its results gave
  them (`ActionResult.started_id`), which is how the echo names them; an echo
  that starts such a character again by name (the same action, the same name,
  and the same label if it gives one) is compared by that id, and its
  references to that name go to the id, so a follow-up runs on the character
  the turn started. Anything else is read and checked like a first plan: a
  start of a held name that is not the one that ran is still an error.

### The ledger

Since issue #571 `gm/ledger.py` records nothing — it is a read-only snapshot of
a `characters.Character` row for the Characters pane. `draft_character(values)`
rehydrates an *unsaved* `Character` so every derived figure comes from the
model's own properties, and `SkillPointAccount` breaks the budget into
experience XP, track grants, spent, remaining and points granted by a Game
Master.

### Reviews

A Game Master presses **Send to Claude** or types `/review <what to look at>`.
`gm_review_create` freezes the whole session with
`gm/transcript.py::transcript_payload` into a `GMReviewRequest.snapshot`. The
agent at `scripts/llm-host/tarmar-gm-review.sh` polls every minute, claims the
row over ssh (`manage.py gm_review claim`), exports `origin/main` beside the
frozen session and runs the Claude CLI locked down —
`scripts/llm-host/gm-review-settings.json` allows `Read(./**)` and denies
`Bash`, `Write`, `Edit`, `WebFetch`, `WebSearch`, `Agent` and every credential
path — then posts findings back. `GMReviewRequest.claim` is an atomic
`.update()` returning `updated == 1`, so two runners cannot claim the same row.
Findings render at `gm:review`; `gm-reviews.js` polls statuses every 15s.

### The CLI

`cli/tarmar.py` is an argparse front door (`play`, `simulate`). `cli/gm.py` runs
**without Django** and shares exact symbols with the web GM: the prompt
(`gm.engine.system_prompt_for`, `DEFAULT_RULES_DIR`, `roll_dice`), the fixed
wordings (`gm.messages`), the env config (`gm.model_config.GMModelConfig`,
`GMRetrievalConfig`), the same `var/gm-index.json`
(`gm.retrieval.canon_entry_for_turn`) and the character schema
(`gm.character_schema`). `TARMAR_GM_DM` and `TARMAR_GM_MODE` stand in for the
account role and the session mode. What it does **not** share: the turn engine.
The CLI is one model call per turn — no plan, no executor, no records, no state
block, no fold, no reviews.

### GM models

```mermaid
erDiagram
    USER ||--o{ GMSESSION : owns
    GMSESSION ||--o{ SESSIONCHARACTER : attaches
    CHARACTER ||--o{ SESSIONCHARACTER : "is attached as"
    GMSESSION ||--o| CAMPAIGNSTATE : has
    GMSESSION ||--o{ SUPPLYITEM : carries
    GMSESSION ||--o{ SCENEENTITY : remembers
    GMSESSION ||--o{ STORYTHREAD : tracks
    GMSESSION ||--o{ TABLERULING : rules
    GMSESSION ||--o{ GMTURNRECORD : records
    GMSESSION ||--o{ GMREVIEWREQUEST : "is reviewed by"
    GMTURNRECORD ||--o{ GMEVENT : emits
    GMTURNRECORD }o--|| GMPROMPTSNAPSHOT : "used prompt"
    GMTURNRECORD ||--o{ STORYTHREAD : opened
    GMSESSION }o--o| BATTLE : "fight in progress"

    GMSESSION {
        int id PK
        int user_id FK
        string name
        string mode "play or aide"
        text history_json "the conversation, hidden kinds included"
        text summary "the fold"
        int summary_covers
        int battle_id FK
    }
    SESSIONCHARACTER {
        int session_id FK
        int character_id FK
        string label "what the conversation calls them"
        int game_master_skill_points
    }
    GMTURNRECORD {
        int id PK
        int session_id FK
        string outcome "ok too_slow error rejected running"
        string command
        string mode
        bool is_game_master
        string model
        json options
        int prompt_id FK
        string app_version
        int duration_ms
        text user_message
        text reply
        text original_reply
        json removed_narration
        int history_start
        int history_end
        json gm_rolls
        json procedures
        json ledger_applied
        json ledger_refused
        json notices
        text error
    }
    GMEVENT {
        int turn_id FK
        int seq
        string kind "state plan action roll ruling narration failed"
        bool visible
        json payload
    }
    GMPROMPTSNAPSHOT {
        string prompt_hash UK
        text text
    }
    CAMPAIGNSTATE {
        int session_id FK "one to one"
        string place
        string place_key "key into gm/maps.py"
        int day
        string time_of_day
    }
    SCENEENTITY {
        int session_id FK
        string kind "person or thing"
        string name
        string where
        string wants
        string condition
        string notes
    }
    STORYTHREAD {
        int session_id FK
        string text
        int opened_turn_id FK
        bool resolved
        string resolution
    }
    SUPPLYITEM {
        int session_id FK
        string name
        string amount
        string note
    }
    TABLERULING {
        int session_id FK
        string topic
        string text
        bool active
        int turn_id FK
    }
    GMREVIEWREQUEST {
        int id PK
        int session_id FK
        int requested_by_id FK
        text note
        json snapshot "the frozen session"
        string status "pending claimed done failed"
        string runner
        text findings
        text failure
    }
```

---

## 7. Data model overview

Across apps, at the level of models and the relations that matter. Field lists
are in sections 4 and 6; this is the shape.

```mermaid
erDiagram
    USER ||--o{ CHARACTER : owns
    USER ||--o{ PARTY : creates
    USER ||--o{ BATTLE : creates
    USER ||--o{ BATTLEDRAFT : drafts
    USER ||--o{ BATTLECOMBATANT : "holds a seat"
    USER ||--o{ GMSESSION : owns
    USER ||--o{ GMTURNRECORD : "acted in"
    USER ||--o{ GMREVIEWREQUEST : requests

    PARTY ||--o{ PARTYMEMBERSHIP : contains
    CHARACTER ||--o{ PARTYMEMBERSHIP : "is a member via"

    BATTLEDRAFT ||--|| BATTLE : "start_draft creates then deletes itself"
    BATTLE ||--o{ BATTLECOMBATANT : seats
    BATTLE ||--o{ BATTLEEVENT : logs
    CHARACTER ||--o{ BATTLECOMBATANT : "fights as"
    BEAST ||--o{ BATTLECOMBATANT : "fights as"

    GMSESSION ||--o{ SESSIONCHARACTER : attaches
    CHARACTER ||--o{ SESSIONCHARACTER : "attached as"
    GMSESSION }o--o| BATTLE : "fight in progress"
    GMSESSION ||--o| CAMPAIGNSTATE : has
    GMSESSION ||--o{ SUPPLYITEM : carries
    GMSESSION ||--o{ SCENEENTITY : remembers
    GMSESSION ||--o{ STORYTHREAD : tracks
    GMSESSION ||--o{ TABLERULING : rules
    GMSESSION ||--o{ GMTURNRECORD : records
    GMSESSION ||--o{ GMREVIEWREQUEST : reviewed
    GMTURNRECORD ||--o{ GMEVENT : emits
    GMTURNRECORD }o--|| GMPROMPTSNAPSHOT : "used prompt"

    RATELIMITCOUNTER {
        string key PK
        int count
        datetime expires_at
    }
    BEAST {
        string slug
        string category
        bool is_generated
    }
    BATTLE {
        int id PK
        string name
        int seed
        string rules_profile "tarmar or classic melee"
        string status "lobby setup paused awaiting finished stalemate"
        string control_mode "deprecated, unread"
        json state_json
        json initial_state_json "for restart"
        json pending_input_json
        json turn_inputs_json
        int turn_number
        int turns_without_progress
        string guest_key
        bool is_deleted
    }
    BATTLECOMBATANT {
        int battle_id FK
        int character_id FK "nullable"
        int beast_id FK "nullable"
        string display_name
        string team
        bool is_open_seat
        int player_id FK "who sat down"
        string guest_key
        bool is_ready
        string control_mode "automatic or manual"
        json snapshot_json
        json snapshot_additions_json "what the release before can't read"
    }
    BATTLEEVENT {
        int battle_id FK
        int turn
        int phase
        int sequence UK
        string event_type "roll decision action movement damage status death phase info"
        string actor
        json payload
        text message "rendered server-side"
    }
    PARTYMEMBERSHIP {
        int party_id FK
        int character_id FK
    }
```

Four things have no models at all and are worth naming so nobody looks for
tables: the equipment catalog (the loaded canon's `equipment.json`, read when
asked), the rules wiki (markdown under `reference/content/` plus
`reference/nav.py`), the generator tables — `ruins/tables.py` and
`ruins/hooks.py` parse the loaded canon's `gm-tools/*.md` at load while
`encounters/generation.py` holds its d20 and d10 tables in Python, keyed to
bestiary slugs — and the canon index (`var/gm-index.json`).

---

## 8. Testing and quality gates

`ci.yml` runs where the repository variable `CI_RUNNER` says (#964): unset,
on GitHub's `ubuntu-24.04`; `datahorde`, on a self-hosted runner in a
container on datahorde. The Mac Studio runner (`scripts/ci-runner/`, #576) no
longer receives jobs.

Since #492 the suite runs as jobs at the same time. `checks.yml` has one job
for ruff, pyright, the migration and guides checks and Jest, and one for
pytest and the Postgres tests; `browser-tests.yml` runs the Playwright suite
in six shards, the tests dealt to them in turn by `scripts/browser_shards.py`
(#603), each keeping the JS coverage it wrote, then one
job that gathers it and judges `jsCoverageThreshold` with
`update_js_coverage_threshold.py --merged`. Every job sets up its own tools
through `.github/actions/set-up`. `pull-request.yml` runs `checks.yml` on
every push to a pull request. `ci.yml` runs both on a pull request that
carries the `full-suite` label (added just before the merge; an unlabelled
pull request's run cancels itself), and its last job, `test (default
canon)`, is the check the ruleset requires; on a push to main it runs them
again only when `scripts/proven_tree.py` cannot show that main holds a tree
that check already passed. DEPLOY.md has the merge steps.
Independently of it, the check that stands between a merge and production runs
locally: `./run gate`.

```mermaid
graph TD
    edit["a change in the working tree"] --> hooks
    subgraph hooks[".pre-commit-config.yaml - on git commit"]
        h1["ruff --fix --exit-non-zero-on-fix"]
        h2["ruff-format"]
        h3["pyright - uv run pyright"]
        h4["makemigrations --check --dry-run<br/>DEBUG=true"]
        h5["pytest -q - fixed --cov-fail-under"]
        h6["playwright e2e via<br/>update_js_coverage_threshold.py --check"]
        h7["build_guides.py --check<br/>freshness plus leak check"]
        h1 --> h2 --> h3 --> h4 --> h5 --> h6 --> h7
    end
    hooks --> commit["commit"] --> push["push, PR, merge to main"]
    push --> gate
    subgraph gate["./run gate - scripts/gate.py, cheapest first"]
        g0["refuse a dirty tree"]
        g1["ruff"] --> g2["ruff format --check"] --> g3["pyright"]
        g3 --> g4["makemigrations --check"] --> g5["build_guides --check"]
        g5 --> g5p["pytest -m postgres<br/>on the local Postgres"]
        g5p --> g6["pytest -q"] --> g7["npx jest"] --> g8["playwright with E2E_PORT"]
        g0 --> g1
    end
    gate -->|"green, and HEAD did not move"| note["git notes --ref=refs/notes/gate<br/>gate: pass, commit, recorded, host,<br/>e2e-port, steps"]
    note -->|"pushed to origin; the gate then starts the Deploy workflow"| deploy["deploy.sh require_gate_record"]
    deploy -->|"no record"| refuse["refuses unless --force"]

    behav["scripts/gm_behaviour_check.py<br/>on demand only, real Ollama"] -.->|"never collected by pytest,<br/>outside the coverage source"| gate
```

**pytest.** `pyproject.toml` `[tool.pytest.ini_options]` runs
`-n auto --dist loadgroup` (xdist, honouring `@pytest.mark.xdist_group`) with
`--cov` over all twelve local packages and `--cov-fail-under=98`. The threshold
is fixed, not ratcheted by the hook: `scripts/update_coverage_threshold.py` is a
hand-run tool (`./run update-cov`), and since issue #576 no hook rewrites or
stages a threshold. `-m 'not postgres'` leaves out the tests only Postgres can
run; CI and the gate each run them in a step of their own, on Postgres, with
`-m postgres` (issue #436).

**Jest.** `jest.config.js` — jsdom, `static/js/**/__tests__/**/*.test.js`,
`coverageThreshold.global` at statements 65 / branches 50 / functions 60 /
lines 65. That is a *different* number from `package.json`'s
`"jsCoverageThreshold": 81`, which is the Playwright/nyc figure; the config file
says so in a comment.

**Playwright.** `playwright.config.js` starts two servers: the app on
`E2E_PORT` (default 8000) and a **fake Ollama** on `E2E_PORT + 1000`, never
11434 — the suite must not reach a real model (issue #515). `e2e/fake-ollama.js`
answers only `POST /api/chat`; everything else 404s, which the app treats as a
degraded grounding step rather than a failed turn. It recognises the planning
call by the phrase "Reply with only the JSON plan" and returns plans for the
scenarios the specs exercise.

No run retries a failed test, locally or in CI (issue #393), so a test that
fails once has to leave its evidence (issue #376). `e2e/traces.js` records every
browser context a test uses and keeps the recordings of one that fails, as
`test-results/<test>/trace-<n>.zip`; a passing test's are deleted. It does not
use Playwright's own `retain-on-failure`, because the zip reader Playwright 1.57
bundles hangs under Node 26. Each CI browser shard uploads its `test-results/`
as a `playwright-traces-<shard>` artifact when it fails, kept for seven days.
The gate's browser step ends its output with each failed test, its assertion and
the `npx playwright show-trace` command for its recording
(`scripts/playwright_report.py`), which is the part a failed gate repeats.
`./run ship` gates in a worktree it then removes, so it has the recordings kept
in `test-results-ship` in the checkout it was started from (`E2E_OUTPUT_DIR`)
and clears them when a gate passes.

A roll the page makes through the server is pinned the same way (issue #959):
the dev server starts with `E2E_DICE_SEEDING=true`, which installs
`common.middleware.PinnedDiceMiddleware`, and `e2e/dice.js` adds an
`X-E2E-Dice-Seed` header to the requests a spec names: one address, or for an
expedition all of them. `startExpedition` (`e2e/expedition.js`) pins every
request to an expedition, in every tab, because its rolls are thrown as a page is
drawn; a spec pins one address, or one page, over that. Every request starts the
seed afresh, so a roll thrown again shows the same number, and a test that a
reload, a second tab or a redraw keeps a roll calls `throwOtherNumbers` first.
Inside a pinned request every unseeded `Roller` draws from `random.Random(seed)`
(`common.rolling.pinned_dice`), so the spec asserts the exact faces rather than
retrying until real dice cooperate. The pin is per request because four workers share one server,
and it ends when the view returns, so dice rolled while a streamed response's
body is being generated are not pinned. `settings.py` refuses the switch unless
`DEBUG` is on.

`E2E_PORT` also sets `baseURL` and the classic arena's `melee.localhost` origin,
which is how two worktrees run at once without one silently testing the other's
code. Workers are capped at 4 locally because the login limiter charges before
the password check (issue #432). Per-worker accounts (issue #620) come from
`e2e/accounts.js`: worker 0 keeps `testuser` / `admin` / `watcher`, worker *n*
gets `-w<n>` suffixes, and `global-setup.js` sizes the seeding off
`config.workers`.

**Why the unit suite cannot test model behaviour.** `./run test` mocks Ollama on
purpose — CI must never depend on a model. That leaves the model itself
unchecked, which is where the bugs in issues #342, #352, #353, #356, #363 and
#370 lived. `scripts/gm_behaviour_check.py` is the acceptance harness for it
(issue #373): real conversations through the real `/tarmar/gm/stream/` view as a
real signed-in player or Game Master, asserted against what the server filed.
Its rules truth is learned by running the code —
`characters.skills.simulate_experience_years` for the survival rule,
`characters.combat.MATRIX` for the combat question — never typed in. It runs
each of its scenarios three times and reports a flake rate rather than a
pass; `STRUCTURE`, `PROVENANCE` and `CONTRADICTION` checks require 1.0, `RUBRIC`
requires 2 of 3. With Ollama unreachable it prints SKIPPED and exits 0. With
retrieval on and its index missing or out of date, or the embedding model not
answering, it refuses to run, because a live table gets the excerpts; a lookup
that fails later fails its scenario. It is
deliberately outside `python_files` and outside the coverage source so nothing
in the gate can come to depend on a model.

**The gate record** (issue #576). `scripts/gate.py` refuses a dirty tree, runs
the eight steps, and on green writes a git note on `refs/notes/gate` naming the
commit, the time, the host, the e2e port and the steps, then pushes it. It
re-checks that HEAD did not move and the tree did not change before recording.
`deploy.sh::require_gate_record` fetches that ref (a plain fetch does not carry
`refs/notes/*`) and refuses a commit with no record unless given `--force`.
A pass on the head of `main` that ran the Tarmar canon then starts the Deploy
workflow with `--expect <sha>`; Deploy no longer starts on a merge, and
`deploy.sh` stands down, green, if `main` has moved to an unrecorded commit by
the time the run starts.

---

## 9. Deployment and operations

```mermaid
sequenceDiagram
    actor Op as Operator on datahorde
    participant D as deploy.sh
    participant G as GitHub
    participant R as standby release checkout
    participant SD as systemd
    participant N as nginx
    participant PG as Postgres
    participant O as Ollama on tarmar-llm

    Op->>D: ./deploy.sh
    D->>D: take_deploy_lock - flock on .deploy.lock, fd 9
    D->>G: git fetch
    D->>G: fetch_gate_notes, require_gate_record origin/main
    alt no gate record and no --force
        D-->>Op: refuse - run ./run gate
    end
    D->>D: git pull --ff-only then exec itself<br/>TARMAR_DEPLOY_PULLED=1, fd 9 inherited
    D->>R: prepare_release standby<br/>git worktree of origin/main<br/>symlink staticfiles logs var
    D->>R: uv sync --group prod --group cli
    D->>R: ruff, ruff format --check, pyright, pytest -q,<br/>makemigrations --check, build_guides --check
    D->>D: load_env_file .env - plain KEY=value only,<br/>never evaluated, never printed
    D->>R: collectstatic --noinput
    D->>PG: backup_database deploy - pg_dump -Fc to var/backups
    D->>PG: manage.py migrate
    D->>R: manage.py build_gm_index - warn only on failure
    D->>SD: install_unit standby from tarmar.service.template
    D->>SD: install and enable tarmar-backup.timer
    D->>SD: systemctl restart tarmar-standby
    D->>SD: assert_worker_flags - gthread, threads, timeout
    D->>R: verify_environment - curl the port, then health_check.py
    D->>N: switch_to - rewrite tarmar-upstream.conf,<br/>nginx -t, systemctl reload nginx
    D->>D: scripts/verify_deployment.py over HTTPS
    D->>O: manage.py warm_gm - warn only on failure
    D-->>Op: active colour and the rollback hint
```

**Rollback.** `./deploy.sh rollback` takes the same lock, then
`check_rollback_migrations` before anything else: it feeds
`scripts/rollback_migrations.py` to the standby's own Python and refuses when
the database holds migrations the standby's checkout lacks (issue #575). Only
then does it verify the standby and flip the upstream. The flip itself is one
file and a reload, so rollback is seconds.

**Migration safety** has three parts: `makemigrations --check --dry-run` in the
verification step (fatal), a `pg_dump` immediately before `migrate` (a failed
dump stops the deploy), and the rollback check above. The `Character` model's
`db_table = "accounts_character"` is part of this — a rename would break the old
colour, which is still serving while `migrate` runs.

**Backups.** `backup_database(kind)` writes
`var/backups/<kind>-<UTC stamp>.dump` with `pg_dump -Fc`, `.partial` first, mode
700 on the directory, keeping `BACKUP_KEEP = 10` per kind. Two kinds: `deploy`
(every deploy) and `nightly` (`tarmar-backup.timer`, `OnCalendar=*-*-*
03:30:00`, `RandomizedDelaySec=15m`, `Persistent=true`), installed and enabled
by every deploy. `DEPLOY.md` documents the restore.

**The GM index.** `manage.py build_gm_index` writes
`var/gm-index.json` — and `var/` is shared, so both colours read one file. The
build is non-fatal: a deploy that cannot reach the embedder warns and carries
on, and `retrieve_for_query` logs a warning naming the command rather than
failing a turn.

**The LLM host.** `scripts/llm-host/` holds the Mac Studio side, with the repo
copy held to the installed one by `scripts/test_llm_host.py`:

- `tarmar-llm-ready.sh` + `com.origamisoftware.tarmar-llm-ready.plist` — at
  login and every 15 minutes: wait for `/api/version`, bootstrap or kickstart
  the Ollama agent after 30 seconds of silence, publish this Mac's `en0` address
  into datahorde's `/etc/hosts` as `tarmar-llm`, and run `manage.py warm_gm`
  over ssh when the GM model is not in `/api/ps`.
- `tarmar-gm-review.sh` + `com.origamisoftware.tarmar-gm-review.plist` — every
  minute: claim a queued review, run the Claude CLI read-only, post findings
  back.
- `README.md` documents what they deliberately do not cover: both are *user*
  agents, so nothing serves until someone is logged in, and FileVault stops an
  unattended reboot at the unlock screen.

**Worker model.** `tarmar.service.template` pins
`--worker-class gthread --workers 3 --threads 4 --timeout 60`, and
`assert_worker_flags` refuses a unit without them (issue #361). Under the
default sync worker the arbiter's timeout doubles as a cap on request duration,
which killed any GM turn over 30 seconds mid-stream and reported a healthy stack
as a connection error. Long turns are bounded in the application instead, by
`GM_STREAM_BUDGET_SECONDS` (default 300), which ends them with a message the
player can read.

**Where logs go.**

| What | Where |
| --- | --- |
| Audit lines (`origami.audit`) | `logs/audit.log` in the main checkout — `RotatingFileHandler`, 10 MB, 5 backups; production only |
| Access logs and tracebacks | the systemd journal for `tarmar-blue` / `tarmar-green` (gunicorn runs `--access-logfile -` and `--error-logfile -`) |
| The apps' own records (`gm`, `battle`, `characters` and the rest), INFO and above | the same journal, in the `server` format (timestamp, level, logger name), through the shared `server` handler in `LOGGING` (issue #38) |
| Deploy output | the operator's terminal; `./deploy.sh status` shows each colour's revision |
| Ollama and the ready agent | `~/Library/Logs/ollama/` on the Mac Studio |
| GM turns | not a log — `GMTurnRecord` plus `GMEvent` rows, read with `manage.py gm_transcript <id>` or the chat page's Transcript button |

---

## 10. Where to look

| I want to change... | Start here |
| --- | --- |
| A game rule about attributes, skills or aging | its number is the canon's `skill-rules.json` (schema in `characters/skill_rules.py`; the default canon's copy in `reference/default_canon/`), its procedure `characters/skills.py`; drift between the default file and the pages is pinned by `characters/tests/test_rules_consistency.py` and `test_dice_fidelity.py` |
| A derived stat on the sheet | the property on `characters/models.py::Character`, then the module it delegates to (`skills.py`, `equipment.py`, `movement.py`, `dice.py`) |
| Character creation or point buy | `characters/views/characters.py::character_create`, `characters/dice.py::roll_all_character_stats` / `build_point_buy_character_stats`, `static/js/point-buy.js` |
| A limit or bound (attribute cap, name length, equipment size) | `characters/constants.py` |
| The equipment catalog, encumbrance, gaits | the canon's `equipment.json` and `equipment-rules.json` (schemas in `characters/equipment_rules.py`; the default canon's copies in `reference/default_canon/`), read through `characters/equipment.py` and `characters/movement.py`; drift between the default files and the pages is pinned by `characters/tests/test_rules_consistency.py` and `test_dice_fidelity.py`, and `characters/tests/test_catalog_follows_the_canon.py` and `test_equipment_rules_follow_the_canon.py` seat invented files to prove the readers follow them |
| Attack resolution | `characters/attack.py::resolve` and `characters/combat.py`; the panel is `static/js/attack-panel.js` |
| What a character export contains | `character_export/export_utils.py::EXPORTABLE_FIELDS` — import reads the same list |
| Any write to a character record | `characters/services.py` — the HTTP views and the GM executor both go through it |
| The incomplete-character rule | `Character.missing_parts` / `is_complete` / `CharacterQuerySet.playable`, partial `characters/templates/characters/_incomplete_marks.html` |
| Battle setup, the roster builder | `battle/views.py` (`battle_setup*`), `battle/services.py::start_draft`, `battle/templates/battle/battle_setup.html`, `static/js/battle-setup.js` |
| Turn order, phases, damage | the pinned `tarmar_engine` package; `battle/engine/*.py` are re-exports and `battle/tests/test_rules_drift.py` guards the phase list |
| How a turn is persisted or paused | `battle/services.py::advance_turn`, `_advance_turn_once`, `_human_decider` |
| Who may control a seat | `battle/access.py::decides_for` / `can_control`, `battle/control.py` |
| A new rules profile | `battle/profiles.py` (`BattleProfile` subclass), `battle/persistence.py::PROFILE_CHOICES`, `battle/viewmodel.py` |
| What a finished battle says of its winner and its fallen | `battle/battle_result.py`, `[battle_result]` and `[figure_state]` in `config/battle-rulings.toml` |
| What the arena draws | `battle/viewmodel.py` for the payload, `static/js/battle.js` for the drawing, `battle/templates/battle/_arena.html` |
| What stays on the screen while a battle waits | `battle_detail.html`'s `.battle-pinned` (the command bar and `_turn_panel.html`) and `#menu-return`, "Pinned, or not" in `static/css/battle.css` for where it may be pinned and how tall, `keepToItsHalf` in `static/js/battle.js` for whether it fits there (it takes `.may-pin` off where it does not), and `paintAdvance` / `paintMenuReturn` / `uncover` beside it (#359) |
| The GM's system prompt | `gm/engine.py` — the `SECTION_*` constants, the `section_*()` builders that state the canon's rules numbers (`section_core()`, `section_character_creation()`, `section_combat()`, `section_magic()`, `section_equipment()`, `section_plan_schema()`, `section_dm_authority()`; issues #68, #48) and `system_prompt_sections()`. The player prompts carry the canon's world section less its GM-only background (`world_section_for_players()`, #221); the Game Master prompts add that background (`SECTION_GM_ONLY_BACKGROUND`) after the shared prompt, so all four still open with the same bytes |
| Adding a GM action | `gm/turn_engine/policy.py::ACTION_NAMES`, `plan.py::_read_action`, `executor.py::RecordsExecutor.run`, `gm/engine.py::section_plan_schema` |
| What the model is told about the session | `gm/turn_engine/state.py::state_block` |
| The two model calls' wording | `gm/turn_engine/messages.py` |
| Refusals and who may do what | `gm/turn_engine/policy.py::TurnPolicy` |
| Campaign records (place, time, people, threads) | `gm/models.py` (`CampaignState`, `SceneEntity`, `StoryThread`, `SupplyItem`) and `executor.py::_campaign` |
| Streaming frames or the chat client | `gm/views.py::_plan_turn.event_stream`, `static/js/chat.js` |
| A side panel tab | one include plus one button in `gm/templates/gm/chat.html`, then `window.gmPanel.registerTab` |
| Long-session behaviour | `gm/summary.py` (the fold), `gm/retrieval.py` (the context guard) |
| The canon index | `gm/retrieval.py`, `gm/management/commands/build_gm_index.py` |
| Rules numbers the GM may quote | `gm/rules_lookup.py::RULES` |
| Debugging a GM session | `manage.py gm_transcript <id>`, `gm/transcript.py`, the `GMTurnRecord` and `GMEvent` rows |
| The offline CLI | `cli/gm.py`, `cli/tarmar.py` |
| A reference page | `reference/content/<path>.md` **and** an entry in `reference/nav.py` — a page absent from the nav is unreachable |
| A generated guide | the source page or `reference/nav.py` `guides` key; `scripts/build_guides.py` regenerates `build/` |
| The passphrase gate or a public path | `common/middleware.py`, `common/public_paths.py`, `common/gate.py` |
| A rate limit | `common/decorators.py` for JSON endpoints, `common/rate_limit.py` for login and the gate |
| Role checks | `common/mixins.py`, `battle/access.py`, `characters/models.py::characters_visible_to` |
| Site settings or a new env var | `tarmar_studio/settings.py`; add it to the README table and `.env.example` |
| The deploy | `deploy.sh`, `tarmar.service.template`, `nginx/`, `DEPLOY.md` |
| The check that gates a deploy | `scripts/gate.py`, `.pre-commit-config.yaml` |
| The e2e suite or its fake model | `e2e/`, `playwright.config.js`, `e2e/fake-ollama.js` |
| Model behaviour against a real model | `scripts/gm_behaviour_check.py` |
| The Mac Studio agents | `scripts/llm-host/` (and `scripts/test_llm_host.py`, which holds the repo copies to the installed ones) |
