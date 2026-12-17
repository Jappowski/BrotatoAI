# Appended only to the per-process dashboard worker. Never loaded by the regular game.
var dashboard_pending = false
var dashboard_started = false
var dashboard_time = 0

func dashboard_message(line):
    if line.begins_with("START|") and line == "START|" + OS.get_environment("BROTATOAI_KEY"):
        if not dashboard_started and not dashboard_pending and not blocked:
            dashboard_pending = true
            dashboard_time = OS.get_ticks_msec()
            training_error = ""
        return true
    if line == "MANUAL" and (dashboard_started or dashboard_pending):
        stop_training()
        release_control()
        get_tree().quit()
        return true
    return false

func dashboard_tick():
    if not dashboard_pending and not dashboard_started:
        if OS.get_ticks_msec() > 90000:
            get_tree().quit()
        return
    if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
        stop_training()
        release_control()
        get_tree().quit()
        return
    var tree = get_tree()
    var scene = tree.current_scene
    if not is_instance_valid(scene) or blocked:
        return
    var menu = get_node_or_null("/root/MenuData")
    var progress = get_node_or_null("/root/ProgressData")
    var run = get_node_or_null("/root/RunData")
    if menu == null or progress == null or run == null:
        return
    if dashboard_pending and OS.get_ticks_msec() - dashboard_time > 30000:
        dashboard_pending = false
        training_error = "Timed out waiting for the game menu or wave."
        return
    if not dashboard_pending:
        return
    if dashboard_started:
        if valid_run() and available_player() != null:
            dashboard_pending = false
            toggle_training()
        return
    if scene.filename != menu.title_screen_scene:
        return
    if OS.get_ticks_msec() - dashboard_time < 750:
        return
    dashboard_started = true
    var character_id = OS.get_environment("BROTATOAI_CHARACTER")
    var weapon_id = OS.get_environment("BROTATOAI_WEAPON")
    var danger = int(OS.get_environment("BROTATOAI_DANGER"))
    var service = get_node("/root/ItemService")
    var selected = null
    var weapon = null
    for candidate in service.characters:
        if candidate.my_id == character_id:
            selected = candidate
            break
    if selected != null:
        for resource in selected.starting_weapons:
            if resource.my_id == weapon_id:
                weapon = resource
                break
    if selected == null or weapon == null or danger < 0 or danger > 5:
        training_error = "This loadout is not available in the installed game."
        dashboard_pending = false
        return
    progress.settings.pause_on_focus_lost = false
    progress.settings.on_lost_focus = 0
    progress.settings.mute_on_focus_lost = true
    OS.window_fullscreen = false
    OS.window_size = Vector2(800, 450)
    run.reset(false)
    run.current_zone = 0
    run.current_difficulty = danger
    run.players_data[0].current_character = selected
    run.players_data[0].selected_weapon = weapon
    progress.reset_and_save_new_run_state()
    run.reset(true)
    tree.paused = false
    if tree.change_scene(menu.game_scene) != OK:
        training_error = "Cannot start the first wave."
        dashboard_pending = false
