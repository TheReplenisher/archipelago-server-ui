# Archipelago Server UI — Design

> **Status:** Alpha 1 is released, and Alpha 2 is built and being tested.
> What is planned for later is in [ROADMAP.md](ROADMAP.md); the work itself is tracked
> as GitHub issues, one milestone per release stage. How changes reach a release:
> [docs/releasing.md](docs/releasing.md).

## 1. What this is

A self-hosted web app for running an [Archipelago](https://archipelago.gg) multiworld
randomizer server for a group. It handles the whole life of a game:

- **Before the game:** players upload YAMLs, and custom apworlds if they need them.
  Every file is checked.
- **Generation:** the admin generates the multiworld and can trial it on a throwaway
  test server.
- **During the game:** the admin runs the server from a console with command
  assistance. Players log in to their own slot to see their items, locations and hints.
- **After the game:** the game is archived and can be restored, and the next game
  opens for uploads.

It installs as a Docker Compose stack or into a Proxmox LXC, and is built for HTTPS.

**Unofficial.** This project is not affiliated with or endorsed by the Archipelago project.

### Scope rules

- **One live multiworld per install.** Concurrent rooms are a Future item.
- **Archipelago is pinned per release** (currently targeting **0.6.8**). Admin-selectable
  AP versions are a *possible* Future item, not a commitment.
  - The pin is `ARG AP_VERSION` in the Dockerfile. A daily workflow opens an `upstream`
    issue for each newer AP version, starting at its first release candidate, with an
    upgrade checklist.
- **Archipelago's own trust model is kept, not reinvented.** A slot is accessed with its
  slot name plus the server password, exactly as a game client would.

## 2. Architecture

One image, three services. Docker runs them as three Compose services; the LXC install
runs them as three systemd units. **Either way the user installs once and manages
everything from the web UI.**

```
                 browser (HTTPS via the user's reverse proxy)
                                 │
                       ┌─────────▼─────────┐
                       │       web         │  FastAPI + React UI, SQLite.
                       │  UI, API, auth,   │  NEVER imports apworld code.
                       │  lifecycle, logs  │
                       └───┬──────────┬────┘
            job queue (shared volume)  │  control channel + AP protocol
                   ┌───────▼──────┐  ┌─▼──────────────────┐
                   │    worker    │  │      server        │
                   │ NO network   │  │ AP MultiServer     │
                   │ read-only fs │  │ live: 38281        │
                   │ CPU/mem/time │  │ test: 38282        │
                   │ limits       │  │ (exposed to players)│
                   └──────────────┘  └────────────────────┘
          validates YAMLs + apworlds,        runs the generated
          runs generation                    multiworld
```

### Why three services (decision: "option C")

A `.apworld` is a zipped Python package. **Validating a YAML or generating a world means
running that package's code.** Uploaded apworlds are therefore treated as untrusted
until an admin approves them, and even then they only ever run in the worker or server.

Rejected alternatives:

- **Spawning containers from the app** needs the Docker socket or a privileged
  container. Socket access is effectively root on the host.
- **A sandboxed process inside the one container** (bubblewrap/nsjail) needs Docker's
  default seccomp profile loosened, and LXC nesting enabled.

The worker gets `network_mode: none`, a read-only root filesystem, dropped capabilities
and resource limits. Under LXC, the same restrictions come from systemd
(`PrivateNetwork=yes`, `ProtectSystem=strict`, `DynamicUser=yes`, `MemoryMax=`, …).

The web service holds the database and secrets, and never imports Archipelago world code.
It learns what it needs through the AP network protocol and from files the worker writes.

### Worker jobs (#16)

- **Jobs pass through `/data/jobs`,** the only part of `/data` the worker can see. Each
  job is a directory that moves by atomic rename: `tmp/` (the web service assembles
  `spec.json` and `input/`) → `queue/` → `running/` (claimed by the worker) → `done/`
  (`result.json`, `log.txt`, `output/`). The format is versioned, in
  `apsui_worker.protocol`.
- **One job at a time, oldest first, each in its own child process,** with a per-job time
  limit. On timeout the job's whole process group is killed. Each job also gets its own
  Archipelago user folder (`XDG_DATA_HOME`), so the apworlds of one job are never loaded
  by another.
- **Results are structured:** status `ok`, `error` or `timeout`, the output, an error
  code and one-line message, the traceback, and the tail of the log. A job interrupted by
  a worker restart is failed with code `interrupted`, never retried.
- **The web service records each job in the `jobs` table,** passes the output to the
  feature that asked for it, then deletes the files. It treats everything in `done/` as
  untrusted: results must name the right job, are size-limited, and symlinks or other
  non-regular files are never followed.

### Mounts, networks and the control channel (#13, #70)

| | web | worker | server |
|---|---|---|---|
| `/data` (database, library, archives) | ✔ | — | — |
| `/data/jobs` (job queue) | ✔ | ✔ | — |
| `/data/game` (current game) | ✔ | — | ✔ |
| `/run/apsui` (sockets) | ✔ | — | ✔ |
| Network | `web` (UI port) | **none** | `game` (game port) |

- **Every service** runs as uid 10001 with a read-only root, no capabilities and
  `no-new-privileges`, under its own memory and process limits.
- **The web service and the server share no network.** The web service talks to the
  server's supervisor through a **Unix socket** in `/run/apsui` (decided in #70): no
  listening port, and filesystem permissions are the authentication. The web service's own
  Archipelago-protocol connections (slot logins, #30; the player feed later) go through a
  second socket there, `/run/apsui/ap.sock`, which the supervisor pipes to MultiServer's
  game port while it runs. So code in the
  server container has **no route to the web API** — checked by `docker/compose-test.sh`,
  by name and by address.
- **Healthchecks:** web `/api/health`; worker a heartbeat file it updates every few seconds,
  also during a long job; server the supervisor answering `status` on the socket.

### The server service also runs apworld code (#5)

Archipelago's MultiServer imports **every** world in its worlds folder when it starts,
including worlds not in the current game. This was confirmed in AP 0.6.8's source and
in a live test.

- **Alpha 1 (decided):** contain the server process.
  - It has no database, no secrets and no access to the library.
  - Only the **current game's locked apworlds** are mounted into its custom worlds folder.
  - Read-only except the game directory, unprivileged, all capabilities dropped,
    memory-limited.
  - It is always started with an explicit `--host`. Without it, MultiServer makes an
    outbound request to look up the host's public IP.
- **Beta hardening (decided):** block the server's outbound traffic while still allowing
  players in.
  - Docker: the server sits on an `internal` network, and a small TCP proxy container
    publishes the game ports.
  - LXC: an nftables owner-match rule on the server unit's user.
- **Rejected:** patching MultiServer to skip `import worlds`. It would mean carrying a
  patch on AP core for every release.

**Known trade-off:** users of single-container platforms (plain `docker run`, Unraid
templates) need three containers. A reduced-isolation single-container mode is a Future
item, and if built it must show a warning on the health page.

### Stack

| Layer | Choice |
|---|---|
| Backend | Python, FastAPI |
| Frontend | React + TypeScript + Vite, Mantine component library |
| Live updates | WebSocket from web service to browser |
| Storage | SQLite (SQLAlchemy; Alembic migrations applied at startup) + a data directory (uploads, library, games, archives) |
| Archipelago | Run from source at a pinned tag (needed for arm64), **without the desktop GUI dependencies** (kivy/kivymd). Every built-in world's requirements are installed except `dolphin-memory-engine` (The Wind Waker's game client only; no arm64 wheel). `requests` and `setuptools<81`, which a normal install gets implicitly, are added explicitly (`docker/install-archipelago.sh`) |
| Packaging | One multi-arch image (amd64 primary, arm64 supported), GHCR. Each architecture is built and smoke-tested on a native CI runner |

**arm64 matters** because Oracle Cloud's free tier is Ampere ARM. It was verified in #8:
every server and generator dependency has a native aarch64 wheel, and generation and
hosting work. Each release is tested under emulated arm64 before it ships.

### Data layout

```
/data
  app.db                SQLite: settings, uploads, library index, logs, audit
  jobs/                 worker job queue: tmp/, queue/, running/, done/ (shared with the worker)
  library/apworlds/     every approved apworld, stored by hash
  library/roms/         (Future) admin-approved base ROMs; never served to users
  game/                 the current game: YAMLs, chosen apworlds, output zip, save file, logs
                        (shared with the server)
  staging/              (Beta) uploads for the next game while one is running
  archives/<id>/        archived games: their files and archive.json (#19)
  backups/              app backups (#38), and .incoming/ for ones being uploaded
```

## 3. Game lifecycle

```
Open ──► Locked ──► Generating ──► Generated ──► Running ──► Archived
 ▲          │            │              │  ▲         │           │
 │          └─ unlock ◄──┴─ on failure ─┘  └── stop ─┘           │
 └──────────────────── new game (ARCHIVE) ◄──────────────────────┘
     ARCHIVE from any state but Generating; restore returns to the state it left
```

| State | Meaning |
|---|---|
| **Open** | Uploads accepted: the admin's, and players' from the Player tab unless the admin turns that off (#33) |
| **Locked** | Uploads frozen; admin reviews before generating |
| **Generating** | Worker runs generation. Failures go to the generation log, and the state returns to Locked |
| **Generated** | Output exists and the server is stopped. The admin can start it, run the **test server** (Beta), or discard the output to change uploads |
| **Scheduled** | (Beta) A countdown to start is running, between Generated and Running |
| **Running** | The live server is up. The admin has **Start / Stop / Save** |
| **Archived** | Read-only, downloadable and restorable |

**Transitions (#17)** — enforced in `apsui/lifecycle.py`; nothing else changes a game's state:

| Action | From | To |
|---|---|---|
| lock / unlock | Open ⇄ Locked | |
| generate | Locked | Generating |
| generation succeeded / failed | Generating | Generated / Locked |
| discard output | Generated | Locked |
| start / stop | Generated ⇄ Running | |
| archive | Open, Locked, Generated or Running | Archived, and a new Open game becomes current |
| restore | Archived | the state it was archived from: Open, Locked or Generated |

- **Exactly one game is current**, enforced by the database. A state change is a
  conditional update on the state it was read in, so two simultaneous requests can't both
  move the game.
- **Stop keeps the game resumable:** it returns to Generated with its save file, and Start
  continues it.
- **Generation is always started manually by the admin.**
- **Start / Stop / Save:** Stop is a clean shutdown with a save. Save writes the save
  file without stopping the server.
- **ARCHIVE** is a separate button, near the others but visually apart. It is labelled
  `ARCHIVE` and has an "Are you sure?" prompt. It ends the game and re-opens uploads.
- **Each archive holds** the multidata, save file, spoiler log, YAMLs, the apworlds used
  and all logs. It can be downloaded as a zip, browsed read-only, or restored.
- **Retention:** the admin can delete archives by hand and set a limit, either
  **max archive count** or **max total archive size**. When the limit is reached, the
  oldest archive is deleted automatically.

**Archives, decided while building them (#19):**

- **Any game with uploads can be archived,** not only a generated one: Open, Locked,
  Generated or Running, but not while generating, nor while an upload is still being
  checked or waits for a name. A game with no uploads and no generations has nothing to
  keep. Running is saved and stopped first.
- **An archive is `archives/<game id>/`** (web service only): `yamls/`, `output/` (the
  multidata zip with its spoiler log and patch files, the save file, `names.json`),
  `logs/`, `apworlds/` (copies of the library apworlds the game was locked to) and
  `archive.json` (slots, worlds, the generation log and the upload log), so a downloaded
  zip stands on its own. The game's database rows stay; the game folder is emptied.
- **Archived YAMLs are named by slot (#105):** `Alice.yaml`, or `Alice+Bob.yaml` for a file
  with several slots; characters a file name can't hold become `_`, and a clash gets `-2`,
  `-3`. `archive.json`'s `yaml_files` maps each one to its upload ID, and restore puts them
  back as `<upload id>.yaml`. Alpha 1 archives (`<id>.yaml`, no map) restore as they are.
- **Only regular files are copied out of the game folder,** never through a symlink: the
  server service, which runs apworld code, can write there.
- **Restore returns a game to the state it was archived from** (Running comes back
  Generated, stopped), and copies back any library apworld that has since gone missing.
  The archive folder is then removed; archiving again makes a new one.
- **The current game has to make way first.** One with nothing in it is simply replaced.
  Otherwise the API refuses with `current-game` and a summary of it, and the admin
  chooses (conne's decision, 2026-10-11): **archive it**, then restore, or **delete it**,
  then restore. Deleting removes its files and rows, upload log included.
- **Browsing is read-only:** the slots, worlds, generation log and every file, each
  downloadable on its own, or the whole archive as one zip streamed while it is built.
  Files are served only by their place in the listing, uncached.
- **Retention runs each time a game is archived,** never when the setting is saved: the
  oldest archives go until the rest fit the count or total size. The archive just made
  (and one being restored) is never deleted, so a limit smaller than one archive keeps
  just the newest. The limit is on the settings page (`archive_limit`,
  `archive_max_count`, `archive_max_size_mb`).
- **Next-game staging (Beta):** while a game is running, players can upload YAMLs for
  the next game.

**Generation, decided while building it (#18):**

- **The worker runs Archipelago's own `Generate` and `Main`** (the `generate` job) on the
  accepted YAMLs, each named `<upload id>.yaml`, plus the library apworld each game is
  locked to. It has up to an hour (the worker's maximum). Its settings (spoiler, race,
  plando, panic method) come from the settings page (#25).
- **The output zip goes to `/data/game/output/`,** where the server service will host it
  (#24). It is checked first: one plain file named `AP_<seed>.zip` that really is a zip.
  The worker can't put anything else there.
- **Every run is recorded** in the generation log: status, seed, players, or the error
  with AP's traceback and the tail of its log. On failure the log names the uploads AP's
  error points at, by the YAML's file name or by a slot name it mentions, and the game
  returns to Locked.
- **Discard output** (Generated → Locked) deletes the output, so the admin can change
  uploads or generate again.
- **Cancel** (Generating → Locked): a job still queued is dropped; for one the worker has, the
  web service puts a `cancel` file in the job's folder, and the worker, which looks every
  second, kills the job. It is recorded as a failed run with the code `cancelled`.

**Nothing waits for ever:** an upload being checked, an apworld being tested and a generation
all end when their worker job is collected. If the job can't be queued (a full disk), they are
rejected or failed at once with `submit-failed`. A game's state and its generation run are
committed together, so neither is ever without the other. If it was lost while the web service was down,
they are settled as `interrupted` when it starts (`apsui/recovery.py`); jobs still queued,
running or waiting to be collected carry on.

## 4. Uploads and validation

### YAMLs — "level 1" checks (every upload)

1. The file parses as YAML. Multi-document files are allowed and give one slot per document.
2. `name` is present, at most 16 characters, and unique in the current game.
3. `game` exists, either as a built-in world or as an approved library apworld.
4. Every option exists for that game and every value is legal. Weighted options and
   triggers are allowed.
5. The total slot count stays under the admin's **max slots** setting. If `allow_quantity`
   is on, each document's quantity counts toward it.

Steps 3–4 import world code, so they run **in the worker** (the `validate-yaml` job,
#20). Decided while building it:

- **Every value that could be rolled is checked,** not just one roll: each key of a
  weighted option with a non-zero weight, each list item, then the option's own
  `verify()`. Archipelago's `roll_settings()` then runs 5 times, which also exercises
  triggers, linked options and `requires`.
- **The name must be one fixed string,** because a slot is logged in to by name (§6).
  Weighted names and templates (`%number%`, `%player%`, `{player}`, `{number}`) don't
  qualify: AP fills them in at generation, so the slot would end up named differently from
  the upload. Any `%`, `{` or `}` in a name is refused (#104).
- **A slot-name problem doesn't reject the file.** Weighted, template, too long,
  missing, reserved, already taken in this game, or used twice in the file: the upload
  waits as *needs a name*, with the reason and a suggested name for each slot. The admin
  either **types new names**, and the service edits only the `name:` entries of the YAML
  (comments and everything else stay as written) and checks the file again from scratch,
  or **cancels**, which rejects it so a fixed file has to be uploaded. Problems a new
  name can't fix (bad options, unknown game, slot limit) still reject outright.
- **Unknown option names are warnings, not errors,** as in Archipelago itself.
- **`quantity` above 1 is rejected** unless *Allow quantity* is on in the settings (#25);
  each of those slots then counts toward the slot limit. (With a fixed name, a quantity
  above 1 could never be unique anyway.)
- **Names and the slot limit are checked by the web service** when the job finishes, since
  they depend on the other uploads. Names are compared without case, as Archipelago does.
- **The accepted file is always the admin's own bytes,** kept in web-only storage while it
  is checked, never a copy back from the worker.
- **Lock waits for checks:** the game can't be locked while a file is still being checked
  or waiting for a name.

**No solo test generation.** Some YAMLs fail on their own but work in a full multiworld,
so a solo test would reject good uploads.

### Apworlds

1. **Static inspection (no code runs):** the file is a valid zip; its folder matches the
   file name; `archipelago.json` gives `game`, `world_version`, `minimum_ap_version`,
   `maximum_ap_version` and `authors`. It is checked against the pinned AP version and
   hashed with SHA-256.
2. **Pending:** a new apworld waits in a pending state. The admin setting is
   **manual approve** (default) or **auto-approve**.
3. **The admin sees, before approving:** the manifest fields, the file list, the hash,
   the uploader and the worker's import result.
   - If the apworld **replaces a built-in world**, it always needs manual approval, and
     the approval screen says so plainly.
4. **Worker import test:** the worker loads the world in isolation and records any errors.

Decided while building it (#21):

- **Static inspection rules** follow what AP 0.6.8 does when it loads a custom world, plus
  limits that keep a hostile zip cheap to look at: at most 64 MB, 256 MB unpacked and
  5000 entries; everything inside one folder named after the file, which must be a Python
  module name (`my_game.apworld` → `my_game/`, with its `__init__.py`); no absolute,
  `..` or symlinked paths; the manifest's `compatible_version` at most 7.
- **Only `game` is required in `archipelago.json`,** because AP 0.6.8 loads a world without
  the rest. The other fields are shown on the approval screen when present. The version
  range is checked against the pinned AP version (`APSUI_ARCHIPELAGO_VERSION`, set in the
  image), and again by AP itself in the import test.
- **A file that fails inspection or the import test is rejected,** not left for the admin:
  an apworld that can't load can't be used. The record stays, as the upload log (#23).
  The same bytes can't be uploaded twice while one copy is checking, pending or in the
  library; after a rejection they can be tried again.
- **The import test also checks that the world registers the game its manifest names.**
- **Replacing a built-in world (#77):** AP loads built-in worlds first and skips a custom
  apworld whose game is already loaded. So wherever AP loads worlds (the import test, YAML
  checks, generation, and MultiServer), the built-in folder of each game a supplied apworld
  replaces is hidden from AP's scan of its worlds folder before `worlds` is first imported
  (`apsui_worker.builtin_worlds`). AP then loads the apworld like any other custom world,
  and builds its data package from it.
  - Which folder holds which built-in game is only known by importing them all, so the
    image records it when it is built (`/opt/apsui/builtin-worlds.json`).
  - MultiServer is started through `apsui_server.multiserver`, which hides the built-ins and
    then runs `MultiServer.py` as if started directly. With no replacement it changes
    nothing.
  - A hidden built-in that other code imports by name is loaded anyway (three worlds import
    `worlds.alttp`). The import test also imports generation's own modules and rejects such
    an apworld (*"Archipelago loads its built-in … anyway"*); generation checks again and
    fails with `builtin-not-replaced`.
  - Generation reports which worlds came from apworlds (`custom_worlds`).
  - Rejected: unregistering the built-in after AP has loaded everything, as the first
    import test did. AP's data package is already built by then, and modules the built-in
    left behind stay imported.
- **The approval setting** (`manual` or `auto`) is on the settings page (#25);
  `APSUI_APWORLD_APPROVAL` is only its default. The uploader is always the admin in
  Alpha 1.
- **YAMLs can't use library apworlds yet:** picking a version and locking it is #22.

### The apworld library

- Approved apworlds go into a library and are reused, so the same file is never stored twice.
- Each entry is labelled `Game · official|custom · version · short hash`, for example
  `Hollow Knight · custom · v1.2.0 · a3f9c1`.
  - Two files with the same version number but different contents count as different
    versions, told apart by hash.
- When uploading a YAML, the player picks which library version their game uses.
- **A new game defaults to the official built-in world.** A custom apworld from an
  earlier game is never reused automatically.
- **The admin can take one out again** (its status becomes `removed`), unless the current game
  is locked to it or an upload is waiting on it. Archives hold their own copies, so they still
  restore; the same file can be uploaded and approved again.

### Version locking

Archipelago allows one world per game in a multiworld. So:

- The first accepted YAML for a game **locks that game to a version** for this multiworld.
- A later upload that picks a different version is rejected with a short error (4–10
  words), for example: *"Different game version already in use — contact the server
  admin."*
- The error code links to the full detail in the admin's upload log.
- **Admin override (Alpha 2):** the admin can change a game's locked version. The UI
  lists every slot whose YAML needs re-uploading for the new version.

Decided while building it (#22):

- **Which world a YAML is checked with,** for each game it uses: the library apworld
  picked with the upload, else the game's locked world, else the official built-in world.
  So once a game is locked to a custom apworld, later uploads get it without picking.
  The worker is given exactly those apworlds and reports which games actually loaded from
  them; a pick that didn't load is rejected (`world-not-loaded`).
- **The lock is checked when the check finishes,** against what the file was checked
  with, not when it is uploaded: two uploads can be checked at once, and the first to be
  accepted locks the game. The other gets `version-locked` and *"Different game version
  already in use — contact the server admin"*. A weighted `game:` locks every game it
  could roll.
- **Removing the last YAML that uses a game unlocks it.**
- **Official worlds are labelled with the Archipelago version** (`APQuest · official ·
  AP 0.6.8`): they ship with it, and the web service can't import them to read their own
  version.
- **A custom version of a built-in game is picked like any other apworld** (#77); the
  upload form marks it *replaces the built-in*.
- **`two-versions`:** one upload can't pick two apworlds for the same game.

Admin override, decided while building it (#34):

- **The admin changes a locked game's version** from the World versions badges on the
  Admin tab: any approved library apworld for that game, or the official built-in world.
  Only while uploads are Open (unlock first), so what gets generated stays settled.
- **Every YAML using the game is checked again at once** (conne's decision,
  2026-10-18): accepted ones and ones waiting for a name go back to the worker with the
  new version, their slots freed meanwhile. The lock remembers which (`rechecked`) and
  when; the Admin tab lists the ones that fail, which are the slots that have to upload
  again. A file that was mid-check when the version changed is still checked against the
  old one, and gets `version-locked`.

### Upload logs (admin)

Every upload (YAML, apworld, and later ROM) gets a log entry containing:

- who uploaded it, when, and the file hash;
- every check and its result;
- the full error and traceback from the worker.

Users only ever see the short error.

Decided while building it (#23):

- **The log is built from what each upload already records:** the upload row, the
  worker's per-document results, the rename history, and its worker job (the full error,
  traceback and the tail of the job's log). Nothing extra is stored, and rejected or
  removed uploads keep their records.
- **Each entry lists its checks in order,** each with a status (ok, failed, warning or
  waiting), a one-line message and the full detail where there is one. YAML: stored,
  parse, each document (warnings included), slot names and renames, custom apworlds,
  result. Apworld: static inspection, import test, built-in replacement, result.
- **A rename checks the file again with a new job;** the entry shows the latest job, and
  the renames are listed with the reasons they were needed.
- **Error codes link to the entry:** in the admin's upload lists, the code after a short
  error opens that upload's log. Entries are addressed as `<kind>-<id>`.
- **"Who" is the admin, or `player` with the client address** for uploads from the
  Player tab (#33).

### Player uploads (Alpha 2, #33)

Decided with conne (2026-10-18) and while building it:

- **Behind an admin setting, *Anyone can upload*, on by default.** While the game is Open,
  players upload YAMLs and apworlds on the Player tab, and they get every check the
  admin's uploads get. Off, or once the game is locked, the Player tab doesn't offer it
  and the API refuses (`player-uploads-off`, `uploads-closed`).
- **Players' apworlds wait for the admin** after their automatic checks, whatever the
  admin's own approval setting. A separate setting, *Players' apworlds*, approves them
  automatically; picking it shows a warning that an apworld is Python code running on the
  server. A built-in replacement always waits.
- **Players have no account; each upload returns a receipt,** a random token their browser
  keeps (localStorage). app.db keeps only its SHA-256. With it, and only with it, a player
  sees that upload's status and short error (never the worker's detail), gives new slot
  names when asked, or withdraws it while uploads are open. Receipts are sent in POST
  bodies, so they stay out of URLs and proxy logs.
- **The library a player can pick from** is the approved apworlds and the versions the
  game is already locked to (`/api/player/library`); the slot names already taken are
  shown too, since a new one has to differ.
- **Limits per client address:** 30 YAMLs per 10 minutes, 5 apworlds per hour; and at most
  10 players' apworlds checking or waiting for the admin at once (`too-many-waiting`).
- **Request size is checked before the body is read,** on every API route
  (`apsui/body_limits.py`: 65 MB for an apworld, 17 MB for a piece of a backup, 1 MB for the
  rest; 411 without a `Content-Length`). FastAPI parses a body before it checks the login,
  and Starlette spools uploads to disk, so anyone could otherwise fill the memory or disk.
- **The admin's lists mark players' files** (`player`, with the address on hover), and the
  upload log records who and from where.

## 5. Running the server

### Start / Stop / Save, decided while building it (#24)

- **The supervisor drives MultiServer through its own console** on stdin: Save sends
  `/save`, and Stop sends `/save` then `/exit`, which MultiServer handles in order. A
  server that hasn't exited after 30 seconds is terminated, then killed. So no
  Archipelago connection is needed for these; the relay socket for the observer feed and
  slot logins comes with #27 and #30.
- **After a restart of the host or the server service,** the game is still Running but
  MultiServer isn't up. **It starts again by itself** from the save (`apsui/keeper.py`), as it
  does after a crash, unless the admin turns off *Start again by itself* (conne's decision,
  2026-12-23: a setting, on by default). The web service checks every 5 seconds. A server
  that stopped when idle stays stopped, since the admin asked for that. The second and third
  tries wait 15 and 60 seconds; after three it stays down until the admin presses Start, and
  ten minutes up clears the count. Each try is in the audit log, by `automatic`. Start on the
  Admin tab always works too (#97).
- **MultiServer starts without Archipelago's default files** (`Players`, sprites, Lua
  scripts), which Archipelago copies into its user folder at every start. It has no use for
  them, and with SELinux the copies carry a label only the container that made them may use:
  the one that replaced it in an update couldn't write over them, and MultiServer crashed.
- **The supervisor reads MultiServer's output whatever its shape:** a line longer than its
  buffer is read in pieces, since MultiServer would block on a full pipe if reading stopped.
- **MultiServer is started with `--host 0.0.0.0`** and the game port, on the one
  `AP_<seed>.zip` in `/data/game/output/`. The save file is written beside it, so
  Discard output also discards the save.
- **Before each start, the web service copies exactly the game's locked custom apworlds**
  into `/data/game/ap/Archipelago/worlds/`, the server's custom worlds folder
  (`XDG_DATA_HOME=/data/game/ap`). Nothing else from the library reaches the server. One
  for a built-in game replaces the built-in world (§4, #77), and the server log says so.
- **Server states:** stopped, starting (loading worlds and the multidata, until
  MultiServer logs "Hosting game at"), running, stopping, crashed. A crash keeps the
  game Running and shows MultiServer's last lines; Stop then clears it and returns to
  Generated. MultiServer's output is kept in `/data/game/logs/server.log`.
- **Start and Stop are game actions** (`POST /api/game/start`, `/stop`); Save is
  `POST /api/server/save`. If the supervisor isn't answering, nothing changes and the
  admin gets a 503.
- **One operation at a time (#94):** the supervisor runs start, stop, save and command
  one after another, so a second Start (a double click, two admin tabs) finds the first
  MultiServer alive and is refused with `already-running`, rather than launching another
  on the same port.


### Admin console and command assistance

- A free-text console still accepts any command, typed by hand.
- **Assistance covers every server command**, not only `/send`:
  1. Pick a command from a dropdown.
  2. Each argument gets the right input: player, item, location, number or text.
  3. Player, item and location inputs are **searchable lists** built from the data
     package of the multiworld currently running. They update when a new game is
     generated.
- **The command list is generated automatically** from the pinned AP version's command
  handlers, then given a hand-maintained map of argument types. This keeps it correct
  when AP is upgraded.
- Decided while building it (#26):
  - **Sending:** `POST /api/server/command` sends one line to MultiServer's console on
    stdin, exactly as if typed there (a `/command`, or chat as the server). The
    supervisor takes a single printable line of up to 1000 characters, only while the
    server is running, so a newline can't smuggle in a second command. `/exit` is
    refused in favour of Stop, which saves first. The output goes to MultiServer's log;
    showing it live is the feed (#27).
  - **The catalog is built into the image** by parsing, not importing, the pinned
    `MultiServer.py`: `ServerCommandProcessor`'s commands as AP's `CommandMeta` collects
    them, each with its help text, whether it takes its text raw, and its arguments
    (default, and whether one takes the rest of the line). The hand-maintained map in
    `apsui_server/commands.py` says which arguments are players, items, locations,
    numbers or server options (`/option`'s names come from `Context.simple_options`). A
    mapped argument that no longer exists fails the image build. Refused commands aren't
    offered.
  - **The names come from generation:** the generate job writes each slot's name and
    game, and each game's item and location names (its data package), as `names.json`.
    The web service parses it strictly and keeps it beside the output zip, so it goes
    with the output. Without it the game still runs, and those arguments are free text.
  - **The built line follows AP's own parsing:** a command's words are split as a shell
    would (`shlex`), so a name with spaces is quoted; a raw command gets the rest of the
    line as it is, so nothing is quoted.
  - The searchable lists show the first 100 matches as you type, so a game with
    thousands of items stays quick. The up and down arrows recall the last 20 lines sent
    (in the page, not saved).

### Server feed (decided in #6: hybrid)

- **Admin console and admin feed:** the server process's stdout, streamed live.
  - It is the only source that includes command output, for example `/players`.
  - It is **admin-only**, because it contains the room password and the passwords of
    refused login attempts.
- **Player feed (Alpha 2) and slot views:** the AP protocol.
  - The backend holds one observer connection (tag `Tracker`). Item sends are broadcast
    to the whole team, structured, with item flags.
  - The flags let the UI highlight progression, useful and trap items, and later drive
    Discord's "important items".
- **Accepted:** every Tracker connection is announced to all players ("X tracking … has
  joined"), including in their game clients. Universal Tracker and PopTracker behave the
  same way.
- Decided while building the admin feed (#27):
  - **The web service follows `logs/server.log`,** which the supervisor appends
    MultiServer's output to, and streams it over a WebSocket (`/api/server/feed`): the
    last 500 lines first, then each line as it is written (checked twice a second). A
    log that is truncated, replaced or removed starts over. MultiServer runs with
    `--logtime`, so its logged lines carry timestamps; command output it prints directly
    (`/players`) doesn't.
  - **Same-origin only:** browsers let any page open a WebSocket anywhere, so one whose
    `Origin` isn't this host is refused, since the feed holds the room password. Clients
    that aren't browsers send no `Origin` and are let in, like the rest of the Alpha 1
    admin API. A reverse proxy must pass the `Host` header through (Caddy, Nginx Proxy
    Manager and Traefik do by default).
  - The page keeps the last 2000 lines, follows the newest unless the admin scrolls up,
    and reconnects after 2 seconds.
- Decided while building the player feed (#35):
  - **One observer connection** (`apsui.player_feed`), as the game's first slot with the
    `Tracker` tag and the room password from the settings, collects MultiServer's
    PrintJSON messages. It opens when a logged-in player first asks for the feed, and
    closes after 30 minutes nobody looks, when the server stops, or for a new game.
  - **Only what every player already sees** in their own client: item sends, `/send`
    cheats, chat, server chat, joins and parts, goals, releases, collects, countdowns,
    and the untyped notices MultiServer broadcasts to everyone (in AP 0.6.8 its console's
    `/send` is one: *Cheat console: sending …*, shown as `Notice`). Hints, tutorials,
    command results and the one untyped message AP sends a single client (a compression
    warning) are addressed to the observer's own slot, so they are dropped: one slot's
    hints never reach the others.
  - **Rendered as parts** (player, item with its flags, location, text), names from the
    data package. The last 500 entries are kept, numbered; the slot view's **Server feed**
    tab polls for new ones every 3 seconds (`/api/slot/feed?after=`), and needs a slot
    login like the rest of the slot view.

### Spoiler log

- The admin can view or download it.
- It always shows an "Are you sure?" prompt first.
- Decided while building it (#28): it is `AP_<seed>_Spoiler.txt` at the top of the output
  zip, read straight out of it; no other entry is. The UI only asks whether one exists
  (and its size) until the admin confirms, since the admin may be playing too. The viewer
  has a line filter for finding one item or location; logs over 5 MB are offered as a
  download only. Responses are `Cache-Control: no-store`. A game generated without a
  spoiler has no button.

### host.yaml settings (decided in #9)

⚡ = applied live with `/option`; everything else applies at the next start or generation.

- **Server:**
  - room `password` ⚡ and `server_password` ⚡
  - `release_mode` ⚡, `collect_mode` ⚡, `remaining_mode` ⚡, `countdown_mode` ⚡
  - `hint_cost` ⚡, `location_check_points` ⚡
  - `disable_item_cheat` ⚡ (**our default: true**, so `!getitem` is off; AP's default has it on)
  - `compatibility` ⚡
  - `auto_shutdown` (shown as "stopped (idle)")
  - `port`
- **Generation:** `spoiler`, `race`, `plando_options` (checkboxes), `panic_method`
- **Advanced section:**
  - `loglevel`
  - `log_network` (with a warning: very large logs)
  - `allow_quantity` (each slot's quantity counts toward **max slots**)
- **Hidden, set by the backend:**
  - `host` (bind all; also stops the public-IP lookup)
  - file paths: `multidata`, `savefile`, `output_path`, `player_files_path`, `weights_file_path`,
    `meta_file_path`
  - `players` (inferred from the uploads)
  - `disable_save` (always false)
  - `logtime` (always on, so the feed has timestamps)
- **Belong to Future features:**
  - per-game sections (ROM paths) go with ROM uploads
  - `meta.yaml` goes with generation presets
- Decided while building it (#25):
  - **Stored in app.db,** validated (each choice from AP's own list, numbers in range,
    passwords a single line, and never `none`, `null`, `""` or `''`, which `/option`
    reads as *no password*, #96), with AP's defaults except `disable_item_cheat`. The upload
    rules from §4 join them: the **slot limit** and **apworld approval**, whose install
    environment variables (`APSUI_MAX_SLOTS`, `APSUI_APWORLD_APPROVAL`) are now only the
    defaults.
  - **The server reads them from host.yaml:** before each start, the web service writes
    the server settings as `server_options` into the server's own Archipelago user folder
    (`/data/game/ap/Archipelago/host.yaml`, where a read-only install looks), and
    removes any `options.yaml` there, which AP would read first. MultiServer takes its
    defaults from it; the supervisor's own flags (`--host`, `--port`, `--logtime`) still
    win.
  - **Live ⚡ settings** that change while the server runs are also sent as `/option`
    lines through the console (#26), and the page says which reached the server. Two
    spellings differ from host.yaml's: `disable_item_cheat` is `/option item_cheat` (the
    inverse), and `auto-enabled` is sent as `auto_enabled`, which `/option` accepts and
    AP reads the same way.
  - **Generation settings** go into each generate job's parameters; `panic_method`,
    which AP reads only from host.yaml, is written to the job's own user folder. The YAML
    checks use the same plando options.
  - **`auto_shutdown`:** when MultiServer stops itself after its idle time ("Shutting
    down due to inactivity", exit 0), the server shows as *idle*, not crashed. **Start**
    then resumes it from the save without leaving Running (#97), as it does for a crashed
    server: the web service re-writes host.yaml and the locked worlds and asks the
    supervisor to start again.
  - **Stored settings are checked one by one when read (#95):** a value that no longer
    validates after an update (a dropped choice, a narrowed range, a renamed key) falls
    back to its default, and only that one. The Settings page lists the ones that did,
    until the admin saves.
  - **`port` is shown by the install, not set here:** under Compose the container's port
    is fixed and the published one is `APSUI_GAME_PORT` (README); LXC (#14) can revisit.

### Patch files

- After generation, each slot's patch or mod file (`.apz5` and similar) can be downloaded.
- **Alpha 1:** admin only. **Alpha 2:** each player can download their own slot's files.
- Decided while building the player side (#36): a player logged in to a slot (§6) sees
  their own files on the slot view (`/api/slot/patches`), matched by slot name as the
  admin's list labels them, and can download only those.
- Decided while building it (#29): the files are read straight out of the output zip,
  one at a time or all together as a zip streamed while it is built; nothing is unpacked
  to disk. Worlds name them `AP_<seed>_P<n>_<name>.<ext>` (most) or `AP-<seed>-P<n>-<name>`
  (Factorio's mod and a few others); entries matching either, for this game's seed, are
  listed with their slot, and only listed entries can be downloaded. The multidata and
  the spoiler log never match (the spoiler viewer is #28).

### Test server (Beta)

- A throwaway copy of the generated output, with its own save file, run alongside the
  live server without touching it.
- The port defaults to the live port + 1 (`38282`); the admin can set a different one.
- It is wiped when stopped.

### Scheduled start (Beta)

- The admin sets either a delay ("in 5 minutes") or a date and time, in the server's
  timezone (an admin setting). Times are stored in UTC.
- The UI shows the countdown in the server's timezone and in the viewer's local time.
- **Countdown modes** (admin's choice):
  - **Open:** players can join at any time; AP's in-game countdown runs.
  - **Restricted:** the server refuses players until 10 seconds remain, then opens and
    runs AP's countdown for the final 10 seconds.
- The countdown is always visible in the UI.

## 6. Player side

### Slot login

- **The login is the slot name plus the server password**, which is the same trust
  model AP itself uses.
  - Here "server password" means the room's connection password (`password` in
    `server_options`), **not** AP's admin `server_password`.
- **It works whether or not a server password is set.** With no password, anyone who
  knows a slot name can view that slot, just as anyone could connect to it in AP.
- **One login is one slot** for now. Logging in once for several slots is a Future item
  (see ROADMAP).
- **Credentials are checked against the running AP server** over the AP protocol, so the
  web app never stores its own copy of slot credentials.
  - **While the server is stopped** there is no slot view and no login: the player sees a
    page saying the server is stopped and to reach out to the admin (conne's decision,
    2026-10-11). It picks up again by itself once the server is back.

### Slot view

| Panel | Content |
|---|---|
| Received items | Items this slot has received |
| Unreceived items | Items for this slot that are still in the multiworld somewhere. **Where they are is not shown** |
| Unchecked locations | Locations in this slot's world not yet checked. **What they hold is not shown** |
| Hints | Every hint involving this slot: found or not, and who holds it |

**No spoilers, ever,** except through hints the player paid for.

The tracker data comes from an AP-protocol connection made as that slot with the
`Tracker` tag. It uses the official protocol, never AP's internal files.

Decided while building it (#30):

- **The login is a real connection:** `Connect` as the slot with the `Tracker` tag and no
  game, through the relay socket. MultiServer's own answer decides (`InvalidSlot`,
  `InvalidPassword`); with no room password set, any password passes, as in AP. Names
  are matched exactly, as MultiServer does.
- **Sessions live in the web service's memory:** a random token in a cookie (`HttpOnly`,
  `SameSite=Strict`, path `/api/slot`, `Secure` behind HTTPS), the slot name and the
  password the player typed, never written to disk. A web restart logs players out; a
  session ends after 12 idle hours, or when a new game is generated (it is bound to the
  seed). Logins are limited to 10 a minute per client address.
- **One connection per slot,** shared by its sessions, closed after 10 idle minutes and
  opened again on the next view. Each new one is announced to every player ("Knight
  (Team #1) tracking … has joined"), and like any tracker it marks a slot that never
  connected as *connected*. If the password stops working (changed live), the session
  ends.
- **The view is polled** every 3 seconds; the connection keeps it current in between
  (`ReceivedItems`, `RoomUpdate`, and `SetNotify` on the slot's hints and status).
- **Unreceived items** need the slot's whole item pool, which only generation knows: the
  generate job writes `slot_items.json` (each slot's items by name, count and flags,
  never where), kept beside the output like `names.json`. The view subtracts what the
  slot has received. **It follows the room's `!remaining` setting** (conne's decision,
  2026-10-11): *enabled* shows the list, *goal* (AP's default) once the slot has reached
  its goal, *disabled* never.
- **Unchecked locations** are the slot's `missing_locations`, by name; what they hold is
  never asked for (no `LocationScouts`).
- **Everything MultiServer sends is untrusted** (it runs apworld code): messages are
  limited to 64 MB and read field by field.

### Player commands (Beta)

- Players can run `!hint`, `!release`, `!collect`, `!remaining`, etc. from the UI.
- What is allowed is decided by the server's own settings, not by this app.

## 7. Admin side

- **Alpha 1 had no admin login:** the admin tab was open to anyone who could reach the UI.
- **Alpha 2:** one default admin account, `admin`. Decided while building it (#32):
  - **First login:** whoever opens Admin first sets the password, no setup code (conne's
    decision, 2026-10-18). The setup screen says so, and how to take it back. Until it is
    set, the admin pages show nothing but that screen.
  - **Override from a shell:** `apsui-admin set-password` (`docker compose exec web …`, or
    as root in the LXC, where a wrapper runs it as `apsui-web`) sets a new password and
    ends every session: the way back in after a forgotten password, or from someone who
    claimed the install first. Shell access to the host already means access to app.db.
  - **Everything but the player pages needs it:** every API route except `/api/health`,
    `/api/whats-new`, `/api/player/*`, `/api/slot/*` and
    `/api/admin/{session,setup,login,logout}` goes through
    `require_admin`; the server feed's WebSocket is closed with 1008 without it. Admin,
    Settings and Health show the setup or the login until the admin is logged in, and go
    back to the login when a request finds the session gone.
  - **Passwords** are hashed with the standard library's scrypt (n=2^16, r=8, p=1, about
    64 MB and 0.2 s), salted, compared in constant time; 8 to 1024 characters.
  - **Sessions** are a random token in the `apsui_admin` cookie (`HttpOnly`,
    `SameSite=Strict`, path `/api`, `Secure` behind HTTPS); app.db keeps only its SHA-256,
    so a restart doesn't log the admin out. A session ends after 7 days unused or 30 days
    in all, at logout, or when the password changes (every other session from the admin
    pages; all of them from the shell).
  - **Logins** are limited to 10 a minute per client address and 30 a minute in all.
  - The health page is behind the login too, so the warning about an unset password is
    the setup screen itself, the README and the LXC install's closing message.
- **Beta:** the default admin can add more admins, each with a role that limits what
  they can do.
- **Audit log (Alpha 2):** every admin action, with who did it and when. Decided while
  building it (#37):
  - **Recorded by middleware** (`apsui.audit`), so no route can be missed: every request
    that changes something and came from a logged-in admin, the admin login routes
    (refused logins too, with no actor), opening the spoiler log, and `apsui-admin`
    (actor `shell`). Reads aren't recorded.
  - **Each entry:** when, who, the action (the route, with a label), the target from the
    path (`apworld 3`), facts the route adds (file names, slot names, a console line,
    which settings changed and from what to what), the HTTP status, and the client
    address. **Never a password:** settings record `password: changed`, and a console
    `/option password …` is stored as `••••`.
  - **Kept 90 days, at most 20 000 entries**, pruned as new ones are written. At most 2 000
    of them are refused logins, and logins turned away by the rate limit aren't recorded:
    anyone can cause those, so they mustn't push the admin's own actions out.
  - **The Audit log tab** lists them newest first, 50 at a time, filtered by action,
    refused or failed only, or text in the target and detail.
- **Health page (Alpha 1):** whether each service is up, ports, disk use, the AP version,
  and the isolation mode.
  - Decided while building it (#31): the web service judges the worker by its heartbeat
    file (down after 30 seconds of silence) and shows the job queue, and the server by
    the supervisor's answer on the control socket. The containers can't see their own
    published ports or how they are isolated, so Compose passes them in
    (`APSUI_PUBLIC_WEB_PORT`, `APSUI_PUBLIC_GAME_PORT`, `APSUI_ISOLATION=compose`).
    Anything other than `compose` or `lxc` shows a reduced-isolation warning; a plain
    development run is `none`.
- **Backup and restore (Alpha 2):** the app database, library and archives. Decided while
  building it (#38):
  - **A backup is one zip in `data/backups/`:** a consistent snapshot of app.db (SQLite's
    backup API, while the app runs), the library, files waiting in `uploads/`, the current
    game's `yamls/`, `output/` and `logs/`, and the archives unless the admin leaves them
    out. `backup.json` lists each file's size and SHA-256 and the app, Archipelago and
    database versions. Only regular files are copied, never through a symlink.
  - **Made in the background,** kept until deleted, downloadable. One that fails says why on
    the Backups tab; what an interrupted one leaves behind is cleared at the next start. No
    restore starts while one is being made. A backup file is
    uploaded in pieces of up to 16 MB (8 MB from the page), so a reverse proxy's body
    limit doesn't matter, then checked before it is listed.
  - **Restore** refuses while the server runs, a generation is under way, or the worker
    has jobs. It makes a safety backup of the current state first (`…-before-restore`,
    without archives), checks every file against the manifest before touching anything,
    then copies the database into the live one in place (SQLite's backup API again),
    migrates it, and replaces the folders. The API answers 503 `restoring` meanwhile.
  - **What stays as it is now:** the admin's password and logins, and the audit log; a
    restore mustn't lock the admin out or rewind the record of who did what. Players are
    logged out of their slots.
  - **What can't resume is settled:** checks under way are rejected as `interrupted`, a
    generation under way failed, a Generating game is Locked and a Running one Generated.
  - **A backup from a newer version** (a database revision this one doesn't know) is
    refused; an older one is migrated. A backup without archives leaves the archives as
    they are.

## 8. Networking and security

- **The web UI is HTTPS by design.** The app serves plain HTTP behind the user's reverse
  proxy (Nginx Proxy Manager, Caddy, Traefik). The README gives setups for each.
- **Game traffic is separate from web traffic.** AP clients connect directly to the
  server port (`38281`), not through the web UI.
  - **LAN games:** plain `ws://` is fine.
  - **Internet games:** `wss://` using AP's own certificate options is recommended.
    This needs verifying against 0.6.8.
- **Cloudflare Tunnel is out of scope for the game port.** AP's standard client uses
  `ws://` and port 38281 by default, so players would have to type `wss://host:443`, and
  clients not written in Python vary. Cloudflare's free plan also caps request bodies at
  100 MB. Tunnelling the web UI is still fine.
- **Uploads are sent in chunks**, so large files work behind proxies with body-size limits.
- **ROMs (Future):** admin approval only, with no auto-approve. ROMs are never served to
  players, and users must supply their own legally obtained copies.

### Requests from other websites (security fix, 2026-10-11)

The admin's browser can reach the UI, so any page it opens can send requests there too:
forms and `fetch()` POST anywhere without a CORS preflight, uploads included. Middleware
in front of the whole web app (`apsui.same_origin`) therefore:

- **Answers only to known host names.** Otherwise DNS rebinding makes an attacker's page
  same-origin with the UI, free to read it (passwords, spoiler) as well as write to it.
  - IP addresses, `localhost` and the reserved local suffixes (`.localhost`, `.local`,
    `.home.arpa`, `.internal`) always pass: public DNS never answers for them.
  - Other names go in `APSUI_ALLOWED_HOSTS`. `*` turns the check off, and the health page
    then warns.
  - `.lan` and dotless names aren't assumed local. Neither is reserved, and DNS search
    domains can make a dotless name public.
- **Refuses unsafe methods and WebSocket handshakes from another origin.**
  - `Sec-Fetch-Site` decides when present: `same-origin` and `none` pass.
  - Browsers send it only to HTTPS and localhost, so on a plain-HTTP install `Origin`
    decides. It is compared with `Host` including the port, and `null` is refused.
  - Requests with neither header come from clients that aren't browsers, and pass.
- **Forbids framing** (`X-Frame-Options: DENY`, `frame-ancestors 'none'`), since clicks
  inside a frame are same-origin.

Rejected:

- **A required custom header** (to force a CORS preflight): it adds nothing to the above
  in current browsers, doesn't help against rebinding, and breaks curl and scripts.
- **CSRF tokens:** before admin login there were no sessions to bind them to.

Admin login (#32) keeps the guard: its cookie is `SameSite=Strict`, and the guard still
covers the login form and the player pages. That pair stands in for CSRF tokens.

## 9. Installation targets

| Target | Alpha 1 |
|---|---|
| Docker Compose | Primary. One `docker compose up -d` |
| Proxmox LXC | A script run **inside** a fresh Debian LXC. It installs the same three services as systemd units |
| Proxmox host one-liner (creates the LXC) | Future |

The README covers installation, first run, reverse proxy and HTTPS, ports, upgrades,
backups and uninstalling.

### The LXC install, decided while building it (#14)

- **`lxc/install.sh`, run as root inside the container,** installs from source: the repo at a
  git ref (`--ref`, default `main`), Archipelago at the Dockerfile's `AP_VERSION`, Python 3.12
  through uv (as the image), and the UI built with a Node.js download that is removed
  afterwards. uv and Node are checked against their published SHA-256 sums. The image's own
  `docker/install-archipelago.sh` installs AP's requirements, so both installs get the same.
- **The same layout as the image:** `/opt/apsui` (web venv, UI, command catalog, built-in
  world map), `/opt/archipelago` and `/opt/archipelago-venv`, all owned by root and read-only
  to the services.
- **The same separation as the Compose volumes,** by user and group instead of mounts:

  | Folder | Owner, mode | Who |
  |---|---|---|
  | `/var/lib/apsui/data` | `apsui-web`, 0700 | web only (database, library, archives, uploads) |
  | `/var/lib/apsui/game` | `apsui-web:apsui-game`, 2770 | web and server |
  | `/var/lib/apsui/jobs` | `apsui-web:apsui-jobs`, 2770 | web and worker |
  | `/run/apsui` | `apsui-server:apsui-game`, 0770 | the sockets: server, and web through the group |

  Every service runs with `UMask=0007`, so what one writes the other can read. The game
  folder is set apart with `APSUI_GAME_DIR` (the web service reads it too now).
- **systemd does the sandboxing:** all three have `NoNewPrivileges`, `ProtectSystem=strict`
  with only their own folders writable, `ProtectHome`, `PrivateTmp`, `PrivateDevices`, and
  memory and task limits (web 512M, worker 2G and 2 CPUs, server 1G, as in Compose). The
  worker adds `DynamicUser` (a throwaway user) and `PrivateNetwork` (no network at all).
  The container needs nesting for these, which Proxmox turns on for unprivileged ones.
- **Settings** are `/etc/apsui/apsui.env`, written once and kept; what the install itself
  sets (the AP version, the installed ref) is `/opt/apsui/install.env`.
- **Upgrade is running the script again.** It refuses while the game is running or
  generating, builds everything it can before stopping the services, moves the old install
  aside rather than deleting it, and puts it back if the rest fails. A venv can't be moved,
  so the venvs are built in place. `--uninstall` removes the install and keeps the data;
  `--purge` deletes that too.
- The health page shows `lxc` isolation, and the ports the services listen on.
