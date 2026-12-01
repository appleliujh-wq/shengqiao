"""Local target-speaker verification for the outgoing microphone stream."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

import numpy as np

from voice_encoder import MODEL_ID


RATE = 16000
WINDOW_MS = 1800
FRAME_MS = 20
END_PAUSE_FRAMES = 10
RMS_FLOOR = 0.003
# Cosine scores for this CAM++ model; the shorter second pass only narrows a match.
MATCH_SCORE = 0.40
HALF_SCORE = 0.32
PROFILE_AGREEMENT = 0.36


def _frame_rms(audio, rate):
    step = rate * FRAME_MS // 1000
    frames = audio[:len(audio) // step * step].reshape(-1, step)
    centered = frames - frames.mean(axis=1, keepdims=True)
    return np.sqrt(np.mean(centered * centered, axis=1))


def _unit_vector(values):
    vector = np.asarray(values, dtype=np.float32)
    if vector.ndim != 1 or not 16 <= vector.size <= 4096 or not np.isfinite(vector).all():
        raise ValueError("声纹数据无效，请重新录入。")
    length = float(np.linalg.norm(vector))
    if not np.isfinite(length) or length < 1e-6:
        raise ValueError("声纹数据无效，请重新录入。")
    return vector / length


def make_profile(encoder, samples):
    """Enroll from a single quiet recording. Keep only its normalized speaker embedding."""
    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim != 1 or not RATE * 6 <= audio.size <= RATE * 60 or not np.isfinite(audio).all():
        raise ValueError("请连续录入约 10 秒钟的清晰说话声。")
    if np.mean(np.abs(audio) >= 0.99) > 0.012:
        raise ValueError("录音过响，麦克风已失真。请稍微移开麦克风，再录一次。")
    rms = _frame_rms(audio, RATE)
    if np.quantile(rms, 0.90) < 0.009 or np.count_nonzero(rms >= RMS_FLOOR) < 150:
        raise ValueError("没有听到足够清楚的说话声。请靠近麦克风，连续朗读约 10 秒。")
    if np.quantile(rms, 0.9) < 1.55 * np.quantile(rms, 0.1):
        raise ValueError("录音中的声音过于单一，请在安静处用正常声音朗读。")
    size = 2 * RATE
    embeddings = []
    for start in range(0, len(audio), size):
        clip = audio[start:start + size]
        if len(clip) < RATE * 1.5 or np.count_nonzero(_frame_rms(clip, RATE) >= RMS_FLOOR) < 42:
            continue
        embeddings.append(_unit_vector(encoder.embed(clip)))
    if len(embeddings) < 3:
        raise ValueError("可用的说话片段太少，请在安静处连续朗读约 10 秒。")
    vectors = np.stack(embeddings)
    pairs = vectors @ vectors.T
    others = ~np.eye(len(vectors), dtype=bool)
    agreement = np.median(pairs[others].reshape(len(vectors), -1), axis=1)
    if np.min(agreement) < PROFILE_AGREEMENT:
        raise ValueError("几段声音差异较大。请在只有你说话时重新录入。")
    return _unit_vector(vectors.mean(axis=0))


def save_profile(path, profile, *, enabled=True):
    """Replace the embedding and its enabled flag in a single atomic operation."""
    path = Path(path)
    vector = _unit_vector(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            np.savez(stream, model_id=MODEL_ID, vector=vector, enabled=bool(enabled))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def load_profile(path):
    try:
        with open(path, 'rb') as stream:
            try:
                with np.load(stream, allow_pickle=False) as data:
                    if data['model_id'].item() != MODEL_ID:
                        raise ValueError("声纹模型已变更。请重新录入你的声音。")
                    flag = data['enabled']
                    if flag.shape != () or flag.dtype != np.bool_:
                        raise ValueError("声纹开关无效，请重新录入。")
                    return _unit_vector(data['vector']), bool(flag.item())
            except (BadZipFile, KeyError, EOFError, TypeError, OSError) as err:
                raise ValueError("无法读取本机声纹，请重新录入。") from err
    except FileNotFoundError:
        return None


class SpeakerGate:
    """Buffer each phrase before deciding what audio can leave this machine."""

    def __init__(self, encoder, profile, sample_rate):
        if sample_rate not in (16000, 24000):
            raise ValueError("不支持的声纹筛选采样率。")
        self.encoder = encoder
        self.profile = _unit_vector(profile)
        self.rate = sample_rate
        self.frame_size = sample_rate * FRAME_MS // 1000
        self.window_size = sample_rate * WINDOW_MS // 1000
        self.waiting = np.empty(0, dtype=np.int16)
        self.ready = np.zeros(self.window_size, dtype=np.int16)
        if sample_rate == 24000:
            # Remove frequencies above the 16 kHz encoder's passband before conversion.
            taps = np.arange(-16, 17)
            kernel = np.sinc(0.6 * taps) * np.hamming(len(taps))
            self.lowpass = (kernel / kernel.sum()).astype(np.float32)

    def _score(self, clip):
        if self.rate != RATE:
            filtered = np.convolve(clip, self.lowpass, mode='same')
            clip = np.interp(np.arange(0, len(clip), 1.5), np.arange(len(clip)), filtered).astype(np.float32)
        if len(clip) < RATE * 1.5:
            clip = np.pad(clip, (0, int(RATE * 1.5) - len(clip)))
        try:
            embedding = _unit_vector(self.encoder.embed(clip))
        except ValueError:
            return -1.0
        if embedding.shape != self.profile.shape:
            raise ValueError("已保存声纹和当前模型不匹配，请重新录入。")
        return float(embedding @ self.profile)

    def _checked(self, pcm):
        result = np.zeros_like(pcm)
        audio = pcm.astype(np.float32) / 32768
        active = _frame_rms(audio, self.rate) >= RMS_FLOOR
        indices = np.flatnonzero(active)
        if len(indices) < 19:
            return result
        start = max(0, int(indices[0]) - 2) * self.frame_size
        end = min(len(pcm), (int(indices[-1]) + 3) * self.frame_size)
        clip = audio[start:end]
        # A short reply must stand on its own even when it follows a verified sentence.
        threshold = MATCH_SCORE + (0.08 if len(indices) < 36 else 0)
        if self._score(clip) < threshold:
            return result
        if len(clip) < self.rate * 1.3:
            result[start:end] = pcm[start:end]
            return result
        # A speaker change can occur inside a long chunk without a pause. Check both
        # halves again. An accepted first half never opens the following half.
        middle = (start + end) // 2
        for left, right in ((start, middle), (middle, end)):
            part = audio[left:right]
            if np.count_nonzero(_frame_rms(part, self.rate) >= RMS_FLOOR) >= 12 and self._score(part) >= HALF_SCORE:
                result[left:right] = pcm[left:right]
        return result

    def _consume(self, final):
        pieces = []
        while len(self.waiting) >= self.frame_size:
            clip = self.waiting[:self.window_size]
            voiced = _frame_rms(clip.astype(np.float32) / 32768, self.rate) >= RMS_FLOOR
            indices = np.flatnonzero(voiced)
            if not len(indices):
                size = len(voiced) * self.frame_size
                pieces.append(np.zeros(size, dtype=np.int16))
            elif indices[0] > 2:
                size = (int(indices[0]) - 2) * self.frame_size
                pieces.append(np.zeros(size, dtype=np.int16))
            else:
                # Finish at a pause, or at the hard duration limit during long speech.
                gaps = np.diff(np.append(indices, len(voiced)))
                pauses = np.flatnonzero(gaps > END_PAUSE_FRAMES)
                if len(pauses):
                    size = (int(indices[pauses[0]]) + 1 + END_PAUSE_FRAMES) * self.frame_size
                elif len(clip) == self.window_size or final:
                    size = len(clip)
                else:
                    break
                pieces.append(self._checked(clip[:size]))
            self.waiting = self.waiting[size:]
        if final and len(self.waiting):
            pieces.append(np.zeros_like(self.waiting))
            self.waiting = self.waiting[:0]
        if pieces:
            self.ready = np.concatenate([self.ready, *pieces])

    def process(self, samples):
        pcm = np.asarray(samples)
        if pcm.ndim != 1 or pcm.dtype != np.int16:
            raise ValueError("声纹筛选需要单声道 PCM16 音频。")
        self.waiting = np.concatenate((self.waiting, pcm))
        self._consume(final=False)
        out = self.ready[:len(pcm)]
        self.ready = self.ready[len(pcm):]
        return out

    def flush(self):
        """Return the verified delayed tail. Unverifiable fragments remain silent."""
        self._consume(final=True)
        audible = np.flatnonzero(self.ready)
        tail = self.ready[:int(audible[-1]) + 1] if len(audible) else self.ready[:0]
        self.ready = np.empty(0, dtype=np.int16)
        return tail
