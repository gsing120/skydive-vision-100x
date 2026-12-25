"""Energy VAD with adaptive noise floor, periodicity transient filter, and hangover.

Pure Python, zero external dependencies.

The utterance ends after `hangover_ms` of silence. A steady sound below the
speech level (a fan or a hum close to the mic) is not silence to an energy
gate, so on its own it would keep the utterance open until it stops or
`max_utterance_s`. Noise escape: once the sound after the speech has stayed
at least `noise_escape_db` under its loudest part and within
`noise_steady_db` of one level for `noise_escape_ms`, the utterance ends
anyway. Speech rises and falls by more than that from syllable to syllable,
so it is never taken for that noise.

Transient filter (`transient_filter=True`): broadband aperiodic sounds (coughs,
keyboard clacks, mouse clicks, desk taps) lack human pitch periodicity
(65-400 Hz normalized autocorrelation) and carry elevated high-frequency
difference energy (`high_freq_ratio >= transient_hf_ratio`). While idle, such
bursts do not open phantom utterances (yet stay in `_pre` so initial speech
fricatives like /s/ are preserved when the vowel arrives). During a trailing
pause, such frames hold the silence counter for at most `unvoiced_hold_ms` (so
an initial fricative on a trailing word credits back cleanly), and once pure
aperiodic sound persists longer than `unvoiced_hold_ms`, it counts toward
hangover instead of keeping the utterance open. Honest tradeoff: a pure
unvoiced whispered trailing word longer than `unvoiced_hold_ms` after a pause
may close early; set `transient_filter=False` for whisper-heavy rooms.

A shorter hangover was measured and dropped: below 500 ms it cut off words
said after a short pause (docs/benchmarks.md, end-of-speech replay).
"""

from __future__ import annotations

import array
import math
from dataclasses import dataclass, field


def rms_dbfs(pcm: bytes) -> float:
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) // 2 * 2])
    if not s:
        return -120.0
    acc = sum(x * x for x in s) / len(s)
    if acc <= 0:
        return -120.0
    return 20 * math.log10(math.sqrt(acc) / 32768.0)


def high_freq_ratio(pcm: bytes) -> float:
    """RMS first-difference divided by signal RMS (0.0 for DC/silence, ~1.41 for white noise)."""
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) // 2 * 2])
    n = len(s)
    if n < 2:
        return 0.0
    acc = sum(x * x for x in s) / n
    if acc <= 0:
        return 0.0
    diff = sum((b - a) * (b - a) for a, b in zip(s, s[1:])) / (n - 1)
    return math.sqrt(diff / acc)


def pitch_periodicity(pcm: bytes, rate: int, *, min_hz: float = 65.0, max_hz: float = 400.0) -> float:
    """Peak normalized autocorrelation over the human pitch band (65-400 Hz).

    Downsamples to ~8 kHz for speed. Returns 1.0 when the chunk is too short
    to evaluate a full pitch cycle (fail-open: never reject brief chunks).
    """
    if rate <= 0:
        return 1.0
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) // 2 * 2])
    step = max(1, rate // 8000)
    ds = s[::step]
    eff = rate / step
    lo = max(1, int(eff / max_hz))
    hi = min(len(ds) // 2, int(eff / min_hz))
    if hi <= lo or len(ds) - lo < 40:
        return 1.0
    best = 0.0
    for lag in range(lo, hi):
        m = len(ds) - lag
        if m < 40:
            break
        num = 0.0
        e1 = 0.0
        e2 = 0.0
        for i in range(0, m, 2):
            a = ds[i]
            b = ds[i + lag]
            num += a * b
            e1 += a * a
            e2 += b * b
        if e1 > 0.0 and e2 > 0.0:
            r = num / math.sqrt(e1 * e2)
            if r > best:
                best = r
    return best


def is_speech_like(
    pcm: bytes,
    rate: int,
    *,
    hf_ratio: float = 0.35,
    min_periodicity: float = 0.45,
) -> bool:
    """True for periodic/low-HF frames (vowels, nasals, tones, DC/short mocks).

    Short-circuits before autocorrelation whenever the chunk is under 20 ms or
    its high-frequency ratio is below `hf_ratio`.
    """
    if rate <= 0 or (len(pcm) // 2) * 1000 < 20 * rate:
        return True
    if high_freq_ratio(pcm) < hf_ratio:
        return True
    return pitch_periodicity(pcm, rate) >= min_periodicity


@dataclass
class VADEvent:
    kind: str  # start | speech | end
    pcm: bytes = b""  # whole utterance so far (speech) or final (end)
    t: float = 0.0  # seconds since stream start


@dataclass
class EnergyVAD:
    rate: int = 16000
    margin_db: float = 12.0  # above the noise floor
    min_db: float = -45.0  # absolute floor for speech
    start_ms: int = 90  # speech needed to open
    hangover_ms: int = 500  # silence needed to close
    noise_escape_ms: int = 750  # steady noise this long after speech closes too (0: off)
    noise_escape_db: float = 10.0  # at least this far below the loudest speech
    noise_steady_db: float = 6.0  # and within this range of levels the whole time
    max_utterance_s: float = 20.0
    noise_db: float = -60.0
    transient_filter: bool = True
    unvoiced_hold_ms: int = 160
    transient_hf_ratio: float = 0.35
    transient_periodicity: float = 0.45
    _voiced_samples: int = 0
    _silent_samples: int = 0
    _unvoiced_samples: int = 0
    _unvoiced_flushed: bool = False
    _steady_samples: int = 0  # how long the sound has been steady and quiet
    _steady_lo: float = 0.0  # the range of levels in that run
    _steady_hi: float = 0.0
    _peak_db: float = -120.0  # loudest chunk of this utterance
    _active: bool = False
    _buf: bytearray = field(default_factory=bytearray)
    _pre: list[bytes] = field(default_factory=list)
    _total_samples: int = 0

    @property
    def _t(self) -> float:
        return self._total_samples / self.rate

    def _speech_like(self, pcm: bytes) -> bool:
        if not self.transient_filter:
            return True
        return is_speech_like(
            pcm,
            self.rate,
            hf_ratio=self.transient_hf_ratio,
            min_periodicity=self.transient_periodicity,
        )

    def feed(self, pcm: bytes, *, emit_speech: bool = True) -> list[VADEvent]:
        """Process every sample. Callers can skip the growing speech snapshot between partials."""
        # Count PCM16 samples so fractional milliseconds survive across chunks.
        if not pcm:
            return []
        samples = len(pcm) // 2
        self._total_samples += samples
        db = rms_dbfs(pcm)
        voiced = db > max(self.min_db, self.noise_db + self.margin_db)
        if not voiced and not self._active:
            self.noise_db = 0.95 * self.noise_db + 0.05 * db
        out: list[VADEvent] = []
        if not self._active:
            self._pre = (self._pre + [pcm])[-10:]
            if voiced:
                if self._speech_like(pcm):
                    self._voiced_samples += samples
                    self._unvoiced_samples = 0
                    self._peak_db = max(self._peak_db, db)
                else:
                    # Keep broadband aperiodic onset sounds (e.g. /s/) in _pre
                    # without letting sustained coughs/taps open phantom turns.
                    self._unvoiced_samples += samples
                    if self._unvoiced_samples * 1000 > self.unvoiced_hold_ms * self.rate:
                        self._voiced_samples = 0
                        self._peak_db = -120.0
            else:
                self._voiced_samples = 0
                self._unvoiced_samples = 0
                self._peak_db = -120.0
            if self._voiced_samples * 1000 >= self.start_ms * self.rate:
                self._active = True
                self._silent_samples = 0
                self._unvoiced_samples = 0
                self._unvoiced_flushed = False
                self._steady_samples = 0
                self._buf = bytearray(b"".join(self._pre))
                out.append(VADEvent("start", t=self._t))
            return out
        self._buf.extend(pcm)
        if not voiced:
            self._silent_samples += samples
            self._unvoiced_samples = 0
            self._unvoiced_flushed = False
        elif self.transient_filter and (self._silent_samples > 0 or self._unvoiced_samples > 0):
            if self._speech_like(pcm):
                self._silent_samples = 0
                self._unvoiced_samples = 0
                self._unvoiced_flushed = False
                self._peak_db = max(self._peak_db, db)
            else:
                self._unvoiced_samples += samples
                if self._unvoiced_samples * 1000 > self.unvoiced_hold_ms * self.rate:
                    if not self._unvoiced_flushed:
                        self._silent_samples += self._unvoiced_samples
                        self._unvoiced_flushed = True
                    else:
                        self._silent_samples += samples
        else:
            self._silent_samples = 0
            self._unvoiced_samples = 0
            self._unvoiced_flushed = False
            self._peak_db = max(self._peak_db, db)
        self._steady(db, voiced, samples)
        if emit_speech:
            out.append(VADEvent("speech", bytes(self._buf), self._t))
        escaped = self.noise_escape_ms > 0 and self._steady_samples * 1000 >= self.noise_escape_ms * self.rate
        if escaped:
            # That steady sound is the room now: the next request has to rise
            # above it, and the noise alone opens nothing.
            self.noise_db = max(self.noise_db, self._steady_hi)
        if (
            self._silent_samples * 1000 >= self.hangover_ms * self.rate
            or escaped
            or len(self._buf) / 2 / self.rate >= self.max_utterance_s
        ):
            out.append(VADEvent("end", bytes(self._buf), self._t))
            self._active = False
            self._voiced_samples = 0
            self._unvoiced_samples = 0
            self._unvoiced_flushed = False
            self._peak_db = -120.0
            self._buf = bytearray()
            self._pre = []
        return out

    def utterance(self) -> bytes:
        """The open utterance so far (pre-roll included), or b"" between utterances."""
        return bytes(self._buf) if self._active else b""

    def _steady(self, db: float, voiced: bool, samples: int) -> None:
        """Track the run of quiet, steady sound (see the module doc). Silence
        neither extends nor breaks it: the hangover handles silence."""
        if not voiced:
            return
        if db > self._peak_db - self.noise_escape_db:
            self._steady_samples = 0  # speech-loud: not noise
            return
        lo, hi = min(self._steady_lo, db), max(self._steady_hi, db)
        if self._steady_samples and hi - lo <= self.noise_steady_db:
            self._steady_lo, self._steady_hi = lo, hi
            self._steady_samples += samples
        else:  # the first quiet chunk, or the level moved: a new run starts here
            self._steady_lo = self._steady_hi = db
            self._steady_samples = samples

    def flush(self) -> list[VADEvent]:
        if self._active and self._buf:
            self._active = False
            self._voiced_samples = 0
            self._unvoiced_samples = 0
            self._unvoiced_flushed = False
            pcm, self._buf = bytes(self._buf), bytearray()
            return [VADEvent("end", pcm, self._t)]
        return []
