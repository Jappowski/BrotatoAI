extends SceneTree

class Arena:
    extends Node
    var _players = []
class Spawner:
    extends Node
    var enemies = []
class Unit:
    extends Node2D
    var current_stats = {"health": 18}
    var max_stats = {"health": 25}
    var dead = false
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
    var player = Unit.new()
    player.position = Vector2(30, 40)
    scene.add_child(player)
    scene._players.append(player)
    for i in range(3):
        var enemy = Unit.new()
        enemy.position = Vector2(i * 10, 20)
        enemy.dead = i == 2
        scene.add_child(enemy)
        spawner.enemies.append(enemy)
    root.add_child(load("res://mods-unpacked/Konrad-BrotatoAI/mod_main.gd").new())
    create_timer(2.0).connect("timeout", self, "quit")
