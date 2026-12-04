#!/usr/bin/env python3
"""Record a short microphone sample and transcribe it with a bundled Vosk model."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from vosk import KaldiRecognizer, Model


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--arecord", required=True, type=Path)
    args = parser.parse_args()

    try:
        model = Model(str(args.model))
        with tempfile.TemporaryDirectory(prefix="ai-buddy-speech-") as directory:
            recording = Path(directory) / "microphone.wav"
            subprocess.run(
                [
                    str(args.arecord),
                    "-q",
                    "-D",
                    "default",
                    "-f",
                    "S16_LE",
                    "-r",
                    "16000",
                    "-c",
                    "1",
                    "-d",
                    "15",
                    str(recording),
                ],
                check=True,
                timeout=20,
            )
            with wave.open(str(recording), "rb") as audio:
                if (
                    audio.getnchannels() != 1
                    or audio.getsampwidth() != 2
                    or audio.getframerate() != 16000
                ):
                    raise ValueError("The microphone recording format is not supported.")
                recognizer = KaldiRecognizer(model, audio.getframerate())
                while frames := audio.readframes(4000):
                    recognizer.AcceptWaveform(frames)
                result = json.loads(recognizer.FinalResult())
        text = result.get("text", "").strip()
        if not text:
            print("No speech was recognized. Please try again.", file=sys.stderr)
            return 1
        print(text)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Linux speech recognition failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
