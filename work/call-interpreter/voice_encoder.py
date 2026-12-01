"""Offline speaker embeddings for 16 kHz mono PCM, using the bundled CAM++ model."""

from pathlib import Path

import numpy as np


MODEL_ID = "3dspeaker-campplus-zh-cn-16k-common-e6af4d4c"
MODEL_FILE = "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
SAMPLE_RATE = 16_000


class SpeakerEncoder:
    def __init__(self):
        import sherpa_onnx

        model = Path(__file__).resolve().parent / "voice_assets" / MODEL_FILE
        if not model.is_file():
            raise FileNotFoundError("未找到本地声纹模型，请重新安装声桥。")
        config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model), num_threads=2, provider="cpu")
        if not config.validate():
            raise RuntimeError("无法载入本地声纹模型，请重新安装声桥。")
        self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)

    def embed(self, samples):
        pcm = np.ascontiguousarray(samples, dtype=np.float32)
        if pcm.ndim != 1 or len(pcm) < SAMPLE_RATE or not np.all(np.isfinite(pcm)):
            raise ValueError("声纹分析需要至少一秒的单声道语音。")
        if float(np.max(np.abs(pcm))) < 1e-4:
            raise ValueError("没有可以识别的语音。")
        stream = self._extractor.create_stream()
        stream.accept_waveform(SAMPLE_RATE, pcm)
        stream.input_finished()
        if not self._extractor.is_ready(stream):
            raise ValueError("语音太短，无法取得声纹。")
        vector = np.asarray(self._extractor.compute(stream), dtype=np.float32)
        norm = float(np.linalg.norm(vector))
        if vector.ndim != 1 or not vector.size or not np.isfinite(norm) or norm <= 1e-8:
            raise ValueError("当前录音无法取得有效声纹。")
        return vector / norm
