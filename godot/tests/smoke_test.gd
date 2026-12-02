extends SceneTree
## Real Godot smoke test. Use: godot --headless --path godot --script res://tests/smoke_test.gd

var failures: Array[String] = []

func _initialize() -> void:
    call_deferred("_run")

func _expect(condition: bool, message: String) -> void:
    if not condition:
        failures.append(message)
        push_error("SMOKE FAILED: " + message)

func _run() -> void:
    var scene: PackedScene = load("res://scenes/Main.tscn")
    _expect(scene != null, "Main scene loads")
    if scene == null:
        quit(1)
        return
    var app := scene.instantiate()
    root.add_child(app)
    await process_frame
    var world = app.get("world")
    _expect(world != null, "Main initializes the 3D world")
    _expect(str(ProjectSettings.get_setting("display/window/stretch/aspect")) == "expand",
        "Window aspect changes expand the canvas without non-uniform stretching")
    var world_monitor: SubViewportContainer = app.get("world_monitor")
    var world_viewport: SubViewport = app.get("world_viewport")
    _expect(world_monitor != null and world_viewport != null,
        "Camera feed has an explicitly managed SubViewport")
    if world_monitor != null and world_viewport != null:
        _expect(world_monitor.stretch, "Camera feed delegates resizing to Godot's responsive SubViewportContainer")
        var original_window_size := root.size
        for test_size in [Vector2i(960, 540), Vector2i(1280, 720),
                Vector2i(1600, 1000), Vector2i(1920, 1080), Vector2i(2560, 1080)]:
            root.size = test_size
            await process_frame
            await process_frame
            var expected_viewport_size := Vector2i(roundi(world_monitor.size.x),
                roundi(world_monitor.size.y))
            _expect(world_monitor.size.x > 0 and world_monitor.size.y > 0
                and world_viewport.size == expected_viewport_size,
                "3D render target automatically matches window resize " + str(test_size))
        root.size = original_window_size
        await process_frame
        await process_frame
        _expect(world_viewport.size == Vector2i(roundi(world_monitor.size.x),
            roundi(world_monitor.size.y)), "3D render target returns to the original window size")
    if world == null:
        quit(1)
        return
    # Art must be local, separate from gameplay state, and follow power/door flags.
    _expect(world.get_node_or_null("RoomArt/LampDiffuser") != null, "Local practical light fixture exists")
    var floor_art: MeshInstance3D = world.get_node_or_null("TexturedFloor")
    var floor_material: StandardMaterial3D = floor_art.material_override as StandardMaterial3D if floor_art != null else null
    _expect(floor_material != null and floor_material.albedo_texture != null,
        "Floor uses a bundled texture")
    _expect(world.flashlight_mesh.get_node_or_null("BatteryTube") != null, "Detailed flashlight is bundled")
    _expect(world.exit_door_mesh.get_node_or_null("Handle") != null, "Handle follows door visibility")
    _expect(world.get_node_or_null("RoomArt/KeyGlyph0") != null, "Keypad has visible numbered keys")
    _expect(not world.snapshot()["objects"].has("StorageCrate"), "Decorative clutter never creates AI capabilities")
    _expect(world.eli_visual.ready_model, "Packaged CC0 humanoid model imported")
    if not world.eli_visual.ready_model:
        quit(1)
        return
    _expect(world.eli_visual.skeleton.get_bone_count() >= 20, "Eli uses a real skeletal rig")
    _expect(world.eli_visual.active_clip == "idle", "Eli starts with animated idle")
    _expect(world.eli_visual.hand_socket != null, "Rig has a right-hand attachment")
    var rig: Node3D = world.eli_visual.model
    var pivot: Node3D = world.eli_visual.scale_pivot
    _expect(pivot.scale.is_equal_approx(Vector3.ONE * 1.10), "Only visual pivot gets the ten percent scale")
    _expect(pivot.position.is_equal_approx(Vector3.ZERO), "No artificial floor lift on visual pivot")
    _expect(rig.transform.is_equal_approx(world.eli_visual.imported_transform),
        "Imported rig transform is preserved before animation")
    _expect(world.actor.scale.is_equal_approx(Vector3.ONE), "Actor movement coordinates remain unscaled")
    if is_instance_valid(world.held_flashlight):
        _expect(absf(world.held_flashlight.scale.x * world.eli_visual.model_scale_factor - 1.0) < 0.001,
            "Held flashlight preserves its original size")
    # The world smoke test drives actions directly. Disconnect the real
    # terminal's bridge callback so it does not attempt localhost POSTs
    # without a server and interfere with the input-focus test.
    var bridge_callback := Callable(app, "_on_world_action_finished")
    if world.action_finished.is_connected(bridge_callback):
        world.action_finished.disconnect(bridge_callback)
    var entry: LineEdit = app.get("input")
    _expect(entry != null, "Terminal chat field exists")
    if entry != null:
        # Check editor focus without an AI bridge and verify that drafting is
        # possible while a previous request is still pending.
        entry.release_focus()
        app.call("_send_pressed")
        await process_frame
        _expect(entry.has_focus(), "Clicking TRANSMIT returns focus to chat")
        var payload := {"session_id": "smoke", "player_text": "Check", "world": world.snapshot()}
        app.call("_request", "/api/decide", payload, "decide")
        _expect(entry.editable, "Chat stays editable while Eli thinks")
        entry.text = "next instruction"
        app.get("http").cancel_request()
        app.call("_idle")
        await process_frame
        _expect(entry.has_focus(), "Chat regains focus after request is done")
        _expect(entry.text == "next instruction", "Draft survives between interactions")
        entry.clear()
        # Failed decisions recover text for manual review, not automatic replay.
        var failure_body := JSON.stringify({"error": "Local dialogue model request failed",
            "category": "invalid_json", "hint": "Try your message again."}).to_utf8_buffer()
        app.set("pending_player_text", "Can you hear me?")
        app.set("request_stage", "decide")
        app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 503, PackedStringArray(), failure_body)
        _expect(entry.text == "Can you hear me?", "Failed decision restores original message")
        _expect(app.get("request_stage") == "idle", "Failure returns the terminal to idle")
        _expect(not bool(app.get("send_button").disabled), "Failure restores the transmit control")
        _expect("invalid response" in str(app.get("log_view").get_parsed_text()),
            "Structured error is explained without dumping raw JSON")
        _expect(str(app.get("pending_player_text")).is_empty(), "Failure clears pending request ownership")
        entry.text = "A newer draft"
        app.set("pending_player_text", "Previous message")
        app.set("request_stage", "decide")
        app.call("_on_http_completed", HTTPRequest.RESULT_TIMEOUT, 0, PackedStringArray(), PackedByteArray())
        _expect(entry.text == "A newer draft", "Timeout does not overwrite a newer draft")
        _expect("timed out" in str(app.get("log_view").get_parsed_text()), "Timeout gets a distinct explanation")
        entry.clear()
        app.set("pending_player_text", "Review malformed reply")
        app.set("request_stage", "decide")
        app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200, PackedStringArray(), "[]".to_utf8_buffer())
        _expect(entry.text == "Review malformed reply", "Unreadable success payload recovers text")
        entry.clear()
        var before_failure: Dictionary = world.snapshot()
        app.get("queued_actions").append({"action": "move_to", "target": "keypad"})
        app.set("request_stage", "outcome")
        app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 503, PackedStringArray(), failure_body)
        _expect(app.get("queued_actions").is_empty(), "Failed outcome cancels remaining physical actions")
        _expect(entry.text.is_empty(), "Failed outcome does not restore or replay a player command")
        _expect(world.snapshot() == before_failure, "Failed outcome never changes the authoritative room")
        _expect("was not undone" in str(app.get("log_view").get_parsed_text()),
            "Outcome failure distinguishes physical reality from a missing receipt")
        entry.clear()
        # Lost Windows focus must not swallow the FIRST character when the
        # terminal is already showing READY. No focus-exited regrab callback.
        entry.release_focus()
        var first_key := InputEventKey.new()
        first_key.pressed = true
        first_key.unicode = 120 # x
        app.call("_unhandled_key_input", first_key)
        _expect(entry.has_focus(), "Unfocused READY chat accepts a keyboard press")
        _expect(entry.text == "x", "Unfocused READY chat does not lose the first typed character")
        entry.clear()
        # The UI logs the full bridge response; the bridge itself must ensure
        # its text has a complete ending, not truncate at 650 characters.
        var full_reply := "I'm listening. " + "This is an intentionally long complete sentence. ".repeat(18)
        app.set("request_stage", "decide")
        entry.release_focus()
        app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200,
            PackedStringArray(),
            JSON.stringify({"speech": full_reply, "action": "wait", "target": ""}).to_utf8_buffer())
        _expect(full_reply in str(app.get("log_view").get_parsed_text()),
            "Terminal preserves full responses beyond the old 650-character cutoff")
        _expect(entry.has_focus(), "Chat focus is restored immediately when READY is shown")
        entry.clear()
    # Phase 3 voice is opt-in and must not replace keyboard, subtitles or
    # the saved action queue when no microphone/AI engine exists in CI.
    var mic_control: Button = app.get("microphone_button")
    var mute_control: CheckButton = app.get("voice_mute_button")
    var text_mode: CheckButton = app.get("voice_text_only_button")
    _expect(mic_control != null and mute_control != null and text_mode != null,
        "Voice push-to-talk, mute and text-only controls exist")
    _expect(app.get("mic_recorder") != null and app.get("eli_voice_player") != null,
        "Godot initializes capture and synthesized speech playback")
    _expect(app.get("voice_stt_http") != null and app.get("voice_tts_http") != null,
        "Mic and speech have separate HTTP clients from the action queue")
    # Simulate an already-issued silent startup request. It owns the speech
    # slot but cannot become a subtitle, audio buffer, or world action.
    var old_transcript := str(app.get("log_view").get_parsed_text())
    app.set("voice_warmup_active", true)
    app.set("tts_pending", true)
    app.set("voice_warmup_settings", {"engine": app.get("voice_engine"),
        "profile": app.get("voice_profile"), "threads": app.get("voice_threads")})
    app.call("_on_eli_wav", HTTPRequest.RESULT_SUCCESS, 200, PackedStringArray(),
        JSON.stringify({"engine": "nano_cuda", "seconds": 1.5}).to_utf8_buffer())
    _expect(not bool(app.get("voice_warmup_active")) and not bool(app.get("tts_pending")),
        "Silent warmup frees the same HTTP slot for gameplay speech")
    _expect(app.get("voice_buffer").is_empty() and not app.get("eli_voice_player").playing,
        "Warmup does not play or buffer audio")
    _expect(str(app.get("log_view").get_parsed_text()) == old_transcript,
        "Warmup cannot create conversation entries")
    app.set("voice_warmup_active", true)
    app.set("tts_pending", true)
    app.call("_on_eli_wav", HTTPRequest.RESULT_TIMEOUT, 0, PackedStringArray(), PackedByteArray())
    _expect(not bool(app.get("tts_pending")), "Warmup failure does not jam speech")
    app.set("voice_warmup_checked", false)
    app.set("voice_muted", true)
    app.call("_start_voice_warmup", {"nano_cuda_ready": true, "nano_ready": true})
    _expect(not bool(app.get("voice_warmup_active")), "Muted startup does not synthesize")
    app.set("voice_muted", false)
    app.set("voice_warmup_checked", false)
    app.set("tts_ready", true)
    app.call("_start_voice_warmup", {"startup_voice": {"status": "ready", "engine": "nano_cuda"},
        "nano_cuda_ready": true})
    _expect(not bool(app.get("voice_warmup_active")) and not bool(app.get("tts_pending")),
        "Launcher readiness does not trigger duplicate in-game synthesis")
    app.set("voice_warmup_checked", false)
    app.call("_start_voice_warmup", {"startup_voice": {"status": "disabled"}})
    _expect(not bool(app.get("tts_ready")), "Explicit launch without speech is respected")
    var engine_control: OptionButton = app.get("voice_engine_control")
    _expect(engine_control != null and engine_control.item_count == 6,
        "Voice Studio includes auto CUDA, explicit CPU, native engines, and Piper")
    if engine_control != null:
        _expect(engine_control.is_item_disabled(2), "Native Nano requires successful local setup")
        _expect(engine_control.is_item_disabled(3), "Vulkan requires its own successful local setup")
        _expect(engine_control.is_item_disabled(4), "CUDA requires its own successful local setup")
        _expect("Automatic" in engine_control.get_item_text(0), "Automatic voice prefers CUDA")
        _expect("CPU" in engine_control.get_item_text(5), "Explicit Nano CPU remains selectable")
    var fallback_path := "user://tlc-smoke-offline.zip"
    var diagnostics_script = load("res://scripts/local_diagnostics.gd")
    var fallback_result: Error = diagnostics_script.build(fallback_path, "user://", "", "smoke_export",
        "Local bridge unavailable", {"lights_on": true})
    _expect(fallback_result == OK, "Godot can create diagnostics without a live bridge")
    if fallback_result == OK:
        var fallback_zip := ZIPReader.new()
        _expect(fallback_zip.open(fallback_path) == OK, "Fallback diagnostics are a readable ZIP")
        _expect(fallback_zip.read_file("conversation.txt").get_string_from_utf8() == "Local bridge unavailable",
            "Fallback includes the visible transcript")
        _expect(fallback_zip.file_exists("current_room.json"), "Fallback includes room state")
        fallback_zip.close()
        DirAccess.remove_absolute(ProjectSettings.globalize_path(fallback_path))
    if mic_control != null and text_mode != null:
        _expect(mic_control.focus_mode == Control.FOCUS_NONE,
            "Holding the microphone button does not steal chat keyboard focus")
        app.call("_on_text_only", true)
        app.call("_start_microphone_recording")
        _expect(not bool(app.get("microphone_recording")),
            "Text-only mode physically disables microphone capture")
        app.call("_message", "ELI", "This reply stays visible without voice hardware.")
        _expect("This reply stays visible" in str(app.get("log_view").get_parsed_text()),
            "Eli's subtitles remain when speech output is disabled")
        app.call("_on_text_only", false)
    # A prior focus-exited callback forced the input to grab focus while the
    # player was clicking CHECK FOR UPDATES, potentially canceling its press.
    var update_btn: Button = app.get("update_button")
    var transmit_btn: Button = app.get("send_button")
    _expect(update_btn != null and transmit_btn != null, "Terminal buttons exist")
    if update_btn != null and transmit_btn != null and entry != null:
        _expect(update_btn.focus_mode == Control.FOCUS_NONE,
            "Checking for updates does not steal chat keyboard focus")
        _expect(transmit_btn.focus_mode == Control.FOCUS_NONE,
            "Transmit does not steal chat keyboard focus")
        _expect(entry.get_signal_connection_list("focus_exited").is_empty(),
            "No focus-exited callback can interrupt a button click")
        # Exercise the actual signal wiring and immediate feedback without
        # relying on GitHub or an AI bridge in the headless test runner.
        update_btn.pressed.emit()
        _expect(str(app.get("update_stage")) == "check",
            "Update button press starts a release check")
        _expect(update_btn.text == "CHECKING GITHUB...",
            "Release check immediately changes the button label")
        _expect(str(app.get("status").text) == "Checking GitHub releases...",
            "Release check immediately shows feedback beside the conversation")
        _expect("Checking GitHub for a newer Windows game release" in str(app.get("log_view").get_parsed_text()),
            "Release check leaves a visible SYSTEM status in the chat log")
        app.get("update_http").cancel_request()
        app.call("_update_idle")
        _expect(not update_btn.disabled and update_btn.text == "CHECK FOR UPDATES",
            "Update button can be used again after a check finishes")
    var export_btn: Button = app.get("export_button")
    _expect(export_btn != null, "Player can export conversation and diagnostics as ZIP")
    if export_btn != null:
        _expect(export_btn.focus_mode == Control.FOCUS_NONE,
            "Export button does not steal keyboard focus from chat")
        _expect(not export_btn.disabled,
            "Export button is accessible without starting an action")
    # The previous release accepted creative experiments from the LLM but
    # mistakenly omitted "experiment" in the Godot queue whitelist. Ensure
    # semantic plans that passed the server can actually reach the engine.
    _expect(bool(app.call("_valid_queue_step", {
        "action": "experiment", "target": "exit_door", "argument": "knock three times"
    })), "Freeform experiments pass the game's queue validator")
    _expect(bool(app.call("_valid_queue_step", {
        "action": "experiment", "target": "room", "argument": "dance in place"
    })), "In-place creative gestures pass the game's queue validator")
    _expect(not bool(app.call("_valid_queue_step", {
        "action": "experiment", "target": "room", "argument": ""
    })), "Creative attempts require a meaningful physical description")
    _expect(bool(app.call("_valid_queue_step", {
        "action": "use", "target": "breaker_box", "argument": ""
    })), "Normalized breaker action reaches Godot without unsupported arguments")
    _expect(not bool(app.call("_valid_queue_step", {
        "action": "use", "target": "breaker_box", "argument": "flip_up"
    })), "Raw model-specific arguments must be normalized before the engine")
    var pre_experiment_power := bool(world.snapshot()["lights_on"])
    world.perform_action("experiment", "room", "dance awkwardly to test the camera")
    var weird: Array = await world.action_finished
    _expect(weird[2] == true and "dance awkwardly" in str(weird[3]),
        "Eli actually attempts a free-form movement inside the room")
    _expect(world.snapshot()["lights_on"] == pre_experiment_power,
        "Unusual physical experiments cannot invent electricity or puzzle success")
    world.perform_action("experiment", "exit_door", "knock on the door")
    weird = await world.action_finished
    _expect(weird[2] == true and "knock on the door" in str(weird[3]),
        "Eli walks to the real door and experiments without an artificial phrase dictionary")
    _expect(world.snapshot()["actor_at"] == "exit_door",
        "Experiment changes position to the real prop")
    _expect(not world.snapshot()["door_unlocked"],
        "Creative experiments do not counterfeit a keypad unlock")
    world.reset_state()
    _expect(world.snapshot()["objects"].has("desk") and
            world.snapshot()["objects"].has("wall"),
        "Room surfaces are now present as actual visible scene targets")
    _expect(not world.snapshot()["inventory"].has("flashlight"), "Flashlight begins on desk")
    world.perform_action("move_to", "breaker_box")
    var moved: Array = await world.action_finished
    _expect(moved[2] == true, "Movement to the breaker box completed")
    _expect(world.snapshot().get("actor_at") == "breaker_box",
        "Snapshot reports actual breaker position")
    _expect(world.eli_visual.active_clip == "idle", "Eli returns to idle after walking")
    _expect(world.actor.position.distance_to(world.object_positions["breaker_box"]) < 0.12,
        "Eli physically reached the breaker box")
    _expect("breaker" in str(world.snapshot().get("last_observation", "")),
        "Snapshot carries actual recent observation")
    world.perform_action("move_to", "breaker_box")
    moved = await world.action_finished
    _expect(moved[2] == true and "already" in str(moved[3]),
        "Repeated move correctly reports Eli already standing there")
    var saved_position: Dictionary = world.export_state()
    world.reset_state()
    world.restore_state(saved_position)
    _expect(world.snapshot().get("actor_at") == "breaker_box",
        "Current position persists after save and restore")
    world.reset_state()
    world.perform_action("move_to", "keypad")
    moved = await world.action_finished
    _expect(world.snapshot().get("actor_at") == "keypad",
        "A second destination changes actual position")
    world.reset_state()
    # The user can request "go to the pin pad and take a look": a single
    # inspect action must actually WALK to the keypad, then examine its red
    # indicator. It must not just say that Eli is walking.
    world.perform_action("inspect", "keypad")
    moved = await world.action_finished
    _expect(moved[2] == true and "glows red" in str(moved[3]),
        "Keypad inspection reports the real red indicator")
    _expect(world.snapshot().get("actor_at") == "keypad",
        "Inspect physically walks Eli from desk to keypad")
    _expect(world.actor.position.distance_to(world.object_positions["keypad"]) < 0.12,
        "Eli stands by keypad after inspecting it")
    world.reset_state()
    # Recreate screenshot: Eli stands at breaker, flashlight remains on desk.
    # The player's indirect "pick that up and turn it on" resolves in the
    # bridge to use/flashlight/on. Godot must actually walk back to the desk.
    world.perform_action("move_to", "breaker_box")
    moved = await world.action_finished
    _expect(moved[2] == true and world.snapshot().get("actor_at") == "breaker_box",
        "Flashlight scenario begins with Eli physically at the breaker")
    _expect(not world.snapshot()["inventory"].has("flashlight"),
        "Flashlight still rests on the desk before instruction")
    # Turning on an uncollected flashlight must physically pick it up first.
    world.perform_action("use", "flashlight", "on")
    var flashlight_action: Array = await world.action_finished
    _expect(flashlight_action[2] == true, "Using uncollected flashlight succeeds via pickup")
    _expect("picked up" in str(flashlight_action[3]), "Outcome reports flashlight pickup truthfully")
    _expect(world.snapshot()["inventory"].has("flashlight"), "Flashlight is in Eli's hand")
    _expect(world.snapshot()["flashlight_on"] == true, "Flashlight is now on")
    _expect(world.snapshot().get("actor_at") == "flashlight",
        "Eli's confirmed location changes from breaker to flashlight desk")
    _expect(world.actor.position.distance_to(world.object_positions["flashlight"]) < 0.12,
        "Eli visibly travels to flashlight before claiming pickup")
    _expect(world.actor.position.z > -0.70,
        "Eli stands in front of the desk instead of intersecting its tabletop")
    _expect(world.object_positions["maintenance_note"].z > -0.70,
        "The maintenance note is also accessible without standing inside the table")
    world.perform_action("use", "flashlight", "on")
    flashlight_action = await world.action_finished
    _expect(flashlight_action[2] == true and world.snapshot()["flashlight_on"] == true,
        "Requesting ON twice does not accidentally toggle OFF")
    world.perform_action("use", "flashlight", "off")
    flashlight_action = await world.action_finished
    _expect(flashlight_action[2] == true and world.snapshot()["flashlight_on"] == false,
        "Explicit OFF state is respected")
    var legacy_desk: Dictionary = world.export_state()
    legacy_desk["actor_z"] = -1.40
    legacy_desk["actor_at"] = "flashlight"
    world.restore_state(legacy_desk)
    _expect(world.actor.position.z > -0.70,
        "Older save positions embedded in the desk are moved to its accessible front")
    world.reset_state()
    _expect(not world.snapshot()["inventory"].has("flashlight"), "Reset returns flashlight to the desk")
    world.perform_action("use", "flashlight", "off")
    flashlight_action = await world.action_finished
    _expect(flashlight_action[2] == true and not world.snapshot()["inventory"].has("flashlight"),
        "Turning OFF a desk flashlight does not make Eli pick it up")
    world.perform_action("take", "flashlight")
    var result: Array = await world.action_finished
    _expect(result[2] == true, "Flashlight pickup succeeds")
    _expect(world.snapshot()["inventory"].has("flashlight"), "Inventory updates after pickup")
    # The user reported "I flipped it but nothing happened". Distinguish
    # a look at the switch from actual activation before and after power.
    world.perform_action("inspect", "breaker_box")
    result = await world.action_finished
    _expect(result[2] == true and "has not flipped" in str(result[3]),
        "Pre-power inspection does not claim the breaker was activated")
    _expect(not world.snapshot()["lights_on"] and not world.note_mesh.visible,
        "Inspecting never changes power or reveals the code note")
    _expect(world.breaker_lever.position.y < 1.5,
        "Unpowered breaker lever is visibly down")
    world.perform_action("use", "breaker_box")
    result = await world.action_finished
    _expect(result[2] == true and "restored" in str(result[3]),
        "Breaker can be switched on and reports restoration")
    _expect(world.snapshot()["lights_on"] == true, "Breaker changes lighting state")
    _expect(world.breaker_lever.position.y > 1.5 and world.note_mesh.visible,
        "Restoring power physically raises the switch and reveals the note")
    var lamp_material: StandardMaterial3D = world.room_art.lamp_diffuser.material_override as StandardMaterial3D
    _expect(lamp_material != null and lamp_material.emission_enabled, "Powered fixture visibly emits light")
    _expect(world.overhead_light.light_energy > 1.0,
        "Power restoration visibly brightens the overhead lights")
    _expect("lever is up" in str(world.snapshot()["objects"]["breaker_box"]["description"]),
        "World snapshot and dialogue context know the switch is now up")
    world.perform_action("inspect", "breaker_box")
    result = await world.action_finished
    _expect(result[2] == true and "lever is up" in str(result[3]),
        "Inspecting after power restoration cannot claim the lever remains down")
    world.perform_action("use", "breaker_box")
    result = await world.action_finished
    _expect(result[2] == true and "already up" in str(result[3]),
        "Repeating an already completed breaker action reports the true state")
    _expect("Nothing happened" not in str(result[3]) and
            "knocks" not in str(result[3]),
        "Repeated action neither falsely fails nor replays one-time knocking")
    _expect(world.snapshot()["lights_on"] == true and
            world.snapshot()["objects"].has("maintenance_note"),
        "Repeated breaker use preserves power and the visible clue")
    world.perform_action("use", "exit_door")
    result = await world.action_finished
    _expect(result[2] == false, "Exit remains locked before solving puzzle")
    _expect(world.snapshot()["heard_knocks"] == true, "Authored knocks fire after power")
    _expect(world.snapshot()["objects"].has("maintenance_note"), "Clue appears after lights")
    world.perform_action("inspect", "maintenance_note")
    result = await world.action_finished
    _expect(result[2] == true and "4317" in str(result[3]), "Inspect reveals code")
    world.perform_action("enter_code", "keypad", "0000")
    result = await world.action_finished
    _expect(result[2] == false, "Incorrect code rejected")
    world.perform_action("enter_code", "keypad", "4317")
    result = await world.action_finished
    _expect(result[2] == true, "Correct code accepted")
    _expect(world.snapshot()["door_unlocked"] == true, "Door unlocks")
    world.perform_action("use", "exit_door")
    result = await world.action_finished
    _expect(result[2] == true and world.snapshot()["escaped"] == true, "Eli escapes")
    var saved: Dictionary = world.export_state()
    world.reset_state()
    _expect(world.snapshot()["escaped"] == false, "Room reset works")
    _expect(world.snapshot()["lights_on"] == false and not world.note_mesh.visible and
            world.breaker_lever.position.y < 1.5,
        "Reset restores powered-off visuals as well as saved puzzle state")
    world.restore_state(saved)
    _expect(world.snapshot()["escaped"] == true, "Escape save restores correctly")
    _expect(world.snapshot()["lights_on"] == true and world.note_mesh.visible and
            world.breaker_lever.position.y > 1.5,
        "Restoring an old power-on save also restores visible breaker and note")
    # Exercise the ACTUAL terminal decision -> world-action handoff, not just
    # direct world.perform_action tests. A response with action=use must move
    # Eli and change authoritative inventory/flashlight state.
    world.reset_state()
    app.set("request_stage", "decide")
    var bridge_decision := {
        "speech": "I'll pick up the flashlight and switch it on.",
        "action": "use", "target": "flashlight", "argument": "on",
        "emotion": "curious",
    }
    app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200,
        PackedStringArray(), JSON.stringify(bridge_decision).to_utf8_buffer())
    _expect(str(app.get("request_stage")) == "action",
        "Game terminal dispatches a returned physical action")
    _expect(world.busy, "Engine starts moving after HTTP decision")
    var routed_outcome: Array = await world.action_finished
    _expect(routed_outcome[2] == true, "Routed flashlight action succeeds")
    _expect(world.snapshot()["inventory"].has("flashlight"),
        "Routed command actually picks flashlight up")
    _expect(world.snapshot()["flashlight_on"] == true,
        "Routed command actually switches flashlight on")
    _expect(world.snapshot()["actor_at"] == "flashlight",
        "Eli physically reaches desk after routed command")
    _expect("picked up" in str(routed_outcome[3]),
        "Routed action emits an authoritative pickup observation")
    # The preceding legacy single-action smoke intentionally skipped its
    # bridge outcome callback. Clear that simulated in-flight request first.
    app.call("_idle")
    # Full queued player order: take flashlight, switch it on, survey room.
    # Inject only one /api/decide response. Simulate the tiny /api/outcome
    # acknowledgments to avoid a real localhost bridge in headless CI.
    world.reset_state()
    app.set("request_stage", "decide")
    var three_steps := [
        {"action": "take", "target": "flashlight", "argument": ""},
        {"action": "use", "target": "flashlight", "argument": "on"},
        {"action": "survey", "target": "room", "argument": ""},
    ]
    var queue_response := {
        "speech": "I'll pick it up, switch it on, then look around.",
        "action": "take", "target": "flashlight",
        "argument": "", "actions": three_steps,
    }
    app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200,
        PackedStringArray(), JSON.stringify(queue_response).to_utf8_buffer())
    _expect(str(app.get("request_stage")) == "action",
        "Queued response dispatches first step, not a conversational wait")
    _expect(app.get("queued_actions").size() == 3,
        "All three requested actions are queued")
    _expect("1/3" in str(app.get("status").text), "Queue shows progress 1 of 3")
    var queue_result: Array = await world.action_finished
    _expect(queue_result[0] == "take" and queue_result[2] == true,
        "First queued step physically picks up flashlight")
    _expect(world.snapshot()["inventory"].has("flashlight"),
        "Flashlight is genuinely in inventory before step two")
    _expect(world.snapshot()["flashlight_on"] == false,
        "Pickup alone does not claim flashlight was switched on")
    app.set("request_stage", "outcome")
    app.set("last_step_succeeded", queue_result[2])
    app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200,
        PackedStringArray(), JSON.stringify({"speech": "Got it."}).to_utf8_buffer())
    _expect("2/3" in str(app.get("status").text),
        "Only after a confirmed successful pickup does step two begin")
    queue_result = await world.action_finished
    _expect(queue_result[0] == "use" and queue_result[2] == true,
        "Second queued step switches on the flashlight")
    _expect(world.snapshot()["flashlight_on"] == true,
        "Flashlight is physically on before survey starts")
    app.set("request_stage", "outcome")
    app.set("last_step_succeeded", queue_result[2])
    app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200,
        PackedStringArray(), JSON.stringify({"speech": "It's on."}).to_utf8_buffer())
    _expect("3/3" in str(app.get("status").text),
        "Final survey runs only after light was confirmed on")
    queue_result = await world.action_finished
    _expect(queue_result[0] == "survey" and queue_result[2] == true,
        "Room survey is a real in-engine action")
    _expect("looks around" in str(queue_result[3]) and
        "flashlight is on" in str(queue_result[3]).to_lower(),
        "Room survey describes verified, illuminated room")
    _expect(not str(queue_result[3]).contains("4317"),
        "Survey never reveals hidden note code without inspecting it")
    app.set("request_stage", "outcome")
    app.set("last_step_succeeded", queue_result[2])
    app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200,
        PackedStringArray(), JSON.stringify({"speech": "That's what I can see."}).to_utf8_buffer())
    _expect(str(app.get("request_stage")) == "idle" and
        app.get("queued_actions").is_empty(),
        "Completed sequence clears queue and returns terminal to Ready")
    _expect("Sequence complete: 3 of 3" in str(app.get("log_view").get_parsed_text()),
        "Terminal confirms exactly three completed steps")

    # When a real Godot action fails, later queued actions must NEVER run.
    world.reset_state()
    app.set("request_stage", "decide")
    var stop_steps := [
        {"action": "use", "target": "exit_door", "argument": ""},
        {"action": "use", "target": "breaker_box", "argument": ""}
    ]
    app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200,
        PackedStringArray(), JSON.stringify({
            "speech": "I'll try the door, then the breaker.",
            "action": "use", "target": "exit_door",
            "argument": "", "actions": stop_steps
        }).to_utf8_buffer())
    var stop_result: Array = await world.action_finished
    _expect(stop_result[0] == "use" and stop_result[1] == "exit_door"
        and stop_result[2] == false, "Locked door fails first queued action")
    app.set("request_stage", "outcome")
    app.set("last_step_succeeded", stop_result[2])
    app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200,
        PackedStringArray(), JSON.stringify({"speech": "The door is locked."}).to_utf8_buffer())
    _expect(str(app.get("request_stage")) == "idle" and
        app.get("queued_actions").is_empty(),
        "Failed step cancels the remaining queue")
    _expect(world.snapshot()["lights_on"] == false,
        "Breaker is not touched after the locked door failure")
    _expect("Sequence stopped at step 1 of 2" in
        str(app.get("log_view").get_parsed_text()),
        "Terminal visibly reports cancelled later steps")
    # The export button uses displayed chat. Verify the FULL conversation
    # survives a save/reload, without duplicated lines or replayed speech,
    # and that starting a new session isolates the old transcript.
    var transcript_session := "eli_smoke_transcript_" + str(Time.get_ticks_usec())
    app.set("session_id", transcript_session)
    app.get("log_view").clear()
    app.call("_message", "YOU", "Please try the breaker again.")
    app.call("_message", "OBSERVATION", "The lever remained down.")
    var expected_transcript := str(app.get("log_view").get_parsed_text())
    var transcript_path := str(app.call("_transcript_path"))
    _expect(FileAccess.file_exists(transcript_path),
        "Conversation is persisted beside the portable save")
    var disk_before := FileAccess.get_file_as_string(transcript_path)
    _expect("Please try the breaker again." in disk_before and
        "The lever remained down." in disk_before,
        "Persisted transcript contains both player and engine lines")
    app.call("_save")
    app.get("log_view").clear()
    app.call("_load_save")
    _expect(str(app.get("session_id")) == transcript_session,
        "Save reload retains the active session identifier")
    _expect(str(app.get("log_view").get_parsed_text()) == expected_transcript,
        "Session reload restores the entire chat transcript")
    _expect(FileAccess.get_file_as_string(transcript_path) == disk_before,
        "Loading chat does not append duplicate lines to the transcript file")
    app.call("_new_game")
    _expect(str(app.get("session_id")) != transcript_session,
        "New session generates a different transcript identifier")
    _expect(not str(app.get("log_view").get_parsed_text()).contains(
        "Please try the breaker again."),
        "New session does not display previous conversation")
    _expect(str(app.call("_transcript_path")) != transcript_path,
        "New session writes to a different transcript file")
    _expect(FileAccess.get_file_as_string(transcript_path) == disk_before,
        "Reset preserves the old session transcript for debugging")
    DirAccess.remove_absolute(transcript_path)

    # Goal engine is now ROOM-OWNED: UI doesn't reinterpret the request,
    # and USE automatically walks to the target before operating it.
    world.reset_state()
    _expect(bool(world.supports_goal({
        "action": "use", "target": "exit_door", "argument": ""
    })), "Door opening is one supported engine goal with implicit approach")
    _expect(not bool(world.supports_goal({
        "action": "use", "target": "keypad", "argument": ""
    })), "Generic keypad use without a valid code is not an engine capability")
    _expect(not bool(world.supports_goal({
        "action": "enter_code", "target": "keypad", "argument": "-123"
    })), "Engine rejects signed numbers posing as a four-digit code")
    _expect(not bool(world.supports_goal({
        "action": "take", "target": "breaker_box", "argument": ""
    })), "Breaker cannot be carried even if a model invents that goal")
    _expect(bool(app.call("_valid_queue_step", {
        "action": "use", "target": "breaker_box", "argument": ""
    })), "UI delegates goal validation to the authoritative world")
    world.perform_goal({"action": "use", "target": "flashlight", "argument": "on"})
    var goal_result: Array = await world.action_finished
    _expect(goal_result[2] == true and
        world.snapshot()["inventory"].has("flashlight") and
        world.snapshot()["flashlight_on"] == true,
        "One flashlight goal physically approaches, takes, and lights it")
    world.perform_goal({"action": "use", "target": "breaker_box", "argument": ""})
    goal_result = await world.action_finished
    _expect(goal_result[2] == true and world.snapshot()["lights_on"] == true,
        "One breaker goal physically travels to the box and restores power")
    _expect(world.snapshot()["objects"].has("maintenance_note"),
        "Engine reveals note only after power goal was confirmed")
    world.perform_goal({"action": "inspect", "target": "maintenance_note", "argument": ""})
    goal_result = await world.action_finished
    _expect(goal_result[2] == true and "4317" in str(goal_result[3]),
        "One note goal performs a close reading and returns confirmed clue")
    world.perform_goal({"action": "enter_code", "target": "keypad", "argument": "4317"})
    goal_result = await world.action_finished
    _expect(goal_result[2] == true and world.snapshot()["door_unlocked"] == true
        and world.snapshot()["escaped"] == false,
        "Code goal unlocks door, but does not silently open or escape")
    # A lock CHECK is a safe, physical, firsthand inspection.
    # It must not open the door or end the scene merely because the keypad
    # became green earlier in this same interaction sequence.
    world.perform_goal({"action": "inspect", "target": "exit_door", "argument": ""})
    goal_result = await world.action_finished
    _expect(goal_result[2] == true and "unlocked" in str(goal_result[3])
        and "remains closed" in str(goal_result[3])
        and world.snapshot()["escaped"] == false,
        "Inspected unlocked door stays physically CLOSED and Eli remains inside")

    # An unlocked exit request always asks for a separate real confirmation.
    var exit_step := {"action": "use", "target": "exit_door", "argument": ""}
    app.set("queued_actions", [exit_step])
    app.set("queue_index", 0)
    app.set("exit_authorized", false)
    # The confirmation itself is native UI; headless CI verifies the pure
    # prerequisite rather than displaying a modal without a real window.
    _expect(bool(app.call("_requires_exit_confirmation", exit_step))
        and app.get("exit_dialog") is ConfirmationDialog
        and world.snapshot()["escaped"] == false,
        "An unlocked terminal door use requires explicit confirmation")
    app.set("request_stage", "confirm_exit")
    app.call("_on_exit_cancelled")
    _expect(str(app.get("request_stage")) == "idle"
        and app.get("queued_actions").is_empty()
        and world.snapshot()["escaped"] == false,
        "Declining the exit leaves the player inside and clears the pending queue")

    # Engine remains capable of a deliberate, confirmed exit. The action itself
    # is still room-owned, not reimplemented as dialogue or a fake animation.
    world.perform_goal({"action": "use", "target": "exit_door", "argument": ""})
    goal_result = await world.action_finished
    _expect(goal_result[2] == true and world.snapshot()["escaped"] == true,
        "Deliberate door goal physically opens the unlocked exit")
    app.set("queued_actions", [
        {"action": "use", "target": "exit_door", "argument": ""},
        {"action": "inspect", "target": "exit_door", "argument": ""}])
    app.set("queue_index", 0)
    app.set("request_stage", "outcome")
    app.set("last_step_succeeded", true)
    app.call("_on_http_completed", HTTPRequest.RESULT_SUCCESS, 200,
        PackedStringArray(), JSON.stringify({
            "speech": "I opened the door and stepped outside."
        }).to_utf8_buffer())
    _expect(str(app.get("request_stage")) == "idle"
        and app.get("queued_actions").is_empty(),
        "Successful terminal escape never executes subsequent queued room steps")
    world.reset_state()
    world.perform_goal({"action": "experiment", "target": "wall",
                        "argument": "knock three times"})
    goal_result = await world.action_finished
    _expect(goal_result[2] == true and world.snapshot()["lights_on"] == false,
        "Creative goal physically attempts gesture without inventing puzzle effects")
    _expect(not bool(world.supports_goal({
        "action": "use", "target": "keypad", "argument": ""
    })) and world.snapshot()["door_unlocked"] == false,
        "Unsupported goal is rejected without a false world transition")

    if failures.is_empty():
        print("GODOT SMOKE PASS: scene, flashlight, breaker, code puzzle, escape and persistence")
        quit(0)
    else:
        printerr("GODOT SMOKE FAILED: ", failures)
        quit(1)
