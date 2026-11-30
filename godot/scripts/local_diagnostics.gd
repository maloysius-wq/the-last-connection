extends RefCounted
## Local-only fallback when the HTTP bridge has exited. Fixed paths, bounded tails.

const LOGS = ["launcher.log", "llama-server.log", "game.log", "runtime-status.json"]
const LOG_LIMIT := 192000

static func _tail(path: String, limit: int, start: int = 0) -> PackedByteArray:
    var file := FileAccess.open(path, FileAccess.READ)
    if file == null:
        return PackedByteArray()
    var end := file.get_length()
    file.seek(maxi(maxi(0, mini(start, end)), end - limit))
    var data := file.get_buffer(mini(limit, end - file.get_position()))
    file.close()
    return data

static func _put(zip: ZIPPacker, name: String, bytes: PackedByteArray) -> Error:
    var result := zip.start_file(name)
    if result != OK:
        return result
    result = zip.write_file(bytes)
    var closed := zip.close_file()
    return result if result != OK else closed

static func build(path: String, data_dir: String, logs_dir: String, session_id: String,
        transcript: String, world: Dictionary) -> Error:
    var safe_id := RegEx.new()
    safe_id.compile("^[A-Za-z0-9_-]{1,64}$")
    if safe_id.search(session_id) == null:
        return ERR_INVALID_PARAMETER
    var zip := ZIPPacker.new()
    var result := zip.open(path)
    if result != OK:
        return result
    var files: Dictionary = {
        "README.txt": ("LOCAL FALLBACK REPORT\nThe AI bridge could not export. This is a local snapshot of the displayed transcript, room state, and available saved diagnostics. Runtime logs can contain local paths; no audio or models included. No automatic upload.").to_utf8_buffer(),
        "conversation.txt": transcript.right(500000).to_utf8_buffer(),
        "current_room.json": JSON.stringify(world, "  ").to_utf8_buffer(),
        "export_manifest.json": JSON.stringify({"session_id": session_id,
            "format": 2, "fallback": true, "utc": Time.get_datetime_string_from_system(true) + "Z"}, "  ").to_utf8_buffer()
    }
    var session_folder := data_dir.path_join("sessions")
    var state := _tail(session_folder.path_join(session_id + ".json"), 256000)
    var trace := _tail(session_folder.path_join(session_id + ".diagnostics.jsonl"), 1500000)
    if not state.is_empty():
        files["conversation_state.json"] = state
    if not trace.is_empty():
        files["diagnostics.jsonl"] = trace
    if not logs_dir.is_empty():
        var boundaries := {}
        var raw := _tail(logs_dir.path_join("launch-boundaries.json"), 4096)
        if not raw.is_empty():
            var parser := JSON.new()
            if parser.parse(raw.get_string_from_utf8()) == OK and typeof(parser.data) == TYPE_DICTIONARY:
                boundaries = parser.data
        for name in LOGS:
            var begin := 0 if name == "runtime-status.json" else int(boundaries.get(name, 0))
            var bytes := _tail(logs_dir.path_join(name), LOG_LIMIT, begin)
            if not bytes.is_empty():
                files["runtime/" + name] = bytes
            var prior := _tail(logs_dir.path_join("previous-launch").path_join(name), LOG_LIMIT)
            if not prior.is_empty():
                files["runtime/previous/" + name] = prior
    for name in files:
        result = _put(zip, name, files[name])
        if result != OK:
            zip.close()
            DirAccess.remove_absolute(path)
            return result
    result = zip.close()
    if result != OK:
        DirAccess.remove_absolute(path)
    return result
