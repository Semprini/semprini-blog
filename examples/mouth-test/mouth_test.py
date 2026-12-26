"""A short narration for trying out the avatar's mouth, paid for once.

    python examples/mouth-test/mouth_test.py load     # put it on a local page
    python examples/mouth-test/mouth_test.py render   # re-join the stored clips, free

``render`` calls ElevenLabs only for a clip that is missing from ``clips/``, and only when
given ``--buy``. Local development only: it refuses to run with DEBUG off.
"""

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLIPS = HERE / "clips"
AUDIO = HERE / "narration.mp3"
TRACK = HERE / "track.json"

sys.path.insert(0, str(HERE.parents[1] / "app"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings.dev")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.core.files.base import ContentFile  # noqa: E402
from django.utils import timezone  # noqa: E402

from devcast import narration  # noqa: E402
from devcast.models import AudioEntryPage, Rendition, RenditionStatus, Voice  # noqa: E402
from devcast.speech import Clip, Segment  # noqa: E402
from devcast.speech.elevenlabs import ElevenLabsEngine  # noqa: E402
from devcast.speech.segmenter import render as join  # noqa: E402

SCRIPT = json.loads((HERE / "script.json").read_text(encoding="utf-8"))


def buy(index, voice):
    texts = [section["text"] for section in SCRIPT["sections"]]
    clip = ElevenLabsEngine().synthesize(
        texts[index],
        voice,
        previous_text=" ".join(texts[:index]),
        next_text=" ".join(texts[index + 1 :]),
    )
    CLIPS.mkdir(exist_ok=True)
    (CLIPS / f"{index + 1}.mp3").write_bytes(clip.audio)
    words = {"text": texts[index], "words": clip.words}
    (CLIPS / f"{index + 1}.json").write_text(json.dumps(words) + "\n", encoding="utf-8")


def render(may_buy):
    sections = SCRIPT["sections"]
    missing = [i for i in range(len(sections)) if not (CLIPS / f"{i + 1}.json").exists()]
    if missing and not may_buy:
        chars = sum(len(sections[i]["text"]) for i in missing)
        sys.exit(f"{len(missing)} clips are missing; --buy pays for {chars} characters")
    for index in missing:
        buy(index, Voice(**SCRIPT["voice"]))

    segments, clips = [], []
    for index, section in enumerate(sections, 1):
        stored = json.loads((CLIPS / f"{index}.json").read_text(encoding="utf-8"))
        if stored["text"] != section["text"]:
            sys.exit(f"clip {index} says something else; delete it to buy it again")
        segments.append(Segment(section["id"], "text", section["text"]))
        clips.append(Clip((CLIPS / f"{index}.mp3").read_bytes(), words=stored["words"]))
    rendered = join(segments, clips)
    AUDIO.write_bytes(rendered.audio)
    track = {"duration": rendered.duration_s, "cues": rendered.cues, "words": rendered.words}
    TRACK.write_text(json.dumps(track, indent=1) + "\n", encoding="utf-8")
    print(f"{AUDIO.name}: {rendered.duration_s:.1f}s, {len(rendered.words)} words")


def load():
    from puput.models import BlogPage
    from puput.urls import get_entry_url

    blog = BlogPage.objects.first()
    if blog is None:
        sys.exit("this database has no blog page to put it under")
    fields = {k: v for k, v in SCRIPT["voice"].items() if k != "key"}
    voice, _ = Voice.objects.get_or_create(
        site=blog.get_site(), key=SCRIPT["voice"]["key"], defaults=fields
    )

    page = AudioEntryPage.objects.child_of(blog).filter(slug=SCRIPT["slug"]).first()
    if page is None:
        page = blog.add_child(
            instance=AudioEntryPage(
                title=SCRIPT["title"], slug=SCRIPT["slug"], date=timezone.now(), live=False
            )
        )
    page.sections = json.dumps(
        [{"type": "text", "id": s["id"], "value": s["text"]} for s in SCRIPT["sections"]]
    )
    page.voice = voice
    page.save_revision().publish()
    page.refresh_from_db()

    track = json.loads(TRACK.read_text(encoding="utf-8"))
    # Publishing queues a narration of its own, which would be paid for again.
    for old in Rendition.objects.filter(page_id=page.pk):
        old.audio.delete(save=False)
        old.delete()
    rendition = Rendition(
        page=page,
        voice=voice,
        script_hash=narration.script_hash(narration.build_script(page)),
        engine=voice.engine,
        engine_rev=narration.engine_revision(voice.engine, voice),
        status=RenditionStatus.READY,
        duration_ms=round(track["duration"] * 1000),
        cues=track["cues"],
        words=track["words"],
        completed_at=timezone.now(),
    )
    rendition.audio.save(AUDIO.name, ContentFile(AUDIO.read_bytes()), save=False)
    rendition.save()
    root = blog.get_site().root_page
    print(f"{page.title}: {get_entry_url(page, blog.page_ptr, root)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["load", "render"])
    parser.add_argument("--buy", action="store_true", help="pay for clips that are missing")
    options = parser.parse_args()
    if not settings.DEBUG:
        sys.exit("local development only")
    load() if options.action == "load" else render(options.buy)
