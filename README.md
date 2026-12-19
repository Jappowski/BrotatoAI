# BrotatoAI | Training dashboard

BrotatoAI streams player and enemy positions, health, and wave information to a local Python receiver. Start.cmd keeps manual control. Optional Python programs steer a single player. First-wave training restarts the current run and uses the game's normal save routines.

## Training dashboard

Run **Visualizer.cmd** with Steam open. The dashboard uses the local training environment described under Setup. It does not need the normal game, the two legacy workers or a separate receiver. Close redundant game windows to free resources.

1. Choose one to four workers. The preview resizes immediately. Four workers share one 2 by 2 grid.
2. Select a character, one of its listed starting weapons, Danger 0 through 5 and a combined step budget. The five characters are Well-Rounded, Ranger, Brawler, Mage and Crazy. The weapon list follows the selection.
3. Set the shared speed slider. Start at 2x. Choose **From scratch** or a saved checkpoint from **Model**, then click **Start fresh** or **Continue training** to launch the selected number of dedicated clients and start a new PPO session. No in-game clicks or training shortcut are required. The dashboard sets the selected difficulty for the isolated experiment.
4. Adjust speed while training. All workers apply the new value on the next batch of actions. The controller targets ten decisions per simulated second by changing telemetry cadence and scaling physics ticks above 2x. Check **Actions / game s** for actual throughput. Speeds above 3x are experimental.
5. **Stop and save** releases the clients and saves a checkpoint if the model has collected steps. **Resume** uses the saved model, original loadout, worker count and remaining target in the same window. **New training** starts from scratch. **Ctrl+Shift+K** inside an arena interrupts the group. The optional **Live monitor** opens the separate manual receiver on the normal game port.

### Practice after a death

**Retry from** sets the earliest wave eligible for practice in regular dashboard training. Select **Off** to always start a fresh run after death. With the default of 6, the worker must reach wave six through normal play. A death from that point onward restores the game's own start-of-wave state in the isolated arena. The worker checks the wave, starting weapon, character, difficulty and inventory before continuing. A clear advances normally, so practice follows the worker into later waves. Each run has at most two retries in total, then a fresh run begins. There is no cross-session save of the practice arena.

The movement policy trains on these waves. The shop and starter only learn from the original attempt. The dashboard marks retries and the worker logs include `practice` and `retry`. Use **Wave source** to view Standard, Practice or All episodes. The chart defaults to Standard. The retry setting is saved in session.json and can be changed before resuming. Frozen evaluation always starts at wave one and disables practice.

### Waves, upgrades and shopping

**Waves** sets the last wave of each run, from 1 to 20 (default 3 for a fresh setup, 20 for the preferred B checkpoint). The dashboard starts again from wave 1 on death or completion of the last selected wave. Each wave is a separate PPO episode. Between waves each worker uses native game actions to choose upgrades, take or recycle crate items, buy affordable offers, combine eligible weapons and reroll while the game offers an affordable reroll in adaptive mode. It can also save money, leave or manage the build using the following actions.

- **Combine and refill** requires a full inventory and a specific visible, affordable weapon. The planner tests the complete build and the marginal improvement from the new weapon. Both must cover a utility threshold of 0.03 plus 0.05 times the share of the wallet spent. The score is a heuristic incorporating damage, set effects, defense and utility. The worker rechecks the card and budget before merging, confirms the resulting inventory, then immediately attempts to buy the same card at the same price. If the game changes the offer, the worker records a partial transaction and excludes it from learning. A completed merge cannot be undone.
- **Sell** recycles an equipped weapon through the game and credits materials. The launcher protects the last weapon and weapons newly acquired during this visit. Selling is disabled when the run locks current weapons or uses special burning rules.
- **Replace** compares an affordable swap when slots are full or recycling can fund a purchase. It estimates the net price, direct DPS, maximum reach and numeric weapon set bonuses lost or gained. The bot confirms the sale, checks the same shop slot, ID, price and budget again, then buys. These are separate game actions. A sale cannot be undone. If the second step fails, the visit records the incomplete trade and excludes it from learning.
- **Lock / Unlock** toggles the game's lock on a weapon or item. A locked card is marked [L]. The policy can toggle a given card once per visit to avoid loops. It skips new locks when only the final wave remains. The game manages persistence across rerolls and waves.

Click a shopping arena for a complete list of decisions and alternatives. The compact tile shows purchases and the selected action, including the refund or net price. Recent choices show actual wallet changes. One wave skips all shop decisions. Manual clients and the standalone evaluator keep their first-wave flow.

**Independent shops.** A worker that finishes a wave handles shopping or restarting on its own socket thread. The other arenas continue collecting movement transitions. Shared PPO updates still pause active games briefly. If every worker is shopping, movement collection waits for the first available arena. The dashboard counts actual movement steps across workers, so local counts can differ. Each rollout uses one movement policy version. Advantages are computed per worker with terminal boundaries before minibatch shuffling. There are no synthetic idle actions. The movement deadline stays at 300 ms.

**Live shop.** The worker tile switches to a list of offers and prices, with its selected action highlighted in green. N/A means unavailable, including weapons at full capacity. Policy and Explore distinguish scored choices from random exploration. Click any tile to review the last visit, including each offer, score, wallet change, inventory, stats and active numeric modifiers. Scores are internal rankings, not probabilities. Recent choices include earlier visits on this worker.

Each player-attributed tree destruction earns **+2.5**, equivalent to ten materials, in addition to drops. Wave cleanup earns nothing. Spending between waves is excluded from movement rewards.

### Adaptive policy

**Starting weapon** accepts a fixed selection, **Random** or **AI**. Choose the character explicitly. A worker boots with a valid weapon, reads that character's starting list from the game and equips the chosen weapon on the first reset and at subsequent run boundaries. Random samples uniformly. AI starts with estimates based on effective weapon stats, scaling, character stats and effect count. It learns a separate return per character, difficulty and weapon. Training adds an exploration bonus and 18% random choices. Frozen evaluation selects the highest score. Special scripted effects are only partially represented.

The shop uses up to nine future waves for its decision horizon, keeping longer runs in the range of the original training data. The real wave limit still controls progression. Inherited linear scores are bounded by 0.18 before they are blended with priors. The neural term is bounded by 0.25. Leaving a useful affordable upgrade has an opportunity cost. Saving remains possible when offers are poor.

The adaptive shop has no fixed reroll count. It estimates the next price from the last observed increase, assuming +2 initially. The game decides the actual price. Three visits to an identical wallet, inventory, card and lock state trigger an exit. A 27-second inactivity timeout still protects against stalled commands. Historical comparisons retain the two-reroll rule.

The policy evaluates direct damage, stat scaling, set bonuses, an approximate durability score, sustain, speed and economy. The preceding wave supplies indicators of damage pressure, clear speed, earnings and mobility. Affordable positive-value buys are tested together in bundles of up to four visible cards, respecting the budget and weapon slots. The worker executes one action and replans after confirmation. Sales, replacements and locks are scored individually. Combining includes the reserved purchase. It cannot see future cards. Click the arena to inspect estimated utility, defense, neural score and planned bundles.

A small neural network with 16 hidden units learns alongside the inherited shop scores. The training signal combines individual estimated effect and cost with discounted results from subsequent waves and the final run. Rerolls get credit for improvements to the available purchases. Leaving the shop considers the best remaining purchase. There is no flat penalty for saved materials. The estimates cannot establish the exact effect of a purchase. The shop network and starter history are saved in the paired build JSON.

**Risk** overlays eight direction scores and projectile positions at 0.25, 0.5 and 1 simulated second. Green, amber and red indicate increasing estimated danger. Click a combat tile for the nine scores, estimated impact times and closest clearances. Negative clearance indicates predicted overlap. The model also sees the risk of standing still. Forecasts use constant velocities, estimated movement speed and approximate collision radii, recalculated each observation. Threat scores are heuristic, not calibrated probabilities. They supplement PPO without overriding the action.

### Frozen reference pilot

From the repository directory, compare a trusted 511-input checkpoint and its matching build file with a candidate initialized from that same pair.

```powershell
.venv\Scripts\python.exe ab_train.py runs/ab/EXPERIMENT/B/latest.zip --adaptive --steps 10000 --runs 8 --speed 3
```

A is a frozen copy of the input and uses SMG. Only B trains, on arenas 3 and 4, with AI starter selection. Evaluation rotates the two frozen variants over all four arenas. Both use Well-Rounded, Danger 3 and ten waves by default. Pass `--waves 20` to allow a full run. Adaptive comparisons also accept 556- and 702-input sources. Existing experiments retain their saved limits. The comparison measures the combined changes plus additional training. It cannot isolate any single change. Resume with `ab_train.py --resume runs/ab/NEW_EXPERIMENT`.

### Historical shop policy

The original shared build policy is an online linear contextual bandit. It considers the stats exposed by ItemService, active numeric effects, inventory, weapon set overlaps, available slots, remaining waves, offer IDs, numeric effects and cost relative to the wallet. It starts with preferences for filling weapon slots, matching sets and some basic stats. It explores randomly on 15% of choices among available actions.

After each wave, decisions from the preceding shop and upgrades receive the same feedback. Death scores -1. A clear compares materials earned + 0.4 per kill + 10 per destroyed tree - 5 per damage against a running average for that wave, character, starting weapon and difficulty. A small survival bonus and tanh scaling keep this signal bounded. The two earlier visits in the same run also receive feedback with a learning rate multiplied by 0.55 per additional wave. This cannot isolate the contribution of one purchase. Movement rewards are unchanged.

### Wave clock and special effects

The second movement input has always carried seconds remaining divided by 60, clipped to one. The 702-input dashboard preserves the first 556 inputs. It adds 24 effect values per weapon slot, wave number divided by 20 and seconds remaining divided by (60 + seconds remaining). The last feature keeps times above a minute distinct. The live tile shows game seconds.

The worker reads each weapon's own effects plus active weapon stats. The input channels cover life steal, healing, consumable healing, slowing on hit or in an area, burn chance, scaled damage, duration, spread, fire puddles, explosions, lightning, extra shots, knockback, structures, stat growth, stacking, critical-hit effects, charm and speed modifiers. Unmapped effects share an indicator. Click an arena to inspect the available effect names and parameters. The estimates do not reproduce arbitrary scripted behavior or identify which target currently has a status.

The starter selector and build simulation use small effect preferences. The shop network receives the equipped profile and the change for each weapon transaction. Older 30-input shop networks expand to 78 inputs with zero weights on new columns. Preserve the matching build JSON beside the movement ZIP. A model needs further training to learn how these signals affect movement.

### Weapon awareness

**Ranges** overlays maximum reach around the player in blue for ranged weapons and gold for melee. Equal ranges of the same type share a circle. Circles are clipped to the arena. These are targeting distances centered on the player, not projectile paths or exact melee hitboxes.

Click an arena to see **Weapons**. Base and current columns include damage, cooldown including attack animation, range, critical chance and multiplier, accuracy, knockback, life steal and scaling coefficients. Projectile weapons add shot count, speed, spread, piercing and bounces. The isolated client reads live weapon instances in combat and uses the game's weapon stat initialization for shop previews. A combine preview uses the next standard tier.

- **Wave DPS** divides the damage credited by the game to each weapon by elapsed simulation time in the wave. It includes idle time. A new weapon has no combat history yet. Attribution can change when weapons are combined.
- **Direct DPS estimate** assumes each projectile connects once. It includes expected critical hits and averages periodic reloads. Additional hits, burns, summons, misses and enemy defenses can change observed damage.
- **Last visit** shows the projected change to total direct DPS and longest range for each supported choice. A merge replaces the two matching weapons. Numeric stat changes use current scaling, percent damage, attack speed, critical chance and range. Forecasts are approximations before rounding, caps and conditional effects. A zero direct change can still have defensive or economic value. The build policy uses these estimates, damage history and weapon features alongside its learned scores.

Each dashboard checkpoint has a matching `*.build.json` file with learned weights and running averages. Keep the pair together when moving a checkpoint. An older model without a companion starts with a fresh build policy. Each session records the wave limit in `session.json`, completed wave data in worker logs and decisions with their next-wave results in `choices.jsonl`. Unfinished waves provide no build update. Resume starts a new run with the saved policies.

The **Model** list shows the saved step count, network input count, checkpoint kind and session timestamp. The dashboard lists locally generated files in `runs/ppo` and `runs/parallel`. Only use trusted files. **From scratch** creates a random 702-input policy. Continuing loads weights and optimizer state and adds the selected number of steps. The dashboard expands 167-, 391-, 511- and 556-input checkpoints automatically. It copies actor and critic parameters and Adam state, zero-initializing the added input columns and their optimizer moments. The original checkpoint stays in its own session. Exploration during training can make its actions more variable than deterministic playback. The dashboard selects the new latest checkpoint after a run. **Resume** uses only the remaining budget of an interrupted run. After reopening the dashboard, the most recent unfinished dashboard checkpoint is offered automatically if it is the latest session with a save. To recover another session, select its **latest** checkpoint in **Model**. **Resume** restores its character, weapon, difficulty, wave limit, worker count and last recorded speed. It starts fresh arenas and continues from saved model weights. Pending actions and incomplete PPO batches are not restored. **Continue training** adds a new budget instead.

Dashboard sessions save their outcome in **result.json** alongside the models. Check the saved count, target, arena snapshots and Python traceback after an interruption. If the process is killed abruptly the report may be missing. The dashboard verifies the latest movement checkpoint before reporting completion. The last rollout can be smaller to reach an exact remaining step count.

The chart selector shows **Reward**, **Survival %**, **Damage taken**, **Trees cut** or **Near wall %**. Filter by wave to compare similar encounters. The blue line covers the last 50 matching episodes across workers. The green line averages up to ten consecutive values. Survival uses 100 for a clear and 0 for death. Missing values are skipped. Before training, the chart previews the latest local session. New logs use completion timestamps for ordering across workers. Older logs use local step counts.

Each map shows the shared policy's movement command in white. Hover over enemies to inspect types. Each worker tracks its own HP, gold, kills, local episode, reward and decision rate. The PPO update counter and total steps are shared. Budgets round up to complete rollouts (500 combined steps, or 510 with three workers).

**Data and isolation.** Only the dedicated dashboard clients accept automatic start. The launcher creates their configuration under the installed game's BrotatoAI folder. They use `%APPDATA%\BrotatoAI\arena-01` through `arena-04` and loopback ports 27861 through 27864. Each start resets those arenas' in-game runs. Existing manual worker profiles use different directories. Steam account features, including achievements, may be shared. Training results stay under `runs/parallel/SESSION`. The session metadata records starting choices. The speed log records changes by combined step. Per-episode speed is the final applied value.

## Continued versus fresh training

Close other isolated games and keep Steam running. Run from the repository directory. Use a trusted 511-input checkpoint with a matching build file. Replace the sample path with your local baseline.

```powershell
.\.venv\Scripts\python.exe -B ab_train.py runs/ab/<previous-experiment>/A/latest.zip --transfer --steps 250000 --speed 3 --runs 20
```

The two processes each train two arenas with Well-Rounded, SMG, Danger 3 and a ten-wave limit. A continues the source movement optimizer and build policy. B starts with fresh PPO weights and an empty learned shopping model. Both retain the same shop rules and initial preferences. Each pair learns its own shopping decisions. Both use a learning rate of 0.0001, up to 5 epochs, minibatches of 100, a combined rollout of 1000 and a target KL of 0.03. A 225,000-step baseline produces targets of 475,000 and 250,000. The original source stays intact.

Open **Visualizer.cmd** during the experiment to see the four arenas. Closing the monitor leaves training running. Reopen Visualizer.cmd to pick up viewer updates during training. The right panel reads existing logs once per second. A is solid blue and B is dashed green. Each point averages up to ten completed waves, aligned by recency across the last 50 points. Select a wave number for like-for-like reward, survival, damage, tree and wall comparisons. Approximate KL and clip fraction use PPO updates across all waves. The table shows the latest reward and recent averages for the selected waves, then full clears, highest wave reached and update counts for the whole training session. The time estimate uses the slower remaining training budget and excludes evaluation. **Stop and save** pauses the experiment by ending both trainers. **Resume both** starts new arenas from each group's last saved pair. Keep the source files in place. To resume from the command line, run the following command using the experiment directory printed at launch.

```powershell
.\.venv\Scripts\python.exe -B ab_train.py --resume runs/ab/<experiment>
```

Dashboard training and A/B evaluation discard expired movement commands. After a movement timeout the dashboard requests a tagged snapshot from the same arena. It discards queued observations until the game echoes the tag, while still checking for stops and wave endings. The 300 ms movement deadline stays in force. A worker can request up to three consecutive new decisions from synchronized observations. The recovery log includes the number of skipped frames and the synchronization time. PPO excludes rejected actions from the step budget and cuts the advantage calculation at the gap. A brief loss of control allows time for a death or wave result to arrive. Persistent pauses, emergency stops and invalid sessions still stop the run. Check `movement-<worker>.jsonl` in the training or evaluation folder for the observed delay, control mode and retry decision.

After both targets are reached, the trainer starts 20 evaluation attempts per variant by default. Each arena alternates between variants with its corresponding shop model. Both movement and shop decisions are frozen and deterministic during evaluation. A win requires ten clears. The trainer records each attempt in the experiment's eval folder and writes summary.json at the end. Use **A/B results** for the comparison. The game's random spawns and offers differ between runs.

### Reading the evaluation dashboard

The top bar counts saved attempts across all arenas. The two smaller bars show saved attempts per model. Each arena displays the active model, its local run number and wave number. For 20 attempts per model, each of four arenas plays ten runs, alternating models. The counter advances on death or the last clear. Resuming preserves completed runs and repeats any unfinished run.

Each combat tile summarizes weapon tiers, duplicate counts, item count, armor and ranged damage. Click the arena for the full build, stats and shop decisions. When no interrupted parallel session takes priority, the setup screen preselects the most recent **B Adaptive** or **B Fresh** checkpoint with AI starter selection, Danger 3 and twenty waves. Verify the step budget before continuing.

New frozen evaluations record the starting build, selected shop actions and damage events in `eval/waves-<arena>.jsonl`. Each event describes the preceding observation, including nearby enemies and projectiles within 150 game units. These are proximity measurements. The game does not report the attacker here. Open **A/B results** and choose **Wave details** to compare shops and combat rates for a selected wave. Use `runs-<arena>.jsonl` for official attempt counts because interrupted runs can leave partial wave logs.

## Three-model frozen evaluation

Add `--shared-shop` to the command below for a movement comparison. All three use a fixed SMG, the same deterministic frozen shop from the third checkpoint, the same wave limit and no retries. The movement networks keep their original inputs. Game randomness and different resource collection can still produce different builds. The mode is saved in experiment.json and retained on resume.

Run `compare_three.py --models FRESH.zip ADAPTIVE.zip EFFECTS.zip` using the training environment and three trusted checkpoints with matching build files. The expected movement input widths are 511, 556 and 702, in that order. The first uses SMG. The other two select starters with their own frozen build policies. Each arena cycles through A, B and C five times at 3x speed, for 20 runs per model on Well-Rounded, Danger 3, with a 20-wave limit.

Open **Visualizer.cmd** during the evaluation to follow the four arenas. Closing the monitor leaves evaluation running. The monitor counts completed attempts and reports the mean waves cleared. **A/B/C results** shows the last completed comparison and **Wave details** opens the per-wave breakdown. Results go to `runs/comparisons/<timestamp>/summary.json`. To continue an interrupted comparison use **Resume** or `compare_three.py --resume runs/comparisons/<timestamp>`. Completed attempts are retained and source file hashes are checked on resume.

## PPO A/B experiment

Close the other isolated arenas and keep Steam running. Both commands use four game windows. Run from the repository directory. Choose a trusted 511-input checkpoint with its matching build policy. Substitute your own paths for the placeholders.

```powershell
.\.venv\Scripts\python.exe -B ab_train.py runs/parallel/<session>/latest.zip --steps 10000 --speed 3
.\.venv\Scripts\python.exe -B ab_eval.py runs/ab/<experiment> --runs 20
```

The training command prints the experiment directory. Both variants load the same weights and optimizer state in separate processes with seed 42. Each variant receives the full step budget. They share the starting shop policy with learning and exploration disabled. All games use Well-Rounded, SMG, Danger 3 and a five-wave limit. In-game randomness and scheduling remain uncontrolled. Stop with Ctrl+Shift+K in a game.

| Variant | Arenas | Learning rate | Epochs | Batch | Total rollout | Target KL |
| --- | --- | --- | --- | --- | --- | --- |
| A | 1, 2 | 0.0003 | 10 | 50 | 500 | None |
| B | 3, 4 | 0.0001 | 5 | 100 | 1000 | 0.03 |

Evaluation uses the final movement checkpoints with deterministic actions. Each arena alternates A and B across attempts. A complete attempt ends on death or clearing wave five. The run count per variant must be a multiple of four. Repeating the evaluation command resumes from completed attempts. Use **A/B results** in the dashboard to review the latest completed comparison. Raw attempts, updates and summary stay under runs/ab. The dashboard lists completed experiment checkpoints as **A Original** and **B Lower rate**. Selecting one and continuing training creates a separate normal session with shop learning enabled again. Three-worker sessions use 510 or 1020 total transitions to keep full minibatches. Materials earned sum the net change during each wave, excluding shopping. Compare clear rates first. Lower raw damage or material totals can reflect shorter survival. Training KL and clip fraction measure update behavior, not gameplay quality. This compares two settings bundles in one training trial each and cannot isolate a single parameter.

## Quick start for manual telemetry

You need Python 3.10 or later. The receiver uses only the standard library.

1. Close Brotato and open the project folder from your Git checkout.
2. Run `Start.cmd`. The default game folder is `E:\Program Files (x86)\Steam\steamapps\common\Brotato`. For another location, run `python start.py "D:\Games\Brotato"` from the project folder instead.
3. Launch Brotato through Steam. The console should show `Connected. Start a wave.` in the menu.
4. Start a wave and compare the console with the health bar. Move to check the coordinates and watch the enemy count change.

Press Ctrl+C to stop the receiver. To restart it while the game is running, run `Start.cmd` again. The mod reconnects automatically.

## PPO with the live arena monitor

**Use a separate test profile.** Training and playback both restart the current run and use normal game saves. Close the standalone receiver, bot and visualizer. The PPO window includes its own arena view and shares the trainer's connection.

### Setup on a fresh checkout

From the repository folder on Windows, run these commands once. The existing local checkout already has this environment.

    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements-training.txt

### First session

1. Close Brotato after updating the mod. Run `TrainPPO.cmd` and wait for the monitor to say **Waiting for Brotato**.
2. Launch Brotato through Steam. Select a dedicated profile and start a solo first wave with Well-Rounded, SMG and Danger 0. These are recommended choices. The trainer uses the actual starting setup.
3. Press **Ctrl+Shift+T** in the game to authorize repeated restarts. Keep the game focused. The default session requests 100,000 steps at 2x speed.
4. **Stop and save** ends the session and writes the latest policy if any steps ran. **Ctrl+Shift+K** locks manual control in Brotato. The game can continue after Python stops. If the monitor says **Stopped**, check the error in the window and use **Resume session** after correcting the cause.

The white arrow shows the selected action. Colored arrows show measured motion. The chart plots the last 50 completed rewards. The gold line is the mean from local rule-based runs matching character, weapon, difficulty and speed. **No data** means there is no matching baseline. To collect one, stop PPO and run `python training.py --episodes 10 --speed 2` separately. Matching loadout and speed do not guarantee identical random waves or other game settings.

### Reading the agent diagnostics

**PPO update** counts completed policy optimization cycles, derived from the saved optimizer epoch count and epochs per rollout. A replay keeps this number fixed. **Inputs** identifies the network format. The header shows the source checkpoint, its original training steps, and up to three frequent enemy kinds. Hover over an enemy to inspect its kind and HP. Green triangles indicate live trees.

| Metric | Measurement |
| --- | --- |
| Actions / game s | Acknowledged steps divided by elapsed simulated physics time |
| Near wall | Percentage of measured game time with the player center within 100 world units of any wall. Missing bounds produce no reading. |
| Reversals | Changes greater than 120 degrees between successive commands of magnitude at least 0.2 |
| Enemy types | First sightings by instance ID during the episode. Reused instances can undercount spawns. |

Episode logs include these metrics, total observed travel distance, the input count and update number. They do not change the reward. A sharp turn can be useful when dodging.

### Simulation speed and parallelism

The default is 2x. Above 2x the mod scales physics ticks and requests more frequent telemetry to target roughly ten decisions per simulated second. The engine frame rate, controller latency and CPU load limit actual throughput. Compare measured decisions per game second, wave outcomes and real elapsed time before increasing speed. The 10x setting is experimental. It does not guarantee ten times as many samples per second.

### Two local Steam clients with shared PPO

On Windows start Steam with an account that owns Brotato. The worker launcher uses the installed executable and the Steamworks local testing configuration. It requires a filesystem that supports hard links. If Steam replaces the game pack, the launcher creates a version-specific link and leaves existing files intact. Leave the normal Steam installation intact. No game files are included in this repository.

| Window | TCP port | Local user data |
| --- | --- | --- |
| Normal game | 27841 | `%APPDATA%\Brotato` |
| BrotatoAI - worker-01 | 27842 | `%APPDATA%\BrotatoAI\worker-01` |
| BrotatoAI - worker-02 | 27843 | `%APPDATA%\BrotatoAI\worker-02` |

1. Run `TrainParallel.cmd --steps 1000` for a short test, or double-click `TrainParallel.cmd` for 100,000 combined steps at 2x. The launcher reuses open worker windows. The normal game can stay closed. Close any other receiver listening to worker ports.
2. In **both worker windows** open the main menu and select **Options > Audio > On losing focus > Do nothing**. Each has separate local settings. Windowed mode makes switching easier.
3. Choose the same solo setup in each worker. Start wave one in the first window and press **Ctrl+Shift+T**. The first client waits during setup. Repeat in the second window. The trainer checks the character, weapon and difficulty. It does not import profile progress or unlock content.
4. **Switch worker** changes which arena is displayed. The step total is combined, while episode counts, rewards and the map refer to the displayed worker. **Stop and save** ends the pair. **Ctrl+Shift+K** in either game interrupts training. The windows remain open.
5. The shared model is saved under `runs/parallel/SESSION`. Each client writes a separate episode log. Resume from the monitor or run `TrainParallel.cmd --resume runs\parallel\SESSION\latest.zip --steps 10000`. The latter requests additional combined steps.

The two clients step concurrently. During independent wave resets and policy updates the trainer pauses the other simulation. Fresh policies use 250 transitions per client per update. Throughput is limited by the slower client. Keep the same speed during comparison. A short dashboard test on four live clients verified automatic launch, one completed wave per client, restart and speed adjustment from 2x to 3x. Longer training and other speed settings still need evaluation.

For a separate manual session, use `Worker.cmd 1` and `WorkerView.cmd 1` (or 2). The launcher creates a directory under `Brotato\BrotatoAI\worker-NN` containing a local mod copy, engine configuration, Steam app ID and a hard link to the original pack. Never edit the linked pack. After game or mod updates, close the workers and move stale launcher directories out of the installation before recreating them. This leaves their AppData profiles in place. Steam achievements and other account-level features may still be shared.

The isolated test below runs the same trainer on two mock scenes with different startup times and wave lengths. It verifies a first session of 64 steps followed by a resume to 96. It never uses the main game ports.

    .venv\Scripts\python.exe -B check_parallel.py "C:\Tools\Godot_v3.6.1-stable_win64.exe"

### Three-way evaluation

Close active dashboard training before running this from the project directory. Substitute trusted local checkpoint paths. The evaluator starts three isolated clients on ports 27861 through 27863 and uses their normal restart and save logic.

    .venv\Scripts\python.exe -B evaluate.py OLD_MODEL.zip NEW_MODEL.zip --episodes 30 --speed 3

The evaluator rotates the two PPO policies and the rule-based bot among the three clients after each wave. Each policy plays the requested number of episodes, which must be a positive multiple of three. PPO actions are deterministic. No learning or checkpoint writes occur. All three clients use Well-Rounded, SMG, Danger 3 and the first wave. Spawn patterns remain random. Each model gets its own observation format. The bot uses raw positions.

See `runs/evaluation/SESSION/scores-*.jsonl` for policy-labeled rows and `summary.json` for means. `speed` is the requested speed. The game restores its prior time scale at wave end, so `terminal_speed` can differ. The evaluation does not establish how well a policy handles later waves.

### Background training and recovery

On Windows the PPO worker requests that the system and display stay awake during an authorized session. **Awake** indicates Windows accepted the request. The worker releases it on completion, cancellation or error. This leaves your power plan unchanged. A screen saver, security lock, manual sleep or closing the lid can still interrupt the game. In the Brotato main menu, set **Options > Audio > On losing focus > Do nothing** for background play.

- **Window still open:** after an interruption or **Stop and save**, click **Resume session**. Use **Retry session** if the connection failed before a checkpoint was created. Close via the window's X to exit.
- **Window already closed:** run `ResumePPO.cmd` to continue the most recently modified local `runs/ppo/*/latest.zip`. Only keep trusted model files there. Run `TrainPPO.cmd` without flags for a new model.
- **In Brotato:** start or return to an active solo first wave on the training profile with the original loadout. Press **Ctrl+Shift+T** again after connecting. Each restart begins a new wave, discarding the partial rollout.
- The step counter includes the checkpoint's previous steps. Recovery uses the remaining budget toward the saved goal. Older sessions without `session.json` default to 100,000 total steps at 2x. PPO completes full rollouts, so the final count can exceed the target by up to 499 steps. The new session folder contains `session.json` and, on orderly exit or a handled failure, `status.json` with the stop reason.

### Save, resume and watch

Each session creates a new timestamped folder beneath `runs/ppo` or `runs/watch`. All files there stay local. Replace SESSION below with the folder name. Only load trusted model files.

    TrainPPO.cmd --steps 1000 --speed 2
    TrainPPO.cmd --resume runs\ppo\SESSION\latest.zip --steps 10000
    TrainPPO.cmd --watch runs\ppo\SESSION\best.zip --episodes 3 --speed 1

Use `--no-view` to run in the console. Resume restores the policy, optimizer and model step count. The requested steps are additional. A new session starts with a fresh wave, statistics and best-score history. Playback uses deterministic policy actions in new live waves. It does not replay a recording.

- `latest.zip` stores the most recent policy after an update or orderly stop. A partial rollout is discarded on exit.
- `step-N.zip` stores periodic checkpoints at 5,000-step boundaries.
- `best.zip` stores the policy with the highest mean reward over the latest up to ten completed training episodes at rollout boundaries. This is a training metric, not an independent evaluation.
- `episodes.jsonl` contains the loadout, outcomes, damage, gold, kills and reward of completed waves.
- Start `TensorBoard.cmd` and open [local TensorBoard](http://127.0.0.1:6006/) for learning curves. A first update is needed for some metrics.

PPO runs a small MLP on CPU, with one environment, 500 steps per rollout and minibatches of 50. Step counts round up to full rollouts. The controller requests a confirmed game pause during policy updates and checkpoint writes. A 10-second watchdog, disconnect or emergency stop releases the pause. The normal 300 ms movement deadline applies outside updates. This is a live simulation, so timing can vary. The window uses the training feed directly. Do not start a second listener.

To exercise learning, resumption, checkpoint loading and playback on isolated mock scenes, run

    .venv\Scripts\python.exe -B check_ppo.py "C:\Tools\Godot_v3.6.1-stable_win64.exe"

The test uses short rollouts and temporary files. It does not train a usable Brotato policy.

## First-wave experiments

**Use a separate in-game profile.** Each reset discards the current run on the selected profile and invokes the game's normal restart and save logic. Progress, statistics and cloud saves may change. The mod does not create or switch profiles or restore old saves.

1. Close the other receivers and Brotato. Run `FirstWave.cmd`, then launch Brotato through Steam.
2. Select your test profile and start a fresh solo run. For a reproducible baseline, try Well-Rounded, SMG and Danger 0. Keep the same starting choices across comparisons.
3. During wave 1, press **Ctrl+Shift+T** in Brotato. This authorizes repeated restarts for the connection and restarts the introductory wave immediately. The three measured episodes begin with fresh arenas.
4. Watch the terminal for the loadout, kills, damage and reward. The controller repeats wave 1 after death or completion. It releases control after the final episode. Play may continue normally afterwards.

**Ctrl+Shift+K** stops control and locks it until reconnect. Ctrl+C closes the Python controller. A pause or stale command interrupts the experiment. Keep the game focused. No shop automation or subsequent waves are included in this stage.

The default launcher runs the existing rule-based bot for three episodes at normal speed. It requires no additional packages and writes one record per completed episode to `runs/wave1-*.jsonl`. To change the count and speed, run `python training.py --episodes 10 --speed 2` after installing the mod. Speed accepts 1 through 10. Values above 2 are experimental. Increasing speed changes the number of decisions per simulated second. The engine's original time scale is restored when remote control ends.

### Gymnasium adapter

Install the optional dependency with `python -m pip install -r requirements-training.txt` in your own virtual environment. Run one environment per game connection. The following example samples random actions for a single episode.

```python
from brotato_env import BrotatoEnv

with BrotatoEnv(game_speed=1) as env:
    obs, info = env.reset()
    while True:
        obs, reward, terminated, truncated, info = env.step(env.action_space.sample())
        if terminated or truncated:
            break
```

The legacy observation has 167 float32 values clipped to [-1, 1]. Seven values describe health fraction, remaining time, gold and four wall distances. For the nearest 12 enemies, 12 shots, 6 materials and 2 healing items, five values encode presence, relative X/Y and velocity X/Y. Missing entities use zero padding. The action is a two-dimensional movement vector. The raw sample is in `info["frame"]`.

Standalone PPO sessions use 391 values. They retain the first 167 and append 16 signed bits of a stable BLAKE2s identifier plus health fraction for each of the 12 nearest enemies, presence, relative X/Y and health fraction for four trees, player velocity X/Y, and the previous action. Type codes convey identity and can collide. They contain no hand-authored behavior rules. Missing kinds use all zeros. The standalone Gymnasium class still defaults to the legacy format. Pass `size=RICH` from `brotato_env` to opt in.

The dashboard appends 20 values for each of six weapon slots to form a 511-input observation. Each slot contains presence, ranged or melee type, tier, maximum and minimum range, damage, interval, critical chance and multiplier, projectile count, piercing, bounces, accuracy, projectile speed, direct and measured DPS, and four scaling coefficients (melee, ranged, elemental and engineering). Empty slots are zero-filled. Full scaling dictionaries remain available to the shop and inspector. Adaptive policies append 45 values for nine direction scores and twelve triples of impact urgency, closest clearance and time to closest approach. The isolated evaluator accepts all five formats. Use the dashboard for weapon-aware training because the regular Steam mod does not stream weapon details.

The initial reward adds 0.1 per elapsed game second, 0.25 per net gold gained and 0.1 per kill, subtracts damage taken, and adds 10 for clearing the wave or subtracts 10 for dying. Net gold can include spending and passive income. The controller waits for action acknowledgement or a terminal event. This is a real-time simulation. Python seeds do not seed Brotato, and a slow learner may exceed the 300 ms command deadline. A lost connection or an unexpected loadout raises an error. No neural network weights are trained by the baseline.

Automated tests cover simulated first-wave restarts, loadout preservation, speed restoration and both outcomes. Three live baseline episodes on version 0.4.0 completed with the same starting setup. The PPO pause and resume path has been tested on mock scenes.

## Live arena monitor

Close any other receiver, including `bot.py`. Run `Start.cmd` once to install the normal mod, stop its receiver, then choose **Live monitor** inside `Visualizer.cmd`. Restart Brotato after updating the mod. For a custom game path, run `python start.py "D:\Games\Brotato" --install-only` and then `python visualizer.py`. The monitor uses Tkinter from the standard Windows Python distribution.

The monitor starts in manual mode. During a single-player wave, press **Ctrl+Shift+B** in Brotato or click **Start bot for this wave** to use the same decision function as `bot.py`. Press **Ctrl+Shift+B** again or click **Stop bot** to regain control. **Starting** means the request is pending. **BOT** confirms that the game accepted control. The bot may stand still when no enemies or materials are present. If switching windows pauses Brotato, click **Start on resume** and resume the same wave. Press **Ctrl+Shift+K** in Brotato to lock manual control until you reconnect. Pausing an active bot, a new wave, player loss or a disconnected stream cancels the request. The emergency lock requires restarting the monitor before another bot request. F8 remains available to the game. The monitor and the console receiver share port 27841. Run one at a time.

The mint ring marks a player. Red dots represent enemies, yellow dots represent enemy projectiles, blue diamonds mark materials and pink crosses mark healing pickups. Toggle **Motion vectors** to show where objects would be after 250 ms at their current velocity. Turning, collisions and curved shots can change that path. The arena uses equal scale on both axes. **LOCAL VIEW** indicates a player-centered crop when arena bounds are missing.

The right panel shows the current phase, HP, object counts, wave totals and recent events. The last wave's totals remain available in the menu until a new arena loads. The rule-based bot still uses enemies, materials and bounds only.

## Test movement

Close any running receiver. Run `MovementTest.cmd` and restart Brotato after installing an update. Start a single-player wave in an open area. The test starts automatically, moves right, down, left and up for one second each, then follows a circle for four seconds. The game still applies speed, collisions and knockback. The test ends by returning control to you.

Press **Ctrl+Shift+K** in the game to cancel and block further commands until reconnect. Ctrl+C also stops the Python controller. Pausing, losing the player, disconnecting or going 300 ms without a fresh command releases control. Only run trusted local programs on port 27841. The loopback protocol has no authentication.

To try the rule-based controller after installation, stop the receiver and run `python bot.py`. It evaluates 16 directions, penalizes nearby enemies and walls, and favors materials. It stops on pause or at the end of one wave. It cannot predict projectiles. If map bounds or materials are unavailable, it skips those scoring terms.

### In-game verification

Manual testing with Brotato 1.2.0.6 on Steam confirmed that the player followed the square and circle, the previous emergency shortcut interrupted a second run, and the rule-based bot moved away from enemies and collected materials. These checks cover single-player movement. Wall avoidance and long-term survival still need separate evaluation.

### Python API

```python
from control import connect

with connect("REMOTE") as game:
    for frame in game.states():
        if frame["control_ready"]:
            game.move(1, 0)  # Right. Positive Y moves down.
```

Send one command per fresh frame. Components range from -1 to 1. Diagonal input is capped at unit length. `game.stop()` requests zero movement. `game.manual()` restores the original movement behavior. The game accepts ASCII lines of the form `seq|mode|x|y` or `MANUAL`. Each command is tied to the player and the sampling time. Modes label the source of the commands. Use `REMOTE` for direct control, `BOT` for rules and `AI` for an external model. No trained model is included.

## Record a session

Stop any running receiver. From the project folder, run `python receiver.py --record wave01.jsonl`. Use a new filename for each session. The file grows until you stop the receiver. Run `python receiver.py` for live output without recording.

## Installation and removal

The installer copies the mod to `mods-unpacked\Konrad-BrotatoAI` and creates `override.cfg` beside `Brotato.exe`. The Godot autoload entry points directly to `mod_main.gd`. The installer preserves unrelated configurations and renames the original 0.1.0 ZIP to end in `.disabled` if it recognizes that package.

To disable telemetry, close the game and rename the installer-created `override.cfg` to `override.cfg.disabled`. Move the installed `Konrad-BrotatoAI` folder out of `mods-unpacked`. Running `Start.cmd` installs the mod again.

## Troubleshooting

- If the receiver keeps waiting, search `%APPDATA%\Brotato\logs\godot.log` for `BrotatoAI` and `SCRIPT ERROR`. If `Telemetry ready` is missing, check the script path in `override.cfg` and restart the game.
- Steam can report that no Workshop mods loaded even when telemetry is working. This setup uses Godot autoload.
- If port 27841 is busy, stop the other receiver before starting a new one.

## Protocol v1

The mod connects to TCP port 27841 on 127.0.0.1 and sends up to 20 newline-delimited UTF-8 JSON objects per second. The same connection carries optional movement commands. The console refreshes up to five times per second and displays player one and the nearest enemy. The recording includes all transmitted units.

| Field | Meaning |
| --- | --- |
| `mode`, `control_ready`, `control_locked` | Current controller, movement availability and emergency lock |
| `ppo_hold` | True while the trainer owns an update pause. |
| `training`, `training_error`, `reset_pending`, `speed`, `last_action_seq` | Local authorization, diagnostic, reset status, engine time scale and last accepted command |
| `character`, `weapon`, `difficulty`, `gold` | Starting selections and latest sampled balance when available |
| `arena_id` | Instance ID of the latest arena. Counters reset on a new arena. |
| `vx`, `vy` | Velocity components in world units per second on players, enemies and shots. Positive Y points down. Use hypot(vx, vy) for speed and atan2(vy, vx) for heading. |
| `trees`, `enemies[].kind` | Living tree positions and health, and per-enemy game type IDs when available |
| `physics_hz`, `sim_seconds` | Configured physics ticks per second and accumulated unpaused simulation time |
| `projectiles` | Visible enemy projectiles with an ID, position and velocity. Disabled shots are excluded. |
| `healing` | IDs and positions of consumables with a healing effect. Actual healing depends on the character. |
| `damage_taken`, `kills`, `deaths` | Wave totals across players. Damage sums positive hit values excluding dodges and protected hits. Kills count enemy deaths credited to players outside cleanup. |
| `wave_ended`, `run_lost`, `run_won` | Wave and run results. A wave ending alone does not mean the run ended. |
| `events` | Rolling list of up to 32 wave events. Deduplicate by id within a game session. Entries include ms, type and value. Types are wave_start, damage, kill, death, wave_end, defeat and victory. |
| `materials`, `bounds` | Material positions and optional arena limits [left, top, right, bottom] |
| `seq`, `ms` | Sample number and milliseconds since engine startup |
| `paused` | Whether the scene tree is paused |
| `wave`, `time_left` | Wave number and seconds remaining when available |
| `state` | One of `menu`, `waiting`, `wave`, or `missing_units`. Do not use this field alone to detect episode completion. |
| `players`, `enemies` | Lists of units with an instance ID (`id`), global coordinates (`x`, `y`), and health (`hp`, `max_hp`). Unavailable health values are `null`. |

## Development

The installer reads the files in `mods-unpacked/Konrad-BrotatoAI` directly. After editing GDScript, close Brotato, move the previous installed mod folder outside the game directory, run `Start.cmd` and restart the game.

Keep generated archives, recordings, model weights and local configuration out of Git. Update this README when commands, controls or telemetry change.

Run these checks from the project folder.

    python -B -m unittest discover -s tests
    python -B check_godot.py "C:\Tools\Godot_v3.6.1-stable_win64.exe"

The live monitor and event fields have automated coverage on simulated data. Verify shot direction, healing markers and wave totals against an actual Steam run after updates. The mod observes signals once units appear in a frame. A unit that spawns and dies between observations may be missed.

The second check chooses a free loopback port and requires a separate Godot 3.6.1 executable. It runs a test scene with a player and three enemies, including one dead enemy. It requires no game files.
