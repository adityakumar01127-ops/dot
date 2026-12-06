"""Human-like Multilingual Neural TTS (`EdgeNeuralTTS` + local `Kokoro-82M` + `MacOSSayTTS` fallback)
with conversational speech normalization, instant barge-in cancellation, and echo-guard timestamps.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional

log = logging.getLogger(__name__)

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_SPEECH_RE = re.compile(
    r"\b(haan|nahi|karo|khol|diya|bhej|ban\s+gaya|chala|gaya|rahi|raha|tum|mera|meri|aap|bhai|yaar|theek|thik|accha|achha|batao|dekho|sun)\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_PATH_RE = re.compile(r"(?:/Users/[^\s,]+|~/[^\s,]+)")
_ROBOTIC_PREFIX_RE = re.compile(
    r"^(?:certainly[!,.]?\s+|of\s+course[!,.]?\s+|as\s+requested[,!]?\s+|"
    r"i\s+have\s+successfully\s+|the\s+task\s+has\s+been\s+completed[.,!]?\s*)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VoicePreset:
    id: str
    label: str
    engine: str  # "edge" | "kokoro" | "macos"
    en_voice: str
    hi_voice: str
    rate: str = "+4%"  # Edge rate string, e.g. "+4%"
    pitch: str = "+0Hz"
    description: str = ""

    def to_public(self) -> dict[str, str]:
        return {
            "id": self.id,
            "label": self.label,
            "engine": self.engine,
            "description": self.description,
        }


VOICE_PRESETS: dict[str, VoicePreset] = {
    "neerja_in": VoicePreset(
        id="neerja_in",
        label="Neerja — Indian Expressive (Recommended)",
        engine="edge",
        en_voice="en-IN-NeerjaExpressiveNeural",
        hi_voice="hi-IN-SwaraNeural",
        rate="+4%",
        description="Warm, natural Indian English + fluent Hindi/Hinglish.",
    ),
    "prabhat_in": VoicePreset(
        id="prabhat_in",
        label="Prabhat — Indian Warm Male",
        engine="edge",
        en_voice="en-IN-PrabhatNeural",
        hi_voice="hi-IN-MadhurNeural",
        rate="+4%",
        description="Calm, grounded Indian male voice + natural Hindi.",
    ),
    "ava_multi": VoicePreset(
        id="ava_multi",
        label="Ava — Seamless Multilingual",
        engine="edge",
        en_voice="en-US-AvaMultilingualNeural",
        hi_voice="en-US-AvaMultilingualNeural",
        rate="+3%",
        description="One continuous warm human voice across English, Hinglish, and Hindi.",
    ),
    "andrew_multi": VoicePreset(
        id="andrew_multi",
        label="Andrew — Conversational Warm",
        engine="edge",
        en_voice="en-US-AndrewMultilingualNeural",
        hi_voice="en-US-AndrewMultilingualNeural",
        rate="+3%",
        description="Relaxed, friendly conversational male voice across languages.",
    ),
    "kokoro_local": VoicePreset(
        id="kokoro_local",
        label="Kokoro-82M — 100% Local Offline Neural",
        engine="kokoro",
        en_voice="af_heart",
        hi_voice="hf_alpha",
        rate="+0%",
        description="Runs 100% offline on-device with zero internet needed.",
    ),
    "macos_classic": VoicePreset(
        id="macos_classic",
        label="macOS Built-in (Classic Offline)",
        engine="macos",
        en_voice="Rishi",
        hi_voice="Lekha",
        rate="+0%",
        description="Zero-latency system speech fallback.",
    ),
}

# Backward-compatible aliases for older vault.enc values ("in" / "us")
_PERSONA_ALIASES = {
    "in": "neerja_in",
    "us": "ava_multi",
    "kokoro": "kokoro_local",
    "macos": "macos_classic",
}


def resolve_voice_preset(persona_id: Optional[str]) -> VoicePreset:
    key = (persona_id or "neerja_in").strip().lower()
    key = _PERSONA_ALIASES.get(key, key)
    return VOICE_PRESETS.get(key, VOICE_PRESETS["neerja_in"])


def is_devanagari(text: str) -> bool:
    return bool(_DEVANAGARI_RE.search(text))


def is_hindi_or_hinglish(text: str) -> bool:
    return is_devanagari(text) or bool(_HINGLISH_SPEECH_RE.search(text))


def humanize_for_speech(text: str) -> str:
    """Clean markdown, raw paths/URLs, and stiff bot phrasing so TTS sounds genuinely human."""
    s = (text or "").strip()
    if not s:
        return ""
    s = _URL_RE.sub("", s)
    s = _PATH_RE.sub("your Downloads folder", s)
    s = re.sub(r"[*_`~#]+", "", s)
    s = re.sub(r"\s*\[[^\]]{1,24}\]\s*", " ", s)
    s = _ROBOTIC_PREFIX_RE.sub("", s)
    s = re.sub(r"\bPPTX?\b", "presentation", s)
    s = re.sub(r"\bDOCX\b", "Word document", s, flags=re.IGNORECASE)
    s = re.sub(r"\bXLSX\b", "Excel sheet", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" -—:")
    if len(s) > 240:
        cut = s[:240].rsplit(".", 1)[0]
        s = (cut + ".") if len(cut) >= 40 else s[:237].rstrip() + "…"
    return s


class MacOSSayTTS:
    """Zero-latency offline bilingual TTS using macOS `say`."""

    def __init__(self, en_voice: str = "Rishi", hi_voice: str = "Lekha", rate: int = 192) -> None:
        self.en_voice = en_voice
        self.hi_voice = hi_voice
        self.rate = rate
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._playing = False
        self.last_ended_monotonic: float = 0.0
        self.last_spoken_text: str = ""

    @property
    def is_playing(self) -> bool:
        return self._playing

    def cancel(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
        self._playing = False
        self.last_ended_monotonic = time.monotonic()

    async def speak(self, text: str) -> None:
        clean = humanize_for_speech(text)
        if not clean or sys.platform != "darwin" or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        self.last_spoken_text = clean
        voice = self.hi_voice if is_devanagari(clean) else self.en_voice
        self._playing = True
        try:
            def _run() -> None:
                with self._lock:
                    p = subprocess.Popen(
                        ["/usr/bin/say", "-v", voice, "-r", str(self.rate), clean],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    self._proc = p
                p.wait()

            await asyncio.to_thread(_run)
        finally:
            self._playing = False
            self.last_ended_monotonic = time.monotonic()


class KokoroTTS:
    """Kokoro-82M neural streaming TTS supporting English (`a`) and Hindi (`h`) 100% offline."""

    SAMPLE_RATE = 24_000

    def __init__(self, en_voice: str = "af_heart", hi_voice: str = "hf_alpha") -> None:
        from kokoro import KPipeline  # lazy: `voice` extra

        self._en_pipe = KPipeline(lang_code="a")
        self._hi_pipe: Optional[KPipeline] = None
        self._KPipeline = KPipeline
        self.en_voice = en_voice
        self.hi_voice = hi_voice
        self._cancel = threading.Event()
        self._playing = False
        self.last_ended_monotonic: float = 0.0
        self.last_spoken_text: str = ""

    @property
    def is_playing(self) -> bool:
        return self._playing

    def cancel(self) -> None:
        self._cancel.set()
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:  # noqa: BLE001
            pass
        self._playing = False
        self.last_ended_monotonic = time.monotonic()

    def _run(self, text: str) -> None:
        import sounddevice as sd

        if is_devanagari(text):
            if self._hi_pipe is None:
                self._hi_pipe = self._KPipeline(lang_code="h")
            pipe, voice = self._hi_pipe, self.hi_voice
        else:
            pipe, voice = self._en_pipe, self.en_voice

        for _gs, _ps, audio in pipe(text, voice=voice):
            if self._cancel.is_set():
                break
            sd.play(audio, self.SAMPLE_RATE)
            while sd.get_stream().active:
                if self._cancel.wait(0.02):
                    sd.stop()
                    return

    async def speak(self, text: str) -> None:
        clean = humanize_for_speech(text)
        if not clean or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        self._cancel.clear()
        self.last_spoken_text = clean
        self._playing = True
        try:
            await asyncio.to_thread(self._run, clean)
        finally:
            self._playing = False
            self.last_ended_monotonic = time.monotonic()


class EdgeNeuralTTS:
    """Studio-grade expressive human neural TTS via `edge-tts` + instant `afplay` barge-in."""

    def __init__(self, preset: Optional[VoicePreset] = None) -> None:
        self.preset = preset or VOICE_PRESETS["neerja_in"]
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._playing = False
        self.last_ended_monotonic: float = 0.0
        self.last_spoken_text: str = ""

    @property
    def is_playing(self) -> bool:
        return self._playing

    def cancel(self) -> None:
        self._cancel.set()
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
        self._playing = False
        self.last_ended_monotonic = time.monotonic()

    def _pick_voice(self, text: str, preset: VoicePreset) -> str:
        if is_devanagari(text) or (
            preset.hi_voice != preset.en_voice and is_hindi_or_hinglish(text)
        ):
            return preset.hi_voice
        return preset.en_voice

    async def speak(self, text: str, preset_override: Optional[VoicePreset] = None) -> None:
        clean = humanize_for_speech(text)
        if not clean or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        import edge_tts

        active_preset = preset_override or self.preset
        voice = self._pick_voice(clean, active_preset)
        self._cancel.clear()
        self.last_spoken_text = clean
        self._playing = True
        tmp_path: Optional[Path] = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                tmp_path = Path(tmp.name)

            comm = edge_tts.Communicate(
                clean,
                voice=voice,
                rate=active_preset.rate,
                pitch=active_preset.pitch,
            )
            await asyncio.wait_for(comm.save(str(tmp_path)), timeout=6.0)
            if self._cancel.is_set() or not tmp_path.exists() or tmp_path.stat().st_size < 128:
                return

            def _play_mp3(path_str: str) -> None:
                if sys.platform == "darwin":
                    cmd = ["/usr/bin/afplay", path_str]
                elif sys.platform == "win32":
                    cmd = ["powershell", "-c", f"(New-Object Media.SoundPlayer '{path_str}').PlaySync()"]
                else:
                    cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path_str]
                with self._lock:
                    if self._cancel.is_set():
                        return
                    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self._proc = p
                p.wait()

            await asyncio.to_thread(_play_mp3, str(tmp_path))
        finally:
            self._playing = False
            self.last_ended_monotonic = time.monotonic()
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)


class HumanHybridTTS:
    """Adaptive human TTS: live-reads selected voice preset & falls back seamlessly offline."""

    def __init__(
        self,
        persona_provider: Optional[Callable[[], str]] = None,
        default_persona: str = "neerja_in",
    ) -> None:
        self._persona_provider = persona_provider
        self._default_persona = default_persona
        self._edge = EdgeNeuralTTS(resolve_voice_preset(default_persona))
        self._macos = MacOSSayTTS()
        self._kokoro: Optional[KokoroTTS] = None
        self._active_backend: Optional[object] = None
        self.last_ended_monotonic: float = 0.0
        self.last_spoken_text: str = ""

    def current_preset(self) -> VoicePreset:
        raw = self._default_persona
        if self._persona_provider is not None:
            try:
                raw = self._persona_provider() or raw
            except Exception:
                pass
        return resolve_voice_preset(raw)

    @property
    def is_playing(self) -> bool:
        return bool(
            self._edge.is_playing
            or self._macos.is_playing
            or (self._kokoro is not None and self._kokoro.is_playing)
        )

    def cancel(self) -> None:
        self._edge.cancel()
        self._macos.cancel()
        if self._kokoro is not None:
            self._kokoro.cancel()
        self.last_ended_monotonic = time.monotonic()

    async def speak(self, text: str) -> None:
        clean = humanize_for_speech(text)
        if not clean:
            return
        preset = self.current_preset()
        self.last_spoken_text = clean
        try:
            if preset.engine == "edge":
                try:
                    self._active_backend = self._edge
                    await self._edge.speak(clean, preset_override=preset)
                    return
                except Exception as e:
                    log.warning("EdgeNeuralTTS unavailable (%s); falling back to offline TTS", str(e)[:120])
            if preset.engine == "kokoro":
                try:
                    if self._kokoro is None:
                        self._kokoro = await asyncio.to_thread(KokoroTTS, preset.en_voice, preset.hi_voice)
                    self._active_backend = self._kokoro
                    await self._kokoro.speak(clean)
                    return
                except Exception as e:
                    log.warning("KokoroTTS unavailable (%s); falling back to macOS speech", str(e)[:120])
            self._active_backend = self._macos
            await self._macos.speak(clean)
        finally:
            self.last_ended_monotonic = time.monotonic()


def make_tts(persona_provider: Optional[Callable[[], str]] = None):
    engine = (os.environ.get("DOT_TTS") or os.environ.get("PUNI_TTS") or "auto").strip().lower()
    persona = (os.environ.get("DOT_VOICE_STYLE") or os.environ.get("PUNI_VOICE_STYLE") or "neerja_in").strip().lower()
    if engine == "kokoro":
        return KokoroTTS()
    if engine == "macos":
        en_voice = "Rishi" if persona in {"in", "neerja_in", "prabhat_in"} else "Samantha"
        return MacOSSayTTS(en_voice=en_voice, hi_voice="Lekha")
    return HumanHybridTTS(persona_provider=persona_provider, default_persona=persona)
