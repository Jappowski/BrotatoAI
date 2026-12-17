extends SceneTree

class Arena:
    extends Node
    signal end_of_the_wave
    var _is_run_lost = false
    var _is_run_won = false
    var _cleaning_up = false
    var _consumables = []
    var _players = []
    var _active_golds = []
class Spawner:
    extends Node
    var enemies = []
    var neutrals = []
class Shot:
    extends Node2D
    var velocity = Vector2(-60, 120)
    var is_disabled = false
class Pickup:
    extends Node2D
    var consumable_data = {}
    var heals = true

    func has_healing_effect():
        return heals
class Unit:
    extends Node2D
    signal took_damage(unit, amount, direction, crit, dodge, shield, armor, args, hit_type, one_shot)
    signal died(unit, args)
    var enemy_id = ""
    var linear_velocity = Vector2(30, -40)
    var current_stats = {"health": 18}
    var max_stats = {"health": 25}
    var dead = false
    var _movement_behavior
    var _current_movement_behavior

    func _physics_process(delta):
        if _current_movement_behavior != null:
            position += _current_movement_behavior.get_movement() * 100.0 * delta
class Run:
    extends Node
    var current_wave = 3

func _init():
    var run = Run.new()
    run.name = "RunData"
    root.add_child(run)
    var scene = Arena.new()
    root.add_child(scene)
    current_scene = scene
    var spawner = Spawner.new()
    spawner.name = "EntitySpawner"
    scene.add_child(spawner)
    var shots = Node2D.new()
    shots.name = "EnemyProjectiles"
    scene.add_child(shots)
    for i in range(2):
        var shot = Shot.new()
        shot.is_disabled = i == 1
        shots.add_child(shot)
        var pickup = Pickup.new()
        pickup.heals = i == 0
        pickup.position = Vector2(42, 51)
        scene.add_child(pickup)
        scene._consumables.append(pickup)
    var player = Unit.new()
    player.position = Vector2(30, 40)
    var behavior = load("res://entities/units/movement_behaviors/movement_behavior.gd").new()
    behavior.name = "MovementBehavior"
    player.add_child(behavior)
    player._movement_behavior = behavior
    player._current_movement_behavior = behavior
    scene.add_child(player)
    scene._players.append(player)
    scene._active_golds.append(player)
    for label in ["Tree", "Rock", "TreeDead"]:
        var entity = Unit.new()
        entity.name = label
        entity.dead = label == "TreeDead"
        scene.add_child(entity)
        spawner.neutrals.append(entity)
    for i in range(3):
        var enemy = Unit.new()
        enemy.position = Vector2(i * 10, 20)
        enemy.enemy_id = "test_foe"
        enemy.dead = i == 2
        scene.add_child(enemy)
        spawner.enemies.append(enemy)
    root.add_child(load("res://mods-unpacked/Konrad-BrotatoAI/mod_main.gd").new())
    create_timer(0.25).connect("timeout", self, "simulate_hits")
    create_timer(24.0).connect("timeout", self, "quit")

func simulate_hits():
    var event = InputEventKey.new()
    event.scancode = KEY_F8
    event.pressed = true
    Input.parse_input_event(event)
    var toggle = InputEventKey.new()
    toggle.pressed = true
    toggle.scancode = KEY_B
    toggle.control = true
    toggle.shift = true
    Input.parse_input_event(toggle)
    var player = current_scene._players[0]
    for dodge in [true, false]:
        player.emit_signal("took_damage", player, 7, Vector2.ZERO, false, dodge, false, false, {}, 0, false)
    var enemy = current_scene.get_node("EntitySpawner").enemies[0]
    for credited in [false, true]:
        enemy.emit_signal("died", enemy, {"enemy_killed_by_player": credited})

func _idle(_delta):
    # The test sends an AI command after the route to trigger an emergency stop.
    var mod = root.get_child(root.get_child_count() - 1)
    if mod.get("control_mode") == "AI":
        var event = InputEventKey.new()
        event.scancode = KEY_K
        event.control = true
        event.shift = true
        event.pressed = true
        Input.parse_input_event(event)
        var player = current_scene._players[0]
        player.emit_signal("died", player, {})
        current_scene._is_run_lost = true
        current_scene.emit_signal("end_of_the_wave")
    return false
