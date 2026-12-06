"""Human-like Multilingual Neural TTS (`EdgeNeuralTTS` + local `Kokoro-82M` + `MacOSSayTTS` fallback)
with conversational speech normalization, instant barge-in cancellation, and echo-guard timestamps.
"""
from __future__ import annotations

import asyncio
import base64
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

import httpx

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
    engine: str  # "gemini" | "elevenlabs" | "edge" | "kokoro" | "macos"
    en_voice: str
    hi_voice: str
    rate: str = "+4%"
    pitch: str = "+0Hz"
    style: str = "warm, relaxed, natural human friend speaking casually"
    description: str = ""

    def to_public(self) -> dict[str, str]:
        return {
            "id": self.id,
            "label": self.label,
            "engine": self.engine,
            "description": self.description,
        }


VOICE_PRESETS: dict[str, VoicePreset] = {
    "gemini_kore": VoicePreset(
        id="gemini_kore",
        label="Gemini 3.8 Kore — Studio Human (Recommended)",
        engine="gemini",
        en_voice="Kore",
        hi_voice="Kore",
        style="warm, relaxed, natural human friend speaking casually with natural breathing and cadence",
        description="Generative human speech (English, Hinglish & Hindi) using your Gemini key.",
    ),
    "gemini_puck": VoicePreset(
        id="gemini_puck",
        label="Gemini 3.8 Puck — Friendly Male",
        engine="gemini",
        en_voice="Puck",
        hi_voice="Puck",
        style="friendly, upbeat, natural human teammate speaking casually",
        description="Expressive conversational male voice with natural intonation.",
    ),
    "gemini_aoede": VoicePreset(
        id="gemini_aoede",
        label="Gemini 3.8 Aoede — Calm & Smooth",
        engine="gemini",
        en_voice="Aoede",
        hi_voice="Aoede",
        style="calm, smooth, expressive everyday human conversation",
        description="Soft, studio-quality conversational voice.",
    ),
    "gemini_zephyr": VoicePreset(
        id="gemini_zephyr",
        label="Gemini 3.8 Zephyr — Bright & Crisp",
        engine="gemini",
        en_voice="Zephyr",
        hi_voice="Zephyr",
        style="bright, warm, energetic natural human conversation",
        description="Lively, crisp generative human voice.",
    ),
    "elevenlabs_aria": VoicePreset(
        id="elevenlabs_aria",
        label="ElevenLabs — Aria (Flash v2.5)",
        engine="elevenlabs",
        en_voice="9BWtsMINqrJLrRacOk9x",
        hi_voice="9BWtsMINqrJLrRacOk9x",
        description="Native ElevenLabs multilingual voice (requires ELEVENLABS_API_KEY in Studio).",
    ),
    "elevenlabs_adam": VoicePreset(
        id="elevenlabs_adam",
        label="ElevenLabs — Adam (Flash v2.5)",
        engine="elevenlabs",
        en_voice="pNInz6obpgDQGcFmaJgB",
        hi_voice="pNInz6obpgDQGcFmaJgB",
        description="Native ElevenLabs warm male voice (requires ELEVENLABS_API_KEY in Studio).",
    ),
    "ava_multi": VoicePreset(
        id="ava_multi",
        label="Edge Ava — Free Multilingual Fallback",
        engine="edge",
        en_voice="en-US-AvaMultilingualNeural",
        hi_voice="en-US-AvaMultilingualNeural",
        rate="+3%",
        description="Free zero-quota neural fallback across English, Hinglish, and Hindi.",
    ),
    "neerja_in": VoicePreset(
        id="neerja_in",
        label="Edge Neerja — Free Indian English",
        engine="edge",
        en_voice="en-IN-NeerjaExpressiveNeural",
        hi_voice="hi-IN-SwaraNeural",
        rate="+4%",
        description="Free Indian English + Hindi neural fallback.",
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

# Backward-compatible aliases for older vault.enc values
_PERSONA_ALIASES = {
    "in": "gemini_kore",
    "us": "gemini_aoede",
    "prabhat_in": "gemini_puck",
    "andrew_multi": "gemini_puck",
    "kokoro": "kokoro_local",
    "macos": "macos_classic",
}


def resolve_voice_preset(persona_id: Optional[str]) -> VoicePreset:
    key = (persona_id or "gemini_kore").strip().lower()
    key = _PERSONA_ALIASES.get(key, key)
    return VOICE_PRESETS.get(key, VOICE_PRESETS["gemini_kore"])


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


def _play_audio_file_sync(
    path_str: str,
    lock: threading.Lock,
    cancel_ev: threading.Event,
    set_proc: Callable[[Optional[subprocess.Popen]], None],
) -> None:
    if sys.platform == "darwin":
        cmd = ["/usr/bin/afplay", path_str]
    elif sys.platform == "win32":
        cmd = ["powershell", "-c", f"(New-Object Media.SoundPlayer '{path_str}').PlaySync()"]
    else:
        cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path_str]
    with lock:
        if cancel_ev.is_set():
            return
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        set_proc(p)
    p.wait()


class GeminiGenerativeTTS:
    """Studio-grade expressive human TTS via Gemini 3.8 (`gemini-3.8-flash-lite-tts` / `gemini-3.8-flash-tts`)."""

    MODELS = ("gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts")

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._playing = False
        self._clients: dict[str, object] = {}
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

    def _get_api_key(self) -> str:
        from ..planner.free_providers import collect_gemini_keys

        keys = collect_gemini_keys()
        if not keys:
            from dotenv import load_dotenv

            load_dotenv(Path(__file__).resolve().parents[5] / ".env", override=False)
            keys = collect_gemini_keys()
        if not keys:
            raise RuntimeError("GEMINI_API_KEY not configured")
        return keys[0]

    def _synthesize_wav(self, text: str, preset: VoicePreset) -> bytes:
        from google import genai

        key = self._get_api_key()
        client = self._clients.get(key)
        if client is None:
            client = genai.Client(
                api_key=key,
                http_options={"api_version": "v1beta", "timeout": 10000, "retry_options": {"attempts": 1}},
            )
            self._clients[key] = client

        last_err: Optional[Exception] = None
        for model in self.MODELS:
            if self._cancel.is_set():
                return b""
            try:
                inter = client.interactions.create(  # type: ignore[attr-defined]
                    model=model,
                    input=[{
                        "type": "user_input",
                        "content": [{
                            "type": "text",
                            "text": text,
                            "annotations": [{
                                "type": "speech_metadata",
                                "style": preset.style,
                            }],
                        }],
                    }],
                    response_format={"type": "audio"},
                    generation_config={"speech_config": [{"voice": preset.en_voice}]},
                    store=False,
                )
                audio = getattr(inter, "output_audio", None)
                if audio and getattr(audio, "data", None):
                    return base64.b64decode(audio.data)
            except Exception as e:
                last_err = e
                log.debug("Gemini TTS %s failed: %s", model, str(e)[:120])
        raise RuntimeError(f"Gemini 3.8 TTS failed: {last_err}")

    async def speak(self, text: str, preset: VoicePreset) -> None:
        clean = humanize_for_speech(text)
        if not clean or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        self._cancel.clear()
        self.last_spoken_text = clean
        self._playing = True
        tmp_path: Optional[Path] = None
        try:
            wav_bytes = await asyncio.to_thread(self._synthesize_wav, clean, preset)
            if self._cancel.is_set() or len(wav_bytes) < 256:
                return
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(wav_bytes)

            def _set_proc(p: Optional[subprocess.Popen]) -> None:
                self._proc = p

            await asyncio.to_thread(_play_audio_file_sync, str(tmp_path), self._lock, self._cancel, _set_proc)
        finally:
            self._playing = False
            self.last_ended_monotonic = time.monotonic()
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)


class ElevenLabsTTS:
    """Native ElevenLabs Flash v2.5 low-latency human TTS (`ELEVENLABS_API_KEY`)."""

    def __init__(self) -> None:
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

    async def speak(self, text: str, preset: VoicePreset) -> None:
        clean = humanize_for_speech(text)
        if not clean or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        api_key = (os.environ.get("ELEVENLABS_API_KEY") or "").strip()
        if not api_key:
            from dotenv import load_dotenv

            load_dotenv(Path(__file__).resolve().parents[5] / ".env", override=False)
            api_key = (os.environ.get("ELEVENLABS_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError("ELEVENLABS_API_KEY not configured")

        self._cancel.clear()
        self.last_spoken_text = clean
        self._playing = True
        tmp_path: Optional[Path] = None
        try:
            url = f"https://api.elevenlabs.io/v1/text-to-speech/{preset.en_voice}"
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(
                    url,
                    headers={"xi-api-key": api_key, "Accept": "audio/mpeg", "Content-Type": "application/json"},
                    json={
                        "text": clean,
                        "model_id": "eleven_flash_v2_5",
                        "voice_settings": {"stability": 0.45, "similarity_boost": 0.80, "style": 0.35},
                    },
                )
                if resp.status_code >= 400 or len(resp.content) < 256:
                    raise RuntimeError(f"ElevenLabs HTTP {resp.status_code}: {resp.text[:140]}")
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                    tmp_path = Path(tmp.name)
                    tmp.write(resp.content)

            if self._cancel.is_set():
                return

            def _set_proc(p: Optional[subprocess.Popen]) -> None:
                self._proc = p

            await asyncio.to_thread(_play_audio_file_sync, str(tmp_path), self._lock, self._cancel, _set_proc)
        finally:
            self._playing = False
            self.last_ended_monotonic = time.monotonic()
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)


class HumanHybridTTS:
    """Adaptive human TTS: Gemini 3.8 Generative / ElevenLabs -> Edge Neural -> Kokoro / macOS fallback."""

    def __init__(
        self,
        persona_provider: Optional[Callable[[], str]] = None,
        default_persona: str = "gemini_kore",
    ) -> None:
        self._persona_provider = persona_provider
        self._default_persona = default_persona
        self._gemini = GeminiGenerativeTTS()
        self._eleven = ElevenLabsTTS()
        self._edge = EdgeNeuralTTS(VOICE_PRESETS["ava_multi"])
        self._macos = MacOSSayTTS()
        self._kokoro: Optional[KokoroTTS] = None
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
            self._gemini.is_playing
            or self._eleven.is_playing
            or self._edge.is_playing
            or self._macos.is_playing
            or (self._kokoro is not None and self._kokoro.is_playing)
        )

    def cancel(self) -> None:
        self._gemini.cancel()
        self._eleven.cancel()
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
            if preset.engine == "elevenlabs":
                try:
                    await self._eleven.speak(clean, preset)
                    return
                except Exception as e:
                    log.warning("ElevenLabsTTS unavailable (%s); falling back to Gemini 3.8 TTS", str(e)[:120])
                    try:
                        await self._gemini.speak(clean, VOICE_PRESETS["gemini_kore"])
                        return
                    except Exception:
                        pass
            elif preset.engine == "gemini":
                try:
                    await self._gemini.speak(clean, preset)
                    return
                except Exception as e:
                    log.warning("GeminiGenerativeTTS unavailable (%s); falling back to Edge Neural", str(e)[:120])
            if preset.engine in {"edge", "gemini", "elevenlabs"}:
                try:
                    edge_preset = preset if preset.engine == "edge" else VOICE_PRESETS["ava_multi"]
                    await self._edge.speak(clean, preset_override=edge_preset)
                    return
                except Exception as e:
                    log.warning("EdgeNeuralTTS unavailable (%s); falling back to offline TTS", str(e)[:120])
            if preset.engine == "kokoro":
                try:
                    if self._kokoro is None:
                        self._kokoro = await asyncio.to_thread(KokoroTTS, preset.en_voice, preset.hi_voice)
                    await self._kokoro.speak(clean)
                    return
                except Exception as e:
                    log.warning("KokoroTTS unavailable (%s); falling back to macOS speech", str(e)[:120])
            await self._macos.speak(clean)
        finally:
            self.last_ended_monotonic = time.monotonic()


def make_tts(persona_provider: Optional[Callable[[], str]] = None):
    engine = (os.environ.get("DOT_TTS") or os.environ.get("PUNI_TTS") or "auto").strip().lower()
    persona = (os.environ.get("DOT_VOICE_STYLE") or os.environ.get("PUNI_VOICE_STYLE") or "gemini_kore").strip().lower()
    if engine == "kokoro":
        return KokoroTTS()
    if engine == "macos":
        en_voice = "Rishi" if persona in {"in", "neerja_in", "prabhat_in"} else "Samantha"
        return MacOSSayTTS(en_voice=en_voice, hi_voice="Lekha")
    return HumanHybridTTS(persona_provider=persona_provider, default_persona=persona)
