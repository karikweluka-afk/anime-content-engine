"""Quota-free, original instrumental synthesis using only the Python standard library.

This adapter intentionally does not synthesize vocals or use external samples,
soundfonts, model weights, or network services. The generated composition and
sound design are produced by this repository's deterministic oscillator code.
"""
from __future__ import annotations

import asyncio
import hashlib
import math
import re
import shutil
import struct
import subprocess
import wave
from pathlib import Path

from app.providers.base import ProviderAdapter, ProviderError, ProviderResult

_SAMPLE_RATE = 11025
_MINOR_CHORDS = (0, 5, 3, 6)
_LEAD_STEPS = (12, 15, 17, 19, 17, 15, 10, 12, 15, 17, 22, 19, 17, 15, 12, 10)


def _frequency(midi_note: int) -> float:
    return 440.0 * (2.0 ** ((midi_note - 69) / 12.0))


def _bpm(prompt: str) -> int:
    match = re.search(r"\b(\d{2,3})\s*bpm\b", prompt or "", re.IGNORECASE)
    return max(70, min(170, int(match.group(1)))) if match else 130


def _synthesize_wav(path: Path, prompt: str, duration: int) -> dict:
    duration = max(30, min(600, int(duration)))
    bpm = _bpm(prompt)
    beat_seconds = 60.0 / bpm
    seed = int.from_bytes(hashlib.sha256((prompt or "original instrumental").encode("utf-8")).digest()[:4], "big")
    root = 45 + (seed % 5)
    lead_shift = (seed >> 4) % 4
    chords = tuple(root + interval for interval in _MINOR_CHORDS)
    total_frames = duration * _SAMPLE_RATE
    path.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(_SAMPLE_RATE)
        block = bytearray()
        for frame in range(total_frames):
            t = frame / _SAMPLE_RATE
            beat_number = int(t / beat_seconds)
            beat_phase = (t / beat_seconds) - beat_number
            bar_number = beat_number // 4
            chord_root = chords[bar_number % len(chords)]
            chord_phase = t % (beat_seconds * 4)

            # Warm sustained chord bed: root, minor third, fifth and octave.
            pad = 0.0
            for semitones in (0, 3, 7, 12):
                frequency = _frequency(chord_root + semitones)
                pad += math.sin(2.0 * math.pi * frequency * t) * (0.010 if semitones == 0 else 0.006)
            pad *= 0.82 + 0.18 * math.sin(2.0 * math.pi * 0.12 * t)

            # Sub-bass pulses on the first and third beats of each bar.
            bass = 0.0
            if beat_number % 4 in (0, 2):
                bass_envelope = math.exp(-max(0.0, beat_phase) * 5.0)
                bass = math.sin(2.0 * math.pi * _frequency(chord_root - 12) * t) * 0.105 * bass_envelope

            # A restrained, original plucked motif with a short decay.
            eighth = int(t / (beat_seconds / 2.0))
            eighth_phase = (t / (beat_seconds / 2.0)) - eighth
            motif = _LEAD_STEPS[(eighth + lead_shift) % len(_LEAD_STEPS)]
            lead_frequency = _frequency(root + motif)
            lead_envelope = math.exp(-eighth_phase * 9.0)
            lead = (math.sin(2.0 * math.pi * lead_frequency * t)
                    + 0.22 * math.sin(4.0 * math.pi * lead_frequency * t)) * 0.035 * lead_envelope

            # Synthesized percussion; no sampled drums or third-party material.
            kick = 0.0
            if beat_number % 4 in (0, 2) and beat_phase < 0.22:
                kick_t = beat_phase * beat_seconds
                kick = math.sin(2.0 * math.pi * (48.0 - 18.0 * kick_t) * kick_t) * 0.22 * math.exp(-kick_t * 18.0)
            snare = 0.0
            if beat_number % 4 in (1, 3) and beat_phase < 0.12:
                snare_t = beat_phase * beat_seconds
                noise = math.sin(2.0 * math.pi * 1733.0 * t) * math.sin(2.0 * math.pi * 2711.0 * t)
                snare = noise * 0.075 * math.exp(-snare_t * 34.0)
            hat_phase = t % (beat_seconds / 2.0)
            hat = 0.0
            if hat_phase < 0.025:
                hat = math.sin(2.0 * math.pi * 6200.0 * t) * 0.018 * math.exp(-hat_phase * 100.0)

            fade_in = min(1.0, t / 1.5)
            fade_out = min(1.0, max(0.0, (duration - t) / 2.0))
            sample = (pad + bass + lead + kick + snare + hat) * fade_in * fade_out
            # Soft saturation keeps summed oscillators within a safe range.
            sample = math.tanh(sample * 1.8) * 0.82
            value = max(-32767, min(32767, int(sample * 32767)))
            block.extend(struct.pack("<h", value))
            if len(block) >= 32768:
                audio.writeframesraw(block)
                block.clear()
        if block:
            audio.writeframesraw(block)

    return {"duration_seconds": duration, "bpm": bpm, "seed": seed}


class ProceduralMusicAdapter(ProviderAdapter):
    """Local instrumental generator; no API key, quota, model download or samples."""

    def __init__(self, provider_id="procedural-music"):
        self.provider_id = provider_id

    async def execute(self, capability: str, payload: dict) -> ProviderResult:
        if capability != "music_generation":
            raise ValueError(f"Unsupported capability: {capability}")
        output = Path(payload["output_path"])
        output.parent.mkdir(parents=True, exist_ok=True)
        duration = max(30, min(600, int(payload.get("duration", 180))))
        prompt = str(payload.get("prompt") or payload.get("caption") or "dark cinematic instrumental")
        wav_path = output.with_suffix(".procedural.wav")
        try:
            details = await asyncio.to_thread(_synthesize_wav, wav_path, prompt, duration)
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                raise ProviderError("ffmpeg is required to encode procedural music as MP3", retryable=True)
            await asyncio.to_thread(
                subprocess.run,
                [ffmpeg, "-y", "-v", "error", "-i", str(wav_path), "-codec:a", "libmp3lame",
                 "-b:a", "192k", "-ar", "44100", str(output)],
                check=True, capture_output=True, timeout=max(120, duration * 3),
            )
            if not output.is_file() or output.stat().st_size < 1024:
                raise ProviderError("Procedural music encoder produced an empty audio file", retryable=True)
            return ProviderResult(
                output=str(output),
                usage=0,
                metadata={
                    "provider": self.provider_id,
                    "generation_method": "original_procedural_synthesis",
                    "instrumental": True,
                    "lyrics_used": False,
                    "commercial_use_basis": "original_synthesis_no_external_samples_or_model_weights",
                    **details,
                },
            )
        except ProviderError:
            raise
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise ProviderError(f"Procedural music generation failed: {exc}", retryable=True) from exc
        finally:
            wav_path.unlink(missing_ok=True)
