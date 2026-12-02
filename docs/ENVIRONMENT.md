# Entorno verificado

Fecha de verificación: **2026-11-28**. Todo lo de abajo se comprobó en esta máquina, no se copió de una guía.

## Host

| Dato | Valor |
|---|---|
| SO | Ubuntu 26.04 LTS |
| CPU | 12 hilos |
| RAM | 14 GB |
| Pantalla | `DISPLAY=:0`, `WAYLAND_DISPLAY=wayland-0` |
| Python del sistema | 3.14.4 (`/usr/bin/python3`) |
| GPU | sin `nvidia-smi`; Gazebo usa render por software/EGL |

## ROS 2 y simulación

| Componente | Versión / estado | Verificación |
|---|---|---|
| ROS 2 | **Lyrical** en `/opt/ros/lyrical` | `source /opt/ros/lyrical/setup.bash` |
| Gazebo | **gz sim 10.5.0** | `gz sim --versions` |
| `nav2_bringup` | 1.5.2 | `ros2 pkg list` |
| `slam_toolbox` | instalado | `ros2 pkg list` |
| `turtlebot3_gazebo` | instalado | mundos, modelos, URDF, bridges |
| `ros_gz_sim`, `ros_gz_bridge`, `ros_gz_image` | instalados | `/scan`, `/odom`, `/tf`, `/cmd_vel`, `/clock` |
| `nav2_minimal_tb3_sim` | instalado | alternativa sin Fuel |

Comprobaciones hechas:

```text
$ gz sim --versions
10.5.0

$ ros2 topic info /cmd_vel
Type: geometry_msgs/msg/TwistStamped
```

`/clock` sale de Gazebo a ~250 Hz cuando el mundo fija `max_step_size = 0.004`; sin ese ajuste salía a ~974 Hz y los nodos Python consumían un núcleo completo. El paquete `arv_core` incluye un `clock_throttle`, pero la solución aplicada es la física del mundo.

## CORTEX

| Dato | Valor |
|---|---|
| Modelo | `cortex/runs/cortex-v4-lite` (330 431 parámetros) |
| Python | `cortex/.venv` (Python 3.14.4) |
| Torch | **2.15.0+cpu** instalado el 2026-11-28 |
| Servicio | `tools/cortex_service.py` en `127.0.0.1:8765` |
| Latencia medida | 13–45 ms por frase (TCP + modelo, CPU) |
| Tests de CORTEX | **179 OK** (`docs/evidence/cortex_tests.log`) |

El Python del sistema **no** tiene torch; por eso el modelo corre en su propio venv y el nodo ROS solo habla el contrato JSON por TCP. Es la misma separación que tendría el despliegue embebido.

## Comandos que fallan y cómo se resolvieron

| Problema | Solución |
|---|---|
| `source /opt/ros/lyrical/setup.bash` bajo `set -u` | `set +u` alrededor del `source` en `scripts/arv_env.sh` |
| `python3` resolvía al venv de ESP-IDF (sin `em`) | usar `/usr/bin/python3` para ROS y tests |
| `ros2 launch ... map:=` vacío | omitir el argumento si no hay mapa |
| Poses PBR de Gazebo 10.5 | el generador usa colores de material planos, no `albedo_map` |
| Plugin de sistema con `name` incorrecto | nombres SDF explícitos (`gz::sim::systems::Sensors`, etc.) |
| `/cmd_vel` es `TwistStamped` | bridge y nodos propios publican ese tipo |
| Nav2 tarda en activar `bt_navigator` | espera de lifecycle y reintento de goal |
| El reloj a 1 kHz saturaba Python | `max_step_size: 0.004` en los mundos |

## Cleanup

`scripts/arv_kill.sh` mata por grupo de procesos y por patrón exacto (Gazebo, bridges, Nav2, SLAM, RViz, nodos ARV). `scripts/arv_sim.sh`, `arv_mapping.sh` y `arv_demo.sh` lo llaman **antes de arrancar** y al cerrar. Comprobación:

```text
$ ps -eo cmd | grep -c "[g]z-sim"
0
```

Regla del proyecto: **nunca** volver a abrir Gazebo sin ejecutar el cleanup.
