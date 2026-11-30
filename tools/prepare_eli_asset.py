"""Acquire the exact CC0 character before Godot import; never run at gameplay time."""
from pathlib import Path
import hashlib
import json
import struct
import subprocess
import tempfile
from urllib import request

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "godot/art/characters/eli.glb"
SOURCE = "https://tevy.dev/models/casual-walker/v1/lod0.glb"
SIZE = 1789516
SHA256 = "60f7fec2c35fc46b848d99da4c67f43213eea6d8464aa05ac683ffacf2a576d7"
CLIPS = {"idle", "walk", "look_around", "wave"}


def validate(data, *, original=True):
    if original and (len(data) != SIZE or hashlib.sha256(data).hexdigest() != SHA256):
        raise ValueError("Eli asset size or SHA-256 differs from the pinned CC0 release")
    magic, version, length = struct.unpack_from("<4sII", data)
    if magic != b"glTF" or version != 2 or length != len(data):
        raise ValueError("Invalid GLB container")
    json_size, chunk_type = struct.unpack_from("<I4s", data, 12)
    if chunk_type != b"JSON":
        raise ValueError("Missing GLB JSON chunk")
    model = json.loads(data[20:20 + json_size])
    if any("uri" in entry for group in ("buffers", "images") for entry in model.get(group, [])):
        raise ValueError("Character asset must not reference external resources")
    if not model.get("skins") or not model.get("meshes"):
        raise ValueError("Character asset lacks a skinned mesh")
    actual_clips = {clip.get("name", "").lower() for clip in model.get("animations", [])}
    if not CLIPS.issubset(actual_clips):
        raise ValueError("Character asset is missing expected clips: " + str(actual_clips))
    if not original and {"EXT_meshopt_compression", "KHR_mesh_quantization"}.intersection(model.get("extensionsUsed", [])):
        raise ValueError("Converted model still uses unsupported compression")
    if not original:
        for skin in model["skins"]:
            print("Rig joints:", [model["nodes"][idx].get("name", "") for idx in skin["joints"]])
    print("Verified " + ("source" if original else "Godot-compatible") + " CC0 character:", len(data), "bytes;", len(model["skins"]), "skins;", sorted(actual_clips))
    return model


def main():
    req = request.Request(SOURCE, headers={"User-Agent": "TheLastConnection-asset-build/1"})
    with request.urlopen(req, timeout=60) as response:
        if not response.geturl().startswith("https://"):
            raise ValueError("Refusing insecure asset redirect")
        data = response.read(SIZE + 1)
    validate(data)
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        original = Path(temp) / "source.glb"
        converted = Path(temp) / "converted.glb"
        original.write_bytes(data)
        subprocess.run(["node", str(ROOT / "tools/eli_asset_tools/convert.mjs"),
                        str(original), str(converted)], check=True, timeout=120)
        result = converted.read_bytes()
        validate(result, original=False)
        temporary = TARGET.with_suffix(".tmp")
        temporary.write_bytes(result)
        temporary.replace(TARGET)


if __name__ == "__main__":
    main()
