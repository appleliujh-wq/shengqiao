"""Apply the iPhone relay update to a private copy of the pinned Go module."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


module = "github.com/purpshell/meowcaller"
version = "v0.0.0-20260906234207-c48c3e2a243c"
checksum = "h1:WTKYJ34EcGTL5hsZWMMfPlDFgNEmiw+GjkgZL3YYbHg="


def prepare(build: Path) -> None:
    ios = Path(__file__).resolve().parent
    info = json.loads(subprocess.check_output(
        ["go", "mod", "download", "-json", module], cwd=ios
    ))
    if (info["Path"], info["Version"], info["Sum"]) != (module, version, checksum):
        raise RuntimeError("Review the relay patch before changing the meowcaller version.")

    target = build / "meowcaller"
    with zipfile.ZipFile(info["Zip"]) as archive:
        archive.extractall(build)
    (build / f"{module}@{version}").rename(target)
    for name in (
        "outbound-relay.patch", "relay-context.patch", "relay-apple-address.patch",
        "relay-retry.patch", "relay-candidates.patch", "relay-handshake-result.patch",
        "relay-eligible-backup.patch", "relay-web-port.patch", "relay-port-race.patch",
        "outgoing-media-signaling.patch", "media-control-observation.patch",
    ):
        patch = ios / "patches" / name
        subprocess.run(["git", "apply", "--no-index", "--unidiff-zero", "-p1", str(patch)],
                       cwd=target, check=True)

    go_mod = build / "iphone.mod"
    shutil.copyfile(ios / "go.mod", go_mod)
    shutil.copyfile(ios / "go.sum", go_mod.with_suffix(".sum"))
    subprocess.run(["go", "mod", "edit", f"-modfile={go_mod}",
                    f"-replace={module}={target.as_posix()}"], cwd=ios, check=True)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve())
