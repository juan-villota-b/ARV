# Arquitectura ARV

**CORTEX entiende, ARV actúa.** El modelo de lenguaje vive en su propio proceso; ARV nunca importa torch. La única interfaz es el contrato JSON v1.1.0 de `cortex/contract/contract.json`.

## Grafo de nodos

```text
                         (texto español)
                               │
                     /arv/text │ std_msgs/String
                               ▼
                    ┌─────────────────────┐
                    │ cortex_bridge       │  ROS 2, Python
                    │  STOP por keyword  │
                    │  acciones no       │
                    │  soportadas        │
                    │  fast path         │
                    └─────────┬───────────┘
                              │ TCP JSON (127.0.0.1:8765)
                    ┌─────────▼───────────┐
                    │ cortex_service.py   │  cortex/.venv + torch
                    │  CORTEX v4-lite     │
                    └─────────┬───────────┘
                              │ contract.json
                     /arv/contract (JSON)
                              ▼
                    ┌─────────────────────┐
                    │ task_manager        │  ROS 2, Python
                    │  site.resolve       │
                    │  affordances.check  │
                    │  planner.plan       │
                    │  cola + STOP        │
                    └───┬──────────┬──────┘
                        │          │
             /cmd_vel   │          │ NavigateToPose (Nav2)
        (TwistStamped)  │          ▼
                        ▼     ┌──────────────┐
                    Gazebo    │ Nav2 + AMCL  │
                  TurtleBot3  │ o SLAM       │
                              └──────────────┘

   /arv/status, /arv/plan, /arv/skill_result  (JSON, para consola y evidencia)
```

## De la frase a la acción

1. **`cortex_bridge`** recibe `/arv/text` y llama al servicio CORTEX v4-lite.
2. **STOP** se reconoce antes del modelo (`language.is_stop_command`). Publica `/arv/stop` y un contrato STOP. No pasa por CORTEX.
3. **Acciones físicamente imposibles** (`abrí`, `cerrá`, `agarrá`, `subí`, `hablá`, …) se rechazan con `unsupported_action`; el robot no intenta manipular.
4. **Fast path determinista** para órdenes estructuralmente inequívocas que el modelo congelado no cubre:
   - `N vueltas` → `SPIN` (extensión ARV; CORTEX no tiene esa cabeza).
   - `avanzá hasta que veas/encuentres algo` → `MOVE_UNTIL`.
   - dos o más lugares nombrados + verbo de movimiento → `PATROL`.
   - `tres lugares diferentes` → `PATROL` con tres lugares del sitio.
5. **CORTEX** devuelve el contrato. El bridge hace *entity linking* de instancias: si el texto dice «baño 2» y el sitio tiene `bano_2`, reemplaza el tipo genérico por la instancia.
6. **`task_manager`** valida esquema, resuelve `place → pose` contra `site.yaml`, aplica `affordances.yaml` y ejecuta los pasos en orden.
7. **Ejecución**:
   - `GOTO`, `APPROACH`, `RETURN_HOME`, `PATROL` → **A\* sobre `maps/<casa>.yaml`** desde la
     pose actual en el **frame `map` corregido por AMCL/TF** (`pose_source=auto`) + seguidor
     de waypoints. Así la línea de RViz y el robot usan la misma pose. La ruta planeada se publica como
     `nav_msgs/Path` en **`/arv/route`** para verla en RViz. Si el seguidor reporta
     bloqueo, se agrega el obstáculo del LiDAR a una memoria transitoria y se
     replanifica desde la pose actual; Nav2 queda como respaldo. La ruta termina
     alineando el `yaw` del waypoint (tolerancia 0.15 rad), así `APPROACH` sigue
     encarando el objeto.
   - El seguidor intenta **rodear** un frente bloqueado girando hacia el lado
     libre antes de detenerse o retroceder; solo declara bloqueo si no hay hueco
     lateral. Los muebles no colisionables se excluyen del LiDAR con
     `visibility_flags=2`, así que no generan discos falsos.
   - `MOVE_DISTANCE`, `ROTATE`, `RETREAT`, `MOVE_UNTIL`, `TURN_UNTIL`, `SPIN` → `/cmd_vel` + odometría.
   - `PAUSE` guarda el trabajo y cancela; `RESUME` reemite el paso guardado.
   - `STOP` publica cero en el callback, sin esperar al worker. Medido: **0.26–0.36 ms**.

## Habilidades

| Habilidad | Ejecuta | Depende de |
|---|---|---|
| `MOVE_DISTANCE` | distancia + rumbo con odometría | `/odom`, `/cmd_vel` |
| `ROTATE` | giro relativo | `/odom` |
| `RETREAT` | reversa | `/odom` |
| `MOVE_UNTIL` | avance hasta obstáculo | `/scan` |
| `TURN_UNTIL` | giro a un lugar o rumbo | mapa + odom |
| `GOTO` | A\* sobre el mapa desde la pose actual; Nav2 de respaldo | mapa + odometría |
| `APPROACH` | igual que `GOTO` (la pose del sitio ya trae el *standoff*) | mapa + odometría |
| `RETURN_HOME` | A\* al inicio; Nav2 de respaldo | mapa + odometría |
| `PATROL` | lista de rutas A\* × repeticiones | mapa + odometría |
| `PAUSE` | cancelar + guardar | — |
| `RESUME` | reemitir el paso guardado | — |
| `STOP` | cancelar todo + cero | — |
| `STATUS` | pose, lugar cercano, batería | — |
| `SPIN` | N vueltas completas | `/odom` |

## El sitio: nombres → poses

`site.yaml` es la única fuente de nombres. El robot nunca recibe la palabra «cocina»: recibe `(x, y, yaw)` en el frame `map`.

El generador transforma las coordenadas del plano al frame del mapa:

```text
map = R(-yaw_inicio) · (world - inicio)
```

Por eso el origen del mapa es la pose de arranque del robot, que es exactamente lo que produce SLAM al empezar a mapear. Cambiar de casa es cambiar `site.yaml` y el mapa; no se recompila ni se reentrena.

CORTEX resuelve los nombres contra su propio vocabulario. Para que no acepte
lugares que la casa no tiene («oficina»), `tools/site_to_cortex.py` exporta cada
`sites/site_<casa>.yaml` a `cortex/configs/site_<casa>.json`; el launch pasa el
archivo de la casa seleccionada.

## Exploración sin mapa

`arv_explore/frontier.py` implementa la primera etapa: el robot no tiene mapa y
elige fronteras (celdas libres junto a desconocido). La utilidad combina
**ganancia de información / longitud real de la ruta**, con histéresis,
compromiso con el objetivo elegido y una preferencia por el **frente-derecha**;
una frontera visitada no se repite salvo que el mapa haya crecido detrás. La
exploración termina solo cuando no queda ninguna frontera alcanzable. La regla
de “siempre a la derecha” se usa como desempate, no como seguidor de pared puro:
en espacios abiertos un wall-follower puede entrar en bucles y es más lento.

## Mapeo

Dos modos en `arv_explore/map_route.py`:

| Modo | Cuándo | Cómo |
|---|---|---|
| `use_nav2=true` | casa 1, mapa inicial | SLAM + Nav2, ruta por habitaciones |
| `use_nav2=false` | mapeo desde cero | A* sobre `maps/<slug>_gt.yaml` + odometría |

El modo A* no necesita localización: planea sobre el plano de referencia con clearance de 3 celdas (0.15 m), y SLAM construye el mapa en paralelo. El controlador es deliberadamente conservador:

- **settle** de 6 s con el robot quieto después de que aparece `/map`, para que SLAM fije el frame en la pose de arranque;
- **warmup** opcional (`warmup_forward_m`, por defecto 0.0): se probó 0.2 m, pero en la casa 3 empujó al robot contra una pared y se desactivó;
- **controlador por waypoints**: puntos cada 0.35 m; gira en el lugar en cada punto (tolerancia 0.12 rad), avanza a 0.11 m/s con corrección de rumbo, timeout de 15 s por punto y guard de obstáculo de 0.10 m;
- **stuck detection** (6 s sin progreso), **recovery** (retroceso 0.15 m + giro 0.7 rad) y **replanificación A*** hasta 3 intentos por habitación;
- **map quality gate**: `tools/map_quality.py` mide la dirección dominante de las paredes; si el mapa SLAM sale rotado más de 8°, no reemplaza al mapa de referencia de AMCL y queda como evidencia `_slam.png`.
- **fallback de navegación**: para `GOTO` a una habitación conocida el task manager usa primero la ruta A*/odometría (la misma del mapeo) y Nav2 queda como respaldo; las puertas de 0.8 m dejaron de ser un cuello de botella.

El mapeo guarda siempre `maps/<casa>_slam.yaml/.pgm`; solo copia a `maps/<casa>.yaml` (el mapa de AMCL) si la ruta terminó y el mapa está alineado.

Los mundos fijan `max_step_size: 0.004` para que `/clock` salga a ~250 Hz; sin eso, los nodos Python consumen un núcleo entero procesando 1 kHz de reloj.

## Mapas: rediseño visual

Los tres planos reales (MSD, CC BY 4.0) se regeneraron con:

- baranda baja en lugar de un segundo perímetro de pared completa;
- marcos de puerta y ventanas visuales;
- mobiliario mínimo: un armario por dormitorio y una cama solo en dormitorios
  grandes (≥ 12 m²); el resto de las habitaciones queda vacío;
- un solo suelo neutro para toda la casa.

El mobiliario es visual: no colisiona ni contamina el mapa de paredes que usa Nav2.

Los previews 2D de `docs/maps/` dibujan los muros y **un punto por habitación**
con su nombre humano y su coordenada `(x, y)` en el frame `map`. No hay áreas
de color por habitación: la caja alineada a los ejes no es el polígono real y
se salía de los muros.

## Paquetes

| Paquete | Responsabilidad |
|---|---|
| `arv_core` | contrato, sitio, afordancias, planner, ejecutor, bridge, consola, teach_waypoint |
| `arv_bringup` | launch, mundos, params de Nav2/SLAM, bridge gz, RViz |
| `arv_explore` | ruta de mapeo, A* sobre grilla |
| `tools/` | generador de planos/mapas, servicio CORTEX, previews, validadores |
| `scripts/` | arranque, parada, mapeo, demo, preview, build |

## Pruebas

- **127 tests** puros (`test/`): contrato, sitio, afordancias, planner, lenguaje, cinemática, fast path, SPIN, ruta A*, holgura y seguidor LiDAR.
- **Integración**: `scripts/arv_mapping.sh` (SLAM guarda `map.pgm/.yaml`) y `scripts/arv_demo.sh` (GOTO, secuencia, skills y STOP).
- **Limpieza**: cada script mata Gazebo y sus nodos antes de arrancar y al cerrar; `ps -eo cmd | grep -c "[g]z-sim"` = 0.

## Escalabilidad

- Un sitio nuevo = un `maps/plans/<slug>.json` + `tools/plan2world.py`.
- Una habilidad nueva = una rama en `planner.py`, una regla en `affordances.py`, un handler en `task_manager.py`.
- El modelo se puede reemplazar sin tocar ARV mientras respete el contrato.
- El modo `use_nav2=false` permite mapear sin depender del tuning de Nav2.
