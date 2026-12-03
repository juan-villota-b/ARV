# Demo y evidencia

La demo se ejecutó en esta máquina el **2026-11-29**; las suites de pruebas se
re-ejecutaron el **2026-12-02**. Los logs crudos están en [`docs/evidence/`](evidence/).

## Arranque rápido

```bash
cd ARV
scripts/arv_build.sh                       # colcon build + 127 tests
scripts/arv_demo.sh start msd-040a1411-piso-compacto
scripts/arv_console.sh                     # consola interactiva: prompt arv>
#   /status   pose, lugar cercano y estado
#   /help     ayuda
#   salir     cierra la consola (el robot sigue)
# o una orden suelta:
scripts/arv_console.sh --once "ve a la sala" --wait 40
scripts/arv_demo.sh stop
```

`scripts/arv_demo.sh start` arranca, en orden: Gazebo con la casa, el bridge gz, Nav2 + AMCL sobre `maps/<house>.yaml`, el servicio CORTEX, `cortex_bridge` y `task_manager`. Antes de arrancar **mata** cualquier Gazebo/nodo anterior.

Con `--gui` abre **una sola GUI cliente separada** (el servidor arranca siempre con `-s`). Cerrar esa ventana ya no apaga el robot; para reabrirla sin reiniciar nada: `scripts/arv_gui.sh`. Si arrancás solo la simulación (`scripts/arv_sim.sh`), la consola ahora avisa que no hay bridge en vez de aceptar órdenes que nadie ejecuta.

## Órdenes verificadas

| Orden | Plan | Resultado observado | Evidencia |
|---|---|---|---|
| `¿dónde estás?` | `STATUS` | `pose=(-2.39, 0.61, 0.25) nearest=cocina` | `console_status.log` |
| `girá noventa grados a la izquierda` | `ROTATE` | `rotated 89.7 deg` | `console_giro.log` |
| `avanzá medio metro` | `MOVE_DISTANCE` | `moved 0.50 m (forward)` | `console_avanza.log` |
| `ve a la sala` | `GOTO` | `reached sala_comedor (2.50, -0.73)` | `final_smoke.log` |
| `andá a la sala y después volvé` | `GOTO` + `RETURN_HOME` | secuencia de 2 pasos, vuelve a `home` | `console_seq.log` |
| `acercate al baño` | `APPROACH` | `reached bano_1 (-3.51, -2.81)` | `console_approach.log` |
| `girá hasta mirar la cocina` | `TURN_UNTIL` | `aligned to 166.3 deg` | `console_turnuntil3.log` |
| `avanzá hasta que veas algo` | `MOVE_UNTIL` | `obstacle at 0.29 m after 0.75 m` | `console_moveuntil2.log` |
| `date cinco vueltas` | `SPIN` (fast path) | `spun 5 turns (1800 deg)` | `console_spin.log` |
| `patrullá la sala y la cocina dos veces` | `PATROL` | `patrol visited 4 waypoints` | `console_patrol2.log` |
| `andá a la sala, la cocina y el baño` | `PATROL` (fast path) | `patrol visited 3 waypoints` | `console_patrol3b.log` |
| `esperá` / `seguí` | `PAUSE` / `RESUME` | trabajo guardado y reemitido; `GOTO -> ok` | `final_smoke.log`, `final_arv.log` |
| `pará` | `STOP` | `zero velocity published in 0.26 ms` / `0.36 ms` | `final_arv.log` |
| `abrí la puerta` | rechazo | `rejected unsupported action: 'abrí la puerta'` | `final_smoke.log`, `final_arv.log` |
| `ve a la cocina` (casa 2) | `GOTO` | `reached cocina (-2.00, -3.07)` | `house2_goto.log` |
| `ve a la cocina` (casa 3) | `GOTO` | `reached cocina (2.37, 3.19)` | `house3_demo.log` |

### Ruta planificada sobre el mapa (2026-12-01)

`GOTO` planifica **A\* sobre `maps/<casa>.yaml`** desde la pose actual del robot y sigue la
ruta con el seguidor de waypoints; Nav2 queda como respaldo. El `global_costmap` de Nav2
usa solo `static_layer` + `inflation_layer`, para que su planificador también razone sobre
el mapa y no sobre props que el mapa no contiene. Corrida real:

```text
route bano_1: 14 points, 4.62 m (A* on msd-040a1411-piso-compacto.yaml)
GOTO -> ok: reached bano_1 (-2.91, -2.76) via A* route
route sala_comedor: 18 points, 6.14 m (A* on msd-040a1411-piso-compacto.yaml)
GOTO -> ok: reached sala_comedor (2.57, -0.64) via A* route
route bano_1: 18 points, 6.24 m (A* on msd-040a1411-piso-compacto.yaml)
GOTO -> ok: reached bano_1 (-2.91, -2.76) via A* route
route cocina: 19 points, 6.56 m (A* on msd-040a1411-piso-compacto.yaml)
GOTO -> ok: reached cocina (-2.42, 0.60) via A* route
route home: 8 points, 2.55 m (A* on msd-040a1411-piso-compacto.yaml)
RETURN_HOME -> ok: reached home (-0.08, 0.04) via A* route
```

La ruta A* se publica como `nav_msgs/Path` en **`/arv/route`** y se republica a
1 Hz, así que si abrís RViz después de dar la orden igual aparece. **No uses
`/plan`**: Nav2 también publica ahí su propio plan y puede mostrar una ruta
vieja que el robot no está siguiendo. El config `src/arv_bringup/rviz/arv.rviz`
ya deja el Path apuntando a `/arv/route`. Si el seguimiento falla y entra Nav2,
la ruta de respaldo aparece en `/plan`.

`ve a la sala y luego al baño` es el caso que abortaba con `Nav2 result status 6`; ahora
completa los dos tramos. El planificador de Nav2 también quedó sano: `ComputePathToPose`
desde `(2.82, -0.77)` (la pose que fallaba con `tolerance 0.3`) devuelve plan. STOP a mitad
de ruta: `GOTO -> stopped: stopped`, cero publicado en **0.23 ms**.

### Trayectorias de patrulla (2026-12-02)

`tools/trajectory_report.py` planifica una pasada por todas las habitaciones de
cada casa con los mismos parámetros de A* del `task_manager` y guarda el
recorrido en [`evidence/trajectories.json`](evidence/trajectories.json). Resumen:

| Casa | Tramos | Longitud total | Holgura mínima |
|---|---:|---:|---:|
| `msd-040a1411-piso-compacto` | 7 | 39.33 m | 0.25 m |
| `msd-0869a4d4-piso-balcones` | 7 | 50.10 m | 0.25 m |
| `msd-3b8fe289-piso-5d` | 9 | 65.86 m | 0.24 m |

Cada tramo registra `from`, `to`, número de puntos, longitud, holgura mínima y
las poses de inicio y objetivo usadas por el planificador.

### STOP en tiempo real

```text
[task_manager-2] [WARN] STOP: zero velocity published in 0.26 ms
[task_manager-2] [INFO] GOTO -> stopped: navigation stopped
[task_manager-2] [WARN] STOP: zero velocity published in 0.36 ms
```

La primera velocidad cero se publica en el callback de `/arv/stop`, antes de cancelar el goal de Nav2. El requisito del plan era < 100 ms; se cumple con dos órdenes de magnitud de margen.

### PAUSA / REANUDACIÓN

```text
[cortex_bridge-1] text='esperá' status=accepted
[task_manager-2]  PAUSE: motion cancelled, job saved at step 1
[task_manager-2]  RESUME accepted: reissuing step 1/1 of 've a la cocina'
[task_manager-2]  GOTO -> ok: reached cocina (-2.46, 0.61)
```

La pausa cancela el goal, guarda el plan y el paso; el `RESUME` reemite ese mismo paso.

### Rechazo por afordancia

```text
[cortex_bridge-1] [WARN] rejected unsupported action: 'abrí la puerta' (abri)
[task_manager-2]  contract rejected: contract status 'rejected' is not executable
```

El modelo congelado a veces clasifica «abrí la puerta» como una habilidad válida; la capa de afordancias de ARV lo rechaza antes de cualquier movimiento y explica el motivo.

## Mapa de navegación de la casa 1

Tras el rediseño visual de los mundos, el mapa de navegación de la casa 1 es el **mapa de referencia** (`maps/msd-040a1411-piso-compacto.yaml`, 10.8×11.2 m). La ruta de mapeo SLAM histórica completó 6 lugares:

```text
[map_route] navigating to dormitorio_1 ... reached (status 4)
[map_route] navigating to sala_comedor ... reached (status 4)
[map_route] navigating to cocina ... reached (status 4)
[map_route] navigating to dormitorio_2 ... reached (status 4)
[map_route] navigating to bano_1 ... reached (status 4)
[map_route] navigating to home ... reached (status 4)
[map_route] mapping route complete: 6 places
```

Guardado:

```text
maps/msd-040a1411-piso-compacto.yaml: 186x188 (9.3x9.4 m)
occupied=2376 free=24861 unknown=7731, ok=True
```

![Mapa SLAM](maps/msd-040a1411-piso-compacto_slam.png)

## Screenshots de Gazebo

| Casa | Imagen |
|---|---|
| Piso compacto | [`maps/msd-040a1411-piso-compacto_gazebo.png`](maps/msd-040a1411-piso-compacto_gazebo.png) |
| Piso con balcones | [`maps/msd-0869a4d4-piso-balcones_gazebo.png`](maps/msd-0869a4d4-piso-balcones_gazebo.png) |
| Piso 5 dormitorios | [`maps/msd-3b8fe289-piso-5d_gazebo.png`](maps/msd-3b8fe289-piso-5d_gazebo.png) |

## Test end-to-end

```bash
scripts/arv_e2e.sh msd-040a1411-piso-compacto
```

Arranca todo, ejecuta `STATUS`, `GOTO`, `MOVE_DISTANCE`, un `STOP` en movimiento y
el rechazo de `abrí la puerta`, mide la latencia de STOP, verifica que no queden
procesos de Gazebo y escribe `docs/evidence/e2e_<casa>.log`. Sale con código 0
solo si todas las comprobaciones pasan.

## Cómo reproducir una orden

```bash
scripts/arv_demo.sh start msd-040a1411-piso-compacto
scripts/arv_console.sh --once "ve a la cocina" --wait 40
scripts/arv_console.sh --once "pará" --wait 3
grep "STOP: zero" /tmp/opencode/arv/arv.log
scripts/arv_demo.sh stop
```

La consola publica en `/arv/text` y espera el acuse del bridge antes de salir; si el mensaje se pierde en el discovery de DDS, reintenta sin duplicar la orden.

## Suite completa

| Suite | Resultado | Log |
|---|---|---|
| ARV (`test/`) | **127 tests, OK** | [`evidence/arv_tests.log`](evidence/arv_tests.log) |
| End-to-end casa 1 | **PASS** (STOP 0.39 ms) | [`evidence/e2e_msd-040a1411-piso-compacto.log`](evidence/e2e_msd-040a1411-piso-compacto.log) |
| CORTEX (`cortex/tests/`) | **179 tests, OK** (torch 2.15.0+cpu) | [`evidence/cortex_tests.log`](evidence/cortex_tests.log) |
| Mapas | 3 mapas válidos, `ok=True` | [`evidence/map_validation.txt`](evidence/map_validation.txt) |
| Limpieza | `gz_procs=0` tras cerrar | [`evidence/map_validation.txt`](evidence/map_validation.txt) |

## Limitaciones conocidas

1. **Casas 2 y 3**: la ruta de mapeo por odometría + A* se ejecutó, pero en la casa 2 se detuvo en una habitación y SLAM acumuló una rotación en el pasillo. Para navegar en esas casas se usa el mapa de referencia (`maps/<slug>.yaml`, copia del `_gt`). La casa 1 también usa el mapa de referencia tras el rediseño; la imagen del SLAM viejo queda como evidencia en `docs/maps/msd-040a1411-piso-compacto_slam.png`.
2. **Casas 2/3**: el GOTO de la casa 2 se verificó sobre el mapa de referencia
   (`house2_goto.log`, `house3_demo.log`). Las rutas de mapeo completaron 5/5 y 7/7
   lugares, pero los mapas SLAM salieron rotados (44.72° en la casa 3); `tools/map_quality.py`
   los rechaza y se conserva el mapa de referencia para AMCL. La casa 1 tiene el mapa SLAM
   bueno.
3. **CORTEX** no entiende todas las frases del plan: `hasta que veas algo` y las rutas de tres lugares se resuelven en el fast path determinista de ARV. `abrí la puerta` se rechaza en ARV, no en el modelo.
4. **Sin hardware**: todo el movimiento es Gazebo. El ESP32-S3 y la latencia int8 no se midieron.
5. Los nodos Python consumen CPU con el reloj de simulación; los mundos ya lo bajan a 250 Hz con `max_step_size: 0.004`.
