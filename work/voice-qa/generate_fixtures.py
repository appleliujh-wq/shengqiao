"""Recreate the public test recordings from pure tones using FFmpeg."""

from pathlib import Path
import subprocess


def main():
    directory = Path(__file__).resolve().parent / "fixtures"
    directory.mkdir(exist_ok=True)
    for name, codec, seconds in [
        ("import-check.m4a", "aac", 8),
        ("import-lossless.m4a", "alac", 8),
        ("import-stereo.mp3", "libmp3lame", 8),
        ("import-60s.m4a", "aac", 60),
        ("import-60s.mp3", "libmp3lame", 60),
    ]:
        signal = "0.1*sin(2*PI*410*t)|0.1*sin(2*PI*870*t)" if seconds == 8 else "0|0"
        source = f"aevalsrc={signal}:s=32000:d={seconds}"
        bitrate = [] if codec == "alac" else ["-b:a", "64k"]
        subprocess.run([
            "ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", source,
            "-codec:a", codec, *bitrate, "-map_metadata", "-1", str(directory / name),
        ], check=True)


if __name__ == "__main__":
    main()
