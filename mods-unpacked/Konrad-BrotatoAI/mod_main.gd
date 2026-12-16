extends Node

const PORT = 27841
const PERIOD_MS = 50
var peer = StreamPeerTCP.new()
var retry_at = 0
var next_frame = 0
var pending = PoolByteArray()
var sequence = 0

const DEADLINE_MS = 300
var controlled = null
var original = null
var driver = null
var control_mode = "MANUAL"
var expires = 0
var blocked = false
var bot_toggle = false
var incoming = ""
var recent = {}

# Track wave events even while the TCP receiver is offline.
var arena_id = 0
var damage_taken = 0
var kills = 0
var deaths = 0
var wave_ended = false
var run_lost = false
var run_won = false
var events = []
var event_number = 0

func note(kind, value = 1):
    event_number += 1
    events.append({"id": event_number, "ms": OS.get_ticks_msec(), "type": kind, "value": value})
    if events.size() > 32:
        events.pop_front()

func on_hit(_unit, amount, _knockback, _critical, dodged, protected_hit, _armor, _args, _hit_type, _one_shot):
    if not dodged and not protected_hit and amount > 0:
        damage_taken += amount
        note("damage", amount)

func on_death(_unit, _args):
    deaths += 1
    note("death")

func on_kill(_unit, args):
    var scene = get_tree().current_scene
    if not is_instance_valid(scene) or scene.get_instance_id() != arena_id or scene.get("_cleaning_up") == true:
        return
    if args != null and args.get("enemy_killed_by_player") == true:
        kills += 1
        note("kill")

func on_wave_end():
    if not wave_ended:
        wave_ended = true
        note("wave_end")
        release_control()

func watch(node, event, callback):
    if node.has_signal(event) and not node.is_connected(event, self, callback):
        node.connect(event, self, callback)

func observe():
    var scene = get_tree().current_scene
    if not is_instance_valid(scene):
        return
    var spawner = scene.get_node_or_null("EntitySpawner")
    if spawner == null:
        return
    if scene.get_instance_id() != arena_id:
        arena_id = scene.get_instance_id()
        damage_taken = 0
        kills = 0
        deaths = 0
        wave_ended = false
        run_lost = false
        run_won = false
        events.clear()
        watch(scene, "end_of_the_wave", "on_wave_end")
        note("wave_start")
    if not run_lost and scene.get("_is_run_lost") == true:
        run_lost = true
        note("defeat")
    if not run_won and scene.get("_is_run_won") == true:
        run_won = true
        note("victory")
    if run_lost or run_won or scene.get("_cleaning_up") == true:
        on_wave_end()
    var players = scene.get("_players")
    if typeof(players) == TYPE_ARRAY:
        for actor in players:
            if is_instance_valid(actor):
                watch(actor, "took_damage", "on_hit")
                watch(actor, "died", "on_death")
    var enemies = spawner.get("enemies")
    if typeof(enemies) == TYPE_ARRAY:
        for enemy in enemies:
            if is_instance_valid(enemy):
                watch(enemy, "died", "on_kill")

func motion(node, velocity):
    if typeof(velocity) != TYPE_VECTOR2:
        velocity = Vector2.ZERO
    var pos = node.global_position
    return {"id": node.get_instance_id(), "x": pos.x, "y": pos.y,
        "vx": velocity.x, "vy": velocity.y}

func collect_shots(container, shots):
    for child in container.get_children():
        if child.is_queued_for_deletion():
            continue
        var velocity = child.get("velocity")
        if child is Node2D and typeof(velocity) == TYPE_VECTOR2:
            if child.is_visible_in_tree() and child.get("is_disabled") != true:
                shots.append(motion(child, velocity))
        elif child.get_child_count() > 0:
            collect_shots(child, shots)

func _input(event):
    if not (event is InputEventKey) or not event.pressed or event.echo:
        return
    if not event.control or not event.shift or event.alt:
        return
    if event.scancode == KEY_K:
        blocked = true
        bot_toggle = false
        release_control()
        print("[BrotatoAI] Manual control locked until reconnect.")
    elif event.scancode == KEY_B and not blocked and available_player() != null:
        bot_toggle = not bot_toggle

func release_control():
    if is_instance_valid(controlled) and controlled.get("_current_movement_behavior") == driver:
        if is_instance_valid(original):
            controlled.set("_current_movement_behavior", original)
    if is_instance_valid(driver):
        driver.queue_free()
    controlled = null
    driver = null
    original = null
    control_mode = "MANUAL"
    recent.clear()

func available_player():
    var scene = get_tree().current_scene
    if wave_ended or blocked or get_tree().paused or not is_instance_valid(scene):
        return null
    var players = scene.get("_players")
    if typeof(players) != TYPE_ARRAY or players.size() != 1:
        return null
    var actor = players[0]
    if not is_instance_valid(actor) or actor.get("dead") == true or actor.is_queued_for_deletion():
        return null
    var movement = actor.get("_movement_behavior")
    if not is_instance_valid(movement) or actor.get_node_or_null("MovementBehavior") != movement:
        return null
    var current = actor.get("_current_movement_behavior")
    if not is_instance_valid(current) or (current != movement and current != driver):
        return null
    return actor

func _physics_process(_delta):
    if control_mode != "MANUAL":
        if OS.get_ticks_msec() >= expires or not is_instance_valid(controlled) or available_player() != controlled or controlled.get("_current_movement_behavior") != driver:
            release_control()

func apply_command(line, now):
    if line == "MANUAL":
        release_control()
        return
    var fields = line.split("|", true)
    if fields.size() != 4 or not fields[0].is_valid_integer():
        release_control()
        return
    var seq = int(fields[0])
    var actor = available_player()
    if actor == null or not recent.has(seq):
        release_control()
        return
    var sample = recent[seq]
    if now >= sample[0] or sample[1] != actor.get_instance_id():
        release_control()
        return
    if not fields[1] in ["REMOTE", "BOT", "AI"] or not fields[2].is_valid_float() or not fields[3].is_valid_float():
        release_control()
        return
    var x = float(fields[2])
    var y = float(fields[3])
    if not (abs(x) <= 1.0 and abs(y) <= 1.0):
        release_control()
        return
    for key in recent.keys():
        if key <= seq:
            recent.erase(key)
    if control_mode == "MANUAL":
        var script_path = get_script().resource_path.get_base_dir().plus_file("remote_movement.gd")
        var behavior = load(script_path)
        if behavior == null or not behavior.can_instance():
            blocked = true
            return
        controlled = actor
        original = actor.get("_current_movement_behavior")
        driver = behavior.new()
        actor.add_child(driver)
        driver.init(actor)
        actor.set("_current_movement_behavior", driver)
    driver.direction = Vector2(x, y).clamped(1.0)
    if control_mode != fields[1]:
        print("[BrotatoAI] Movement accepted: ", fields[1])
    control_mode = fields[1]
    expires = sample[0]

func receive_commands(now):
    var count = peer.get_available_bytes()
    if count <= 0:
        return
    if count > 2048:
        peer.disconnect_from_host()
        release_control()
        return
    var result = peer.get_data(count)
    if result[0] != OK:
        release_control()
        peer.disconnect_from_host()
        return
    incoming += result[1].get_string_from_ascii()
    while incoming.find("\n") >= 0:
        var end = incoming.find("\n")
        var line = incoming.substr(0, end)
        incoming = incoming.substr(end + 1)
        apply_command(line, now)
    if incoming.length() > 128:
        release_control()
        peer.disconnect_from_host()

func _exit_tree():
    release_control()

func _ready():
    pause_mode = Node.PAUSE_MODE_PROCESS
    print("[BrotatoAI] Telemetry ready on loopback port ", PORT)

func _process(_delta):
    observe()
    var now = OS.get_ticks_msec()
    var status = peer.get_status()
    if status == StreamPeerTCP.STATUS_CONNECTING:
        return
    if status != StreamPeerTCP.STATUS_CONNECTED:
        if control_mode != "MANUAL":
            release_control()
        if now >= retry_at:
            recent.clear()
            incoming = ""
            blocked = false
            bot_toggle = false
            retry_at = now + 1500
            pending = PoolByteArray()
            peer = StreamPeerTCP.new()
            peer.connect_to_host("127.0.0.1", PORT)
        return
    receive_commands(now)
    if pending.size() == 0:
        if now < next_frame:
            return
        next_frame = now + PERIOD_MS
        sequence += 1
        pending = (JSON.print(snapshot(now)) + "\n").to_utf8()
    # Keep a partial line intact. Skip samples while the receiver is slow.
    var result = peer.put_partial_data(pending)
    if result[0] != OK:
        peer.disconnect_from_host()
    elif result[1] == pending.size():
        pending = PoolByteArray()
    elif result[1] > 0:
        pending = pending.subarray(result[1], pending.size() - 1)

func units(source):
    var rows = []
    if typeof(source) != TYPE_ARRAY:
        return rows
    for actor in source:
        if not is_instance_valid(actor) or not (actor is Node2D):
            continue
        if actor.is_queued_for_deletion() or actor.get("dead") == true:
            continue
        var row = motion(actor, actor.get("linear_velocity"))
        var stats = actor.get("current_stats")
        var maximum = actor.get("max_stats")
        row.hp = stats.get("health") if stats != null else null
        row.max_hp = maximum.get("health") if maximum != null else null
        rows.append(row)
    return rows

func snapshot(now):
    var tree = get_tree()
    var scene = tree.current_scene
    var data = {"v": 1, "seq": sequence, "ms": now, "paused": tree.paused,
        "state": "menu", "players": [], "enemies": [], "wave": null, "time_left": null}
    var actor = available_player()
    data.arena_id = arena_id
    data.damage_taken = damage_taken
    data.kills = kills
    data.deaths = deaths
    data.wave_ended = wave_ended
    data.run_lost = run_lost
    data.run_won = run_won
    data.events = events
    data.projectiles = []
    data.healing = []
    data.materials = []
    data.bounds = null
    data.mode = control_mode
    data.control_ready = actor != null
    data.control_locked = blocked
    data.bot_toggle = bot_toggle and actor != null
    bot_toggle = false
    for key in recent.keys():
        if recent[key][0] <= now:
            recent.erase(key)
    if actor != null:
        recent[sequence] = [now + DEADLINE_MS, actor.get_instance_id()]
    if not is_instance_valid(scene):
        return data
    var spawner = scene.get_node_or_null("EntitySpawner")
    if spawner == null:
        return data
    var run = get_node_or_null("/root/RunData")
    var timer = scene.get_node_or_null("WaveTimer")
    if run != null:
        data.wave = run.get("current_wave")
    if timer is Timer:
        data.time_left = timer.time_left
    var players = scene.get("_players")
    var enemies = spawner.get("enemies")
    if typeof(players) != TYPE_ARRAY or typeof(enemies) != TYPE_ARRAY:
        data.state = "missing_units"
        return data
    var zone = get_node_or_null("/root/ZoneService")
    if zone != null:
        var low = zone.get("current_zone_min_position")
        var high = zone.get("current_zone_max_position")
        if typeof(low) == TYPE_VECTOR2 and typeof(high) == TYPE_VECTOR2 and high.x > low.x and high.y > low.y:
            data.bounds = [low.x, low.y, high.x, high.y]
    var drops = scene.get("_active_golds")
    if typeof(drops) == TYPE_ARRAY:
        for item in drops:
            if is_instance_valid(item) and item is Node2D:
                data.materials.append({"x": item.global_position.x, "y": item.global_position.y})
    var shots = scene.get_node_or_null("EnemyProjectiles")
    if shots != null:
        collect_shots(shots, data.projectiles)
    var pickups = scene.get("_consumables")
    if typeof(pickups) == TYPE_ARRAY:
        for pickup in pickups:
            if not is_instance_valid(pickup) or not (pickup is Node2D) or pickup.is_queued_for_deletion():
                continue
            if pickup.get("consumable_data") != null and pickup.has_method("has_healing_effect") and pickup.has_healing_effect():
                var pos = pickup.global_position
                data.healing.append({"id": pickup.get_instance_id(), "x": pos.x, "y": pos.y})
    data.players = units(players)
    data.enemies = units(enemies)
    data.state = "wave" if data.players.size() > 0 else "waiting"
    return data
