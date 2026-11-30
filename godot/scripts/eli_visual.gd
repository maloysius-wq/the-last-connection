extends Node3D
## Presentation only. The World node owns translation, inventory and all outcomes.
## Imported model faces +Z. The visual controller never moves the actor root.
const ASSET_PATH := "res://art/characters/eli.glb"
## World units are meters. Increase the measured 2.0m imported rest bounds by 10% to match the oversized room proportions.
const TARGET_HEIGHT := 2.20
var model_scale_factor := 1.0
var normalized_height := 0.0
var normalized_floor := 0.0
var animation_player: AnimationPlayer
var skeleton: Skeleton3D
var model: Node3D
var hand_socket: BoneAttachment3D
var ready_model := false
var active_clip := ""
var _face_active := false
var _desired_yaw := 0.0

func load_character() -> bool:
    if not ResourceLoader.exists(ASSET_PATH):
        push_warning("Eli CC0 asset is missing; run python tools/prepare_eli_asset.py before Godot import.")
        return false
    var packed := load(ASSET_PATH) as PackedScene
    if packed == null:
        push_warning("Eli model could not be loaded.")
        return false
    model = packed.instantiate() as Node3D
    if model == null:
        return false
    model.name = "RiggedEli"
    add_child(model)
    var players := model.find_children("*", "AnimationPlayer", true, false)
    var rigs := model.find_children("*", "Skeleton3D", true, false)
    if players.is_empty() or rigs.is_empty():
        model.queue_free()
        return false
    animation_player = players[0] as AnimationPlayer
    skeleton = rigs[0] as Skeleton3D
    for clip in ["idle", "walk", "look_around"]:
        if _clip_name(clip).is_empty():
            model.queue_free()
            animation_player = null
            skeleton = null
            return false
    if not _normalize_body_size():
        push_warning("Eli imported mesh has invalid standing bounds.")
        model.queue_free()
        animation_player = null
        skeleton = null
        return false
    # Use the imported hand bone, not a hard-coded position relative to the room.
    for bone in range(skeleton.get_bone_count()):
        var name_key := str(skeleton.get_bone_name(bone)).to_lower().replace("_", "").replace(".", "").replace(":", "").replace("-", "").replace(" ", "")
        if name_key.ends_with("righthand") or name_key.ends_with("handr") or name_key.ends_with("rhand"):
            hand_socket = BoneAttachment3D.new()
            hand_socket.name = "RightHandSocket"
            hand_socket.bone_name = skeleton.get_bone_name(bone)
            skeleton.add_child(hand_socket)
            break
    ready_model = true
    idle()
    return true

func _body_vertical_bounds() -> Vector2:
    # Measure the imported body meshes in this controller's coordinate space,
    # including the GLB's own nested transforms. Attachments are added afterward.
    var bottom := INF
    var top := -INF
    for child in model.find_children("*", "MeshInstance3D", true, false):
        var mesh_node := child as MeshInstance3D
        if mesh_node.mesh == null:
            continue
        var bounds := mesh_node.get_aabb()
        for corner in range(8):
            var p := to_local(mesh_node.to_global(bounds.get_endpoint(corner)))
            bottom = minf(bottom, p.y)
            top = maxf(top, p.y)
    return Vector2(bottom, top)

func _normalize_body_size() -> bool:
    var bounds := _body_vertical_bounds()
    var original_height := bounds.y - bounds.x
    if not is_finite(original_height) or original_height <= 0.05:
        return false
    model_scale_factor = TARGET_HEIGHT / original_height
    # Only the visual rig changes scale. The actor root and its movement
    # coordinates remain in world meters.
    model.scale *= model_scale_factor
    var scaled_bounds := _body_vertical_bounds()
    model.position.y -= scaled_bounds.x
    var final_bounds := _body_vertical_bounds()
    normalized_height = final_bounds.y - final_bounds.x
    normalized_floor = final_bounds.x
    print("Eli standing height: %.3fm (source %.3fm, multiplier %.3f)" % [normalized_height, original_height, model_scale_factor])
    return absf(normalized_height - TARGET_HEIGHT) < 0.02 and absf(normalized_floor) < 0.02

func _clip_name(wanted: String) -> String:
    if animation_player == null:
        return ""
    for clip in animation_player.get_animation_list():
        var tail := str(clip).get_file().to_lower()
        if tail == wanted or tail == wanted + "-loop":
            return str(clip)
    return ""

func _play_clip(wanted: String, speed: float = 1.0) -> void:
    if not ready_model:
        return
    var clip := _clip_name(wanted)
    if clip.is_empty():
        return
    if active_clip == wanted and animation_player.is_playing():
        animation_player.speed_scale = speed
        return
    var animation := animation_player.get_animation(clip)
    animation.loop_mode = Animation.LOOP_LINEAR
    animation_player.speed_scale = speed
    animation_player.play(clip, 0.16)
    active_clip = wanted

func face_point(point: Vector3) -> void:
    var actor := get_parent() as Node3D
    var delta := point - actor.global_position
    delta.y = 0
    if delta.length_squared() < 0.0001:
        return
    _desired_yaw = atan2(delta.x, delta.z)
    _face_active = true

func walk_toward(destination: Vector3, seconds: float) -> void:
    var actor := get_parent() as Node3D
    var distance := actor.global_position.distance_to(destination)
    if distance < 0.03:
        idle()
        return
    face_point(destination)
    # Adjust the clip cadence to the authored world travel rate. Actor
    # translation is still entirely controlled by the engine tween.
    _play_clip("walk", clampf(distance / maxf(seconds, 0.1) / (1.35 * model_scale_factor), 0.55, 1.85))

func idle() -> void:
    _play_clip("idle")

func look_around() -> void:
    _face_active = false
    _play_clip("look_around")

func stop_facing() -> void:
    _face_active = false

func _process(delta: float) -> void:
    if _face_active:
        var actor := get_parent() as Node3D
        actor.rotation.y = lerp_angle(actor.rotation.y, _desired_yaw, 1.0 - exp(-14.0 * delta))
