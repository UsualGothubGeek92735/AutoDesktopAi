#!/usr/bin/env python3
"""Record a short microphone sample and transcribe it with a bundled Vosk model."""

from __future__ import annotations

import argparse
import json
import os
import re
import select
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path


def normalized_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def wake_request_text(text: str, assistant_name: str) -> str | None:
    words = normalized_words(text)
    wake_words = ["hey", *normalized_words(assistant_name)]
    if not wake_words or words[: len(wake_words)] != wake_words:
        return None
    return " ".join(words[len(wake_words) :])


def emit_event(event: str, **fields: str) -> None:
    print(json.dumps({"event": event, **fields}), flush=True)


def listen_for_wake(model_path: Path, arecord_path: Path, assistant_name: str) -> int:
    audio = None
    try:
        from vosk import KaldiRecognizer, Model

        model = Model(str(model_path))
        audio = subprocess.Popen(
            [
                str(arecord_path),
                "-q",
                "-D",
                "default",
                "-f",
                "S16_LE",
                "-r",
                "16000",
                "-c",
                "1",
                "-t",
                "raw",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        if audio.stdout is None:
            raise RuntimeError("The microphone recorder did not provide an audio stream.")
        recognizer = KaldiRecognizer(model, 16000)
        activated = False
        command_deadline = None
        emit_event("ready")

        while True:
            if command_deadline is not None and time.monotonic() >= command_deadline:
                emit_event("timeout")
                return 0
            ready, _, _ = select.select([audio.stdout, sys.stdin.buffer], [], [], 0.5)
            if sys.stdin.buffer in ready:
                if sys.stdin.buffer.readline().strip().casefold() == b"stop":
                    emit_event("stopped")
                    return 0
            if audio.poll() is not None:
                raise RuntimeError(
                    "The microphone recorder stopped. Check microphone permissions and the default audio input."
                )
            if audio.stdout not in ready:
                continue
            frames = os.read(audio.stdout.fileno(), 8000)
            if not frames:
                raise RuntimeError("The microphone audio stream ended unexpectedly.")
            if not recognizer.AcceptWaveform(frames):
                continue

            text = json.loads(recognizer.Result()).get("text", "").strip()
            if not text:
                continue
            if not activated:
                request = wake_request_text(text, assistant_name)
                if request is None:
                    continue
                activated = True
                command_deadline = time.monotonic() + 15
                emit_event("wake")
                if request:
                    emit_event("recognized", text=request)
                    return 0
            else:
                emit_event("recognized", text=text)
                return 0
    except (
        ImportError,
        OSError,
        RuntimeError,
        ValueError,
        subprocess.SubprocessError,
    ) as error:
        emit_event("error", message=f"Linux wake-word listening failed: {error}")
        return 1
    finally:
        if audio is not None and audio.poll() is None:
            audio.terminate()
            try:
                audio.wait(timeout=2)
            except subprocess.TimeoutExpired:
                audio.kill()
                audio.wait()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--arecord", required=True, type=Path)
    parser.add_argument("--wake-name")
    args = parser.parse_args()
    try:
        if args.wake_name is not None:
            return listen_for_wake(args.model, args.arecord, args.wake_name)

        from vosk import KaldiRecognizer, Model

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
