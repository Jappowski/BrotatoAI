extends SceneTree

class Run:
    extends Node
    var current_wave = 1
    var is_coop_run = false
    var current_difficulty = 0
    var resets = 0

    func get_player_count():
        return 1

    func get_player_gold(_index):
        return 4

    func get_player_character(_index):
        return {"my_id": "test_character"}

    func get_player_selected_weapon(_index):
        return {"my_id": "test_weapon"}

    func reset(keep):
        assert(keep)
        resets += 1

class Progress:
    extends Node
    var current_profile_id = 2
    var saves = 0

    func reset_and_save_new_run_state():
        saves += 1

class Menu:
    extends Node
    var game_scene = "res://arena.tscn"

func _init():
    var run = Run.new()
    run.name = "RunData"
    root.add_child(run)
    var progress = Progress.new()
    progress.name = "ProgressData"
    root.add_child(progress)
    var menu = Menu.new()
    menu.name = "MenuData"
    root.add_child(menu)
    var mod = load("res://mods-unpacked/Konrad-BrotatoAI/mod_main.gd").new()
    mod.name = "BrotatoAI"
    root.add_child(mod)
    change_scene(menu.game_scene)
    create_timer(20.0).connect("timeout", self, "quit")
