# Evidence log index

All files here are raw command output captured in this repository.
They are the evidence behind `docs/DEMO.md`. Absolute author paths were replaced by
`<repo>` or `~` so the logs are portable; the command output is otherwise unchanged.

Verification date for the two test logs: **2026-12-02**.

| File | What it proves |
|---|---|
| `arv_tests.log` | 108 ARV unit tests, OK |
| `cortex_tests.log` | 179 CORTEX tests, OK (torch 2.15.0+cpu) |
| `trajectories.json` | planned patrol trajectories for the three houses: legs, length and minimum continuous clearance |
| `map_validation.txt` | the three ROS maps are valid; `gz_procs=0` after cleanup |
| `map_quality.log` | wall-angle detector: aligned house 1 map, synthetic 30° map and house 3 SLAM attempt |
| `e2e_msd-040a1411-piso-compacto.log` | full end-to-end run: PASS (STATUS, GOTO, MOVE_DISTANCE, STOP, rejection, cleanup) |
| `e2e_msd-040a1411-piso-compacto.log.node.log` | node side of the e2e: STOP 0.12/0.43 ms, GOTO ok |
| `house3_demo.log` | house 3 demo: `GOTO -> ok: reached cocina (2.37, 3.19)` |
| `final_smoke.log` | STATUS, GOTO, MOVE_DISTANCE, PAUSE/RESUME, STOP, rejection |
| `final_arv.log` | node-side log: STOP 0.26/0.36 ms, PAUSE saved job, RESUME reissued, GOTO ok |
| `console_status.log` | `STATUS: ok pose=(-2.39, 0.61, 0.25) nearest=cocina` |
| `console_giro.log` | `ROTATE: ok rotated 89.7 deg` |
| `console_avanza.log` | `MOVE_DISTANCE: ok moved 0.50 m` |
| `console_seq.log` | 2-step sequence GOTO + RETURN_HOME |
| `console_approach.log` | `APPROACH: ok reached bano_1` |
| `console_turnuntil3.log` | `TURN_UNTIL: ok aligned to 166.3 deg` |
| `console_moveuntil2.log` | `MOVE_UNTIL: ok obstacle at 0.29 m after 0.75 m` |
| `console_spin.log` | `SPIN: ok spun 5 turns (1800 deg)` |
| `console_patrol2.log` | `PATROL: ok patrol visited 4 waypoints` |
| `console_patrol3b.log` | `PATROL: ok patrol visited 3 waypoints` |
| `console_reject2.log` | `abrí la puerta` rejected by the affordance layer |
| `console_stop.log` | STOP console side: GOTO canceled, STOP accepted |
| `house2_goto.log` | same stack, house 2 map, `GOTO cocina` succeeded |
| `house1_goto_final.log` | house 1 GOTO after the Nav2 filter fix; succeeded |
| `known_issue_house2_nav2.log` | house 2 demo attempt with an old Nav2 lifecycle issue; documented limitation |
| `cortex_room_names.log` | the generated site vocabulary resolves `baño 2` to `bano_2`, `hab 1` to `dormitorio_1`, an arbitrary room to its own id, and rejects a lone `baño 2` when only `bano_1` exists |
| `exploration_<casa>.json` / `.md` | frontier run on that house: coverage against the reference map, per-room coverage, origin offset and trajectory length |
| `exploration_<casa>_trajectory.jsonl` | sampled `map` poses of the exploration run |
| `exploration_<casa>.log` | explorer node log: frontiers, sweeps, blacklists and final state |
| `exploration_msd-040a1411-piso-compacto_quality.json` | wall alignment of the explored map (4.1°, aligned) |
| `cortex_room_names_explored.log` | CORTEX resolves the generated house site: `baño 1 -> bano_1`, `habitación 1 -> dormitorio_1`, `corredor -> pasillo_1`, `sala -> sala_comedor` |
| `docs/maps/<casa>_gui.png` | GUI screenshot with six labelled rooms and the save paths |
| `docs/maps/<casa>_nombres.png` | static preview of the labelled map |
