"""Barge-in + VAD gate + pipeline with mock adapters (no models, no mic)."""
import asyncio

from puni_daemon.audio.barge_in import BargeInController
from puni_daemon.audio.pipeline import VoicePipeline
from puni_daemon.audio.vad import VadGate


class FakeTTS:
    def __init__(self, playing=True):
        self._playing = playing
        self.cancelled = 0

    @property
    def is_playing(self):
        return self._playing

    async def speak(self, text):
        self._playing = True

    def cancel(self):
        self.cancelled += 1
        self._playing = False


class States:
    def __init__(self, initial="DORMANT"):
        self.state = initial
        self.history = []

    async def set(self, state, **kw):
        self.state = state
        self.history.append(state)


def test_vad_gate_thresholds_and_hangover():
    g = VadGate()  # start 0.3, hangover 500 ms at 20 ms frames
    assert g.process(0.29) is None
    assert g.process(0.31) == "speech_start"
    for _ in range(24):  # 480 ms of silence: still speaking
        assert g.process(0.0) is None
    assert g.process(0.0) == "speech_end"  # 500 ms
    assert not g.in_speech


def test_vad_gate_hangover_resets_on_speech():
    g = VadGate()
    g.process(0.9)
    for _ in range(20):
        g.process(0.0)
    g.process(0.8)  # speech resumes -> silence counter resets
    for _ in range(24):
        assert g.process(0.0) is None
    assert g.process(0.0) == "speech_end"


async def test_barge_in_during_tts_cancels_everything():
    tts, st, cleared = FakeTTS(playing=True), States("ACTING"), []
    b = BargeInController(tts, st.set, lambda: cleared.append(1) or 3, lambda: st.state)
    llm = b.track_llm(asyncio.create_task(asyncio.sleep(10)))
    assert await b.on_speech_start() is True
    await asyncio.sleep(0)
    assert tts.cancelled == 1 and not tts.is_playing
    assert llm.cancelled()
    assert cleared == [1]
    assert st.history == ["LISTENING"]


async def test_speech_while_idle_wakes_to_listening_without_cancel():
    tts, st = FakeTTS(playing=False), States("DORMANT")
    b = BargeInController(tts, st.set, lambda: 0, lambda: st.state)
    assert await b.on_speech_start() is False
    assert tts.cancelled == 0 and st.history == ["LISTENING"]


class ListSource:
    def __init__(self, frames):
        self._frames = frames

    async def frames(self):
        for f in self._frames:
            yield f

    async def close(self):
        pass


class FakeSTT:
    name = "fake"

    def __init__(self):
        self.calls = []

    def transcribe(self, samples):
        self.calls.append(len(samples))
        return "open safari", 0.9


async def test_pipeline_emits_transcript_and_triggers_barge_in():
    # 5 silent frames, 10 speech frames, 30 silent frames (>500 ms hangover)
    probs = [0.0] * 5 + [0.9] * 10 + [0.0] * 30
    frames = [[p] * 320 for p in probs]  # sample value encodes prob for the fake detector
    tts, st = FakeTTS(playing=True), States("ACTING")
    b = BargeInController(tts, st.set, lambda: 0, lambda: st.state)
    got = []

    async def on_t(text, final, conf):
        got.append((text, final, conf))

    stt = FakeSTT()
    p = VoicePipeline(ListSource(frames), lambda f: f[0], stt, b, on_t)
    await p.run()
    assert got == [("open safari", True, 0.9)]
    assert tts.cancelled == 1 and st.history == ["LISTENING"]
    # pre-roll (5 frames) + 10 speech + 25 hangover frames
    assert stt.calls == [(5 + 10 + 25) * 320]
