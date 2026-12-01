"""Fetch the upstream runtime assets used by the Windows source build."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
from urllib.request import Request, urlopen
from zipfile import ZipFile


APP = Path(__file__).resolve().parents[1] / "work" / "call-interpreter"
PROTO_URL = "https://portal.volccdn.com/obj/volcfe/cloud-universal-doc/upload_967450dd993ac6fc417ab0f0c9cf9b27.zip"
PROTO_SHA = "d00600e311e9f054b638d481c890d54e01c9557c9875e9232514a3b391d7406a"
MODEL_FILE = "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/" + MODEL_FILE
MODEL_SHA = "e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25"
MODULES = {
    "common/events_pb2.py": "ea7b295907a7cd3ff718f9d8e60e17a6f2d9499a9b21a2a6ef98464170cfc1c8",
    "common/rpcmeta_pb2.py": "169c79dccf4782dca280143c65081c405420ba80b71909d9d2777433e5bb5251",
    "products/understanding/ast/ast_service_pb2.py": "2d3affccfe830457dae75163e48e36b304d35d845fac5b309b8df57fe57737f3",
    "products/understanding/base/au_base_pb2.py": "56ffa67e6339297afa6a7b50210b1f84564230980f752ac29ceaa3916c34d2be",
}


def verified(path, expected):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def download(url, expected, output):
    request = Request(url, headers={"User-Agent": "Shengqiao-asset-setup/1"})
    with urlopen(request, timeout=90) as response, output.open("wb") as target:
        shutil.copyfileobj(response, target)
    if not verified(output, expected):
        raise ValueError(f"Unexpected SHA-256 for upstream download: {url}")


def fetch_protocol(app, temp):
    package = app / "python_protogen"
    files = dict(MODULES)
    for name in MODULES:
        for directory in Path(name).parents:
            files[(directory / "__init__.py").as_posix()] = hashlib.sha256(b"").hexdigest()
    if all(verified(package / name, digest) for name, digest in files.items()):
        return
    archive = temp / "ast-python.zip"
    download(PROTO_URL, PROTO_SHA, archive)
    with ZipFile(archive) as demo:
        for name, digest in files.items():
            data = demo.read("ast_python/python_protogen/" + name)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Unexpected protobuf binding in vendor demo: {name}")
            target = package / name
            target.parent.mkdir(parents=True, exist_ok=True)
            pending = temp / "pending.py"
            pending.write_bytes(data)
            os.replace(pending, target)


def fetch_model(app, temp):
    target = app / "voice_assets" / MODEL_FILE
    if verified(target, MODEL_SHA):
        return
    pending = temp / MODEL_FILE
    download(MODEL_URL, MODEL_SHA, pending)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(pending, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path, default=APP, help="Application source directory")
    parser.add_argument("--protocol-only", action="store_true", help="Skip the optional speaker verification model")
    args = parser.parse_args()
    args.app_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.app_dir, prefix=".asset-download-") as folder:
        temp = Path(folder)
        fetch_protocol(args.app_dir, temp)
        if not args.protocol_only:
            fetch_model(args.app_dir, temp)
    print("Verified requested Shengqiao assets.")


if __name__ == "__main__":
    main()
