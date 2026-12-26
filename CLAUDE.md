# semprini-blog — Claude Instructions

## What this is

`semprini.me` — a Wagtail 7.4 / Django 6 blog with **puput** grafted in as the blog engine,
plus a first-party `devcast` app adding dev-project pages, narrated audio posts and animated
diagrams.

Depends on the **semprini-core** stack (`/home/paul/Dev/semprini-core`) being up first: it owns
Traefik, Keycloak and the `semprini_internal` Docker network this stack joins as `external`.

## Deployment

**A job is not finished until it is live on semprini.me.** When a change is complete, push it
live without waiting to be asked: dump the database, `sync-to-host.sh --deploy`, publish static
to S3, apply any content the change needs in production (a diagram script, a snippet, a page
edit), then verify on the live site. Downtime from a restart is fine. Local tests passing is not
done.

**Host:** `ubuntu@192.168.1.39` — Semprini-Core, the home PC that runs semprini-core (since 2026-12-04; Lightsail is deleted),
x86_64. SSH by key, no `~/.ssh/config` entry needed. Traefik (from semprini-core) fronts it;
the web container binds `172.17.0.1:8000` only.

**The host is not a git checkout.** Code flows laptop → host by rsync:

```bash
./infra/sync-to-host.sh            # sync only, prints the follow-up commands
./infra/sync-to-host.sh --deploy   # sync, rebuild web+narrator, restart, wait for gunicorn
```

**From the Windows PC** there is no `rsync` in Git Bash, and WSL's does not know the host's key.
Send the files you changed over SSH, then run the script's rebuild step by hand:

```bash
F="app/static/js/avatar.js CLAUDE.md"      # the files you changed, relative to the repo root
tar cf - --owner=0 --group=0 --mode=u=rw,go=r $F \
  | ssh ubuntu@192.168.1.39 'cd ~/semprini-blog && tar xf - --no-same-owner --no-overwrite-dir'
sha1sum $F | sed 's/ \*/  /' | ssh ubuntu@192.168.1.39 'cd ~/semprini-blog && sha1sum -c -'
ssh ubuntu@192.168.1.39 'cd ~/semprini-blog && docker compose build web narrator \
  && docker compose up -d web narrator'
```

That `--mode` drops the executable bit, so send `*.sh` files another way.

Then, **always**, because static is served from S3 and not by Django:

```bash
ssh ubuntu@192.168.1.39 'cd ~/semprini-blog && docker run --rm --env-file .env.prod.db \
  -e STATIC_DIR=/app/static_collected -v "$PWD/upload_static_s3.py:/tmp/upload_static_s3.py:ro" \
  --entrypoint python semprini-blog-web /tmp/upload_static_s3.py'
```

This runs the uploader inside the freshly built image, which holds both the static files and
`boto3`. Running it on the host directly does not work as `ubuntu`: that user has no `boto3`, and
`data/static_collected/` belongs to `paul`.

### Five things that will catch you out

1. **Python deps come from `app/requirements.txt`, not `pyproject.toml`.** The Dockerfile
   `pip install -r /requirements.txt`. Adding a dependency to `pyproject.toml` alone changes
   nothing in the container — it must go in both. Most of it is unpinned, so **a rebuild can
   upgrade packages you did not touch** (2026-12-24 took `python-dateutil` from 2.9 to 4.0).
   Check the site's pages after every rebuild, not only the change you made.
2. **Static is served from S3**, `STATIC_URL=https://s3.ap-southeast-2.amazonaws.com/semprini.me/static/`.
   `collectstatic` runs at *image build* time into `/app/static_collected` inside the container.
   Nothing publishes it. New JS/CSS 404s in the browser until the upload above is run.
   `data/static_collected/` on the host is an old staging copy and is no longer used.
3. **Migrations run in the container's CMD**, so `docker compose up -d web` applies them. That
   makes a restart a schema change. **Take a dump first:**
   ```bash
   ssh ubuntu@192.168.1.39 'docker exec semprini-blog-db-1 sh -c \
     "pg_dump -U \$POSTGRES_USER -d \$POSTGRES_DB" | gzip > ~/snapshots/semprini-blog-$(date -u +%Y%m%dT%H%M%SZ).sql.gz'
   ```
4. **The host is authoritative for secrets and data.** `.env.prod`, `.env.prod.db`,
   `.env.narrator`, `data/postgres18_data/`, `data/media/`, `data/backup/` are excluded from the sync. Pushing
   the laptop's copies over them reverts rotated credentials or destroys live data.
5. `manage.py check` should report **no issues**. The 8 treebeard/puput warnings it used to show went
   away with Wagtail 7.4.5, so a new one is yours.

### Verifying a deploy

```bash
ssh ubuntu@192.168.1.39 'cd ~/semprini-blog && docker compose ps \
  && docker exec semprini-blog-web-1 python manage.py showmigrations devcast | tail -3'
curl -s -o /dev/null -w "%{http_code}\n" https://semprini.me/
# each static file you changed should match its live copy
curl -s https://s3.ap-southeast-2.amazonaws.com/semprini.me/static/js/avatar.js | sha1sum
sha1sum < app/static/js/avatar.js
```

## Architecture

- **puput graft.** `devcast.conf.page_base()` resolves `DEVCAST_PAGE_BASE` to
  `puput.models.EntryPage`, so devcast page types inherit the blog's URLs, feeds, archives and
  comments. This is set before the first migration and cannot change afterwards.
- **`devcast` is written to be extractable** into `wagtail-devcast`. It reads settings only
  through `devcast/conf.py` and never imports `semprini`, `feedback` or `search` directly.
  Keep it that way. See `docs/devcast-design.md` §10.
- **Blocks carry a narration contract.** Every block in `devcast/blocks.py` implements
  `narration_text()`, returning what a speech engine should read or `""` to be skipped. A new
  block that omits it silently breaks the audio pipeline.
- **Narration audio is rendered by the `narrator` container**, not in the request cycle. Two
  engines: ElevenLabs (paid, `ELEVEN_LABS_API_KEY`) and VoxCPM2 on The Kurgan (free, but the PC has
  to be on; see `README.md`). Kurgan's secret goes in `.env.narrator`, which web never sees.
- **Code is never narrated.** `ProseBlock.narration_text()` strips fenced code from the Markdown
  *source* before rendering, then strips `<pre>` from the HTML as a backstop for indented code.
  Source-level stripping is what catches a fence indented inside a list item (the renderer leaves
  it as ordinary text) and an unclosed fence (never becomes a `<pre>` at all). Inline `` `code` ``
  *is* still read — "the `body` field" should say "the body field".
- **Code blocks are highlighted server-side by Pygments.** wagtail-markdown already runs the
  `codehilite` extension; without Pygments it emits a bare `<pre><code>` and Bootstrap 3's
  `pre{background:#f5f5f5}` / `code{color:#c7254e}` take over, which is grey-on-white with pink
  text. `app/static/css/codehilite.css` is generated from Pygments' `native` theme (regenerate
  with the one-liner in its header) and re-grounded on `#141414`.

### Sign-in and permissions — Keycloak decides

Visitors sign in through Keycloak (`app/oidc_backend.py`). Permissions come **only** from roles
on the `semprini-blog` Keycloak client, and every login rebuilds them:

| Client role | Grants |
|---|---|
| `superuser` | `is_superuser` and `is_staff` |
| `wagtail_admin` | `is_staff` |
| `wagtail_editor` | Editors group |
| `wagtail_moderator` | Moderators group |

Every other group is removed at login, and realm roles are ignored. Other apps use realm roles
too (`superuser` means edit rights in conk), so holding one must grant nothing here. A GitHub
visitor gets only the realm `guest` role, so they get nothing.

- **Grant access in Keycloak, not the Wagtail admin.** A group or the admin flag set by hand on
  an OIDC user lasts only until their next login. Before the backend synced groups, the GitHub
  user `semprini` kept moderator access for ten days through hand-set groups while holding only
  `guest` in Keycloak.
- The local `admin` superuser signs in with a password at `/admin/login/`
  (ModelBackend) and is not touched by the sync. It is the break-glass account.
- The login's token exchange calls `auth.semprini.me`, which only resolves to something
  reachable on `semprini_internal`; `web` must stay on that network (see `docker-compose.yml`).
- Tests: `cd app && ../.venv/bin/python manage.py test test_oidc_backend`.

### Rich text vs StreamField — this matters

puput `EntryPage` bodies are **Draftail rich text**, not StreamFields. Existing blog posts
(entry 69 and friends) therefore **cannot host a StreamField block**. Anything that must be
insertable into an ordinary post has to be a **rich text embed type**, the way images are:
`<embed embedtype="diagram" id="3"/>`, registered in `devcast/wagtail_hooks.py`.

Only `AudioEntryPage.sections` and `DevProjectPage.showcase` are StreamFields.

## Diagrams (animated draw.io exports)

Designed in `docs/devcast-design.md` §6; validated by the trial in `examples/data-architecture/`
whose `FINDINGS.md` is the reference for anything UI-shaped.

- `devcast/svgtools.py` — sanitise → strip raster labels → pin colour scheme → wrap camera group
  → index. Runs once on `Diagram.save()`, never at render time.
- **Uploaded SVG becomes live DOM** in a logged-out reader's browser (it has to be inlined to be
  animatable). The sanitiser is an allowlist over a parsed tree — never regex over a string, and
  never at render time.
- `app/static/js/diagram.js` — one paused GSAP timeline per figure, playhead driven from
  outside. GSAP is **vendored** at `app/static/js/gsap.min.js` (resolved via `import.meta.url`,
  so it works from S3) and injected only when a page actually has an animated diagram.

### Adding a diagram — the whole process

Everything one diagram needs lives on **one snippet**. There is no zip, and nothing goes in
Documents.

1. **Snippets → Diagrams → Add.** Upload the `.svg` export. Add the `.drawio` too if you have it:
   it is the only thing that names the connectors, which are unlabelled in the SVG. Save.
   Sanitising, indexing and the camera wrap all run on save.
2. **Read the Targets panel** that appears after saving. It lists every shape and connector with
   the key a script may name. Half of them have no label of their own, so this list is the only
   way to know what the ids are.
3. **Paste an animation script** into the Script field (JSON, validated on save — it rejects
   unknown targets rather than silently rendering a still diagram). Leave it empty for a still
   diagram, which is a perfectly good outcome.
4. **Put it on a page.** Ordinary puput posts: the **Diagram** button in the rich text toolbar.
   Narrated `AudioEntryPage`s: the **Diagram** block in `sections` — *not* the rich-text embed,
   because those pages render `sections` and ignore `body`.

`manage.py import_diagram <svg> --title … --model … --page … --script …` does steps 1–3 from
files, which is how the example was loaded.

**On a narrated page the diagram follows the voice.** `DiagramBlock.narration_text()` returns the
step captions, so the audio speaks them; `diagram.js` then matches each caption against the word
timings in the cue track and starts that step exactly where it is spoken. `script["speed"]` only
governs standalone playback — when narration drives it, the voice sets the pace.

**Outstanding:** the script is raw JSON, not the step-builder of §6 — no target dropdown, no
preview. The Draftail chooser (`devcast/static/devcast/js/diagram-chooser.js`) is the one piece
never exercised in a browser. Animating the real "Data Products E2E" needs an SVG export of it;
entry 69 currently shows the Concept diagram under that name.

## Local development

SQLite by default, so no containers needed:

```bash
cd app && ../.venv/bin/python manage.py migrate && ../.venv/bin/python manage.py runserver
```

Point at a scratch database with `SQL_DATABASE=/tmp/x.sqlite3` rather than using `app/db.sqlite3`,
which is a real local dev database.

The 3D avatar is generated, not hand-modelled — `data/blender_scripts/build_avatar.py` rebuilds
`semprini_avatar.glb` and `data/Semprini_rigged.blend` from `data/Semprini.blend` (about a minute):

```bash
blender -b data/Semprini.blend --factory-startup --python data/blender_scripts/build_avatar.py \
  -- data/Semprini_rigged.blend app/static/models/glb/semprini_avatar.glb
```

Only the head comes from the source model. `teddy_body.py` sculpts the body and paws,
`teddy_paint.py` colours them to match the head's baked light, and `teddy_fur.py` grows the fur
(its constants at the top set how coarse or smooth it is). `teddy_mouth.py` cuts the mouth: a jaw,
a tongue and five lip shapes, which `lipsync.js` drives from a narration's word timings. His small
slanting mouth at rest is part of the character, so check it survives any change there. Hand edits to `Semprini_rigged.blend`
are lost on the next build. The joint positions are frozen: `avatar.js` authors its gestures, and
which way each paw faces (`palm`, `fingers`), against them. Blender's preview lighting is not the
site's, so judge changes to colour or materials in the browser.

`data/Semprini_sculpt.blend` is a terminal
branch for hand-sculpting and is *not* regenerable from it.

## Key docs

- `docs/devcast-design.md` — the design for both devcast content types and §6 diagrams
- `examples/README.md` and `examples/data-architecture/FINDINGS.md` — the diagram trial
- `../semprini-core/docs/dns-records.md` — the authoritative host/IP record
- `../semprini-core/CLAUDE.md` — the core stack, its networks and startup order
