extends Node
signal end_of_the_wave
var _players = []
var _is_run_lost = false
var _is_run_won = false
var _cleaning_up = false
var ready_at = 0
var armed = false
var ticks = 0

class Spawner:
    extends Node
    var enemies = []

class Player:
    extends Node2D
    signal died(unit, args)
    var dead = false
    var _movement_behavior
    var _current_movement_behavior
    var current_stats = {"health": 10}
    var max_stats = {"health": 10}

func _ready():
    var spawner = Spawner.new()
    spawner.name = "EntitySpawner"
    add_child(spawner)
    var player = Player.new()
    var behavior = load("res://entities/units/movement_behaviors/movement_behavior.gd").new()
    behavior.name = "MovementBehavior"
    player.add_child(behavior)
    player._movement_behavior = behavior
    player._current_movement_behavior = behavior
    add_child(player)
    _players.append(player)
    ready_at = OS.get_ticks_msec() + 600

func _process(_delta):
    var run = get_node("/root/RunData")
    var mod = get_node("/root/BrotatoAI")
    assert(get_node("/root/ProgressData").saves == run.resets)
    if run.resets == 0 and not armed and OS.get_ticks_msec() >= ready_at:
        var event = InputEventKey.new()
        event.scancode = KEY_T
        event.control = true
        event.shift = true
        event.pressed = true
        Input.parse_input_event(event)
        armed = true
    if run.resets > 0 and mod.control_mode == "AI" and not _cleaning_up:
        ticks += 1
        if ticks >= 20:
            if run.resets == 2:
                _players[0].dead = true
                _players[0].emit_signal("died", _players[0], {})
                _is_run_lost = true
            _cleaning_up = true
            emit_signal("end_of_the_wave")
