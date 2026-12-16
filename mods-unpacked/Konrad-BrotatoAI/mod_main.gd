extends Node

const PORT = 27841
const PERIOD_MS = 50
var peer = StreamPeerTCP.new()
var retry_at = 0
var next_frame = 0
var pending = PoolByteArray()
var sequence = 0

func _ready():
    pause_mode = Node.PAUSE_MODE_PROCESS
    print("[BrotatoAI] Telemetry ready on loopback port ", PORT)

func _process(_delta):
    var now = OS.get_ticks_msec()
    var status = peer.get_status()
    if status == StreamPeerTCP.STATUS_CONNECTING:
        return
    if status != StreamPeerTCP.STATUS_CONNECTED:
        if now >= retry_at:
            retry_at = now + 1500
            pending = PoolByteArray()
            peer = StreamPeerTCP.new()
            peer.connect_to_host("127.0.0.1", PORT)
        return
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
        var pos = actor.global_position
        var stats = actor.get("current_stats")
        var maximum = actor.get("max_stats")
        rows.append({"id": actor.get_instance_id(), "x": pos.x, "y": pos.y,
            "hp": stats.get("health") if stats != null else null,
            "max_hp": maximum.get("health") if maximum != null else null})
    return rows

func snapshot(now):
    var tree = get_tree()
    var scene = tree.current_scene
    var data = {"v": 1, "seq": sequence, "ms": now, "paused": tree.paused,
        "state": "menu", "players": [], "enemies": [], "wave": null, "time_left": null}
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
    data.players = units(players)
    data.enemies = units(enemies)
    data.state = "wave" if data.players.size() > 0 else "waiting"
    return data
