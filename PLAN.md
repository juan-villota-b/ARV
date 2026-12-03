# ARV — plan del robot

**Versión 2.0 · 2026-11-08.** Reemplaza el plan anterior (v1), que tenía tres datos verificados como
incorrectos y asumía un calendario que no cierra.

> **Nota de cierre (2026-12-03).** El modelo CORTEX se incorporó al repositorio
> en `cortex/` y el flujo final se documenta en `README.md`. Este plan conserva
> las decisiones y el calendario originales; los números de pruebas y el estado
> vigente están en el README y en `docs/evidence/`.

ARV ejecuta sobre un robot simulado las órdenes que **CORTEX** entiende. Este repositorio contiene el
robot: ROS 2, Nav2, SLAM, el sitio y las habilidades. No contiene el modelo de lenguaje.

> **CORTEX entiende, ARV actúa.**

---

## 0. Resumen

| Pregunta | Respuesta |
|---|---|
| **¿Qué es?** | Un TurtleBot3 Burger en Gazebo Sim que obedece órdenes en español. |
| **¿Quién entiende?** | CORTEX, en otro proyecto. ARV consume su JSON. |
| **¿Qué aporta ARV?** | El robot, el mapa, el sitio, las habilidades y la seguridad. |
| **¿Cuál es la novedad?** | **El robot no sabe qué es una cocina.** Solo recibe poses. Los nombres son configuración. |
| **¿Cómo se prueba?** | Dos mapas distintos, mismo código, mismo modelo, solo cambia `site.yaml`. |
| **¿Qué es simulación?** | Todo el movimiento. No hay hardware. |
| **¿Cuánto tarda?** | 4 semanas, con recortes declarados en §9. |

---

## 1. Correcciones al plan anterior

El `PLAN.md` v1 afirmaba tres cosas que no son ciertas. Se corrigen acá para que no se propaguen al
informe.

| Afirmación v1 | Realidad verificada |
|---|---|
| "No están instalados `slam_toolbox` ni `nav2_bringup`" | **Los dos están instalados.** No hay que instalar nada. |
| "Microduck se entrenó con Isaac Lab" | Las políticas que se venden son **MuJoCo + PPO**, exportadas a ONNX. Isaac Lab, Omniverse y RTX Spark fueron el escenario del GTC, no el stack del producto. |
| "Órdenes por voz en vivo, el pato entiende" | El pato **no entiende lenguaje**. Ejecuta una de siete políticas. La comprensión estaba en un enrutador externo del demo de NVIDIA. |

Esa tercera corrección es la que da sentido al proyecto: **el hueco que Microduck deja abierto es
exactamente el que CORTEX llena**, con el modelo en el borde y sin nube.

---

## 2. Entorno verificado

| Componente | Estado | Versión |
|---|---|---|
| Ubuntu | — | 26.04 LTS |
| ROS 2 | Instalado | **Lyrical** |
| Simulador | Instalado | **gz sim 10.5.0** (Gazebo Sim, no Classic) |
| `nav2_bringup` | Instalado | — |
| `slam_toolbox` | Instalado | — |
| `turtlebot3_gazebo` | Instalado | mundos, modelos, URDF y bridges |
| `ros_gz_sim` | Instalado | puente ROS ↔ Gazebo |
| `nav2_minimal_tb3_sim` | Instalado | sandbox autocontenido del equipo de Nav2 |
| `teleop_twist_keyboard` | Instalado | — |
| `turtlebot3_teleop` | **No instalado** | se usa el anterior |

### 2.1 La trampa verificada

El bridge de TurtleBot3 en Lyrical espera **`TwistStamped`**, no `Twist`:

```yaml
# turtlebot3_burger_bridge.yaml
- ros_topic_name: "cmd_vel"
  ros_type_name: "geometry_msgs/msg/TwistStamped"
```

Consecuencias:

1. `teleop_twist_keyboard` necesita `--ros-args -p stamped:=true` o el robot no se mueve.
2. Nav2 de Lyrical ya publica `TwistStamped`, así que la navegación funciona sin tocarlo.
3. Cualquier nodo propio que publique `/cmd_vel` tiene que usar el tipo correcto.

---

## 3. El robot

**TurtleBot3 Burger.**

| Dato | Valor |
|---|---|
| Tamaño / peso | 138 × 178 × 192 mm, 1 kg |
| Velocidad lineal máx. | 0.22 m/s |
| Velocidad angular máx. | 2.84 rad/s |
| LiDAR | LDS-01, 360°, 3.5 m, mínimo 0.12 m |
| Radio de colisión | ≈ 0.105 m |

**Por qué este:**

| Alternativa | Por qué no |
|---|---|
| Waffle Pi | Cámara que no se usa y render más caro en Gazebo |
| TurtleBot4 | Paquetes no instalados, LiDAR 3D y OAK-D: más peso sin beneficio |
| Robot propio | 3–4 días de URDF, plugins y bridge que no aportan al objetivo |

Es el mismo robot del Laboratorio 5, así que la cinemática y la teleoperación ya se conocen.

### 3.1 El mundo

`turtlebot3_house`: una casa con varias habitaciones y muebles, con el **modelo local** en
`/opt/ros/lyrical/share/turtlebot3_gazebo/models/turtlebot3_house` (4,3 MB). No hay que descargarlo.

Único cuidado: el mundo referencia `Ground Plane` y `Sun` por URL de Fuel. La primera ejecución necesita
red para cachearlos; después queda local. Plan B: el sandbox de `nav2_minimal_tb3_sim`, que es xacro
autocontenido.

---

## 4. La arquitectura

```
┌──────────────────────────────────────────────────────────────┐
│ CORTEX (otro repo)                                           │
│   texto → CNN → {skill, place, mods, condition, conf}        │
└───────────────────────────┬──────────────────────────────────┘
                            │ JSON  (contract.json v1.0.0)
┌───────────────────────────▼──────────────────────────────────┐
│ ARV                                                          │
│                                                              │
│  bridge      → lee JSON, valida esquema                      │
│  resolver    → place  →  pose   (site.yaml)                  │
│  validator   → afordancias, rangos, precondiciones           │
│  task_manager→ cola, cancelación, STOP prioritario           │
│  nav_adapter → NavigateToPose (Nav2)                         │
│  motion_adapter → /cmd_vel + odometría                       │
└───────────────────────────┬──────────────────────────────────┘
                            │
┌───────────────────────────▼──────────────────────────────────┐
│ Nav2 + AMCL  │  SLAM (solo para mapear)  │  Gazebo Sim       │
└──────────────────────────────────────────────────────────────┘
```

### 4.1 La pila, por capas

| Capa | Qué hace | Consume | Produce | Cuándo corre |
|---|---|---|---|---|
| Gazebo | Simula mundo y robot | `/cmd_vel` | `/scan`, `/odom`, `/tf` | Siempre |
| **SLAM** | Construye el mapa | `/scan` + `/odom` | `map.pgm`, `map.yaml`, TF `map→odom` | **Una vez** |
| **AMCL** | Ubica en el mapa | mapa + `/scan` + `/odom` | TF `map→odom` corregido | Al navegar |
| **Nav2** | Planifica y sigue | pose objetivo + mapa + TF | `/cmd_vel` | Al navegar |
| **ARV** | Entiende la orden y elige | JSON de CORTEX | pose o `/cmd_vel` | Por comando |

**SLAM y AMCL son mutuamente excluyentes**: los dos publican `map→odom`. Correrlos juntos hace que el robot
tiemble o se teletransporte.

```
Mapear:   SLAM encendido, AMCL apagado
Navegar:  AMCL encendido, SLAM apagado
```

---

## 5. El sitio: cualquier mapa

Esta es la decisión de diseño central y lo que separa a ARV de un laboratorio más.

### 5.1 El principio

Un robot comercial no entiende el edificio. Tiene un mapa, una lista de puntos enseñados y una
correspondencia entre nombres y poses. Nada más.

```
"la cocina"  →  (3.20, 1.40, 1.57)  →  NavigateToPose
```

El robot nunca recibe la palabra "cocina". Recibe una pose.

### 5.2 `site.yaml`

```yaml
name: casa
map: maps/casa.yaml
frame: map

waypoints:
  home:
    pose: [0.0, 0.0, 0.0]
    tolerance: {xy: 0.20, yaw: 0.30}
    aliases: [inicio, origen, base]
  cocina:
    pose: [3.20, 1.40, 1.57]
    tolerance: {xy: 0.20, yaw: 0.30}
    aliases: [cocina, la cocina, kitchen]
  bano:
    pose: [4.80, 0.90, 0.00]
    aliases: [bano, baño, el baño]
  sala:
    pose: [1.10, 2.60, -1.57]
    aliases: [sala, living, sala de estar]
  carga:
    pose: [5.50, 3.10, 3.14]
    aliases: [carga, zona de carga, base de carga]
```

### 5.3 Enseñar un punto

El procedimiento de un robot comercial, implementado en 40 líneas:

```bash
# 1. Mapear (una vez por sitio)
ros2 launch turtlebot3_gazebo turtlebot3_house.launch.py
ros2 launch slam_toolbox online_async_launch.py use_sim_time:=true
ros2 run teleop_twist_keyboard teleop_twist_keyboard --ros-args -p stamped:=true
ros2 run nav2_map_server map_saver_cli -f maps/casa --ros-args -p use_sim_time:=true

# 2. Localizar sobre el mapa guardado
ros2 launch nav2_bringup bringup_launch.py map:=maps/casa.yaml use_sim_time:=true

# 3. Llevar el robot al lugar y guardarlo
ros2 run arv teach_waypoint --name cocina --aliases "cocina,la cocina,kitchen"
```

`teach_waypoint` lee `/amcl_pose`, espera convergencia y escribe la entrada en `site.yaml`. Si AMCL no
convergió, se niega a guardar.

### 5.4 Lo que esto habilita

| Propiedad | Cómo |
|---|---|
| Funciona con **cualquier mapa** | El robot solo recibe poses |
| **No alucina destinos** | Si el nombre no está en `site.yaml`, se rechaza |
| **No reentrena** al cambiar de lugar | Los nombres son configuración |
| Cambiar de sitio es barato | Un mapa y un YAML |

---

## 6. Las habilidades

Trece, y **solo las que el Burger puede cumplir**. Lo que no está en la lista se rechaza.

| Habilidad | Grupo | Ejecuta | Frase típica |
|---|---|---|---|
| `MOVE_DISTANCE` | relativo | `/cmd_vel` + odometría | avanzá dos metros |
| `ROTATE` | relativo | `/cmd_vel` | girá noventa grados |
| `RETREAT` | relativo | `/cmd_vel` | retrocedé medio metro |
| `MOVE_UNTIL` | relativo | `/cmd_vel` + LiDAR | avanzá hasta que veas algo |
| `TURN_UNTIL` | relativo | AMCL + TF2 | girá hasta mirar la cocina |
| `GOTO` | navegación | Nav2 | ve a la cocina |
| `APPROACH` | navegación | Nav2 + offset | acercate a la puerta |
| `RETURN_HOME` | navegación | Nav2 | volvé |
| `PATROL` | navegación | `waypoint_follower` | patrullá la sala dos veces |
| `PAUSE` | control | cancelar + guardar | esperá |
| `RESUME` | control | reemitir | seguí |
| `STOP` | control | cancelar todo | pará |
| `STATUS` | consulta | `/amcl_pose`, batería | ¿dónde estás? |

### 6.1 Las dos rutas de ejecución

$$\text{sin mapa} \Rightarrow \texttt{/cmd\_vel} \qquad \text{con mapa} \Rightarrow \text{Nav2}$$

Las cinco habilidades relativas **no necesitan mapa ni localización**. Por eso son la ruta de respaldo: si
AMCL no converge, "avanzá dos metros" sigue funcionando. La demo no se cae entera.

### 6.2 El filtro de afordancia

`affordances.yaml` declara parámetros, rangos y precondiciones:

```yaml
- name: GOTO
  params: {place: {type: site_waypoint}}
  preconditions: [localized, map_loaded]
  tolerance: {xy: 0.20, yaw: 0.30}

- name: MOVE_DISTANCE
  params: {distance_m: {min: 0.05, max: 5.0}, direction: [forward, backward]}
  preconditions: [localized]
  guards: {clearance_m: 0.25}
```

Si una precondición no se cumple, **no se ejecuta**: se responde con el motivo. Es el mismo principio que
CORTEX aplica al lenguaje, ahora aplicado al movimiento.

### 6.3 `STOP` no pasa por el modelo

`STOP` se reconoce por palabra clave **antes** de invocar a CORTEX, cancela todos los goals y publica
velocidad cero. Un milisegundo de latencia en una parada de emergencia no es aceptable, y esa decisión se
justifica sola en el informe.

---

## 7. El contrato con CORTEX

ARV lee `contract/contract.json` del proyecto CORTEX. Es el **único** acoplamiento.

### 7.1 Entrada que ARV recibe

```json
{
  "contract_version": "1.0.0",
  "status": "accepted",
  "noul": 0.99,
  "n_cmds": 2,
  "relation": "sequence",
  "commands": [
    {"skill": "GOTO", "place": "cocina", "mods": ["slow"],
     "distance_m": null, "angle_deg": null, "magnitude": null,
     "condition": null, "conf": 0.94},
    {"skill": "RETURN_HOME", "place": null, "mods": ["fast"],
     "distance_m": null, "angle_deg": null, "magnitude": null,
     "condition": null, "conf": 0.88}
  ]
}
```

### 7.2 Los cinco pasos de ARV

1. **Validar el esquema.** `skill` en el catálogo, campos completos.
2. **Resolver lugares.** `place` → pose. Si no existe: rechazo con la lista de lugares conocidos.
3. **Validar afordancias.** Precondiciones, rangos, costmap.
4. **Encolar.** Hasta tres comandos, con la relación declarada.
5. **Ejecutar y reportar.** Cada comando con su resultado.

### 7.3 División de responsabilidades

| Pregunta | Responde |
|---|---|
| ¿Qué me pidieron? | **CORTEX** |
| ¿Es orden o pregunta? | **CORTEX** |
| ¿Cuántos comandos y en qué orden? | **CORTEX** |
| ¿Con qué confianza? | **CORTEX** |
| ¿Existe ese lugar? | ARV |
| ¿Puedo hacerlo? | ARV |
| ¿Es seguro? | ARV |
| ¿Cómo llego? | ARV |

### 7.4 Modo sin placa

ARV no depende del ESP32-S3 para desarrollarse. Corre CORTEX en el PC, en modo ONNX, con el mismo
contrato. Cuando el firmware exista, se cambia la fuente y nada más.

---

## 8. Estructura del repositorio

```
arv/
├── PLAN.md
├── README.md
├── src/
│   ├── arv_bringup/          # launch, mundos, mapas, rviz
│   ├── arv_core/
│   │   ├── bridge.py         # JSON de CORTEX → comandos
│   │   ├── resolver.py       # place → pose (site.yaml)
│   │   ├── validator.py      # afordancias, rangos, precondiciones
│   │   ├── task_manager.py   # cola, cancelación, STOP
│   │   ├── nav_adapter.py    # NavigateToPose
│   │   ├── motion_adapter.py # /cmd_vel + odometría
│   │   ├── teach_waypoint.py # enseñar un lugar
│   │   └── console_cli.py    # consola interactiva
│   └── arv_msgs/
├── config/
│   ├── site_casa.yaml
│   ├── site_arena.yaml
│   └── affordances.yaml
├── maps/
├── eval/
└── test/
```

---

## 9. Fases

| Fase | Entregable | Criterio de aceptación | Días |
|---|---|---|---|
| **F0** | Entorno verificado | El loopback de Nav2 arranca; el Burger se teleopera con `TwistStamped` | 1 |
| **F1** | Mapa de la casa | `map.pgm` + `map.yaml` guardados; AMCL converge en 3 puntos | 2 |
| **F2** | Nav2 + sitio | El robot llega a 3 waypoints enseñados, sin chocar | 2 |
| **F3** | Puente CORTEX | Un JSON de prueba mueve el robot: `GOTO` y `MOVE_DISTANCE` | 2 |
| **F4** | Cola y seguridad | Secuencia de 2 comandos; `STOP` cancela en < 100 ms | 2 |
| **F5** | Segundo mapa | El mismo código funciona en `site_arena.yaml` sin recompilar | 2 |
| **F6** | Métricas e informe | Tabla de éxito por habilidad, latencia y tasa de aclaración | 3 |

**Total: ~14 días de trabajo efectivo.** Con holgura, 4 semanas.

### 9.1 Recorte declarado

Si el tiempo aprieta, en este orden:

1. Se cae `PATROL` (waypoint_follower).
2. Se cae `APPROACH`.
3. El segundo mapa se demuestra con solo tres waypoints.
4. Se cae el informe de robustez con ruido.

**No se recorta:** el mapa, Nav2, el sitio, `STOP` ni el demo de dos mapas. Sin eso no hay proyecto.

---

## 10. Evaluación

| Métrica | Cómo se mide | Objetivo |
|---|---|---|
| Éxito de tarea | El robot llega / completa la acción | ≥ 0,90 |
| Exactitud de estructura | Heredada de CORTEX sobre el test humano | la de CORTEX |
| Resolución de lugares | `place` → pose correcta | 1,00 |
| Rechazo correcto | Órdenes imposibles rechazadas | ≥ 0,95 |
| Tasa de aclaración | Cuántas veces pregunta en vez de actuar | reportar |
| Latencia extremo a extremo | Texto → primer `/cmd_vel` | medida, no objetivo |
| Latencia de `STOP` | Tecla → velocidad cero | < 100 ms |
| Colisiones | Contactos durante la suite | 0 |

---

## 11. Demo

**Ocho beats, tres minutos.**

| # | Frase | Qué muestra |
|---|---|---|
| 1 | `avanzá un metro` | Movimiento relativo exacto |
| 2 | `girá noventa grados a la izquierda` | Giro preciso |
| 3 | `ve a la cocina` | Navegación con mapa |
| 4 | `acercate a la puerta` | Parámetro calculado |
| 5 | `andá a la sala despacio y después volvé` | Secuencia + modificador |
| 6 | `avanzá hasta que veas algo` | Condición sobre el estado |
| 7 | `abrí la puerta` | **Rechazo** por afordancia |
| 8 | Cambiar `site.yaml` al segundo mapa | **Mismo código, otro sitio** |

El beat 8 es el que ningún otro proyecto de la materia va a tener.

---

## 12. Riesgos

| Riesgo | Verificado | Mitigación |
|---|---|---|
| `TwistStamped` vs `Twist` | **Sí** | `-p stamped:=true`; nodos propios con el tipo correcto |
| Mundo depende de Fuel | **Sí** | Primera corrida con red; plan B `nav2_minimal_tb3_sim` |
| Nav2 sin afinar para Burger | Probable | `robot_radius: 0.105`, `max_vel_x: 0.22`, `max_vel_theta: 2.84` |
| Enseñar un punto con AMCL mal convergido | Probable | `teach_waypoint` exige convergencia; verificar navegando |
| `site.yaml` de un mapa y mapa de otro | Probable | El sitio declara su mapa; se valida al cargar |
| Gazebo consume CPU | Conocido | Sin cámara, `-s` en tests, cerrar RViz |
| Puertas angostas en la casa | Por verificar | Burger es el más angosto; subir `inflation_radius` si falla |

---

## 13. Diferencia con Microduck

| Microduck | ARV |
|---|---|
| Bípedo de 15 motores | Diferencial de 2 ruedas |
| Políticas de locomoción con RL (MuJoCo + PPO) | Cinemática analítica + Nav2 |
| Entrenamiento en simulación de física | Sin RL: el movimiento es conocido |
| Comprensión **externa**, en la nube | Comprensión **en el borde**, con CORTEX |
| 7 comportamientos de fábrica | 13 habilidades declaradas |
| USD 399, hardware real | Simulación, costo cero |

**Lo que se toma de Microduck:** la idea de una **biblioteca de habilidades** que un enrutador elige.
**Lo que se agrega:** el enrutador entiende español y corre embebido.

---

## 14. Referencias

- Microduck, Pollen Robotics × Hugging Face: <https://pollen-robotics.com/microduck>
- `microduck_rl` (políticas MuJoCo + PPO): <https://github.com/pollen-robotics/microduck_rl>
- Nav2: <https://nav2.org>
- SLAM Toolbox: <https://github.com/SteveMacenski/slam_toolbox>
- TurtleBot3: <https://emanual.robotis.com/docs/en/platform/turtlebot3/>
- SayCan (afordancias): Ahn et al., 2022.
