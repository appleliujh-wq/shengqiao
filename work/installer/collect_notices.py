"""Copy the license texts from the actual Windows Python and wheel distributions."""

from importlib.metadata import distribution
from pathlib import Path
import shutil
import sys


def copy_notice(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def main():
    destination = Path(sys.argv[1])
    base = Path(sys.base_prefix)
    copy_notice(base / "LICENSE.txt", destination / "Python/LICENSE.txt")
    for name in ("Tcl", "Tk"):
        for notice in sorted((base / "tcl").glob(f"{name.lower()}[0-9]*/license.terms")):
            copy_notice(notice, destination / name / notice.name)

    distribution_names = [
        "cffi", "numpy", "packaging", "protobuf", "pycparser", "pyinstaller",
        "sherpa-onnx", "sherpa-onnx-core", "sounddevice", "websockets",
    ]
    installed = [f"CPython {sys.version.split()[0]} for Windows x64"]
    for name in distribution_names:
        dist = distribution(name)
        installed.append(f"{name} {dist.version}")
        for file in dist.files or []:
            if not file.parts[0].endswith(".dist-info"):
                continue
            parts = file.parts[1:]
            if not parts:
                continue
            if parts[0].lower() == "licenses" or file.name.lower().startswith(("license", "notice", "copying")):
                copy_notice(dist.locate_file(file), destination.joinpath(name, *parts))
    (destination / "COMPONENTS.txt").write_text("\n".join(installed) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
