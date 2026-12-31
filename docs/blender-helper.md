# Blender helper

A small, locked-down service that turns one 3D file into four pictures, a list of measurements and a `.glb`.
SQAG's own `.glb` reader (`webapp/model_intake.py`, `read_design`) then reads that `.glb`, so every 3D
format ends in the same design evidence as a design package or a bare `.glb`.

Status: built and tested in CI, and run beside an app only by the steps of the
[release runbook](internal-uat-coolify-deploy.md), each with the owner's own OK. The staff analysis job calls it when `SQAG_BLENDER_HELPER_URL` and
`SQAG_BLENDER_HELPER_SIGNING_KEY` are both set, never in the request thread; staff cannot add a 3D file on the page yet,
and the Quotation API's `create` does not call it. How it runs on a server is below
(On a server).

## What it takes and gives back

| Format | Read by | Units |
| --- | --- | --- |
| `.blend` (Blender 4.5 and newer files, plain or compressed) | `open_mainfile`, scripts off | Known from the scene's unit system and scale; `NONE` counts as unknown |
| `.fbx` (binary) | Blender's C++ FBX importer | Known: the importer applies the file's own unit scale |
| `.3ds` | `io_scene_3ds` add-on (pinned, reviewed below) | Unknown: the format states none |
| `.obj` | Blender's OBJ importer | Unknown: the format states none |
| `.glb` | Blender's glTF importer | Metres by definition |

The type is checked from the file's first bytes against the type the caller declared; a mismatch is refused.
Text `.fbx`, `.gltf` with outside files, `.dae`, `.max`, `.skp`, `.usd` and `.stl` are not taken.

For every file the helper loads it into an empty Blender, moves its objects into a new scene of its own,
measures every drawn object (world-space size, Blender axes: x width, y depth, z up), exports a `.glb` (glTF's
+Y up, modifiers applied, no cameras, lights, animation or extras), then renders four views (front, left and right three-quarter, top) framed to the
model's bounds: Cycles on the CPU, 8 samples with the fast denoiser, 1600 x 1067 JPEG at quality 85.

Where the file states its unit, the measurements and the `.glb` are in metres. The scene itself stays in the file's
own unit, so copies placed from a collection, also inside another placed collection or with an offset of the
collection's own, keep their size and place whatever the unit, and so do objects hung from such a copy.

Measurements, the `.glb` and the pictures all hold what the file's own scene renders: collections excluded from
its active view layer stay out (nested ones too), and so do objects and collections switched off for rendering,
even when they show in the viewport. Something hidden only in the viewport still renders, so it is measured and
shown, and so are instances of a collection that is itself excluded (a common way to place one part many times).
Inside such a placed copy the same holds: parts and collections switched off for rendering stay out, a placed copy
of a switched-off collection stays out whole, and a shown part stays in when its parent is switched off or is not in
the placed collection. Loose points, loose edges and lines without thickness are not drawn, so they are not measured.
Nor is a thing hidden from the camera only (Ray Visibility, Camera), or what it places: a picture shows it at most in a
mirror, through glass or by its shadow. The same holds for a thing set to Shadow Catcher, often a large ground, of which a
picture shows only the shadow on it, and for the objects of a collection set to Indirect Only in the active view layer;
a copy of such a collection placed elsewhere does show, so it counts. All this is how Cycles, which makes the helper's
pictures, sees a file. Other engines ask less: EEVEE only whether a thing itself is hidden from the camera, not what places
it, and Workbench nothing. In a file that renders with one of them such things are left out as well, and it is noted
`parts_missing` when its own render shows them.

A thing set to Holdout is measured and exported as any other, but the helper's pictures show a hole there: the file is noted
`parts_missing`, whatever engine it renders with. Cycles, which makes the pictures, goes by the setting of the scene's own
object and by that of a collection it stands in, so of a placed copy by those of what places it. EEVEE also goes by the
setting of the copied thing itself: a file that renders with it is noted for that too, as its own render shows the hole.
A Holdout node in the material of something drawn cuts the same hole, in the pictures and in the file's own render with
Cycles or EEVEE, so that has the same note, whatever engine the file renders with. The node must be in use: linked and not
muted, nor in a muted node group. A group that is linked to nothing counts, as it can hold the material's own output. Not
asked is how much of the hole shows: a file where the node is mixed in at nothing, or where no face has the material, is
noted for nothing.

Some settings are in a file twice, once for working in it and once for rendering: whether a modifier is on, how fine
Subdivision is, how many steps a Screw takes, how smooth a curve or metaball is, how many particles show. The sizes and
the `.glb` use those for rendering, as the pictures do (`show_only_what_renders`). Adaptive Subdivision, which would
smooth the pictures alone, is switched off, and a patch of a surface hidden while editing it counts. A part that was being
edited when the file was saved is taken out of that first, as Blender lists it without a face until then. A part that
stays in such a mode is noted `parts_missing`. A key frame or driver on one of these settings is worked out again after
the helper has set it, so such a file is noted `parts_missing`. Settings in a linked file are left as they are; when that
file is not here, as is usual, the note is `linked_file_missing`.

A shape is often finer for rendering than while working: each step of Subdivision has 4 times the faces. So the `.glb` and
the memory needed can be larger than the file looks, and such a file may be refused as `output_too_large` or
`out_of_memory`. The helper does not fall back to the rough shape: its sizes would not be those in the pictures.

Blender's exporter follows other rules than a render, so it never sees the file's own objects. `convert.py` takes the
list Blender draws from and builds a scene of its own from it: a plain mesh for each shape at its place and an empty for
each thing that only holds others, under the file's own names and in the order the exporter gives the file's own objects
(the app numbers parts in that order). So a text, a metaball, or a copy made by a collection, Geometry Nodes, particles or
an object's corners or faces, also one inside another, is in the `.glb` once, where it is drawn. Objects that share a mesh,
text or curve share it there too, unless a modifier or shape key makes one its own; so do the curve a text follows and a
parent that bends it (an armature or lattice). A child that shows only
as copies on corners or faces is not there a second time as itself; that child's own child is, because Blender draws it.
A shape that leans (a turned part of a stretched one) takes two nodes, one inside the other. Lights, cameras and copies
of a collection that draws nothing are left out by name too; what hangs from one moves up to the next thing above it. So
is a shape of which nothing is left when it renders, and one that only holds or places such shapes: no picture shows it.

Not in the `.glb`: hair, point clouds, volumes and particle strands, which have no faces, and copies past what the app
reads of a `.glb`: 20,000 nodes and 4 MiB of scene description (`MAX_NODES` and `MAX_DESCRIPTION`, the same as the app's
own limits). Copies are cut from the end of the biggest crowd first, so grass over a floor goes before any part of a
placed counter, also when each blade stands on a copy that no camera sees, and the scene's own objects are never cut. All
of it still shows in the pictures and counts in the measurements, and the answer is noted `parts_missing`. What is not in
the `.glb` anyway does not count towards the limit.

Three things can be another size in the pictures than while measuring, so a file with one has the same note: a material
that really moves the surface (Displacement, not Bump Only; also when its output stands in a node group) on something
drawn; an object that stands on another's particles (Particle Instance) of which only some show while working, when
they stand still or are baked; and Geometry Nodes that ask for the active camera, which is another one for each
picture, or for a camera's view (Camera Info).

Three rare constructions have the same note, because Blender does not say which shapes belong together and a part may be
measured without some of its own: an object that does not show itself (Show Instancer off) and stands on another object's
corners or faces, unless it is an empty without a modifier (one that places nothing has the note for nothing); an object
that places things inside a collection that Geometry Nodes places whole; and moving particles that place objects and of
which only some show while working. Without a note: where Geometry Nodes places an object several times as one group, what
hangs from that object in the file hangs from what places the group instead, at its own place and size. Blender never draws
a metaball inside a placed collection, so one there is neither measured nor noted.

The app compares the overall size in the facts with the one it reads from the `.glb`: when a side differs by more
than 1 cm and more than 1%, it refuses the answer (`model_incomplete`, cause `answer_size`) instead of using either,
and tells staff to send a `.glb` export or the design package: the same file would fail again.

## Calling it

`blender_helper/client.py` is the reference client (standard library only).

`POST /v1/convert` with the file as the body and:

| Header | Value |
| --- | --- |
| `X-Helper-Kind` | `blend`, `fbx`, `3ds`, `obj` or `glb` |
| `X-Helper-Time` | Unix seconds; refused when more than 120 s from the helper's clock |
| `X-Helper-Nonce` | 32 random hex digits, new for every request |
| `X-Helper-Signature` | Hex HMAC-SHA256 with the shared key over `sqag-helper-v2`, time, nonce, kind and the body's SHA-256 hex, joined by newlines |
| `Content-Length` | Required; chunked bodies are refused |

A signature is accepted once, and only inside its 120 s window: the helper stops reading a body that is
still arriving when the window closes, checks the window again after the body, and remembers each used
signature for as long as its window is open, also one stamped ahead of the helper's clock. The nonce makes each request's signature its own, so the same
file sent twice in one second is converted twice; only a copied request is refused as a replay.

How long to wait: one conversion runs (at most 600 s) and two wait, so a file the helper has taken can need
three conversions' time. The app's deadline covers that (`DEADLINE_SECONDS` in `webapp/design_converter.py`:
3 x 600 s plus 180 s for sending and reading, 33 minutes), so a waiting file is not given up while the helper
still converts it; a fourth file is refused at once as `busy`. A helper run with a longer `HELPER_TIME_LIMIT` or
more `HELPER_MAX_WAITING` than the defaults needs `HELPER_SECONDS` and `HELPER_PLACES` there raised with it. The
client stops at its deadline whatever the helper sends, on Linux and Windows alike, and refuses an answer that
ends early or closes the connection (`Connection: close` or HTTP/1.0: the helper sends neither).

The answer is JSON:

- `kind`, `blender` (the pinned version).
- `facts`: `units` (`known`, `scale_to_metres`), `size` (overall, metres), `counts` (objects, triangles),
  `objects` (up to 500: name, type, size, up to 16 plain custom properties), `notes` (codes such as
  `units_unknown`, `linked_file_missing`, `image_file_missing`, `text_file_missing`, `objects_truncated`,
  `parts_missing`).
  At most 1 MiB: when a file's facts are larger (many objects with long non-ASCII names or properties),
  custom properties are left out first, from the end of the list, then objects from the end, and
  `objects_truncated` is noted; `counts.objects` stays the real count. Rebuilt by the service from what
  Blender wrote: names are cut to 120 characters, control characters removed, numbers bounded. Still
  untrusted input for the app.
- `views`: four `{name, mime: image/jpeg, data: base64}`, each at most 1 MiB.
- `glb`: base64, at most 64 MiB.
- `stats`: `seconds`, `cpu_seconds`, `peak_memory_bytes` for the Blender process.

Refusals are `{"error": code, "message": plain text}` and never echo file content:

| Code | Status | When |
| --- | --- | --- |
| `bad_request` | 400 | Missing or malformed headers (the nonce included), chunked body, short body |
| `unauthorised` | 401 | Bad, expired or reused signature, or a body still arriving when the signature's window closes |
| `not_found` | 404 | Any other path |
| `too_large` | 413 | Body over the input cap (checked before the body is read) |
| `wrong_kind` | 415 | First bytes do not match the declared kind |
| `unreadable` | 422 | Blender could not open the file, or its outputs failed the checks |
| `nothing_to_show` | 422 | Nothing measurable in the file |
| `too_slow` | 422 | Time limit reached; the whole process group is killed |
| `out_of_memory` | 422 | Blender was killed by the memory cap |
| `output_too_large` | 422 | A picture, the `.glb` or a written file passed its cap |
| `busy` | 503 | One conversion running and the waiting slots full (a client that asks first, with `Expect: 100-continue`, hears it before sending the body; once told to go on, its place is held for it) |
| `failed` | 500 | Anything unexpected (fixed message) |

`GET /healthz` answers `{"ok": true, "blender": "5.2.6"}`.

Settings (environment): `HELPER_SIGNING_KEY` (required, at least 32 characters), `HELPER_MAX_INPUT_BYTES`
(default 128 MiB), `HELPER_TIME_LIMIT` (600 s), `HELPER_THREADS` (2), `HELPER_MAX_WAITING` (2),
`HELPER_PORT` (8080).

## Controls for untrusted files

| Threat | Control | Test |
| --- | --- | --- |
| Scripts in a `.blend` (registered text blocks, Python drivers) | `blender -b -Y --factory-startup --offline-mode`, `open_mainfile(use_scripts=False)` | Container: `hostile.blend` leaves no canary file; the positive control with `-y` writes them |
| Scripts that run with auto-run off (Freestyle style modules) and render-time writes (compositor File Output nodes) | The file's scenes are never rendered: objects move to a new scene, every other scene is removed, Freestyle, compositing, the sequencer and OSL are off in every scene | Same test: Freestyle and compositor canaries appear only in the control |
| Links to outside files (`.blend` libraries, pictures, external texts, `.mtl`) | The container holds only Blender, the helper and the one file; no host folders are mounted; missing links are noted by code, paths never echoed | Container: `linked.blend` loads the 50 m host object, picture and text in the control, nothing in the helper |
| Network | Internal-only network shared with the app alone (in tests: a Docker `--internal` network) | Container: connect and DNS fail from the helper, succeed from the default network (control) |
| Secrets | Only the signing key; Blender runs with a minimal environment (no key); the service is marked non-dumpable so same-user processes cannot read its environment or memory | Unit: Blender's environment; container: `/proc/1/environ` and `/proc/1/mem` unreadable as the helper user |
| Resource use | 2 CPU, 4 GiB, 256 processes (container); one conversion at a time, 2 waiting; 600 s limit with a process-group kill; per-process file-size (256 MiB), open-file (256) and core-dump (0) limits; Blender is the first choice of the out-of-memory killer | Unit: each limit with a fake Blender; container: 1 MiB input cap, 5 s time limit, and a small `.blend` that needs about three times the 4 GiB cap once opened (the container's own out-of-memory count must rise) |
| Leftover processes or files between conversions | Each conversion gets new folders that are deleted afterwards, and every other process of the helper user is killed after each conversion | Unit: the stray-process sweep; container: a process started as the helper user is gone after one conversion while the service lives on, and no Blender process is left after a kill |
| Crashing importers | A fresh Blender per file, non-root user, read-only system disk; a crash is a refusal, never a retry | Container: an unreadable `.blend` is refused |
| Outputs from a possibly compromised Blender | Facts rebuilt and bounded; pictures must be JPEG within 1 MiB, the model a `.glb` within 64 MiB, no symbolic links; the app's own `.glb` reader checks the model again | Unit: each output check |
| Third-party code | Blender 5.2.6 LTS and the add-on pinned by SHA-256 in `blender_helper/dist.lock`, checked at fetch and again in the image build; base image pinned by digest on one literal `FROM` line | CI builds from the lock; unit: the Dockerfile names its base image once, literally, with a digest |

Logs are one content-free line per request (`helper status=... result=... cause=... bytes=... seconds=...`):
no file names, object names or content. `cause` appears on refusals that have one: a fixed code naming the
check that failed (for example `blender_exit_3`, `blender_signal_11`, `facts_invalid`, `view_not_jpeg`,
`output_missing`, `expired`, `replay`, `body_too_slow`) or, for `failed`, the error's class name only, never
its message. Blender's own output stays in the job folder and is deleted with it.

## Runtime flags

`deploy/blender-helper/compose.yaml` holds the flags the helper runs with. The container tests start it with the same
ones (`HELPER_RUN_FLAGS` in `tests/test_blender_helper_container.py`; a test keeps the two in step):
`--read-only`, a 1 GiB in-memory `/scratch` owned by user 10001, `--cap-drop ALL`,
`--security-opt no-new-privileges`, `--pids-limit 256`, `--cpus 2`, `--memory 4g --memory-swap 4g`,
on an `--internal` network with the app. The image itself runs as user 10001.

Three more rules the code depends on:

- No health check inside the container. Anything run inside the container runs as the helper user with the
  container's environment, `HELPER_SIGNING_KEY` included, where Blender could read it, and is killed by the
  stray-process sweep after each conversion. So the compose file has none; ask from the app's place instead
  (`GET /healthz`).
- `HELPER_SIGNING_KEY` is a runtime variable only, never a build variable: build variables stay in the
  image's layers and history.
- No init process (`init: true`, `--init`): the service itself must be process 1, the non-dumpable process
  that holds the key. An init process holding the environment as process 1 would be readable by other
  processes of the helper user (inference from how Linux marks processes; not tested).

## On a server

The helper is not a Coolify resource. Coolify gives every service of a stack a network with internet and all the
settings of that stack, so a script on the server starts the helper with plain Docker Compose instead
(`scripts/blender_helper_host.sh`: `start`, `check`, `stop`). Each app has a helper, a network and a key of its own:
`rehearsal`, `rehearsal-copy` and `live`, listed in `deploy/blender-helper/instances.txt`.

The network, `sqag-blender-helper-<name>`:

- It is internal: no internet and no names from outside.
- It is `isolated`: the server itself has no IPv4 address on it, and containers there have no IPv6. On a network that is only internal, a container still
  reaches the services that run on the server. This needs Docker 28 or newer; `start` refuses an older one.
- It has no free address. The helper and the app name theirs, and the only address Docker may hand out is reserved.
  Coolify's proxy joins every network of every container Coolify manages each time it starts, and here that fails, which
  the proxy ignores. Whoever names an address can still join, so `check` tells who is there.

`check` compares the running helper with a container it makes from the compose file, never starts and removes again. It
fails on another flag, image, setting or network and on anyone on the network but the helper and one app, and names what
differs, never a value. It runs nothing inside the helper. `start` looks at the network and who is on it before it
replaces a helper, so one that works is left alone when something is wrong there.

A `start` that was cut off while it replaced the helper can leave two of them. `check` then says "there is not exactly
one helper", and `start --keep-key` refuses, because nobody knows which key each has. Run `set_blender_helper_key.py`
again: it clears both away and makes one with a new key; then deploy the app. If it names a container that does not
belong on the network, take that away first: the same command again would only name it again. `stop` and
`stop --remove` work with two as well.

The key is made by `scripts/set_blender_helper_key.py` on the laptop. It starts the helper with it over ssh and writes
the address and the key to that one app in Coolify. The key is kept nowhere else and cannot be looked up: for a helper
that has to be made anew, run the script again and deploy the app. A stopped helper keeps its key
(`stop`, then `start --keep-key`). After a restart of the server or of Docker a helper that was running comes back by
itself with its key, one that was stopped stays stopped until `start --keep-key`, and `check` passes as before,
also after an update of Docker.

`scripts/check_blender_helper.py` sends one made-up file the way the app does, with the app's own settings, and prints
the size, the notes, the time and the memory.

Two things to know:

- Delete the app before its helper's network (`stop --remove` refuses the other order). While an app names a network that
  is gone, Coolify makes a plain one of that name when its proxy starts, with internet; `start` refuses to use that one.
- `docker network inspect` shows the addresses 10.213.47.0 to 10.213.47.23. They are private to the server and are the
  same on every server; another network there with the same range makes `start` fail.

### An early try on the test server

These steps try the helper alone, outside a release (a release has its own steps in the runbook): one image, one helper with its network, and the check with
made-up models. No app is made or changed and Coolify is not used. Every step on the server needs the owner's OK for
this list. `<sha>` is the full commit, `<short>` its first 7 characters.

1. On the laptop, in a clean worktree of the commit, make the two inputs and copy them to the server:

   ```bash
   bash scripts/build_internal_image.sh archive --commit <sha> --out <folder>
   python scripts/fetch_blender_helper_dist.py <folder>/blender-dist
   ```

   Copy `<folder>` to `/root/sqag-helper-try` on the server, and `scripts/build_internal_image.sh` into it.

2. On the server, look before starting: Docker 28 or newer, BuildKit, at least 6 GB of free memory and 10 GB of free
   disk, and no address of the helper in use.

   ```bash
   docker version --format '{{.Server.Version}}'; docker buildx version; nproc; free -g; df -h /var/lib/docker
   ip route | grep '10\.213\.47\.' || echo "addresses free"
   ```

3. Build the image and the six models (the `sha256` is in the archive's JSON line). Keep `image_id` from the last line.

   ```bash
   cd /root/sqag-helper-try
   bash build_internal_image.sh build-helper --commit <sha> --tar <the archive> --tar-sha256 <hex> --dist blender-dist
   ```

4. Start one helper and a container in the app's place, all in one shell. The key stays in that shell's memory.

   ```bash
   cd /root/sqag-helper-build-<short>
   IMAGE=sha256:<image id>
   export SQAG_BLENDER_HELPER_URL=http://blender-helper:8080
   export SQAG_BLENDER_HELPER_SIGNING_KEY="$(openssl rand -base64 48 | tr '+/' '-_')"
   printf '%s\n' "$SQAG_BLENDER_HELPER_SIGNING_KEY" | bash scripts/blender_helper_host.sh start --instance rehearsal --image "$IMAGE"
   docker run -d --name sqag-rehearsal-helper-try --network sqag-blender-helper-rehearsal --ip 10.213.47.3 \
     --label com.docker.compose.service=quote-rehearsal --read-only --cap-drop ALL --security-opt no-new-privileges \
     --memory 2g -e SQAG_BLENDER_HELPER_URL -e SQAG_BLENDER_HELPER_SIGNING_KEY -v "$PWD:/app:ro" \
     --entrypoint /bin/sleep "$IMAGE" 7200
   ```

5. Send the models, one after the other, then check. Each must end with `"result": "read"`, 4 pictures and the booth's
   size: 6 x 3 x 2.55 m with 9 parts, but 6 x 3 x 2.5 m with 8 parts for `booth.3ds` (its exporter leaves the largest
   shape out). The time and the memory in each line are the server's own numbers.

   ```bash
   for model in booth.blend booth.fbx booth.obj booth.3ds booth.glb booth_heavy.blend; do
     docker exec -i sqag-rehearsal-helper-try /usr/local/bin/sqag-python -B /app/scripts/check_blender_helper.py "$model" < "models/$model"
   done
   bash scripts/blender_helper_host.sh check --instance rehearsal --image "$IMAGE"
   ```

   While one converts, open live and the other sites from the laptop: they must answer as before.

6. Remove what the try made, and nothing else:

   ```bash
   docker rm -f sqag-rehearsal-helper-try
   bash scripts/blender_helper_host.sh stop --instance rehearsal --remove
   unset SQAG_BLENDER_HELPER_SIGNING_KEY
   cd /root && docker image rm "sqag-blender-helper:<sha>"
   rm -r /root/sqag-helper-build-<short> /root/sqag-helper-build-<short>.build.log /root/sqag-helper-try
   ```

What the try leaves open, because it has no Coolify app: that Coolify keeps the app's fixed address on this network, that
its proxy starts as before with it there, and that the settings reach the app. Steps 3 and 7 of the runbook show those.

## Pinned outside files

`blender_helper/dist.lock` lists each file's SHA-256, name and address:

- Blender 5.2.6 LTS for Linux x64 from download.blender.org, or one of its mirrors (below); the hash matches blender.org's published
  `blender-5.2.6.sha256`. 5.2 opens the design tool's Blender 5.2 files.
- `io_scene_3ds` 3.0.2 ("Autodesk 3D Studio (.3ds)", maintainer Sebastian Sille, GPL-3.0-or-later) from
  extensions.blender.org, hash as listed by the extensions site. Reviewed on 2 Dec 2026 before use: four files
  (`__init__.py`, `import_3ds.py`, `export_3ds.py`, `blender_manifest.toml`); no network, subprocess, `eval`
  or `exec` (`importlib` only reloads its own two modules); the importer opens only the given file and pictures by name next to it (the helper
  turns picture search off); its manifest asks only for file access. Known limit: its exporter skips objects
  with more than 65,535 array items.
- Base image `debian:trixie-slim` by multi-arch digest (in the Dockerfile).

`scripts/fetch_blender_helper_dist.py` downloads into a folder and checks every hash; CI caches that folder.
download.blender.org turns some of GitHub's machines away (HTTP 403 on every path), so the script then asks the
public mirrors named in it (`MIRRORS`) for the same file. The hash decides: a file that does not match fails at once,
wherever it came from, and so does an address that says the file does not exist.
A plain `docker build blender_helper` downloads and checks them itself, from the addresses in `dist.lock` only.

### Updating them

The helper opens untrusted files with Blender's own libraries, so patch releases matter.

- Weekly check: the `Blender helper updates` workflow (`scripts/check_blender_helper_updates.py`, Mondays or by
  hand) compares the Blender and add-on pins in `dist.lock` with Blender's release tags and the extensions site's
  list. It opens one tracking issue for a newer patch in the pinned series, a newer add-on, a blocked add-on or a
  pinned version no longer listed, and comments there when that changes. It changes no pin and does not report a
  new Blender series; the steps below are still done by hand. Details: `docs/current-cicd-status.md`, Blender
  Helper Updates.
- Base image: Dependabot's weekly `docker` entry for `/blender_helper` reads the Dockerfile's one literal
  `FROM debian:trixie-slim@sha256:... AS base` line and opens a pull request with the new digest. The first such
  pull request goes to the owner for review, not to auto-merge, to confirm Dependabot reads the file and the
  `Blender helper` CI job rebuilds and passes on it. Dependency auto-merge merges only updates Dependabot
  marks as semver patch or minor; a new digest for the same `trixie-slim` tag has no version number, so it
  waits for the owner.
- Blender: for a new patch in the pinned series (5.2.x), take the file name, address and SHA-256 from
  download.blender.org and its published `blender-<version>.sha256`, update the `dist.lock` line and the
  version in the Dockerfile (tarball and folder names, `BLENDER_VERSION`), this page and the tests'
  expected version; the `Blender helper` CI job then rebuilds from the lock and runs every container test.
  A new minor or major series also needs `convert.py` checked against Blender's API changes.
- Add-on: for a new `autodesk_3ds_format` version on extensions.blender.org, read its source changes first
  (no network, subprocess, `eval` or `exec`; it opens only the given file), then update its `dist.lock`
  line with the hash the extensions site lists, the Dockerfile's file name, and this page.

Licence: Blender is GPL. Running it as a separate internal service is internal use; `convert.py` calls
Blender's Python API and is not distributed.

## Measurements

Render time and memory of `booth.blend` are measured by the container tests on every run (helper capped at 2 CPU and
4 GiB; the other formats hold the same booth and convert with small pictures there, for time) and published in the `Blender helper` CI job summary; `_logs/blender-helper/measurements.json` holds
the numbers of a local run. Test booth: 9 parts, 36,576 triangles, one small packed picture, 4 views.

First recorded run, 2 Dec 2026, local Docker Desktop (Windows host, Linux engine), helper capped at 2 CPU:

| File | Wall time | CPU time | Peak memory (Blender) |
| --- | --- | --- | --- |
| `booth.blend` | 67 s | 128 s | 1,610 MiB |
| `booth_cm.blend` (centimetres, compressed) | 73 s | 140 s | 1,612 MiB |
| `booth.fbx` | 74 s | 139 s | 1,616 MiB |
| `booth.obj` | 84 s | 158 s | 1,609 MiB |
| `booth.3ds` (8 parts; see the add-on limit) | 63 s | 118 s | 1,594 MiB |
| `booth.glb` | 76 s | 144 s | 1,630 MiB |

About 15 s per view; loading, measuring and the `.glb` export take a few seconds. Peak memory is mostly
Blender and Cycles themselves, so the 4 GiB cap leaves room for larger booths. The peak counts Blender's own
program files, which the kernel can drop and reload under pressure, so the test booth sits near a 1 GiB cap:
refused there locally and in one CI run, not in another. The memory-cap test therefore uses a file that needs
about three times the 4 GiB cap (20 subdivided objects of about 600 MiB each, killed in about 30 s).
For comparison, 16 samples with the default denoiser took about 43 s per view on the same machine.
Real design files with large textures or millions of triangles will take longer; the 600 s limit refuses
anything slower. These are test-machine numbers, not the server's: the server's own numbers are
measured in each release (runbook, step 8.2).

## Files

- `blender_helper/Dockerfile`, `dist.lock`: the image.
- `blender_helper/service.py`: HTTP service, admission, limits, output checks.
- `blender_helper/convert.py`: the script Blender runs for one file.
- `blender_helper/client.py`: signing client.
- `scripts/fetch_blender_helper_dist.py`: downloads and checks the pinned files.
- `scripts/build_internal_image.sh build-helper`: builds the image on the server and makes the made-up models.
- `deploy/blender-helper/`: `compose.yaml` (how the helper runs) and `instances.txt` (which helpers there are).
- `scripts/blender_helper_host.sh`: starts, checks and stops a helper on the server.
- `scripts/set_blender_helper_key.py`: gives a helper and its app the same new key.
- `scripts/check_blender_helper.py`: sends one made-up file through the app's own path.
- `scripts/check_blender_helper_updates.py`: the weekly check for newer, blocked or pulled pins.
- Tests: `tests/test_blender_helper_service.py` (no Blender), `tests/test_blender_helper_container.py`
  (real image), fixture scripts in `tests/blender_helper/`, `tests/test_fetch_blender_helper_dist.py`
  (the download), `tests/test_check_blender_helper_updates.py` (the weekly check), `tests/test_build_internal_image.py`,
  `tests/test_blender_helper_host.py`, `tests/test_set_blender_helper_key.py` and `tests/test_check_blender_helper.py`
  (the server's scripts, without Docker).
