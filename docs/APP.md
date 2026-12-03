# ARV Studio: explorar, nombrar, navegar y patrullar

El flujo completo de la casa desconocida queda unido en tres piezas:

```text
1. Explorar y mapear      2. Nombrar habitaciones      3. Navegar / patrullar
   Gazebo + SLAM             GUI sobre el mapa            mapa explorado + sitio
   RViz en vivo              sites/site_<casa>_nombres   CORTEX + A* + LiDAR
```

El sitio de referencia (`sites/site_<casa>.yaml`) y su mapa no se tocan. El flujo
escribe:

- `maps/<casa>_explored.yaml/.pgm` — mapa SLAM de la exploración.
- `maps/<casa>_explored.ready` — marcador de mapa **completo** (solo aparece
  cuando la exploración terminó sola, sin timeout).
- `sites/site_<casa>_nombres.yaml` — nombres puestos por el usuario.
- `cortex/configs/site_<casa>_nombres.json` — mismo vocabulario para CORTEX.

## Un solo comando

```bash
cd ~/Documentos/Semestre_VIII/Robótica/ARV
scripts/arv_all.sh
```

Hace todo: exploración con RViz, GUI de nombres, navegación sobre el mapa
explorado y patrulla de todas las habitaciones. Si la exploración no termina
sola (timeout), el comando se detiene antes de nombrar/navegar y avisa que el
mapa quedó parcial. Opcional:

```bash
scripts/arv_all.sh msd-3b8fe289-piso-5d 1800
```

## Terminal por fases

```bash
cd ~/Documentos/Semestre_VIII/Robótica/ARV

# 1) explorar sin mapa; abre RViz si hay DISPLAY
scripts/arv_flow.sh explore msd-040a1411-piso-compacto --timeout=1800

# 2) abrir la GUI de nombres
scripts/arv_flow.sh label msd-040a1411-piso-compacto

# 3) navegar sobre el mapa explorado y el sitio nombrado
#    (agregá --gui si además querés abrir Gazebo)
scripts/arv_flow.sh navigate msd-040a1411-piso-compacto

# 4) recorrer todas las habitaciones nombradas
scripts/arv_flow.sh patrol msd-040a1411-piso-compacto 1

# o todo seguido
scripts/arv_flow.sh all msd-040a1411-piso-compacto --timeout=1800

# detener todo
scripts/arv_flow.sh stop
```

`patrol` envía un contrato `PATROL` con todos los waypoints del sitio; el
`task_manager` calcula A* desde la pose actual a cada uno, con la memoria de
obstáculos LiDAR y la ruta visible en `/arv/route`.

## Panel gráfico

```bash
scripts/arv_app.sh
```

Abre la interfaz primero. **RViz es el visor del mapa en vivo** (el mismo del
laboratorio: `/map`, `/scan`, TF, `/arv/route` con Fixed Frame `map`). La app lo
abre sola al lanzar **Explorar** o **Navegar**, o con el botón **Mapa en RViz**;
la app queda como panel de control y como superficie para nombrar. La pestaña
**Mapa** de la app muestra un resumen (m², fronteras, fase) y el mapa explorado
estático para hacer clic y nombrar. Todo comparte `ROS_DOMAIN_ID=47`, así que un
mapeo lanzado desde la app se ve en su RViz. Los botones se habilitan en orden:

- sin mapa: solo **Explorar y mapear**;
- mapa parcial: **Mapear de nuevo** (vuelve a empezar; el mapa parcial se
  reemplaza) y **Navegar** queda deshabilitado;
- mapa completo (`_explored.ready`): **Nombrar habitaciones**;
- con sitio nombrado: **Navegar ahora** y **Patrullar toda la casa**.

**Gazebo** abre la GUI del simulador que ya está corriendo; **Consola** envía
órdenes en español y muestra `/arv/plan` y `/arv/skill_result`. No necesita
RViz.

El panel permite lanzar las mismas fases con botones:

1. **Explorar y mapear**.
2. **Nombrar habitaciones** (abre la GUI existente).
3. **Navegar en el mapa**.
4. **Patrullar toda la casa**.
5. **Flujo completo**.
6. **RViz** y **Detener**.

RViz se abre automáticamente en exploración/navegación. El Path debe estar en
**`/arv/route`** (no en `/plan`, que también usa Nav2).

## Requisitos

- `scripts/arv_build.sh` antes de usar el flujo (instala launch, RViz y nodos).
- `python3-tk` y `python3-pil` para la GUI.
- `DISPLAY` para RViz/GUI; la exploración y la navegación funcionan headless.
