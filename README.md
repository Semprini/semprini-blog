# Blogging system for [semprini.me](https://semprini.me)

# Boilerplate for nginx, docker and postgres with Let's Encrypt on docker-compose

`init-letsencrypt.sh` fetches and ensures the renewal of a Let’s
Encrypt certificate for one or multiple domains in a docker-compose
setup with nginx.

## Installation
1. [Install docker-compose](https://docs.docker.com/compose/install/#install-compose).

2. Clone this repository: `git clone https://github.com/wmnnd/nginx-certbot.git .`

3. Modify configuration:
- Add domains and email addresses to init-letsencrypt.sh
- Replace all occurrences of example.org with primary domain (the first one you added to init-letsencrypt.sh) in data/nginx/app.conf

4. Run the init script:

        ./init-letsencrypt.sh

5. Run the server:

        docker-compose up

## Kurgan narration

The `narrator` worker can read posts with VoxCPM2, a cloned voice rendered for free on The Kurgan.
The service, its errors and its voices are described in `the_kurgan/docs/blog-voxcpm2-provider.md`.
Existing recordings keep playing, and new ones carry the word timings that highlighting and the
avatar's mouth need.

**On the server.** Put these in `~/semprini-blog/.env.narrator`, which only the narrator reads (not
`.env.prod`, which the public web process shares). The secret is `SEMPRINI_NARRATOR_SECRET` in
`~/semprini-core/core_stack/.env`.

```
KURGAN_SPEECH_URL=https://hw.semprini.me
KURGAN_SPEECH_CLIENT_SECRET=...
```

**On the Kurgan PC itself**, no secret is needed. Queue a narration, then:

```bash
KURGAN_SPEECH_URL=http://127.0.0.1:8080 python manage.py render_narrations
```

**Choosing the voice.** In Wagtail add a `Voice` with its own key (`semprini-hastings-v2`), engine
`voxcpm2` and, as the engine voice ID, a voice Kurgan holds (`hastings-v2`). Give each recording its
own `Voice`: clips are cached against it. The delivery sliders belong to ElevenLabs and do nothing here.
Make the new voice the site default when it should read new posts; a post that names a voice keeps it.

**Keeping the accent steady.** Every section of a post is generated on its own, so a weak sample lets
the accent wander from one to the next. `hastings` (10 seconds, no transcript) turned American on
short sections. `hastings-v2` (36 seconds, with an exact transcript) holds its English accent far
better. Give a new voice a sample of 30 seconds or more and the exact words spoken in it, then listen
to a post's shortest sections first: they drift the most.

If the PC is off or its GPU is busy, the job stays queued and is tried again every five minutes.
