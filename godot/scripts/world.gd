extends Node3D
## A tiny authoritative world simulation. The LLM cannot mutate this node.

signal action_finished(action: String, target: String, success: bool, description: String)

const RoomArt = preload("res://scripts/room_art.gd")
const EliVisual = preload("res://scripts/eli_visual.gd")
var eli_visual: EliVisual
var held_flashlight: Node3D
var room_art: RoomArt
var inventory: Array[String] = []
var busy := false
var breaker_on := false
var door_unlocked := false
var escaped := false
var knocks_heard := false
var actor: Node3D
var flashlight_mesh: Node3D
var note_mesh: Node3D
var exit_door_mesh: MeshInstance3D
var keypad_indicator: MeshInstance3D
var overhead_light: OmniLight3D
var breaker_lever: MeshInstance3D
var breaker_indicator: MeshInstance3D
var handheld_light: OmniLight3D
var flashlight_on := false
var actor_at := "room_center"
var last_observation := ""
var object_positions: Dictionary = {
    # Approach from the CAMERA side. The desk occupies z=-1.85..-0.95;
    # standing at z=-1.4 put Eli's body right through the tabletop.
    "flashlight": Vector3(-1.7, 0.0, -0.40),
    "breaker_box": Vector3(0.0, 0.0, -1.8),
    "exit_door": Vector3(2.0, 0.0, -1.8),
    "keypad": Vector3(2.9, 0.0, -1.8),
    "maintenance_note": Vector3(-1.3, 0.0, -0.40),
    "desk": Vector3(-1.7, 0.0, -0.40),
    "wall": Vector3(-2.7, 0.0, -1.4),
    "floor": Vector3(-0.8, 0.0, -0.30),
    "ceiling": Vector3(0.0, 0.0, -0.50)
}
var descriptions := {
    "flashlight": "A metal flashlight resting on the left-hand desk.",
    "breaker_box": "A breaker box on the back wall; its lever is down.",
    "exit_door": "A heavy locked door on the back wall.",
    "keypad": "A four-digit number pad beside the door; its indicator glows red.",
    "maintenance_note": "The maintenance note reads: 'RESET SEQUENCE 4317'. Below it someone scrawled: 'Don't listen to the knocking.'",
    "desk": "A sturdy wooden desk with a scratched surface and sturdy legs.",
    "wall": "Plain, heavy walls surround the maintenance room.",
    "floor": "A hard, dusty floor beneath Eli's feet.",
    "ceiling": "A low ceiling with the overhead light fixture."
}

func _ready() -> void:
    _construct_room()

func _box(parent: Node3D, pos: Vector3, size: Vector3, color: Color) -> MeshInstance3D:
    var mesh_instance := MeshInstance3D.new()
    var mesh := BoxMesh.new()
    mesh.size = size
    mesh_instance.mesh = mesh
    mesh_instance.position = pos
    var material := StandardMaterial3D.new()
    material.albedo_color = color
    material.roughness = 0.9
    mesh_instance.material_override = material
    parent.add_child(mesh_instance)
    return mesh_instance

func _construct_room() -> void:
    room_art = RoomArt.new()
    room_art.name = "RoomArt"
    add_child(room_art)
    var env_node := WorldEnvironment.new()
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color("0a0d13")
    env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    env.ambient_light_color = Color("85958e")
    env.ambient_light_energy = 0.24
    env_node.environment = env
    add_child(env_node)

    var floor := _box(self, Vector3(0, -0.12, -0.6), Vector3(8, 0.2, 5.8), Color.WHITE)
    floor.name = "TexturedFloor"
    room_art.surface(floor, RoomArt.FLOOR, Color("b1b3a9"), 0.85)
    # Preserve the actual opening and the original movement clearances.
    var walls: Array[MeshInstance3D] = [
        _box(self, Vector3(-1.35, 1.9, -3.48), Vector3(5.3, 3.8, 0.25), Color.WHITE),
        _box(self, Vector3(3.35, 1.9, -3.48), Vector3(1.3, 3.8, 0.25), Color.WHITE),
        _box(self, Vector3(2.0, 3.15, -3.48), Vector3(1.4, 1.3, 0.25), Color.WHITE),
        _box(self, Vector3(-4, 1.9, -0.6), Vector3(0.25, 3.8, 5.8), Color.WHITE),
        _box(self, Vector3(4, 1.9, -0.6), Vector3(0.25, 3.8, 5.8), Color.WHITE)]
    for wall in walls:
        room_art.surface(wall, RoomArt.WALL, Color("a1aaa0"), 0.82)
    var desktop := _box(self, Vector3(-1.7, 0.8, -1.4), Vector3(1.7, 0.14, 0.9), Color.WHITE)
    desktop.name = "WorkbenchTop"
    room_art.surface(desktop, RoomArt.WOOD, Color("b9ad95"), 1.25)
    for side in [-2.3, -1.1]:
        _box(self, Vector3(side, 0.36, -1.4), Vector3(0.12, 0.72, 0.7), Color("474441"))

    flashlight_mesh = Node3D.new()
    flashlight_mesh.name = "Flashlight"
    flashlight_mesh.position = Vector3(-1.7, 0.93, -1.4)
    add_child(flashlight_mesh)
    room_art.detail_flashlight(flashlight_mesh)

    note_mesh = Node3D.new()
    note_mesh.name = "MaintenanceNote"
    note_mesh.position = Vector3(-1.3, 0.9, -1.38)
    add_child(note_mesh)
    _box(note_mesh, Vector3.ZERO, Vector3(0.28, 0.025, 0.38), Color("d7d0ae"))
    room_art.detail_note(note_mesh)
    note_mesh.visible = false

    var panel := _box(self, Vector3(0.0, 1.45, -3.31), Vector3(0.85, 1.0, 0.22), Color.WHITE)
    panel.name = "BreakerCabinet"
    room_art.surface(panel, RoomArt.STEEL, Color("89968b"), 1.35, 0.2)
    room_art.box(self, "PanelInset", Vector3(0, 1.46, -3.184), Vector3(0.69, 0.83, 0.03), Color("46514a"), 0.2)
    room_art.label(self, "PanelLabel", "MAIN SUPPLY", Vector3(-0.08, 1.80, -3.165), 0.0016, Color("c3c5ab"))
    # The breaker switch and its indicator visibly reflect power state.
    # The static old bar was easy to mistake for a switch Eli never moved.
    _box(self, Vector3(0.0, 1.54, -3.17), Vector3(0.4, 0.12, 0.06), Color("545d65"))
    breaker_lever = _box(self, Vector3(0.0, 1.38, -3.10),
        Vector3(0.11, 0.29, 0.10), Color("b0a78b"))
    breaker_indicator = _box(self, Vector3(0.30, 1.72, -3.14),
        Vector3(0.12, 0.12, 0.06), Color("b93232"))
    exit_door_mesh = _box(self, Vector3(2.0, 1.25, -3.29), Vector3(1.4, 2.5, 0.15), Color("3f454d"))
    exit_door_mesh.name = "ExitDoor"
    room_art.surface(exit_door_mesh, RoomArt.STEEL, Color("777e76"), 0.95, 0.25)
    room_art.detail_door(exit_door_mesh)
    _box(self, Vector3(3.0, 1.25, -3.3), Vector3(0.3, 0.5, 0.21), Color("535f69"))
    keypad_indicator = _box(self, Vector3(3.0, 1.42, -3.17), Vector3(0.12, 0.07, 0.02), Color("b93232"))

    room_art.detail_keypad()
    room_art.build_perimeter()

    overhead_light = OmniLight3D.new()
    overhead_light.position = Vector3(0, 3.2, -0.8)
    overhead_light.light_color = Color("d5e3d5")
    overhead_light.shadow_bias = 0.06
    overhead_light.shadow_normal_bias = 0.6
    overhead_light.light_energy = 0.25
    overhead_light.omni_range = 8
    add_child(overhead_light)
    _apply_power_visuals()

    actor = Node3D.new()
    actor.name = "Eli"
    add_child(actor)
    eli_visual = EliVisual.new()
    eli_visual.name = "EliVisual"
    actor.add_child(eli_visual)
    if not eli_visual.load_character():
        # Source checkouts without the prepared asset keep an explicit
        # placeholder. CI requires the real rig; shipping cannot use this.
        var body_mesh := MeshInstance3D.new()
        var body_shape := CapsuleMesh.new()
        body_shape.radius = 0.28
        body_shape.height = 1.5
        body_mesh.mesh = body_shape
        body_mesh.position.y = 0.87
        var body_mat := StandardMaterial3D.new()
        body_mat.albedo_color = Color("8794a4")
        body_mesh.material_override = body_mat
        actor.add_child(body_mesh)
        var head := MeshInstance3D.new()
        var sphere := SphereMesh.new()
        sphere.radius = 0.21
        sphere.height = 0.42
        head.mesh = sphere
        head.position.y = 1.73
        var head_mat := StandardMaterial3D.new()
        head_mat.albedo_color = Color("bb998a")
        head.material_override = head_mat
        actor.add_child(head)

    if eli_visual.hand_socket != null:
        held_flashlight = Node3D.new()
        held_flashlight.name = "HeldFlashlight"
        eli_visual.hand_socket.add_child(held_flashlight)
        room_art.detail_flashlight(held_flashlight)
        # The model is scaled to adult height, but the flashlight keeps its
        # original world size rather than growing with the skeleton.
        held_flashlight.scale = Vector3.ONE / eli_visual.model_scale_factor
        held_flashlight.position = Vector3(0.0, 0.025, 0.0) / eli_visual.model_scale_factor
        held_flashlight.visible = false
    handheld_light = OmniLight3D.new()
    handheld_light.position = Vector3(0.15, 1.3, -0.35)
    handheld_light.light_color = Color("e7e2bd")
    handheld_light.light_energy = 1.0
    handheld_light.omni_range = 4.0
    handheld_light.visible = false
    actor.add_child(handheld_light)

    var camera := Camera3D.new()
    camera.position = Vector3(0.18, 3.04, 5.6)
    camera.fov = 57.0
    add_child(camera)
    camera.look_at(Vector3(0, 1.23, -1.2), Vector3.UP)
    camera.current = true

func _apply_power_visuals() -> void:
    # The saved/engine-authoritative breaker flag determines every visible
    # consequence. A second USE request must never undo power implicitly.
    overhead_light.light_energy = 1.5 if breaker_on else 0.25
    overhead_light.shadow_enabled = breaker_on
    room_art.set_power(breaker_on)
    note_mesh.visible = breaker_on
    breaker_lever.position.y = 1.67 if breaker_on else 1.38
    breaker_lever.rotation.z = -0.55 if breaker_on else 0.55
    var indicator_material := StandardMaterial3D.new()
    indicator_material.albedo_color = Color("4eaf81") if breaker_on else Color("b93232")
    breaker_indicator.material_override = indicator_material


func snapshot() -> Dictionary:
    var objects := {}
    for key in descriptions.keys():
        if key == "maintenance_note" and not breaker_on:
            continue
        if key == "flashlight" and inventory.has("flashlight"):
            objects[key] = {"visible": true, "reachable": true, "can_take": false,
                "description": "The flashlight is in Eli's inventory. It is " + ("on." if flashlight_on else "off.")}
            continue
        var description: String = descriptions[key]
        if key == "breaker_box" and breaker_on:
            description = "The breaker lever is up. Power is restored and the overhead lights are on."
        if key == "maintenance_note":
            description = "A folded note is on the desk; the writing must be examined closely."
        if key == "exit_door" and door_unlocked:
            description = "The exit's keypad is green; the heavy door is unlocked."
        if key == "keypad" and door_unlocked:
            description = "The keypad glows green after accepting a four-digit code."
        objects[key] = {"visible": true, "reachable": true, "can_take": key == "flashlight",
            "description": description}
    return {"room": "maintenance_chamber", "inventory": inventory.duplicate(),
        "lights_on": breaker_on, "flashlight_on": flashlight_on,
        "door_unlocked": door_unlocked, "escaped": escaped,
        "heard_knocks": knocks_heard, "actor_at": actor_at,
        "last_observation": last_observation.left(500), "objects": objects}

# The AI delivers GOALS rather than a script of walking commands.
# World capabilities and movement live here, not in UI text matching.
func supports_goal(goal: Dictionary) -> bool:
    var action := str(goal.get("action", ""))
    var target := str(goal.get("target", ""))
    var argument := str(goal.get("argument", ""))
    if action == "survey":
        return target == "room" and argument.is_empty()
    if action == "experiment" and target == "room":
        return argument.strip_edges().length() >= 2 and argument.length() <= 120 and not (
            argument.contains("\n") or argument.contains("\r"))
    if not object_positions.has(target):
        return false
    if action == "experiment":
        return argument.strip_edges().length() >= 2 and argument.length() <= 120 and not (
            argument.contains("\n") or argument.contains("\r"))
    if action == "move_to" or action == "inspect":
        return argument.is_empty()
    if action == "take":
        return target == "flashlight" and argument.is_empty()
    if action == "enter_code":
        if target != "keypad" or argument.length() != 4:
            return false
        for i in range(argument.length()):
            var digit := argument.unicode_at(i)
            if digit < 48 or digit > 57:
                return false
        return true
    if action == "use":
        if target == "flashlight":
            return argument in ["", "on", "off"]
        return target in ["breaker_box", "exit_door"] and argument.is_empty()
    return false


func perform_goal(goal: Dictionary) -> void:
    var action := str(goal.get("action", ""))
    var target := str(goal.get("target", ""))
    var argument := str(goal.get("argument", ""))
    if not supports_goal(goal):
        action_finished.emit(action, target, false, "This goal is not supported by the room.")
        return
    # The engine computes the approach to the target, handles held objects,
    # checks current visibility and performs state changes as one goal.
    perform_action(action, target, argument)


func perform_action(action: String, target: String, argument: String = "") -> void:
    if busy:
        action_finished.emit(action, target, false, "Eli is already performing an action.")
        return
    if escaped:
        action_finished.emit(action, target, false, "Eli has already escaped the maintenance chamber.")
        return
    if action == "survey" and target != "room":
        action_finished.emit(action, target, false, "Eli can only survey the room.")
        return
    if action == "experiment" and (argument.strip_edges().length() < 2 or
            argument.length() > 120 or argument.contains("\n") or argument.contains("\r")):
        action_finished.emit(action, target, false, "The proposed attempt is not a valid physical gesture.")
        return
    if action != "survey" and not (action == "experiment" and target == "room") and not snapshot()["objects"].has(target):
        action_finished.emit(action, target, false, "Eli cannot see or reach that object yet.")
        return
    if action not in ["move_to", "inspect", "take", "use", "enter_code", "survey", "experiment"]:
        action_finished.emit(action, target, false, "Unsupported physical action.")
        return
    if action == "enter_code":
        if target != "keypad" or argument.length() != 4 or not argument.is_valid_int():
            action_finished.emit(action, target, false, "Eli needs exactly four digits for the keypad.")
            return
    if action == "use" and target == "flashlight" and argument not in ["", "on", "off"]:
        action_finished.emit(action, target, false, "The flashlight can only be switched on or off.")
        return
    busy = true
    if action == "experiment" and target == "room":
        # Allow creative in-place experiments: Eli visibly turns and gestures.
        _experiment_gesture(action, target, argument)
        return
    if action == "survey":
        eli_visual.look_around()
        # Eli visibly looks around without moving to a made-up object.
        var original_y := actor.rotation.y
        var glance := create_tween()
        glance.tween_property(actor, "rotation:y", original_y - 0.65, 0.35)
        glance.tween_property(actor, "rotation:y", original_y + 0.65, 0.40)
        glance.tween_property(actor, "rotation:y", original_y, 0.35)
        glance.finished.connect(_finish_action.bind(action, target, argument))
        return
    # A repeated travel request should not claim new movement when he is already there.
    if action == "move_to" and actor.position.distance_to(object_positions[target]) < 0.12:
        call_deferred("_finish_action", action, target, argument)
        return
    # Handling the flashlight in hand takes no walk to its old desk location.
    # Turning it off while still on the desk also needs no movement.
    if target == "flashlight" and ((inventory.has("flashlight") and action in ["use", "inspect", "take", "experiment"])
            or (action == "use" and argument == "off")):
        call_deferred("_finish_action", action, target, argument)
        return
    var destination: Vector3 = object_positions[target]
    var tween := create_tween()
    var approaching_desk := target in ["flashlight", "maintenance_note"]
    var leaving_desk := actor_at in ["flashlight", "maintenance_note"]
    var aisle := Vector3(-0.38, 0.0, -0.40)
    # Avoid passing straight through the desk on the way to/from wall props.
    if approaching_desk and actor.position.z < -0.90:
        _walk_leg(tween, actor.position, aisle)
        _walk_leg(tween, aisle, destination)
    elif leaving_desk and destination.z < -0.90:
        _walk_leg(tween, actor.position, aisle)
        _walk_leg(tween, aisle, destination)
    else:
        _walk_leg(tween, actor.position, destination)
    if action == "experiment":
        tween.finished.connect(_experiment_gesture.bind(action, target, argument))
    else:
        tween.finished.connect(_arrived.bind(action, target, argument))

func _walk_leg(tween: Tween, from: Vector3, destination: Vector3) -> void:
    var seconds := maxf(0.20, from.distance_to(destination) / 1.35)
    tween.tween_callback(eli_visual.walk_toward.bind(destination, seconds))
    tween.tween_property(actor, "position", destination, seconds)

func _arrived(action: String, target: String, argument: String) -> void:
    eli_visual.idle()
    var focus_points := {
        "flashlight": Vector3(-1.7, 0, -1.4),
        "maintenance_note": Vector3(-1.3, 0, -1.38),
        "desk": Vector3(-1.7, 0, -1.4),
        "breaker_box": Vector3(0, 0, -3.17),
        "keypad": Vector3(3.0, 0, -3.17),
        "exit_door": Vector3(2.0, 0, -3.17),
        "wall": Vector3(-3.8, 0, -1.4)}
    if focus_points.has(target):
        eli_visual.face_point(focus_points[target])
    _finish_action(action, target, argument)

func _experiment_gesture(action: String, target: String, argument: String) -> void:
    # The simulation actually moves Eli and animates an attempt, but does not
    # pretend a new puzzle mechanism or inventory object was created.
    eli_visual.look_around()
    var initial := actor.rotation.y
    var gesture := create_tween()
    gesture.tween_property(actor, "rotation:y", initial - 0.28, 0.18)
    gesture.tween_property(actor, "rotation:y", initial + 0.32, 0.24)
    gesture.tween_property(actor, "rotation:y", initial, 0.18)
    gesture.finished.connect(_finish_action.bind(action, target, argument))

func _finish_action(action: String, target: String, argument: String) -> void:
    busy = false
    eli_visual.idle()
    var success := true
    var description := "Eli moved to " + target.replace("_", " ") + "."
    if action == "survey":
        description = _survey_result()
    elif action == "move_to":
        if actor.position.distance_to(object_positions[target]) > 0.12:
            success = false
            description = "Eli has not reached the " + target.replace("_", " ") + " yet."
        elif actor_at == target:
            description = "Eli is already standing by the " + target.replace("_", " ") + "."
        else:
            description = "Eli walked to the " + target.replace("_", " ") + " and is standing beside it."
    elif action == "inspect":
        if target == "exit_door":
            # Inspect the actual latch without changing the door state.
            # A lock check must NEVER become an irreversible escape.
            description = ("Eli checked the door latch. It is unlocked, but "
                + "the door remains closed and Eli is still inside the room.") if door_unlocked else (
                "Eli checked the door latch. It is locked, and the door "
                + "remains closed. The keypad beside it glows red.")
        elif target == "maintenance_note":
            # The secret writing is revealed by an actual close inspection,
            # never by a generic room snapshot or a brief look around.
            description = str(descriptions[target])
        else:
            var current_objects: Dictionary = snapshot()["objects"]
            var item: Dictionary = current_objects.get(target, {})
            description = str(item.get("description",
                descriptions.get(target, "Nothing unusual is visible.")))
        if target == "breaker_box":
            description = ("Eli inspected the breaker. Its lever is up; "
                + "the overhead lights are on, and a folded note is visible "
                + "on the desk.") if breaker_on else (
                "Eli inspected the breaker. Its lever is down and the overhead "
                + "lights are out. He has not flipped the switch.")
    elif action == "experiment":
        var place := "in the middle of the room" if target == "room" else ("at the " + target.replace("_", " "))
        description = ("Eli moved and tried to " + argument.strip_edges() + " " + place +
            ". He made the physical attempt, but no new mechanism opened, "
            + "the power and locks remain in their previous states, and nothing new "
            + "entered his inventory.")
    elif action == "take":
        if target == "flashlight" and not inventory.has("flashlight"):
            inventory.append("flashlight")
            flashlight_mesh.visible = false
            description = "Eli picked up the flashlight from the desk. It is now in inventory."
        elif target == "flashlight":
            description = "Eli is already holding the flashlight."
        else:
            success = false
            description = "This object cannot be taken."
    elif action == "enter_code":
        if not breaker_on:
            success = false
            description = "The keypad is unpowered. The lights are still out."
        elif door_unlocked:
            success = false
            description = "The keypad has already unlocked the door."
        elif argument == "4317":
            door_unlocked = true
            var indicator_material := StandardMaterial3D.new()
            indicator_material.albedo_color = Color("4eaf81")
            keypad_indicator.material_override = indicator_material
            description = "The keypad accepted the code. Its indicator is green; the exit door unlocked."
        else:
            success = false
            description = "The keypad rejected the code. Its red indicator flashed twice."
    elif action == "use":
        if target == "breaker_box":
            if not breaker_on:
                breaker_on = true
                knocks_heard = true
                _apply_power_visuals()
                description = ("Eli flipped the breaker up. Power was restored, "
                    + "the overhead lights switched on, and a folded note appeared "
                    + "on the desk. Three slow knocks sounded behind the exit door.")
            else:
                # An idempotent repeat must acknowledge ALREADY ON, not say
                # "Nothing happened" or imply the switch failed.
                _apply_power_visuals()
                description = ("Eli checked the breaker again. Its lever is "
                    + "already up, the overhead lights are on, and a folded note "
                    + "is visible on the desk. Power was restored earlier.")
        elif target == "exit_door" and door_unlocked:
            escaped = true
            exit_door_mesh.visible = false
            actor.visible = false
            description = "Eli opened the unlocked door and stepped beyond the doorway."
        elif target == "exit_door":
            success = false
            description = "The exit door is locked. A keypad is mounted beside it."
        elif target == "flashlight":
            if argument == "off" and not inventory.has("flashlight"):
                description = "The flashlight is already off on the desk; Eli has not picked it up yet."
            else:
                var picked_up := false
                if not inventory.has("flashlight"):
                    inventory.append("flashlight")
                    flashlight_mesh.visible = false
                    picked_up = true
                var desired_on := flashlight_on
                if argument == "on":
                    desired_on = true
                elif argument == "off":
                    desired_on = false
                else:
                    desired_on = not flashlight_on
                var unchanged := flashlight_on == desired_on
                flashlight_on = desired_on
                handheld_light.visible = flashlight_on
                if picked_up:
                    description = "Eli picked up the flashlight from the desk and switched it " + ("on." if flashlight_on else "off.")
                elif unchanged:
                    description = "Eli is holding the flashlight. It is already " + ("on." if flashlight_on else "off.")
                else:
                    description = "Eli switched " + ("on" if flashlight_on else "off") + " the handheld flashlight."
        else:
            success = false
            description = "Nothing happened when Eli tried that."
    if success and object_positions.has(target) and actor.position.distance_to(object_positions[target]) < 0.12:
        actor_at = target
    if is_instance_valid(held_flashlight):
        held_flashlight.visible = inventory.has("flashlight") and not escaped
    last_observation = description
    action_finished.emit(action, target, success, description)

func _survey_result() -> String:
    # Draw only on current authoritative flags. No unexamined puzzle secrets
    # appear merely because Eli glanced around.
    var light_text := "The handheld flashlight is on." if flashlight_on else (
        "The flashlight is in Eli's hand but switched off." if inventory.has("flashlight")
        else "The flashlight rests on the desk.")
    var power_text := "The overhead lights are on." if breaker_on else "The overhead lights are out."
    var door_text := "The keypad glows green and the door is unlocked." if door_unlocked else (
        "The keypad glows red beside the locked door.")
    var note_text := " A folded note is visible on the desk, but its writing must be examined closely." if breaker_on else (
        " Nothing else newly visible stands out from this position.")
    return ("Eli looks around the maintenance room. " + light_text + " " + power_text +
        " The breaker box is mounted on the wall. " + door_text + note_text)


func export_state() -> Dictionary:
    return {"inventory": inventory.duplicate(), "breaker_on": breaker_on,
        "flashlight_on": flashlight_on, "door_unlocked": door_unlocked,
        "knocks_heard": knocks_heard, "escaped": escaped,
        "actor_x": actor.position.x, "actor_z": actor.position.z,
        "actor_at": actor_at, "last_observation": last_observation}

func restore_state(data: Dictionary) -> void:
    inventory.clear()
    for item in data.get("inventory", []):
        if item == "flashlight" and not inventory.has(item):
            inventory.append(item)
    flashlight_mesh.visible = not inventory.has("flashlight")
    flashlight_on = bool(data.get("flashlight_on", false)) and inventory.has("flashlight")
    handheld_light.visible = flashlight_on
    breaker_on = bool(data.get("breaker_on", false))
    knocks_heard = bool(data.get("knocks_heard", false))
    _apply_power_visuals()
    door_unlocked = bool(data.get("door_unlocked", false))
    escaped = bool(data.get("escaped", false))
    exit_door_mesh.visible = not escaped
    actor.visible = not escaped
    eli_visual.stop_facing()
    eli_visual.idle()
    if is_instance_valid(held_flashlight):
        held_flashlight.visible = inventory.has("flashlight") and not escaped
    var indicator_material := StandardMaterial3D.new()
    indicator_material.albedo_color = Color("4eaf81") if door_unlocked else Color("b93232")
    keypad_indicator.material_override = indicator_material
    actor.position = Vector3(float(data.get("actor_x", 0)), 0, float(data.get("actor_z", 0)))
    actor.rotation.y = 0.0
    actor_at = str(data.get("actor_at", "room_center"))
    if not data.has("actor_at") or not object_positions.has(actor_at):
        actor_at = "room_center"
        for target in object_positions.keys():
            if actor.position.distance_to(object_positions[target]) < 0.12:
                actor_at = target
                break
    # Older saves positioned Eli INSIDE the desk. Move only those legacy desk
    # saves to the newly accessible front edge without changing inventory.
    if actor_at in ["flashlight", "maintenance_note"] and actor.position.z < -0.90:
        actor.position = object_positions[actor_at]
    last_observation = str(data.get("last_observation", "")).left(500)

func reset_state() -> void:
    restore_state({})
