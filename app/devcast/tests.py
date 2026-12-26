import base64
import datetime
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from io import BytesIO, StringIO
from types import SimpleNamespace
from unittest import mock

import requests
from django.core.files.base import ContentFile
from django.core.files.images import ImageFile
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from puput.models import BlogPage
from wagtail.images.models import Image
from wagtail.models import Page, Site

from . import conf, narration
from .blocks import CodeBlock, ImageBlock, ProseBlock
from .conversion import blocks_from_richtext
from .models import (
    AudioCue,
    AudioEntryPage,
    ChangelogEntry,
    DevProjectPage,
    JobState,
    RenderJob,
    Rendition,
    RenditionStatus,
    SegmentClip,
    Voice,
)
from .speech import Clip, EngineError, EngineUnavailable, Segment, segmenter
from .speech.elevenlabs import words_from_alignment
from .speech.voxcpm import VoxCPMEngine

# Renders write real files; they belong in /tmp, not in the repo's media root.
TEST_MEDIA = tempfile.mkdtemp(prefix="devcast-tests-")


class VoxCPMTests(SimpleTestCase):
    """Kurgan is never called from here; every answer is a stand-in for one of its."""

    def setUp(self):
        self.env = {
            "KURGAN_SPEECH_URL": "https://render.example",
            "KURGAN_SPEECH_CLIENT_SECRET": "test-only",
        }
        self.voice = SimpleNamespace(key="kurgan", engine_voice_id="paul-v2")
        self.clip = self.answer(
            audio_base64=base64.b64encode(b"mp3").decode(),
            duration_s=1.0,
            words=[[0.1, 0.5, "Hello"]],
        )
        patcher = mock.patch("devcast.speech.voxcpm.requests.post")
        self.post = patcher.start()
        self.addCleanup(patcher.stop)

    def answer(self, status=200, **body):
        response = mock.Mock(status_code=status)
        response.json.return_value = body
        return response

    def token(self, value="speech-token"):
        return self.answer(access_token=value, expires_in=300)

    def engine(self):
        with mock.patch.dict("os.environ", self.env, clear=True):
            return VoxCPMEngine()

    def test_one_token_serves_several_clips(self):
        self.post.side_effect = [self.token(), self.clip, self.clip]
        engine = self.engine()
        clip = engine.synthesize("Hello", self.voice)
        engine.synthesize("Hello", self.voice)

        self.assertEqual((clip.audio, clip.words), (b"mp3", [[0.1, 0.5, "Hello"]]))
        self.assertEqual(self.post.call_count, 3)
        sent = self.post.call_args
        self.assertEqual(sent.args[0], "https://render.example/v1/audio/speech")
        self.assertEqual(sent.kwargs["headers"], {"Authorization": "Bearer speech-token"})
        self.assertEqual(
            sent.kwargs["json"], {"model": "voxcpm2", "voice": "paul-v2", "input": "Hello"}
        )

    def test_a_refused_token_is_replaced_once(self):
        refused = self.answer(401, error="expired")
        self.post.side_effect = [self.token("old"), refused, self.token("new"), self.clip]
        self.engine().synthesize("Hello", self.voice)
        self.assertEqual(
            self.post.call_args.kwargs["headers"], {"Authorization": "Bearer new"}
        )

        self.post.side_effect = [self.token(), refused, self.token(), refused]
        with self.assertRaisesRegex(EngineError, "401: expired"):
            self.engine().synthesize("Hello", self.voice)

    def test_the_kurgan_pc_itself_needs_no_secret(self):
        self.env = {"KURGAN_SPEECH_URL": "http://127.0.0.1:8080"}
        self.post.side_effect = [self.clip]
        self.engine().synthesize("Hello", self.voice)
        self.assertEqual(self.post.call_args.kwargs["headers"], {})

        for env in (
            {"KURGAN_SPEECH_URL": "https://render.example"},
            {"KURGAN_SPEECH_URL": "http://render.example", "KURGAN_SPEECH_CLIENT_SECRET": "x"},
            {},
        ):
            self.env = env
            with self.subTest(env), self.assertRaises(EngineError):
                self.engine()

    def test_a_pc_that_is_off_or_busy_is_told_apart_from_a_bad_request(self):
        for answer in (
            self.answer(502, error="off"),
            self.answer(503, error="busy"),
            requests.ConnectTimeout(),
            requests.ReadTimeout(),
        ):
            self.post.side_effect = [self.token(), answer]
            with self.subTest(answer), self.assertRaises(EngineUnavailable):
                self.engine().synthesize("Hello", self.voice)

        self.post.side_effect = [self.token(), self.answer(400, error="unknown voice")]
        with self.assertRaisesRegex(EngineError, "400: unknown voice") as caught:
            self.engine().synthesize("Hello", self.voice)
        self.assertNotIsInstance(caught.exception, EngineUnavailable)

    def test_word_times_that_do_not_fit_the_clip_are_refused(self):
        for words in ([[0, 2, "long"]], [[0.5, 0.6, "b"], [0.1, 0.2, "a"]], [], [["x"]]):
            bad = self.answer(audio_base64="bXAz", duration_s=1.0, words=words)
            self.post.side_effect = [self.token(), bad]
            with self.subTest(words), self.assertRaises(EngineError):
                self.engine().synthesize("Hello", self.voice)

    def test_brackets_are_read_as_commas_but_the_page_keeps_its_own_words(self):
        text = "Is it logical? (tag it) Use storage (DuckLake, Iceberg too) is time travel (ha)."
        said = "Is it logical? tag it, Use storage, DuckLake, Iceberg too, is time travel, ha."
        words = [[i, i + 0.5, word] for i, word in enumerate(said.split())]
        answer = self.answer(audio_base64="bXAz", duration_s=20.0, words=words)
        self.post.side_effect = [self.token(), answer]
        clip = self.engine().synthesize(text, self.voice)

        self.assertEqual(self.post.call_args.kwargs["json"]["input"], said)
        self.assertEqual([word for _start, _end, word in clip.words], text.split())

    def take(self, audio, words):
        return self.answer(
            audio_base64=base64.b64encode(audio).decode(), duration_s=60.0, words=words
        )

    def test_a_take_that_skips_or_adds_speech_is_recorded_again(self):
        text = "Separate infrastructure like the one I am using in 3rd place"
        good = [[i * 0.4, i * 0.4 + 0.3, word] for i, word in enumerate(text.split())]
        skipped = [[i * 0.1, i * 0.1 + 0.08, word] for i, word in enumerate(text.split())]
        added = [*good[:-2], [good[-2][0], 28.0, "3rd"], [28.1, 28.4, "place"]]
        for bad in (skipped, added):
            self.post.side_effect = [self.token(), self.take(b"bad", bad), self.take(b"ok", good)]
            with self.subTest(bad):
                self.assertEqual(self.engine().synthesize(text, self.voice).audio, b"ok")

        # Never clean: the least bad take is kept, and the log says where to listen.
        self.post.side_effect = [
            self.token(),
            self.take(b"awful", added),
            self.take(b"poor", skipped),
            self.take(b"awful", added),
        ]
        with self.assertLogs("devcast.speech.voxcpm", "WARNING"):
            self.assertEqual(self.engine().synthesize(text, self.voice).audio, b"poor")

    def test_long_paths_and_numbers_are_not_mistaken_for_extra_speech(self):
        words = [[0, 4, "data_model/data_products/canonical.md"], [4.1, 7.5, "1,234,567"]]
        self.post.side_effect = [self.token(), self.take(b"ok", words)]
        spoken = " ".join(word for _start, _end, word in words)
        self.assertEqual(self.engine().synthesize(spoken, self.voice).audio, b"ok")

    def test_a_long_passage_is_split_without_losing_a_word(self):
        voice = SimpleNamespace(engine="voxcpm2")
        text = "word " * 420 + "last"
        pieces = narration.split_pieces([Segment("same-block", "prose", text)], voice)
        self.assertGreater(len(pieces), 1)
        self.assertTrue(
            all(len(piece.text) <= 900 and piece.block_id == "same-block" for piece in pieces)
        )
        self.assertEqual(" ".join(piece.text for piece in pieces), text)


class ProjectPlacementTests(TestCase):
    """The puput graft is the fragile part: Wagtail matches subpage_types by
    exact class and caches the result, so a subclass is only allowed under a
    blog because integrations.puput patched the list at startup."""

    def setUp(self):
        root = Page.objects.get(depth=1)
        self.blog = BlogPage(title="Blog", slug="blog")
        root.add_child(instance=self.blog)

    def test_project_page_allowed_under_blog(self):
        self.assertIn(DevProjectPage, BlogPage.allowed_subpage_models())

    def test_project_page_appears_in_blog_entries(self):
        project = DevProjectPage(
            title="Avatar rig", slug="avatar-rig", body="<p>about</p>"
        )
        self.blog.add_child(instance=project)
        project.save_revision().publish()
        self.assertIn(project.page_ptr_id, self.blog.get_entries().values_list("id", flat=True))


class ChangelogGroupingTests(TestCase):
    def setUp(self):
        root = Page.objects.get(depth=1)
        blog = BlogPage(title="Blog", slug="blog")
        root.add_child(instance=blog)
        self.project = DevProjectPage(title="Thing", slug="thing", body="<p>x</p>")
        blog.add_child(instance=self.project)

    def _add(self, version, day, kind="changed"):
        self.project.changelog.add(
            ChangelogEntry(
                version=version,
                released_on=datetime.date(2025, 1, day),
                kind=kind,
                summary=f"{version} {kind}",
            )
        )

    def test_entries_group_by_release_newest_first(self):
        self._add("0.1.0", 1)
        self._add("0.2.0", 5, "added")
        self._add("0.2.0", 5, "fixed")

        groups = self.project.changelog_groups

        self.assertEqual([g["version"] for g in groups], ["0.2.0", "0.1.0"])
        self.assertEqual(len(groups[0]["entries"]), 2)
        self.assertEqual(
            sorted(c["kind"] for c in groups[0]["counts"]), ["added", "fixed"]
        )


class NarrationContractTests(TestCase):
    def test_code_is_never_read_aloud(self):
        block = CodeBlock()
        value = block.to_python(
            {"language": "python", "code": "secret = 1", "narration": "sets a flag"}
        )
        self.assertEqual(block.narration_text(value), "sets a flag")

    def test_prose_drops_code_but_keeps_sentences(self):
        block = ProseBlock()
        spoken = block.narration_text("Some **markdown**.\n\n    print('code')")
        self.assertEqual(spoken, "Some markdown.")

    def test_a_link_is_read_as_its_text_never_its_url(self):
        spoken = ProseBlock().narration_text(
            "See the [canonical data model](https://eip.com/patterns/Canonical.html) pattern."
        )
        self.assertEqual(spoken, "See the canonical data model pattern.")

    def test_a_url_written_as_the_visible_text_is_reduced_to_its_host(self):
        block = ProseBlock()
        self.assertEqual(
            block.narration_text("Docs at <https://dataengineering.wiki/Concepts/Medallion>."),
            "Docs at dataengineering dot wiki.",
        )
        self.assertEqual(
            block.narration_text("Go to https://www.semprini.me/data_products/ for part one."),
            "Go to semprini dot me for part one.",
        )


class CueTrackTests(TestCase):
    def setUp(self):
        root = Page.objects.get(depth=1)
        blog = BlogPage(title="Blog", slug="blog")
        root.add_child(instance=blog)
        self.page = AudioEntryPage(
            title="Listen",
            slug="listen",
            sections=[
                {"type": "heading", "value": {"text": "One", "level": "h2"}},
                {"type": "text", "value": "First part."},
                {"type": "text", "value": "Second part."},
            ],
            audio_duration=90.0,
        )
        blog.add_child(instance=self.page)

    def _cue(self, start):
        self.page.cues.add(AudioCue(start=start))

    def test_no_track_without_audio(self):
        self._cue(0)
        self.assertIsNone(self.page.cue_track)

    def test_cues_bind_to_blocks_in_order_and_chain_ends(self):
        self.page.manual_audio = _document()
        for start in (0, 12.5, 40):
            self._cue(start)

        track = self.page.cue_track
        block_ids = [str(b.id) for b in self.page.sections]

        self.assertEqual([c["id"] for c in track["cues"]], block_ids)
        self.assertEqual([c["start"] for c in track["cues"]], [0, 12.5, 40])
        # each cue ends where the next begins; the last runs to the audio length
        self.assertEqual([c["end"] for c in track["cues"]], [12.5, 40, 90.0])

    def test_extra_cues_beyond_the_sections_are_ignored(self):
        self.page.manual_audio = _document()
        for start in (0, 10, 20, 30, 40):
            self._cue(start)

        self.assertEqual(len(self.page.cue_track["cues"]), 3)

    def test_narration_enabled_off_suppresses_the_player(self):
        self.page.manual_audio = _document()
        self._cue(0)
        self.page.narration_enabled = False
        self.assertIsNone(self.page.cue_track)

    def test_script_skips_blocks_with_nothing_to_say(self):
        self.page.sections = [
            {"type": "heading", "value": {"text": "Intro", "level": "h2"}},
            {"type": "image", "value": {"image": None, "caption": "", "narration": ""}},
        ]
        kinds = [segment.kind for segment in self.page.narration_script()]
        self.assertEqual(kinds, ["heading"])


def _document():
    from django.core.files.base import ContentFile
    from wagtail.documents import get_document_model

    doc = get_document_model()(title="narration")
    doc.file.save("narration.mp3", ContentFile(b"not really audio"), save=True)
    return doc


class FakeEngine:
    """Records what it was asked to say. Nothing in the test suite may ever
    reach a real provider - that would cost money on every CI run."""

    name = "fake"
    revision = "fake-v1"

    def __init__(self):
        self.said = []
        self.context = []

    def synthesize(self, text, voice, previous_text="", next_text=""):
        self.said.append(text)
        self.context.append((previous_text, next_text))
        return Clip(audio=b"\x00" * 16, duration_s=1.0, words=[[0.0, 0.5, text.split()[0]]])


def _fake_render(pieces, clips):
    """Stands in for ffmpeg: one second per clip, no gap."""
    cues, at = [], 0.0
    for piece in pieces:
        cues.append({"id": piece.block_id, "kind": piece.kind, "start": at, "end": at + 1.0})
        at += 1.0
    return segmenter.Rendered(audio=b"mp3", duration_s=at, cues=cues, words=[])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class SegmentTimingTests(SimpleTestCase):
    def test_cues_keep_time_with_the_joined_audio(self):
        """MP3 padding used to push each section ~35 ms later than the voice."""
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "tone.mp3"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=440:r=44100:d=0.5",
                    "-c:a", "libmp3lame", "-b:a", "128k", str(path),
                ],
                check=True,
            )
            tone = path.read_bytes()
        count = 8
        result = segmenter.render(
            [Segment(block_id=str(i), kind="text", text="tone") for i in range(count)],
            [Clip(audio=tone, words=[[0.0, 0.5, "tone"]]) for _ in range(count)],
        )
        spoken = count * 0.5 + (count - 1) * conf.segment_gap_ms() / 1000
        self.assertAlmostEqual(result.words[-1][1], spoken, delta=0.01)
        # The finished file's own header still counts one lot of padding.
        self.assertAlmostEqual(result.duration_s, spoken, delta=0.06)


class NarrationPageMixin:
    def make_page(self, sections=None, title="Listen", slug="listen"):
        root = Page.objects.get(depth=1)
        blog = BlogPage.objects.first()
        if blog is None:
            blog = BlogPage(title="Blog", slug="blog")
            root.add_child(instance=blog)
        page = AudioEntryPage(
            title=title,
            slug=slug,
            sections=sections
            or [
                {"type": "heading", "value": {"text": "One", "level": "h2"}},
                {"type": "text", "value": "First part."},
            ],
        )
        blog.add_child(instance=page)
        return page

    def make_voice(self):
        return Voice.objects.create(
            site=Site.objects.first(),
            key="test",
            label="Test",
            engine="fake",
            engine_voice_id="abc123",
            is_default=True,
        )


class ScriptHashTests(NarrationPageMixin, TestCase):
    """The hash is the spend guard: it must ignore cosmetics and notice order.

    It is taken over block ids as well as text, which is why these work at the
    segment level - re-assigning a StreamField mints new ids and would hide the
    behaviour under test.
    """

    def test_whitespace_changes_do_not_rerecord(self):
        tidy = [Segment("b1", "text", "First part.")]
        messy = [Segment("b1", "text", " First   part.\n")]
        self.assertEqual(narration.script_hash(tidy), narration.script_hash(messy))

    def test_reordering_blocks_does_rerecord(self):
        segments = [Segment("b1", "text", "One."), Segment("b2", "text", "Two.")]
        self.assertNotEqual(
            narration.script_hash(segments), narration.script_hash(list(reversed(segments)))
        )

    def test_rewriting_a_page_changes_its_hash(self):
        page = self.make_page()
        before = narration.script_hash(narration.build_script(page))
        page.sections = [{"type": "text", "value": "Something else entirely."}]
        self.assertNotEqual(narration.script_hash(narration.build_script(page)), before)

    def test_control_characters_never_reach_the_engine(self):
        self.assertEqual(narration.sanitise("hi\x07 there\u200b"), "hi there")


class QueueTests(NarrationPageMixin, TestCase):
    def setUp(self):
        self.voice = self.make_voice()
        self.page = self.make_page()

    def test_queueing_creates_a_pending_rendition_and_job(self):
        rendition = narration.queue_render(self.page)
        self.assertEqual(rendition.status, RenditionStatus.PENDING)
        self.assertEqual(rendition.job.state, JobState.QUEUED)

    def test_an_existing_ready_rendition_is_never_paid_for_twice(self):
        rendition = narration.queue_render(self.page)
        Rendition.objects.filter(pk=rendition.pk).update(status=RenditionStatus.READY)

        again = narration.queue_render(self.page)

        self.assertEqual(again.pk, rendition.pk)
        self.assertEqual(Rendition.objects.count(), 1)

    def test_editing_cancels_the_superseded_job(self):
        first = narration.queue_render(self.page)
        self.page.sections = [{"type": "text", "value": "Completely different."}]
        second = narration.queue_render(self.page)

        first.job.refresh_from_db()
        self.assertEqual(first.job.state, JobState.CANCELLED)
        self.assertEqual(second.job.state, JobState.QUEUED)

    def test_oversized_scripts_are_rejected_before_any_request(self):
        self.page.sections = [{"type": "text", "value": "word " * 200}]
        with override_settings(DEVCAST_MAX_SCRIPT_CHARS=50):
            with self.assertRaises(narration.BudgetExceeded):
                narration.queue_render(self.page)
        self.assertFalse(Rendition.objects.exists())

    def test_narration_disabled_queues_nothing(self):
        self.page.narration_enabled = False
        self.assertIsNone(narration.queue_render(self.page))

    def test_the_site_voice_is_used_when_the_page_names_none(self):
        self.assertEqual(narration.queue_render(self.page).voice, self.voice)

    def test_a_page_may_override_the_site_voice(self):
        guest = Voice.objects.create(
            site=Site.objects.first(),
            key="guest",
            label="Guest",
            engine="fake",
            engine_voice_id="def456",
        )
        self.page.voice = guest
        self.page.save()

        self.assertEqual(narration.queue_render(self.page).voice, guest)


class LeaseTests(NarrationPageMixin, TestCase):
    def setUp(self):
        self.make_voice()
        self.page = self.make_page()
        narration.queue_render(self.page)

    def test_a_leased_job_is_not_handed_out_twice(self):
        self.assertIsNotNone(narration.claim_job("worker-a"))
        self.assertIsNone(narration.claim_job("worker-b"))

    def test_an_expired_lease_is_reclaimed(self):
        job = narration.claim_job("worker-a")
        RenderJob.objects.filter(pk=job.pk).update(
            leased_until=timezone.now() - datetime.timedelta(minutes=1)
        )
        self.assertIsNotNone(narration.claim_job("worker-b"))

    def test_a_job_stops_being_retried_after_the_attempt_cap(self):
        with override_settings(DEVCAST_RENDER_ATTEMPTS=1):
            self.assertIsNotNone(narration.claim_job())
            RenderJob.objects.update(state=JobState.QUEUED)
            self.assertIsNone(narration.claim_job())


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class RenderTests(NarrationPageMixin, TestCase):
    def setUp(self):
        self.make_voice()
        self.page = self.make_page()
        self.rendition = narration.queue_render(self.page)
        self.engine = FakeEngine()

    def render(self):
        with mock.patch.object(segmenter, "render", _fake_render):
            return narration.render(self.rendition, engine=self.engine)

    def test_rendering_stores_audio_cues_and_duration(self):
        rendition = self.render()
        self.assertEqual(rendition.status, RenditionStatus.READY)
        self.assertEqual(rendition.duration_ms, 2000)
        self.assertEqual(
            [cue["id"] for cue in rendition.cues],
            [str(block.id) for block in self.page.sections],
        )

    def test_each_clip_is_told_what_surrounds_it(self):
        self.render()
        first, second = self.engine.context
        self.assertEqual(first, ("", self.engine.said[1]))
        self.assertEqual(second, (self.engine.said[0], ""))

    def test_a_stale_job_is_refused_rather_than_recording_the_wrong_words(self):
        self.page.sections = [{"type": "text", "value": "Rewritten."}]
        self.page.save()
        with self.assertRaises(EngineError):
            self.render()

    def test_the_monthly_budget_stops_a_render(self):
        with override_settings(DEVCAST_MONTHLY_CHAR_BUDGET=1):
            with self.assertRaises(narration.BudgetExceeded):
                self.render()

    def test_a_failure_is_recorded_and_retried(self):
        job = narration.claim_job()
        self.engine.synthesize = mock.Mock(side_effect=EngineError("provider exploded"))

        with mock.patch.object(segmenter, "render", _fake_render):
            self.assertFalse(narration.run_job(job, engine=self.engine))

        job.refresh_from_db()
        self.rendition.refresh_from_db()
        self.assertEqual(job.state, JobState.QUEUED)
        self.assertEqual(self.rendition.status, RenditionStatus.FAILED)
        self.assertIn("provider exploded", self.rendition.error)

    def test_an_engine_that_is_switched_off_is_waited_for(self):
        self.engine.synthesize = mock.Mock(side_effect=EngineUnavailable("PC is off"))
        for _ in range(conf.render_attempts() + 1):
            RenderJob.objects.update(leased_until=None)
            job = narration.claim_job()
            self.assertFalse(narration.run_job(job, engine=self.engine))

        job.refresh_from_db()
        self.assertEqual((job.state, job.attempts), (JobState.QUEUED, 0))
        self.assertIsNone(narration.claim_job())
        state = narration.narration_state(self.page)
        self.assertEqual(state.code, "queued")
        self.assertIn("PC is off", state.detail)

        # Asking again by hand does not sit out the rest of the wait.
        narration.queue_render(self.page)
        self.assertIsNotNone(narration.claim_job())

    def test_storage_that_refuses_to_delete_does_not_stop_the_worker(self):
        self.render()
        RenderJob.objects.update(state=JobState.QUEUED)
        with (
            override_settings(DEVCAST_KEEP_PREVIOUS_RENDITIONS=-1),
            mock.patch.object(segmenter, "render", _fake_render),
            mock.patch("django.core.files.storage.FileSystemStorage.delete", side_effect=OSError("denied")),
            self.assertLogs("devcast.narration", "WARNING"),
        ):
            self.assertTrue(narration.run_job(narration.claim_job(), engine=self.engine))
        self.rendition.refresh_from_db()
        self.assertEqual(self.rendition.status, RenditionStatus.READY)

    def test_the_lease_is_renewed_for_each_passage(self):
        job = narration.claim_job()
        RenderJob.objects.update(leased_until=timezone.now())
        self.render()
        job.refresh_from_db()
        self.assertGreater(job.leased_until, timezone.now() + datetime.timedelta(minutes=10))

    def test_an_engine_that_is_not_set_up_fails_its_own_job_and_the_worker_goes_on(self):
        call_command("render_narrations", stdout=StringIO(), stderr=StringIO())
        self.rendition.refresh_from_db()
        self.assertEqual(self.rendition.status, RenditionStatus.FAILED)
        self.assertIn("Unknown speech engine", self.rendition.error)
        self.assertEqual(RenderJob.objects.get().state, JobState.FAILED)

    def test_an_engine_of_our_own_is_not_held_to_the_budget(self):
        voice = narration.voice_for_page(self.page)
        voice.engine = "voxcpm2"
        voice.save()
        self.rendition = narration.queue_render(self.page)
        self.assertTrue(narration.render_plan(self.page).is_free)
        with override_settings(DEVCAST_MONTHLY_CHAR_BUDGET=1):
            rendition = self.render()
        self.assertEqual((rendition.status, rendition.billed_chars), (RenditionStatus.READY, 0))

    def test_long_blocks_split_for_the_engine_but_stay_one_cue(self):
        long_text = " ".join(f"Sentence number {n}." for n in range(60))
        self.page.sections = [{"type": "text", "value": long_text}]
        self.page.save()
        rendition = narration.queue_render(self.page, force=True)
        self.rendition = rendition

        with override_settings(DEVCAST_MAX_SEGMENT_CHARS=100):
            self.render()

        self.assertGreater(len(self.engine.said), 1)
        self.assertEqual(len(rendition.cues), 1)
        self.assertEqual(rendition.cues[0]["end"], len(self.engine.said))


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class CueTrackFromRenditionTests(NarrationPageMixin, TestCase):
    def setUp(self):
        self.make_voice()
        self.page = self.make_page()
        self.rendition = narration.queue_render(self.page)

    def _make_ready(self, rendition):
        rendition.audio.save("n.mp3", ContentFile(b"mp3"), save=False)
        rendition.status = RenditionStatus.READY
        rendition.duration_ms = 2000
        rendition.cues = [{"id": str(self.page.sections[0].id), "start": 0, "end": 2}]
        rendition.completed_at = timezone.now()
        rendition.save()

    def test_a_ready_rendition_becomes_the_track(self):
        self._make_ready(self.rendition)
        track = self.page.cue_track
        self.assertFalse(track["stale"])
        self.assertEqual(track["audio"]["duration"], 2.0)

    def test_an_edit_marks_the_old_recording_stale_rather_than_hiding_it(self):
        self._make_ready(self.rendition)
        self.page.sections = [{"type": "text", "value": "Rewritten."}]
        self.assertTrue(self.page.cue_track["stale"])

    def test_pending_narration_falls_back_to_no_player(self):
        self.assertIsNone(self.page.cue_track)


class VoiceTuningTests(NarrationPageMixin, TestCase):
    def test_unset_sliders_are_left_to_the_provider(self):
        voice = self.make_voice()
        voice.stability = 0.45
        self.assertEqual(voice.engine_settings, {"stability": 0.45})

    def test_extra_settings_ride_alongside_the_sliders(self):
        voice = self.make_voice()
        voice.speed = 1.1
        voice.extra_settings = {"seed": 7}
        self.assertEqual(voice.engine_settings, {"speed": 1.1, "seed": 7})

    def test_retuning_invalidates_existing_renditions(self):
        voice = self.make_voice()
        voice.stability = 0.45
        before = voice.tuning_rev
        voice.stability = 0.9
        self.assertNotEqual(voice.tuning_rev, before)


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class ClipReuseTests(NarrationPageMixin, TestCase):
    """Editing one section of a published page must not re-buy the article."""

    def setUp(self):
        self.voice = self.make_voice()
        self.page = self.make_page()

    def record(self):
        engine = FakeEngine()
        rendition = narration.queue_render(self.page, force=True)
        with mock.patch.object(segmenter, "render", _fake_render):
            narration.render(rendition, engine=engine)
        rendition.refresh_from_db()
        return rendition, engine

    def rewrite_second_section(self):
        self.page.sections = [
            {"type": "heading", "value": {"text": "One", "level": "h2"}},
            {"type": "text", "value": "A rewritten second part."},
        ]
        self.page.save()

    def test_only_the_changed_section_is_bought_again(self):
        _first, engine = self.record()
        self.assertEqual(len(engine.said), 2)

        self.rewrite_second_section()
        rendition, engine = self.record()

        self.assertEqual(engine.said, ["A rewritten second part."])
        self.assertEqual(rendition.billed_chars, len("A rewritten second part."))
        self.assertEqual(len(rendition.cues), 2)
        self.assertEqual(rendition.duration_ms, 2000)

    def test_moving_a_section_does_not_re_record_it(self):
        self.record()
        self.page.sections = [
            {"type": "text", "value": "First part."},
            {"type": "heading", "value": {"text": "One", "level": "h2"}},
        ]
        self.page.save()

        rendition, engine = self.record()

        self.assertEqual(engine.said, [])
        self.assertEqual([cue["kind"] for cue in rendition.cues], ["text", "heading"])

    def test_changing_the_voice_re_records_everything(self):
        self.record()
        self.voice.stability = 0.9
        self.voice.save()

        _rendition, engine = self.record()

        self.assertEqual(len(engine.said), 2)

    def test_a_fully_reused_render_never_touches_the_budget(self):
        self.record()
        with override_settings(DEVCAST_MONTHLY_CHAR_BUDGET=1):
            rendition, engine = self.record()

        self.assertEqual(engine.said, [])
        self.assertEqual(rendition.billed_chars, 0)

    def test_only_bought_characters_count_against_the_month(self):
        first, _engine = self.record()
        self.rewrite_second_section()
        second, _engine = self.record()

        self.assertEqual(
            narration.month_char_usage(),
            first.billed_chars + second.billed_chars,
        )

    def test_re_recording_by_hand_pays_for_the_page_again(self):
        self.record()
        self.assertEqual(narration.forget_clips(self.page), 2)

        _rendition, engine = self.record()

        self.assertEqual(len(engine.said), 2)

    def test_a_failure_halfway_keeps_the_passages_already_paid_for(self):
        engine = FakeEngine()
        speak = engine.synthesize

        def flaky(text, voice, **kwargs):
            if engine.said:
                raise EngineError("provider exploded")
            return speak(text, voice, **kwargs)

        engine.synthesize = flaky
        rendition = narration.queue_render(self.page)
        with mock.patch.object(segmenter, "render", _fake_render):
            with self.assertRaises(EngineError):
                narration.render(rendition, engine=engine)

        self.assertEqual(SegmentClip.objects.count(), 1)

        _rendition, retry = self.record()
        self.assertEqual(retry.said, ["First part."])

    def test_forgotten_clips_are_bought_again(self):
        self.record()
        SegmentClip.objects.update(last_used_at=timezone.now() - datetime.timedelta(days=400))

        self.assertEqual(narration.prune_clips(), 2)
        self.assertEqual(narration.prune_clips(days=0), 0)


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class NarrationStateTests(NarrationPageMixin, TestCase):
    """What the admin shows an editor about the audio's freshness."""

    def setUp(self):
        self.voice = self.make_voice()
        self.page = self.make_page()

    def record(self):
        rendition = narration.queue_render(self.page, force=True)
        with mock.patch.object(segmenter, "render", _fake_render):
            narration.render(rendition, engine=FakeEngine())
        return rendition

    def test_a_page_that_has_never_been_rendered_says_so(self):
        state = self.page.narration_state
        self.assertEqual(state.code, "none")
        self.assertFalse(state.is_current)

    def test_a_queued_render_is_visible_before_the_worker_runs(self):
        narration.queue_render(self.page)
        self.assertEqual(self.page.narration_state.code, "queued")

    def test_rendered_audio_reports_up_to_date(self):
        self.record()
        state = self.page.narration_state
        self.assertEqual(state.code, "current")
        self.assertTrue(state.is_current)

    def test_an_edit_reports_how_much_would_be_re_recorded(self):
        self.record()
        self.page.sections = [
            {"type": "heading", "value": {"text": "One", "level": "h2"}},
            {"type": "text", "value": "A rewritten second part."},
        ]

        state = self.page.narration_state

        self.assertEqual(state.code, "stale")
        self.assertEqual(state.plan.resynthesized, 1)
        self.assertEqual(state.plan.reused, 1)

    def test_a_retuned_voice_reports_a_full_re_record(self):
        self.record()
        self.voice.stability = 0.9
        self.voice.save()

        state = self.page.narration_state

        self.assertEqual(state.code, "stale")
        self.assertEqual(state.plan.resynthesized, 2)

    def test_a_failed_render_reports_the_reason(self):
        rendition = narration.queue_render(self.page)
        Rendition.objects.filter(pk=rendition.pk).update(
            status=RenditionStatus.FAILED, error="provider exploded"
        )

        state = self.page.narration_state

        self.assertEqual(state.code, "failed")
        self.assertIn("provider exploded", state.detail)

    def test_narration_switched_off_is_not_reported_as_out_of_date(self):
        self.page.narration_enabled = False
        state = self.page.narration_state
        self.assertEqual(state.code, "disabled")
        self.assertFalse(state.is_current)


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class NarrationAdminTests(NarrationPageMixin, TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        self.make_voice()
        self.page = self.make_page()
        user = get_user_model().objects.create_superuser(
            "editor", "editor@example.com", "not-a-real-password"
        )
        self.client.force_login(user)

    def test_the_editor_is_told_the_audio_is_missing(self):
        response = self.client.get(
            reverse("wagtailadmin_pages:edit", args=[self.page.pk])
        )
        self.assertContains(response, "No audio yet")

    def test_the_confirm_page_says_what_it_will_buy(self):
        response = self.client.get(
            reverse("devcast_render_narration", args=[self.page.pk])
        )
        self.assertContains(response, "2 of 2 sections")

    def test_the_rich_text_body_is_not_offered(self):
        """It is derived from the Markdown on save, so editing it is a trap."""
        fields = (
            AudioEntryPage.get_edit_handler()
            .get_form_class()
            .base_fields
        )
        self.assertNotIn("body", fields)
        self.assertIn("markdown_body", fields)

    def test_standard_entries_keep_the_rich_text_body(self):
        from puput.models import EntryPage

        self.assertIn(
            "body", EntryPage.get_edit_handler().get_form_class().base_fields
        )


class PruneTests(NarrationPageMixin, TestCase):
    def test_the_previous_recording_survives_a_re_render(self):
        voice = self.make_voice()
        page = self.make_page()
        for index in range(4):
            Rendition.objects.create(
                page_id=page.pk,
                voice=voice,
                script_hash=f"{index:064d}",
                engine="fake",
                engine_rev="fake-v1",
                status=RenditionStatus.READY,
            )
        narration.prune_page(page.pk)
        self.assertEqual(Rendition.objects.count(), 2)


class AlignmentTests(TestCase):
    def test_character_timings_collapse_into_words(self):
        words = words_from_alignment(
            {
                "characters": list("hi there"),
                "character_start_times_seconds": [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7],
                "character_end_times_seconds": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8],
            }
        )
        self.assertEqual(words, [[0.0, 0.2, "hi"], [0.3, 0.8, "there"]])

    def test_mismatched_alignment_is_dropped_not_guessed(self):
        self.assertEqual(
            words_from_alignment({"characters": ["a"], "character_start_times_seconds": []}),
            [],
        )


@override_settings(MEDIA_ROOT=TEST_MEDIA)
class ImageAlignmentTests(TestCase):
    def setUp(self):
        self.image = Image.objects.create(
            title="General",
            file=ImageFile(BytesIO(_PNG), name="general.png"),
            width=1,
            height=1,
        )

    def render(self, **value):
        block = ImageBlock()
        return block.render(
            block.to_python({"image": self.image.pk, "caption": "", "narration": "", **value})
        )

    def test_a_picture_stored_before_alignment_existed_is_centred(self):
        self.assertIn("devcast-figure--center", self.render())

    def test_the_editor_can_move_a_picture_to_one_side(self):
        self.assertIn("devcast-figure--right", self.render(alignment="right"))


class RichTextConversionTests(TestCase):
    def test_a_side_aligned_image_keeps_its_side(self):
        image = Image.objects.create(
            title="Portrait",
            file=ImageFile(BytesIO(_PNG), name="portrait.png"),
            width=1,
            height=1,
        )
        blocks = blocks_from_richtext(
            f'<embed embedtype="image" format="left" id="{image.pk}" alt="A portrait"/>'
            f'<embed embedtype="image" format="fullwidth" id="{image.pk}" alt="A portrait"/>'
        )
        self.assertEqual([value["alignment"] for _, value in blocks], ["left", "center"])

    def test_rules_and_images_split_prose_into_addressable_blocks(self):
        image = Image.objects.create(
            title="Diagram",
            file=ImageFile(BytesIO(_PNG), name="diagram.png"),
            width=1,
            height=1,
        )
        html = (
            '<p data-block-key="a">First.</p><hr/>'
            '<p data-block-key="b">Second.</p>'
            f'<embed embedtype="image" format="fullwidth" id="{image.pk}" alt="A diagram"/>'
            '<p data-block-key="c">Third.</p>'
        )

        blocks = blocks_from_richtext(html)

        self.assertEqual(
            [kind for kind, _ in blocks], ["text", "text", "image", "text"]
        )
        self.assertEqual(blocks[0][1], "First.")
        self.assertEqual(blocks[2][1]["caption"], "A diagram")

    def test_empty_paragraphs_do_not_become_silent_blocks(self):
        self.assertEqual(blocks_from_richtext('<p data-block-key="a"></p><hr/>'), [])


# A 1x1 PNG, so the conversion test can make a real image without a fixture.
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmM"
    "IQAAAABJRU5ErkJggg=="
)
