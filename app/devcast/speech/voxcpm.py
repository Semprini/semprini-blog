"""VoxCPM2 voice cloning on The Kurgan, a workstation reached over a private route.

The guide is ``docs/blog-voxcpm2-provider.md`` in the_kurgan. The workstation is not
always on, and its GPU may be busy, so "not now" is an ordinary answer here and is raised
as ``EngineUnavailable`` rather than as a failure.
"""

import base64
import logging
import math
import os
import re
import time
from urllib.parse import urlsplit

import requests

from .base import Clip, EngineError, EngineUnavailable, truncate_error

logger = logging.getLogger(__name__)

VOICE_ID = re.compile(r"^[a-z0-9_-]{1,40}$")
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def _host(url):
    """The URL's host if it is safe to send a credential to, otherwise ``None``."""
    try:
        parsed = urlsplit(url)
        if parsed.username or not parsed.hostname:
            return None
        if parsed.scheme == "https" or (
            parsed.scheme == "http" and parsed.hostname in LOOPBACK
        ):
            return parsed.hostname
    except ValueError:
        pass
    return None


def _error_detail(response):
    try:
        detail = response.json()["error"]
    except (ValueError, KeyError, TypeError):
        return ""
    return f": {truncate_error(detail)}"


def _spoken(text):
    """Brackets as commas. The model skips bracketed words, or loses its place at them and
    babbles or repeats itself. The number of words stays the same."""
    text = re.sub(r"(\w)(\s+)\(", r"\1,\2", text)
    text = re.sub(r"\)(?=\s+\w)", ",", text)
    return re.sub(r"[()]", "", text)


def _flaw(words):
    """How far a take strays from its text; anything over 1 is a bad one.

    Kurgan times the words it was asked for against the sound it made, so words that were
    skipped are squeezed into almost no time, and speech that is not in the text makes one
    word impossibly long. Good takes stay under 25 letters a second and 1.7 seconds a word.
    """
    worst = 0.0
    letters = [len(re.findall(r"[^\W\d_]", word)) for _start, _end, word in words]
    for index, (start, end, word) in enumerate(words):
        # Long paths and numbers take a while to say.
        digits = len(re.findall(r"\d", word))
        worst = max(worst, (end - start) / max(2, 0.15 * len(word), 0.6 * digits))
        count = 0
        for last in range(index, len(words)):
            count += letters[last]
            if count >= 30:
                worst = max(worst, count / (words[last][1] - start) / 25)
                break
    return worst


class VoxCPMEngine:
    name = "voxcpm2"
    # Changes only when Kurgan's model does.
    revision = "voxcpm2-7936080-v1"
    # Our own hardware: nothing is bought, so the monthly budget does not apply.
    metered = False
    text_limit = 900
    client_id = "semprini-narrator"
    token_url = "https://auth.semprini.me/realms/semprini/protocol/openid-connect/token"
    # Kurgan may hold a request for ten minutes behind a busy GPU, then load the model.
    timeout = (10, 900)
    max_takes = 3

    def __init__(self):
        self.base_url = os.environ.get("KURGAN_SPEECH_URL", "").rstrip("/")
        self.token_url = os.environ.get("KURGAN_SPEECH_TOKEN_URL") or self.token_url
        self.secret = os.environ.get("KURGAN_SPEECH_CLIENT_SECRET", "")
        host = _host(self.base_url)
        if not host or not _host(self.token_url):
            raise EngineError("KURGAN_SPEECH_URL and its token URL must be HTTPS URLs")
        # Kurgan's own local port asks for no token, so developing on that machine
        # needs no copy of the secret.
        if not self.secret and host not in LOOPBACK:
            raise EngineError("KURGAN_SPEECH_CLIENT_SECRET is not set")
        self.token = ""
        self.token_until = 0.0

    def _access_token(self):
        now = time.monotonic()
        if now < self.token_until:
            return self.token
        try:
            response = requests.post(
                self.token_url,
                data={"grant_type": "client_credentials"},
                auth=(self.client_id, self.secret),
                timeout=(10, 30),
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise EngineUnavailable(f"Keycloak did not answer: {type(exc).__name__}") from None
        if response.status_code >= 500:
            raise EngineUnavailable(f"Keycloak returned {response.status_code}")
        if response.status_code != 200:
            raise EngineError(f"Keycloak refused the narrator: {response.status_code}")
        try:
            data = response.json()
            token, expires = data["access_token"], float(data["expires_in"])
            if not isinstance(token, str) or not token:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise EngineError("Keycloak returned an unreadable token") from None
        self.token, self.token_until = token, now + expires - 30
        return token

    def _send(self, payload):
        headers = {}
        if self.secret:
            headers["Authorization"] = f"Bearer {self._access_token()}"
        try:
            return requests.post(
                f"{self.base_url}/v1/audio/speech",
                json=payload,
                headers=headers,
                timeout=self.timeout,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise EngineUnavailable(f"Kurgan did not answer: {type(exc).__name__}") from None

    def synthesize(self, text, voice, previous_text="", next_text=""):
        """The surrounding text is ignored: VoxCPM2 has nowhere to put it."""
        voice_id = (voice.engine_voice_id or "").strip()
        if not VOICE_ID.match(voice_id):
            raise EngineError(f"Voice {voice.key!r} has an invalid Kurgan voice id")
        if not text.strip() or len(text) > self.text_limit:
            raise EngineError(f"VoxCPM2 takes 1 to {self.text_limit} characters a clip")

        best, least = None, math.inf
        for _take in range(self.max_takes):
            clip = self._take(text, voice_id)
            flaw = _flaw(clip.words)
            if flaw < least:
                best, least = clip, flaw
            if least <= 1:
                return best
        logger.warning(
            "No clean take in %s (flaw %.1f), listen to: %s", self.max_takes, least, text[:80]
        )
        return best

    def _take(self, text, voice_id):
        payload = {"model": self.name, "voice": voice_id, "input": _spoken(text)}
        response = self._send(payload)
        if response.status_code == 401 and self.secret:
            self.token_until = 0.0
            response = self._send(payload)
        if response.status_code in (502, 503, 504):
            raise EngineUnavailable(
                f"Kurgan returned {response.status_code}{_error_detail(response)}"
            )
        if response.status_code != 200:
            raise EngineError(
                f"Kurgan returned {response.status_code}{_error_detail(response)}"
            )

        try:
            data = response.json()
            audio = base64.b64decode(data["audio_base64"], validate=True)
            duration = float(data["duration_s"])
            words = [[float(start), float(end), word] for start, end, word in data["words"]]
        except (ValueError, KeyError, TypeError):
            raise EngineError("Kurgan returned an unreadable clip") from None
        if not audio or not math.isfinite(duration) or duration <= 0:
            raise EngineError("Kurgan returned an empty clip")
        previous = 0.0
        for start, end, word in words:
            if not (previous <= start < end <= duration + 0.05 and str(word).strip()):
                raise EngineError("Kurgan returned word times that do not fit the clip")
            previous = start
        if not words:
            raise EngineError("Kurgan returned no word times")
        # The page is highlighted from its own words, brackets included.
        written = [word for word in text.split() if re.search(r"\w", word)]
        if len(written) == len(words):
            words = [[start, end, word] for (start, end, _), word in zip(words, written)]
        return Clip(audio=audio, duration_s=duration, words=words)
