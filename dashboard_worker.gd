# Appended only to the per-process dashboard worker. Never loaded by the regular game.
var repeat_wave = false
var next_starter = ""
var starter_catalog = []
var starter_sent = false
var dashboard_pending = false
var dashboard_started = false
var dashboard_time = 0
var sync_seq = -1

func dashboard_message(line):
    if line.begins_with("SYNC|"):
        var sync = line.split("|")
        if training and not blocked and not reset_pending and hold_until == 0:
            if sync.size() == 3 and sync[1] == str(authorized_arena) and sync[2].is_valid_integer():
                # Only a snapshot produced after this request can carry its sequence.
                sync_seq = int(sync[2])
                next_frame = 0
        return true
    if line.begins_with("REPEAT|"):
        if training and not blocked and not reset_pending and (run_lost or deaths > 0):
            if line == "REPEAT|" + str(authorized_arena):
                repeat_wave = true
        return true
    if line.begins_with("KIT|"):
        if training and not blocked and not reset_pending:
            var parts = line.split("|")
            if parts.size() == 3 and parts[1] == str(authorized_arena):
                next_starter = parts[2]
        return true
    if line.begins_with("PICK|"):
        select_offer(line.split("|"))
        return true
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

var trees_destroyed = 0
var offer_buttons = []
var refill_cards = {}
var slot_capacity = 6
var offer_seq = -1
var picked_seq = -1
var next_pick = 0
var entering_wave = false
var rerolls = 0
var original_gear = null
var wave_origin = 0.0
var combat_time = 0.0

func begin_arena():
    rerolls = 0
    original_gear = null
    wave_origin = sim_seconds
    combat_time = 0.0
    trees_destroyed = 0
    offer_buttons.clear()
    if entering_wave and training:
        authorized_arena = arena_id
    entering_wave = false

func between_waves():
    return dashboard_started and wave_ended and not run_lost and not blocked

func watch_trees(spawner):
    var neutrals = spawner.get("neutrals")
    if typeof(neutrals) == TYPE_ARRAY:
        for obj in neutrals:
            if is_instance_valid(obj) and (obj.filename.get_file() == "tree.tscn" or obj.name.to_lower().begins_with("tree")):
                watch(obj, "died", "tree_died")

func tree_died(_tree, args):
    var scene = get_tree().current_scene
    if wave_ended or not is_instance_valid(scene) or scene.get_instance_id() != arena_id:
        return
    if not scene.get("_cleaning_up") and args != null and not args.cleaning_up and args.enemy_killed_by_player:
        trees_destroyed += 1
        note("tree")

func attack_interval(s, base, multiplier):
    if base:
        return s.get_base_cooldown_value(s, multiplier)
    return s.get_cooldown_value(0, multiplier)

func weapon_values(s, base = false):
    var scales = {}
    var names = get_node("/root/Keys").hash_to_string
    for pair in s.scaling_stats:
        var key = names.get(pair[0], str(pair[0]))
        scales[key] = scales.get(key, 0.0) + pair[1]
    var period = attack_interval(s, base, 1.0)
    if s.additional_cooldown_every_x_shots > 0 and s.additional_cooldown_multiplier > 0:
        period += (attack_interval(s, base, s.additional_cooldown_multiplier) - period) / s.additional_cooldown_every_x_shots
    var result = {"damage":s.damage, "interval":period, "min_range":s.min_range,
        "range":s.max_range, "crit":s.crit_chance, "multiplier":s.crit_damage,
        "accuracy":s.accuracy, "lifesteal":s.lifesteal, "knockback":s.knockback,
        "scaling":scales, "shots":1, "piercing":0, "bounce":0}
    result.reload_every = s.additional_cooldown_every_x_shots
    result.reload_multiplier = s.additional_cooldown_multiplier
    if s.get("nb_projectiles") != null:
        result.shots = s.nb_projectiles
        for field in ["piercing", "bounce", "piercing_dmg_reduction", "bounce_dmg_reduction", "projectile_speed", "projectile_spread"]:
            result[field] = s.get(field)
    return result

func burn_info(burn):
    var result = {"chance":burn.chance, "damage":burn.damage, "duration":burn.duration, "spread":burn.spread, "scaling":{}}
    var names = get_node("/root/Keys").hash_to_string
    for pair in burn.scaling_stats:
        var key = names.get(pair[0], str(pair[0]))
        result.scaling[key] = result.scaling.get(key, 0) + pair[1]
    return result

func weapon_specials(w, effective):
    var rows = []
    var has_burn = false
    for effect in w.effects:
        var script = effect.get_script()
        var name = script.resource_path.get_file().get_basename() if script != null else "effect"
        var record = {"kind":name, "key":effect.key, "value":effect.value}
        for field in ["chance", "scale", "stat", "stat_nb", "value2", "duration_secs", "spawn_cooldown", "interval"]:
            var value = effect.get(field)
            if typeof(value) in [TYPE_INT, TYPE_REAL, TYPE_STRING]:
                record[field] = value
        var burn = effect.get("burning_data")
        if burn != null:
            record.burn = burn_info(burn)
            has_burn = true
        rows.append(record)
    if not has_burn and effective.burning_data != null and effective.burning_data.damage > 0:
        rows.append({"kind":"burning_effect", "key":"effect_burning", "value":0, "burn":burn_info(effective.burning_data)})
    return rows

func weapon_info(w, live = null):
    var ranged = w.stats.get("nb_projectiles") != null
    var effective = live
    if effective == null:
        # Match the game's weapon initialization without equipping the candidate.
        var service = get_node("/root/WeaponService")
        var args = service._init_stats_args_service.get_script().new()
        args.sets = w.sets
        args.effects = w.effects
        if ranged:
            effective = service.init_ranged_stats(w.stats, 0, false, args)
        else:
            effective = service.init_melee_stats(w.stats, 0, args)
    var result = {"id":w.my_id, "tier":w.tier, "ranged":ranged, "live":live != null,
        "base":weapon_values(w.stats, true), "current":weapon_values(effective), "sets":[]}
    result.specials = weapon_specials(w, effective)
    result.current.is_healing = effective.is_healing
    result.current.speed_modifier = effective.speed_percent_modifier
    for tag in w.sets:
        result.sets.append(tag.my_id)
    return result

func set_table(table, tags):
    for tag in tags:
        if table.has(tag.my_id):
            continue
        var levels = [{}, {}]
        for bonus in tag.set_bonuses:
            var delta = {}
            for effect in bonus:
                if effect.key and typeof(effect.value) in [TYPE_INT, TYPE_REAL]:
                    delta[effect.key] = delta.get(effect.key, 0) + effect.value
            levels.append(delta)
        table[tag.my_id] = levels

func resale_value(w):
    var run = get_node("/root/RunData")
    var keys = get_node("/root/Keys")
    var value = w.value
    for modifier in run.get_player_effect(keys.specific_items_price_hash, 0):
        if keys.hash_to_string.get(modifier[0], "") in w.my_id:
            value = int(value * modifier[1])
            break
    return get_node("/root/ItemService").get_recycling_value(run.current_wave, value, 0, true)

func can_sell(run, w):
    var keys = get_node("/root/Keys")
    return (run.players_data[0].weapons.size() > 1 and w in run.players_data[0].weapons
        and not run.get_player_effect_bool(keys.lock_current_weapons_hash, 0)
        and not run.get_player_effect_bool(keys.burn_weapon_give_primitive_bonus_hash, 0))

func dashboard_reset(progress):
    var run = get_node("/root/RunData")
    if repeat_wave:
        repeat_wave = false
        run.reset_to_start_wave_state()
        return true
    if not apply_starter():
        return false
    progress.reset_and_save_new_run_state()
    run.reset(true)
    return true

func apply_starter():
    if next_starter == "":
        return true
    var player_data = get_node("/root/RunData").players_data[0]
    for candidate in player_data.current_character.starting_weapons:
        if candidate.my_id == next_starter:
            starter_sent = true
            player_data.selected_weapon = candidate
            next_starter = ""
            return true
    stop_training("Requested weapon is unavailable for this character.")
    return false

func build_frame(data):
    data.sync_seq = sync_seq
    data.trees_destroyed = trees_destroyed
    if not training or reset_pending:
        return
    var run = get_node("/root/RunData")
    var utils = get_node("/root/Utils")
    var stats = {}
    for stat in get_node("/root/ItemService").stats:
        stats[stat.stat_name] = utils.get_stat(stat.stat_hash, 0)
    var names = get_node("/root/Keys").hash_to_string
    var effects = run.get_player_effects(0)
    for key in effects:
        var value = effects[key]
        if typeof(value) in [TYPE_INT, TYPE_REAL, TYPE_BOOL] and value and names.has(key) and not stats.has(names[key]):
            stats[names[key]] = value
    stats.stat_materials = run.get_player_gold(0)
    stats.stat_levels = run.players_data[0].current_level
    if OS.get_environment("BROTATOAI_STARTERS") == "1" and run.current_wave == 1 and not wave_ended and not starter_sent:
        if starter_catalog.empty():
            for candidate in run.players_data[0].current_character.starting_weapons:
                var info = weapon_info(candidate)
                info.effects = {}
                for effect in candidate.effects:
                    if effect.key and typeof(effect.value) in [TYPE_INT, TYPE_REAL]:
                        info.effects[effect.key] = effect.value
                starter_catalog.append(info)
        data.starters = starter_catalog
    data.stats = stats
    data.picked_seq = picked_seq
    var player_data = run.players_data[0]
    data.weapons = []
    data.items = []
    data.loadout = []
    var active = {}
    var arena = get_tree().current_scene
    if not wave_ended and is_instance_valid(arena) and arena.get_instance_id() == arena_id:
        combat_time = max(0.0, sim_seconds - wave_origin)
        var actors = arena.get("_players")
        if typeof(actors) == TYPE_ARRAY and actors.size() == 1 and is_instance_valid(actors[0]):
            var equipped = actors[0].get("current_weapons")
            if typeof(equipped) == TYPE_ARRAY:
                for instance in equipped:
                    if is_instance_valid(instance) and instance.get("current_stats") != null:
                        active[instance.weapon_pos] = instance.current_stats
    for weapon in player_data.weapons:
        var details = weapon_info(weapon, active.get(data.weapons.size()))
        details.dealt = weapon.dmg_dealt_last_wave
        details.elapsed = combat_time
        data.loadout.append(details)
        data.weapons.append(weapon.my_id)
    for item in player_data.items:
        data.items.append(item.my_id)
    data.wallet = run.get_player_gold(0)
    offer_buttons.clear()
    refill_cards.clear()
    var scene = get_tree().current_scene
    if not between_waves() or entering_wave or not is_instance_valid(scene) or OS.get_ticks_msec() < next_pick:
        return
    var panel = scene if scene.name == "Shop" else scene.get_node_or_null("UI/UpgradesUI")
    if panel != null and panel.is_visible_in_tree():
        data.offers = []
        data.bonuses = {}
        slot_capacity = int(stats.get("weapon_slot", 6))
        scan_offers(panel, data.offers, scene.name == "Shop", data.bonuses)
        data.sets = {}
        for weapon in player_data.weapons:
            set_table(data.bonuses, weapon.sets)
            for tag in weapon.sets:
                data.sets[tag.my_id] = data.sets.get(tag.my_id, 0) + 1
        if scene.name == "Shop":
            data.rerolls = rerolls
            if original_gear == null:
                original_gear = player_data.weapons.duplicate()
            for slot in range(player_data.weapons.size()):
                var owned = player_data.weapons[slot]
                if owned in original_gear and can_sell(run, owned):
                    var refund = resale_value(owned)
                    data.offers.append({"action":"sell", "id":owned.my_id, "slot":slot,
                        "refund":refund, "price":-refund, "effects":{}, "tier":owned.tier})
                    offer_buttons.append({"sell":owned, "slot":slot, "refund":refund})
            var seen = []
            for weapon in player_data.weapons:
                if not weapon.my_id in seen and run.can_combine(weapon, 0) and not stats.get("lock_current_weapons", false):
                    seen.append(weapon.my_id)
                    data.offers.append({"action":"combine", "id":weapon.my_id, "price":0, "effects":{}, "tier":weapon.tier})
                    if weapon.upgrades_into != null:
                        data.offers.back()["weapon"] = weapon_info(weapon.upgrades_into)
                    offer_buttons.append(weapon)
        offer_seq = sequence

func scan_offers(node, offers, shop, bonuses):
    if node is CanvasItem and not node.is_visible_in_tree():
        return
    if node is BaseButton:
        var enabled = not node.disabled and node.get("active") != false
        var actions = {"BuyButton":"buy", "GoButton":"go", "RerollButton":"reroll"} if shop else {"ChooseButton":"upgrade", "TakeButton":"take", "DiscardButton":"discard"}
        if actions.has(node.name):
            var action = actions[node.name]
            var offer = {"action":action, "id":action, "price":0, "effects":{}}
            var card = null
            if action == "reroll":
                var cost = node.get("_value")
                if not enabled or not typeof(cost) in [TYPE_INT, TYPE_REAL] or cost < 0 or cost > get_node("/root/RunData").get_player_gold(0):
                    return
                offer.price = cost
            elif not enabled and action != "buy":
                return
            elif action != "go":
                var field = "item_data" if shop else ("upgrade_data" if action == "upgrade" else "_item_data")
                var box = node.get_parent()
                while box != null and box.get(field) == null:
                    box = box.get_parent()
                if box == null:
                    return
                var resource = box.get(field)
                offer.id = resource.my_id
                offer.tier = resource.tier
                if shop:
                    if not box.active:
                        return
                    card = box
                    var player = get_node("/root/RunData").players_data[0]
                    if resource.my_id.begins_with("weapon_"):
                        set_table(bonuses, resource.sets)
                        offer.weapon = weapon_info(resource)
                        offer.sets = []
                        for tag in resource.sets:
                            offer.sets.append(tag.my_id)
                        if player.weapons.size() >= slot_capacity:
                            enabled = false
                        offer.refill_ok = box.active and box.value >= 0 and box.value <= get_node("/root/RunData").get_player_gold(0)
                        if offer.refill_ok:
                            refill_cards[offers.size()] = {"card":box, "item":resource, "price":box.value}
                    offer.shop_slot = box.get_instance_id()
                    offer.locked = box.locked
                    offer.price = box.value
                    offer.available = enabled and box.active and box.value <= get_node("/root/RunData").get_player_gold(0)
                for effect in resource.effects:
                    if typeof(effect.value) in [TYPE_INT, TYPE_REAL]:
                        offer.effects[effect.key] = offer.effects.get(effect.key, 0) + effect.value
            offers.append(offer)
            offer_buttons.append(node if offer.get("available", true) else null)
            if action == "buy":
                if card != null and card.item_data.is_lockable and card.has_method("change_lock_status") and not get_node("/root/RunData").get_player_effect_bool(get_node("/root/Keys").disable_item_locking_hash, 0):
                    offers.append({"action":"unlock" if card.locked else "lock", "id":offer.id,
                        "shop_slot":offer.shop_slot, "cost":offer.price, "price":0, "effects":{}, "tier":offer.tier})
                    offer_buttons.append({"card":card, "target":card.item_data, "locked":card.locked})
    for child in node.get_children():
        scan_offers(child, offers, shop, bonuses)

func select_offer(parts):
    if not parts.size() in [3, 4] or not training or not between_waves() or parts[1] != str(offer_seq):
        return
    if not parts[2].is_valid_integer():
        return
    var index = int(parts[2])
    if index < 0 or index >= offer_buttons.size():
        return
    var button = offer_buttons[index]
    if typeof(button) == TYPE_DICTIONARY:
        var shop_scene = get_tree().current_scene
        if not is_instance_valid(shop_scene) or shop_scene.name != "Shop":
            return
        if button.has("sell"):
            var state = get_node("/root/RunData")
            var inventory = state.players_data[0].weapons
            if not can_sell(state, button.sell) or button.slot >= inventory.size() or inventory[button.slot] != button.sell or resale_value(button.sell) != button.refund:
                return
            shop_scene._on_item_discard_button_pressed(button.sell, 0)
        else:
            var card = button.card
            if not is_instance_valid(card) or not card.active or not card.is_visible_in_tree() or card.item_data != button.target or card.locked != button.locked:
                return
            card.change_lock_status(not button.locked)
            if card.locked == button.locked:
                return
        picked_seq = offer_seq
        offer_buttons.clear()
        next_pick = OS.get_ticks_msec() + 400
        return
    if button is Resource:
        if parts.size() != 4 or not parts[3].is_valid_integer():
            return
        var refill = refill_cards.get(int(parts[3]))
        if refill == null or not is_instance_valid(refill.card) or not refill.card.active or not refill.card.is_visible_in_tree():
            return
        if refill.card.item_data != refill.item or refill.card.value != refill.price:
            return
        var scene = get_tree().current_scene
        var run = get_node("/root/RunData")
        if run.players_data[0].weapons.size() != slot_capacity or refill.price > run.get_player_gold(0):
            return
        if is_instance_valid(scene) and scene.name == "Shop" and button in run.players_data[0].weapons and run.can_combine(button, 0):
            picked_seq = offer_seq
            offer_buttons.clear()
            next_pick = OS.get_ticks_msec() + 400
            scene._on_item_combine_button_pressed(button, 0)
        return
    if not is_instance_valid(button) or not button.is_visible_in_tree() or button.disabled or button.get("active") == false:
        return
    picked_seq = offer_seq
    if button.name == "RerollButton":
        rerolls += 1
    entering_wave = button.name == "GoButton"
    offer_buttons.clear()
    next_pick = OS.get_ticks_msec() + 400
    button.emit_signal("pressed")
