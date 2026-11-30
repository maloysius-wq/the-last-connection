extends Node3D
## Local-only environment art. No gameplay objects, collision, AI state or input.
## Geometry stays at the room perimeter or on existing props.

const WALL = preload("res://art/concrete.svg")
const FLOOR = preload("res://art/floor.svg")
const STEEL = preload("res://art/painted_steel.svg")
const WOOD = preload("res://art/workbench.svg")
var materials: Dictionary = {}
var lamp_diffuser: MeshInstance3D

func material(color: Color, metallic: float = 0.0) -> StandardMaterial3D:
    var key := str(color) + ":" + str(metallic)
    if materials.has(key):
        return materials[key]
    var mat := StandardMaterial3D.new()
    mat.albedo_color = color
    mat.roughness = 0.78
    mat.metallic = metallic
    materials[key] = mat
    return mat

func surface(node: MeshInstance3D, texture: Texture2D, tint: Color, scale: float, metal: float = 0.0) -> void:
    var key := texture.resource_path + str(tint) + str(scale) + str(metal)
    if not materials.has(key):
        var mat := StandardMaterial3D.new()
        mat.albedo_texture = texture
        mat.albedo_color = tint
        mat.roughness = 0.88
        mat.metallic = metal
        mat.uv1_triplanar = true
        mat.uv1_world_triplanar = true
        mat.uv1_scale = Vector3.ONE * scale
        materials[key] = mat
    node.material_override = materials[key]

func box(parent: Node3D, id: String, pos: Vector3, size: Vector3, color: Color, metal: float = 0.0, shadow: bool = false) -> MeshInstance3D:
    var node := MeshInstance3D.new()
    node.name = id
    var shape := BoxMesh.new()
    shape.size = size
    node.mesh = shape
    node.material_override = material(color, metal)
    node.position = pos
    if not shadow:
        node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    parent.add_child(node)
    return node

func pipe(parent: Node3D, id: String, a: Vector3, b: Vector3, radius: float, color: Color, metal: float = 0.25) -> MeshInstance3D:
    var node := MeshInstance3D.new()
    node.name = id
    var shape := CylinderMesh.new()
    shape.top_radius = radius
    shape.bottom_radius = radius
    shape.height = a.distance_to(b)
    shape.radial_segments = 12
    shape.rings = 1
    node.mesh = shape
    node.material_override = material(color, metal)
    node.position = (a + b) * 0.5
    node.quaternion = Quaternion(Vector3.UP, (b - a).normalized())
    node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    parent.add_child(node)
    return node

func label(parent: Node3D, id: String, text: String, pos: Vector3, size: float, color: Color) -> void:
    var lettering := Label3D.new()
    lettering.name = id
    lettering.text = text
    lettering.position = pos
    lettering.font_size = 32
    lettering.pixel_size = size
    lettering.modulate = color
    lettering.outline_size = 0
    parent.add_child(lettering)

func detail_flashlight(parent: Node3D) -> void:
    # x-axis body, lens to the left. Fits the previous 0.44 m envelope.
    var dark := Color("303537")
    var metal := Color("77796f")
    pipe(parent, "BatteryTube", Vector3(-0.13, 0, 0), Vector3(0.20, 0, 0), 0.045, dark)
    pipe(parent, "Bezel", Vector3(-0.22, 0, 0), Vector3(-0.105, 0, 0), 0.070, metal)
    pipe(parent, "Lens", Vector3(-0.224, 0, 0), Vector3(-0.219, 0, 0), 0.056, Color("bdc8bb"), 0.1)
    pipe(parent, "TailCap", Vector3(0.17, 0, 0), Vector3(0.22, 0, 0), 0.05, metal)
    for i in range(6):
        var x := -0.065 + i * 0.034
        pipe(parent, "Grip%d" % i, Vector3(x, 0, 0), Vector3(x + 0.011, 0, 0), 0.050, Color("4a4c49"))
    box(parent, "Switch", Vector3(0.075, 0.047, 0), Vector3(0.055, 0.021, 0.037), Color("a3885a"))

func detail_note(parent: Node3D) -> void:
    box(parent, "FoldedCorner", Vector3(0.095, 0.018, -0.13), Vector3(0.07, 0.010, 0.10), Color("c1b58e"))
    # Non-readable marks only; code remains engine-gated behind inspection.
    for i in range(5):
        box(parent, "Ink%d" % i, Vector3(-0.025, 0.015, -0.1 + i * 0.045),
            Vector3(0.16 - (i % 3) * 0.024, 0.003, 0.006), Color("6f6759"))

func detail_door(door: Node3D) -> void:
    var iron := Color("555b58")
    for x in [-0.56, 0.56]:
        box(door, "DoorStile", Vector3(x, 0, 0.09), Vector3(0.075, 2.30, 0.038), iron, 0.25)
    for y in [-1.13, 1.13]:
        box(door, "DoorRail", Vector3(0, y, 0.09), Vector3(1.20, 0.065, 0.04), iron, 0.25)
    box(door, "KickPlate", Vector3(0, -0.91, 0.095), Vector3(1.15, 0.28, 0.038), Color("747b74"), 0.4)
    box(door, "LockPlate", Vector3(0.54, -0.10, 0.10), Vector3(0.20, 0.32, 0.045), Color("858b7d"), 0.4)
    box(door, "Handle", Vector3(0.48, -0.10, 0.16), Vector3(0.22, 0.055, 0.085), Color("a3a499"), 0.55)
    box(door, "ServiceSign", Vector3(0, 0.62, 0.11), Vector3(0.73, 0.18, 0.028), Color("302f28"))
    label(door, "ServiceLettering", "SERVICE ACCESS", Vector3(0, 0.62, 0.127), 0.0016, Color("d1c39e"))
    for y in [-0.85, 0.0, 0.85]:
        pipe(door, "Hinge", Vector3(-0.665, y - 0.095, 0.10), Vector3(-0.665, y + 0.095, 0.10), 0.035, iron)

func detail_keypad() -> void:
    var button_color := Color("313936")
    for row in range(4):
        for column in range(3):
            var index := row * 3 + column
            var p := Vector3(3.0 + (column - 1) * 0.075, 1.32 - row * 0.061, -3.174)
            box(self, "Key%d" % index, p, Vector3(0.058, 0.047, 0.035), button_color, 0.05)
            var glyph: String = str(index + 1) if index < 9 else str(["*", "0", "#"][index - 9])
            label(self, "KeyGlyph%d" % index, glyph, p + Vector3(0, 0, 0.019), 0.00085, Color("d4d7bf"))
    box(self, "KeypadHood", Vector3(3, 1.51, -3.23), Vector3(0.34, 0.035, 0.29), Color("343b38"), 0.2)

func build_perimeter() -> void:
    var steel := Color("4e5855")
    var pipe_color := Color("6b7168")
    var aged := Color("7f6850")
    var baseboard := Color("444a45")
    # All new footprint geometry remains outside the central approach aisle.
    # No front wall: the fixed surveillance camera needs its existing sightline.
    var ceiling := box(self, "CeilingSlab", Vector3(0, 3.79, -0.6), Vector3(8.0, 0.20, 5.8), Color.WHITE, 0.0, true)
    surface(ceiling, WALL, Color("8b8e88"), 0.9)
    for side in [-1, 1]:
        box(self, "SideSkirting", Vector3(side * 3.82, 0.12, -0.6), Vector3(0.12, 0.22, 5.8), baseboard)
        box(self, "SideRail", Vector3(side * 3.82, 3.35, -0.6), Vector3(0.17, 0.19, 5.7), steel)
        for z in [-2.9, -0.8, 1.3]:
            box(self, "WallRib", Vector3(side * 3.81, 1.75, z), Vector3(0.14, 3.45, 0.12), baseboard)
    box(self, "RearSkirtingLeft", Vector3(-1.35, 0.11, -3.31), Vector3(5.28, 0.19, 0.10), baseboard)
    box(self, "RearSkirtingRight", Vector3(3.35, 0.11, -3.31), Vector3(1.28, 0.19, 0.10), baseboard)
    for x in [1.24, 2.76]:
        box(self, "DoorJamb", Vector3(x, 1.28, -3.22), Vector3(0.12, 2.56, 0.30), steel, 0.25, true)
    box(self, "DoorLintel", Vector3(2, 2.57, -3.22), Vector3(1.64, 0.14, 0.30), steel, 0.25, true)
    box(self, "DoorThreshold", Vector3(2, 0.025, -3.24), Vector3(1.39, 0.05, 0.36), Color("62645a"), 0.3)
    # Dark recess behind the doorway, preserving a genuine open exit.
    var recess := box(self, "CorridorEnd", Vector3(2, 1.25, -4.55), Vector3(1.4, 2.5, 0.10), Color("14191a"))
    surface(recess, WALL, Color("4d5655"), 0.8)
    box(self, "CorridorFloor", Vector3(2, -0.11, -3.95), Vector3(1.4, 0.20, 1.4), Color("343935"))
    # Utility risers and back-wall conduits, away from the player path.
    for y in [2.91, 3.13]:
        pipe(self, "RearMain", Vector3(-3.69, y, -3.15), Vector3(0.82, y, -3.15), 0.058, pipe_color)
        for x in [-3.35, -1.9, -0.5, 0.68]:
            pipe(self, "PipeCollar", Vector3(x - 0.035, y, -3.15), Vector3(x + 0.035, y, -3.15), 0.076, aged)
    for x in [-3.52, -3.24]:
        pipe(self, "Riser", Vector3(x, 0.25, -3.16), Vector3(x, 3.13, -3.16), 0.067, pipe_color)
        for y in [0.63, 1.78, 2.75]:
            pipe(self, "RiserCollar", Vector3(x, y - 0.035, -3.16), Vector3(x, y + 0.035, -3.16), 0.084, aged)
    for x in [-0.25, 0.25]:
        pipe(self, "BreakerConduit", Vector3(x, 1.94, -3.22), Vector3(x, 2.88, -3.22), 0.032, steel)
    pipe(self, "KeypadConduit", Vector3(3, 1.51, -3.23), Vector3(3, 2.87, -3.23), 0.025, steel)
    pipe(self, "HighConduit", Vector3(3, 2.87, -3.23), Vector3(0.8, 2.87, -3.23), 0.025, steel)
    # Wall ventilation grille and junction box. No implied puzzle capability.
    box(self, "VentHousing", Vector3(-1.65, 2.43, -3.27), Vector3(0.89, 0.52, 0.14), Color("454e49"), 0.25)
    for i in range(7):
        box(self, "VentSlat%d" % i, Vector3(-1.65, 2.21 + i * 0.071, -3.18),
            Vector3(0.80, 0.025, 0.07), Color("7d8275"), 0.3)
    box(self, "JunctionBox", Vector3(-2.67, 1.47, -3.26), Vector3(0.35, 0.36, 0.18), steel, 0.2)
    box(self, "JunctionLid", Vector3(-2.67, 1.47, -3.15), Vector3(0.31, 0.31, 0.035), Color("777a6c"))
    # Narrow shelving in the rear-left corner, entirely behind the desk.
    for x in [-3.72, -2.99]:
        for z in [-3.21, -2.56]:
            box(self, "ShelfPost", Vector3(x, 1.04, z), Vector3(0.05, 2.07, 0.05), steel)
    for y in [0.30, 1.0, 1.70]:
        var shelf := box(self, "ShelfDeck", Vector3(-3.355, y, -2.885), Vector3(0.79, 0.055, 0.72), Color.WHITE, 0.2, true)
        surface(shelf, STEEL, Color("92978a"), 1.2, 0.15)
    box(self, "StorageCrate", Vector3(-3.42, 0.49, -2.92), Vector3(0.50, 0.32, 0.48), Color("77684c"), 0.0, true)
    box(self, "CrateLid", Vector3(-3.42, 0.66, -2.92), Vector3(0.54, 0.04, 0.52), Color("8b7a58"))
    box(self, "ToolCase", Vector3(-3.32, 1.13, -2.91), Vector3(0.56, 0.20, 0.38), Color("485854"), 0.0, true)
    box(self, "CaseLatch", Vector3(-3.32, 1.12, -2.71), Vector3(0.08, 0.055, 0.023), Color("aaa18b"), 0.3)
    for i in range(2):
        pipe(self, "Can%d" % i, Vector3(-3.47 + i * 0.23, 1.73, -2.94), Vector3(-3.47 + i * 0.23, 1.99, -2.94), 0.085, Color("777d68"))
    # Bench details underneath or at the back edge; keep note/flashlight clear.
    box(self, "BenchRearBrace", Vector3(-1.7, 0.42, -1.79), Vector3(1.42, 0.10, 0.07), steel)
    box(self, "BenchDrawer", Vector3(-2.12, 0.65, -1.40), Vector3(0.54, 0.16, 0.75), Color("555952"))
    box(self, "DrawerPull", Vector3(-2.12, 0.65, -1.01), Vector3(0.18, 0.04, 0.06), Color("9c9d90"), 0.35)
    box(self, "BenchPartsTray", Vector3(-2.26, 0.89, -1.70), Vector3(0.30, 0.045, 0.20), Color("4b544f"))
    for i in range(3):
        box(self, "LoosePart%d" % i, Vector3(-2.33 + i * 0.06, 0.924, -1.70),
            Vector3(0.038, 0.027, 0.07), Color("959383"), 0.35)
    # A visible ceiling fixture, switched by the same authoritative power flag.
    box(self, "LampHousing", Vector3(0, 3.54, -0.8), Vector3(1.52, 0.18, 0.43), Color("444e49"), 0.15)
    lamp_diffuser = box(self, "LampDiffuser", Vector3(0, 3.437, -0.8), Vector3(1.37, 0.04, 0.31), Color("a1a99a"))
    for x in [-0.69, 0.69]:
        box(self, "LampEndCap", Vector3(x, 3.46, -0.8), Vector3(0.11, 0.14, 0.45), steel)
    pipe(self, "CeilingFeed", Vector3(0, 3.62, -1.03), Vector3(0, 3.62, -3.3), 0.026, steel)
    # Shallow floor seams, flat below foot height.
    for x in [-2.6, 0.0, 2.6]:
        box(self, "FloorJoint", Vector3(x, -0.016, -0.6), Vector3(0.018, 0.007, 5.7), Color("303632"))

func set_power(on: bool) -> void:
    if not is_instance_valid(lamp_diffuser):
        return
    var mat := StandardMaterial3D.new()
    mat.albedo_color = Color("d2dfd6") if on else Color("636c64")
    mat.roughness = 0.6
    mat.emission_enabled = on
    mat.emission = Color("d4e4d8")
    mat.emission_energy_multiplier = 0.9 if on else 0.0
    lamp_diffuser.material_override = mat
