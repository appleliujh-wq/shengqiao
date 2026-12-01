"""Capture local enrollment audio and prepare live packets before either provider sees them."""

import asyncio

import numpy as np
import sounddevice as sd


def record_sample(device, rate, channels, stop, progress):
    seconds = 10
    block = max(1, round(rate / 10))
    chunks = []
    frames = 0
    last_remaining = None
    with sd.RawInputStream(device=device, channels=channels, samplerate=rate, dtype="int16") as stream:
        while frames < rate * seconds:
            if stop.is_set():
                return None
            remaining = seconds - frames // rate
            if remaining != last_remaining:
                progress(f"正在录音，请继续说话，还剩 {remaining} 秒。")
                last_remaining = remaining
            count = min(block, rate * seconds - frames)
            raw, overflow = stream.read(count)
            if overflow:
                raise ValueError("录音出现中断。请检查麦克风后重新录入。")
            chunk = np.frombuffer(raw, dtype="<i2").reshape(count, channels)
            chunks.append(chunk.mean(axis=1, dtype=np.float32) / 32768.0)
            frames += count
    sample = np.concatenate(chunks)
    if rate == 16000:
        return sample
    positions = np.arange(seconds * 16000) * (rate / 16000)
    return np.interp(positions, np.arange(len(sample)), sample).astype(np.float32)


async def upload_packet(route, chunk):
    if getattr(route, "speaker_gate", None) is None:
        return route.next_audio(chunk)
    # Inference must not hold up the customer's incoming audio or network responses.
    return await asyncio.to_thread(route.next_audio, chunk)


async def final_packets(route):
    gate = getattr(route, "speaker_gate", None)
    if gate is not None:
        tail = await asyncio.to_thread(gate.flush)
        step = route.packet_frames
        for offset in range(0, len(tail), step):
            yield tail[offset:offset + step].astype("<i2", copy=False).tobytes()
