# Maintenance-room art foundation

The four SVG surface textures and procedural meshes in `scripts/room_art.gd` are original project-authored assets, generated for this game. No third-party model or image was copied. They are bundled in the Godot export and require no network. Third-party CC0 environment and rigged-character asset selection remains a separate pass; record each source URL, license, version and imported files before integrating. Keep models and textures under `res://`.

Visual QA: compare power off/on and flashlight on, check full-room visibility, desk/door approach clearances, note reveal, keypad and breaker indicators, and door escape. Headless tests do not establish visual fidelity or GPU frame rate.

## Eli character candidate

Source: [Tevy Casual Walker, v1](https://tevy.dev/models/casual-walker), CC0 1.0 (https://creativecommons.org/publicdomain/zero/1.0/). LOD0 GLB, 27,997 triangles, 1,789,516 bytes. Pinned download: https://tevy.dev/models/casual-walker/v1/lod0.glb. SHA-256: `60f7fec2c35fc46b848d99da4c67f43213eea6d8464aa05ac683ffacf2a576d7` (published asset catalog). The build fetches and verifies the binary with `python tools/prepare_eli_asset.py`, imports it into Godot and embeds it in the exported executable. Never fetch at gameplay time. No model/voice settings changed. Rig alignment and animation appearance require visual QA.

Godot 4.5.2 cannot import the source's required meshopt and mesh-quantization extensions. The pinned build-only Node conversion decodes meshopt, dequantizes geometry, removes only the unsupported compression extension, then verifies the output GLB. For an editor checkout install the pinned tools from CI first. Node and npm packages are not part of the portable game.
