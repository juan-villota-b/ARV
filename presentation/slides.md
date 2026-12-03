---
theme: default
title: ARV — CORTEX entiende, ARV actúa
info: |
  ## Proyecto final de Robótica
  Navegación en español, 100 % local, sobre ROS 2 y Gazebo
class: text-left
highlighter: shiki
lineNumbers: false
drawings:
  persist: false
transition: slide-left
aspectRatio: 16/9
canvasWidth: 980
colorSchema: light
comark: true
---

<img src="/cover.svg" class="absolute inset-0 w-full h-full object-cover" />

<div class="relative z-10 pt-10 pl-2 max-w-[390px]">

<div class="etiqueta">Robótica · UNAL Manizales · 2026-2</div>

<h1 class="portada-titulo">ARV<br><span class="azul">CORTEX entiende,<br>ARV actúa</span></h1>

<div class="text-[0.98rem] leading-snug opacity-75 mt-1">
  Del español a una pose, de una pose a una ruta.
  Navegación autónoma <strong>100 % local</strong>.
</div>

<div class="mt-4">
  <span class="chip">330 431 parámetros</span>
  <span class="chip">322.7 KiB int8</span>
  <span class="chip">3 casas reales</span>
</div>

<div class="mt-7 text-sm opacity-80">
  Juan David Villota · Ingeniería Electrónica
</div>
<div class="text-[0.62rem] opacity-50 mt-0.5">
  Proyecto final · Corke, <em>Robotics, Vision and Control</em><br>
  ROS 2 Lyrical · Gazebo Sim 10.5
</div>

</div>

---

<div class="kicker">La tesis del proyecto</div>

# No es un informe más: es el lazo completo

<div class="grid grid-cols-[1.05fr_0.95fr] gap-6 items-start">

<div class="text-[0.84rem] leading-relaxed">

Los otros informes responden **una** pregunta: cinemática directa, inversa, control, trayectorias. ARV conecta todas las piezas en un solo sistema:

<div class="grid grid-cols-4 gap-2 mt-3 text-center text-[0.66rem]">
  <div class="node node-rojo"><div class="node-titulo">1 · lenguaje</div>orden en español</div>
  <div class="node node-rojo"><div class="node-titulo">2 · intención</div>CORTEX → JSON</div>
  <div class="node node-azul"><div class="node-titulo">3 · mundo</div>mapa + sitio</div>
  <div class="node node-verde"><div class="node-titulo">4 · acción</div>A* + Nav2</div>
</div>

<div class="carta mt-4">
<div class="carta-titulo">La diferencia</div>
El robot <strong>no entiende lenguaje</strong> y <strong>no conoce el mapa</strong>. CORTEX produce una pose; ARV la ejecuta. Los nombres de las habitaciones son configuración, no entrenamiento: cambiar de casa no cambia una línea de código.
</div>

<div class="carta carta-verde mt-2">
<div class="carta-titulo">Lo que se puede ver</div>
Explorar sin mapa, definir los nombres en el sitio, navegar por voz, esquivar un armario en tiempo real y volver a la misma meta.
</div>

</div>

<div>

<div class="figura p-2">
<img src="/casa1_plan.png" class="w-full max-h-[250px] object-contain" />
<div class="figcap mt-1">Casa 1: 9.7 × 9.6 m, 6 habitaciones. El plano es el mismo que usa AMCL/Nav2.</div>
</div>

<div class="grid grid-cols-3 gap-2 mt-2 text-center">
<div class="carta py-1.5"><div class="cifra text-base azul">3</div><div class="figcap">casas MSD</div></div>
<div class="carta py-1.5"><div class="cifra text-base azul">20</div><div class="figcap">habitaciones</div></div>
<div class="carta py-1.5"><div class="cifra text-base azul">0</div><div class="figcap">llamadas a la nube</div></div>
</div>

</div>

</div>

---

<div class="kicker">Arquitectura</div>

# Una frase entra, un movimiento sale

<div class="grid grid-cols-[1fr_auto_1fr_auto_1fr_auto_1fr] gap-1 items-center mt-4">

<div class="node node-rojo py-3">
<div class="node-titulo">texto</div>
<span class="mono text-[0.72rem]">«ve a la cocina»</span>
</div>
<div class="flecha">→</div>

<div class="node node-rojo py-3">
<div class="node-titulo">CORTEX</div>
CNN congelada<br><span class="figcap">330k · local</span>
</div>
<div class="flecha">→</div>

<div class="node node-azul py-3">
<div class="node-titulo">contrato</div>
<span class="mono text-[0.66rem]">skill · place · mods</span><br><span class="figcap">JSON v1.1.0</span>
</div>
<div class="flecha">→</div>

<div class="node node-verde py-3">
<div class="node-titulo">ARV</div>
sitio + A* + Nav2<br><span class="figcap">ROS 2</span>
</div>

</div>

<div class="grid grid-cols-[1.1fr_0.9fr] gap-5 mt-4 items-start">

<div class="text-[0.78rem] leading-snug">

<div class="carta mb-2">
<div class="carta-titulo">Por qué está separado</div>
CORTEX vive en su propio proceso con <span class="mono">torch</span>; ARV nunca importa el modelo. La única interfaz es el contrato. Así se puede reentrenar o sustituir CORTEX sin tocar la navegación.
</div>

<div class="carta carta-roja">
<div class="carta-titulo">La regla de oro</div>
<span class="mono">STOP</span> y las acciones imposibles (<span class="mono">abrí</span>, <span class="mono">agarrá</span>, <span class="mono">subí</span>) <strong>no pasan por la red</strong>: se resuelven antes, en microsegundos.
</div>

</div>

<div class="figura p-2">
<div class="mono text-[0.58rem] leading-relaxed">
<span class="azul">{"contract_version": "1.1.0",</span><br>
&nbsp;"status": "accepted",<br>
&nbsp;"commands": [{<br>
&nbsp;&nbsp;"skill": <span class="destacado">"GOTO"</span>,<br>
&nbsp;&nbsp;"place": <span class="destacado">"cocina"</span>,<br>
&nbsp;&nbsp;"mods": ["slow"]<br>
&nbsp;}]}
</div>
<div class="figcap mt-1">El robot nunca ve la palabra «cocina»: recibe una pose del sitio.</div>
</div>

</div>

---

<div class="kicker">CORTEX · el modelo</div>

# Una CNN pequeña, no un LLM

<div class="grid grid-cols-[0.95fr_1.05fr] gap-6 items-start">

<div class="text-[0.78rem] leading-snug">

CORTEX convierte la frase en **hasta 3 comandos** con 13 habilidades. No usa atención ni recurrencia: es una CNN de caracteres, pensada para caber y cuantizarse.

<table class="text-[0.7rem] mt-2">
<tbody>
<tr><td>Parámetros</td><td class="mono azul">330 431</td></tr>
<tr><td>Vocabulario</td><td class="mono azul">2 705</td></tr>
<tr><td>Entrada</td><td class="mono">3 cláusulas × 32 tokens</td></tr>
<tr><td>Canales</td><td class="mono">80 · 96 · 128</td></tr>
<tr><td>Embedding</td><td class="mono">40 · char 14/28</td></tr>
<tr><td>Ocultas</td><td class="mono">160</td></tr>
<tr><td>Dropout</td><td class="mono">0.3</td></tr>
</tbody>
</table>

<div class="carta carta-verde mt-2 text-[0.7rem]">
<div class="carta-titulo">La decisión</div>
No es un modelo generativo: es un <strong>parser supervisado</strong>. La salida es un contrato cerrado, validable y seguro; no texto libre.
</div>

</div>

<div>

<div class="figura p-3">
<div class="text-center mono text-[0.58rem] opacity-60 mb-2">FRASE → CARACTERES → CLÁUSULAS → CABEZAS</div>
<div class="grid grid-cols-5 gap-1 text-center text-[0.58rem]">
  <div class="node node-rojo py-2">texto<br><span class="figcap">«andá a la sala»</span></div>
  <div class="node py-2">char<br><span class="figcap">CNN 1D</span></div>
  <div class="node py-2">cláusulas<br><span class="figcap">pooling</span></div>
  <div class="node node-azul py-2">cabezas<br><span class="figcap">13 campos</span></div>
  <div class="node node-verde py-2">JSON<br><span class="figcap">contrato</span></div>
</div>

<div class="grid grid-cols-2 gap-2 mt-3 text-[0.64rem]">
<div class="carta py-1.5"><strong>Qué predice</strong><br>skill · place · distancia · ángulo · condición · repeticiones · mods</div>
<div class="carta py-1.5"><strong>Qué no hace</strong><br>no inventa coordenadas, no decide por el robot, no llama a la nube</div>
</div>
</div>

<div class="grid grid-cols-3 gap-2 mt-2 text-center">
<div class="carta py-1.5"><div class="cifra text-base azul">1.6 ms</div><div class="figcap">media host</div></div>
<div class="carta py-1.5"><div class="cifra text-base azul">5.2 ms</div><div class="figcap">p95 host</div></div>
<div class="carta py-1.5"><div class="cifra text-base azul">13–45 ms</div><div class="figcap">por TCP</div></div>
</div>

</div>

</div>

---

<div class="kicker">CORTEX · la decisión de diseño</div>

# ¿Por qué una red y no reglas?

<div class="grid grid-cols-2 gap-6 items-start">

<div class="text-[0.8rem] leading-snug">

<div class="carta carta-roja mb-2">
<div class="carta-titulo">El problema real</div>
La gente no habla en comandos. Dice <em>«andá a la sala y después volvé»</em>, <em>«acercate al baño»</em>, <em>«date cinco vueltas»</em>, o escribe <span class="mono">bano</span>, <span class="mono">bñao</span>, <span class="mono">salaa</span>. Un ASR agrega ruido, elisiones y sustituciones.
</div>

Con reglas, cada sinónimo, typo o forma de componer dos órdenes es una regla nueva. El espacio crece: 2 705 palabras, 13 habilidades, 3 cláusulas, modificadores, negaciones y condiciones.

<div class="carta mt-2">
<div class="carta-titulo">Lo que la red aporta</div>
Generaliza desde ejemplos: la misma intención con distintas palabras; la misma palabra con distinto ruido. Y lo hace con una latencia y un tamaño que caben en el borde.
</div>

<div class="carta carta-verde mt-2 text-[0.7rem]">
<div class="carta-titulo">Lo determinista no desaparece</div>
STOP, rechazos y fast path siguen siendo reglas. La red entiende; las reglas protegen.
</div>

</div>

<div>

<table class="text-[0.72rem]">
<thead><tr><th>Entrada</th><th>Salida esperada</th></tr></thead>
<tbody>
<tr><td class="mono">ve a la cocina</td><td>GOTO · cocina</td></tr>
<tr><td class="mono">andá a la sala y volvé</td><td>GOTO + RETURN_HOME</td></tr>
<tr><td class="mono">acercate al baño</td><td>APPROACH · bano_1</td></tr>
<tr><td class="mono">girá hasta mirar la cocina</td><td>TURN_UNTIL · heading</td></tr>
<tr><td class="mono">date cinco vueltas</td><td>SPIN · 5</td></tr>
<tr><td class="mono">abrí la puerta</td><td>rechazo seguro</td></tr>
</tbody>
</table>

<div class="carta carta-gris mt-3 text-[0.7rem]">
<div class="carta-titulo">La prueba de fuego</div>
561 frases humanas que el modelo nunca vio: <strong>534 correctas = 95.2 %</strong>. La estructura completa (no una cabeza suelta) es 89.9 % en frases limpias.
</div>

<div class="figcap mt-2">
La red no “adivina” el movimiento: produce un contrato que ARV valida contra el mapa y las afordancias.
</div>

</div>

</div>

---

<div class="kicker">CORTEX · resultados</div>

# Los números que sostienen la promesa

<div class="grid grid-cols-4 gap-3">
<div class="kpi"><div class="kpi-valor">0.899</div><div class="kpi-label">estructura · humano limpio</div></div>
<div class="kpi"><div class="kpi-valor">0.990</div><div class="kpi-label">status · humano limpio</div></div>
<div class="kpi"><div class="kpi-valor">1.000</div><div class="kpi-label">skill F1 · humano</div></div>
<div class="kpi"><div class="kpi-valor">95.2 %</div><div class="kpi-label">561 frases ciegas</div></div>
</div>

<div class="grid grid-cols-[1.15fr_0.85fr] gap-5 mt-4 items-start">

<div>

<table class="text-[0.71rem]">
<thead><tr><th>Split</th><th>Estructura</th><th>Status</th><th>Intent</th></tr></thead>
<tbody>
<tr><td>test sintético</td><td class="mono">0.824</td><td class="mono">0.897</td><td class="mono">0.983</td></tr>
<tr><td><strong>humano limpio</strong></td><td class="mono destacado">0.899</td><td class="mono">0.990</td><td class="mono">0.960</td></tr>
<tr><td>humano + typos</td><td class="mono">0.687</td><td class="mono">0.758</td><td class="mono">0.798</td></tr>
<tr><td>humano + ruido leve</td><td class="mono">0.849</td><td class="mono">0.950</td><td class="mono">0.939</td></tr>
<tr><td>humano + ruido fuerte</td><td class="mono">0.697</td><td class="mono">0.849</td><td class="mono">0.869</td></tr>
</tbody>
</table>

<div class="figcap mt-1">Exactitud de estructura completa; no de una cabeza aislada.</div>

<div class="carta carta-roja mt-3 text-[0.7rem]">
<div class="carta-titulo">Límite declarado</div>
Los typos fuertes bajan a 68.7 %. Por eso el sistema tiene fast path y validación: la red no se usa sola en el camino crítico.
</div>

</div>

<div>

<div class="carta py-2 mb-2">
<div class="carta-titulo">Entrenamiento</div>
Caracteres, 3 cláusulas, 20 épocas, AdamW, semilla fija. Pesos congelados en <span class="mono">cortex/runs/cortex-v4-lite</span>.
</div>

<div class="carta py-2 mb-2">
<div class="carta-titulo">Comparación justa</div>
Se eligió v4-lite entre v1, v2 y v4 por la mejor relación exactitud / tamaño. No es el modelo más grande: es el que cabe.
</div>

<div class="carta carta-verde py-2">
<div class="carta-titulo">Costo</div>
1.6 ms de media y 5.2 ms p95 en CPU; 13–45 ms por TCP. Sin GPU, sin nube, sin cuota.
</div>

</div>

</div>

---

<div class="kicker">CORTEX · el borde</div>

# 322.7 KiB: la IA cabe en un ESP32

<div class="grid grid-cols-[1.05fr_0.95fr] gap-6 items-start">

<div class="text-[0.8rem] leading-snug">

El modelo se entrenó en fp32, pero se exporta a **int8**. Los pesos solos pasan de **1 290.75 KiB a 322.69 KiB**: menos de un tercio.

<div class="mt-3">
<div class="flex items-center gap-2 text-[0.68rem] mb-1"><span class="mono w-[72px]">fp32</span><div class="h-3 rounded" style="width:100%; background:#1f3a5f; opacity:.75"></div><span class="mono">1.29 MiB</span></div>
<div class="flex items-center gap-2 text-[0.68rem]"><span class="mono w-[72px]">int8</span><div class="h-3 rounded" style="width:25%; background:#b4532a"></div><span class="mono">322.7 KiB</span></div>
</div>

<div class="carta mt-3 text-[0.72rem]">
<div class="carta-titulo">Lectura para hardware</div>
Un ESP32-S3 típico tiene 512 KiB de SRAM y varios MiB de PSRAM/flash. Los pesos int8 entran; el runtime y las activaciones piden menos de 1 MiB. El modelo no necesita internet.
</div>

<div class="carta carta-verde mt-2 text-[0.72rem]">
<div class="carta-titulo">Honestidad de ingeniería</div>
La latencia embebida todavía no se midió en placa. Lo que sí está medido: 1.6 ms en CPU host y 322.69 KiB de pesos. El siguiente hito es el benchmark en ESP32-S3.
</div>

</div>

<div>

<div class="figura p-4">
<div class="text-center">
<div class="mono text-[0.6rem] opacity-60">PRESUPUESTO DE MEMORIA · ESTIMACIÓN</div>
<div class="cifra text-[2.2rem] azul mt-1">322.7 KiB</div>
<div class="figcap">pesos int8 · 330 431 parámetros</div>
</div>

<div class="grid grid-cols-3 gap-2 mt-3 text-center text-[0.62rem]">
<div class="carta py-2"><div class="cifra text-base">2 705</div><div class="figcap">vocabulario</div></div>
<div class="carta py-2"><div class="cifra text-base">13</div><div class="figcap">habilidades</div></div>
<div class="carta py-2"><div class="cifra text-base">3</div><div class="figcap">cláusulas</div></div>
</div>
</div>

<div class="carta carta-roja mt-3 text-[0.72rem]">
<div class="carta-titulo">Por qué importa</div>
La inferencia puede vivir en el robot, no en un servidor. Eso elimina latencia de red, costo por consulta y el riesgo de mandar audio o datos de la casa a la nube.
</div>

</div>

</div>

---

<div class="kicker">Los mapas · 1 de 2</div>

# Tres casas reales, no cajas inventadas

<div class="grid grid-cols-[0.95fr_1.05fr] gap-6 items-start">

<div class="figura p-2">
<img src="/casa1_plan.png" class="w-full max-h-[330px] object-contain" />
<div class="figcap mt-1">Casa 1 · 9.7 × 9.6 m · 6 habitaciones. Los puntos rojos son los waypoints con nombre; el verde es el inicio.</div>
</div>

<div class="text-[0.76rem] leading-snug">

Los planos vienen de **Modified Swiss Dwellings (enriched)**, CC BY 4.0: geometría vectorial en metros de apartamentos reales. No son dibujos a mano.

<table class="text-[0.68rem] mt-2">
<thead><tr><th>Casa</th><th>Huella</th><th>Hab.</th></tr></thead>
<tbody>
<tr><td class="mono">040a1411</td><td>9.7 × 9.6 m</td><td>6</td></tr>
<tr><td class="mono">0869a4d4</td><td>9.9 × 12.1 m</td><td>6</td></tr>
<tr><td class="mono">3b8fe289</td><td>10.6 × 10.9 m</td><td>8</td></tr>
</tbody>
</table>

<div class="carta mt-2 text-[0.7rem]">
<div class="carta-titulo">Cómo se llaman las habitaciones</div>
<span class="mono">home</span> · <span class="mono">sala_comedor</span> · <span class="mono">cocina</span> · <span class="mono">pasillo_1</span> · <span class="mono">bano_1</span> · <span class="mono">habitación 1</span> · <span class="mono">habitación 2</span>
</div>

<div class="figcap mt-2">
Cada nombre vive en <span class="mono">sites/site_&lt;casa&gt;.yaml</span> con su pose <span class="mono">(x, y, yaw)</span>. Cambiar de casa es cambiar el YAML, no el código.
</div>

</div>

</div>

---

<div class="kicker">Los mapas · 2 de 2</div>

# Del plano vectorial al mundo Gazebo

<div class="grid grid-cols-[1.15fr_0.85fr] gap-5 items-start">

<div class="figura p-2">
<img src="/casa1_gazebo.png" class="w-full max-h-[300px] object-contain" />
<div class="figcap mt-1">Casa 1 en Gazebo Sim 10.5: muros, puertas, ventanas y mobiliario visual. El robot es un TurtleBot3 Burger.</div>
</div>

<div class="text-[0.74rem] leading-snug">

<div class="grid grid-cols-4 gap-1 text-center text-[0.55rem] mb-3">
<div class="node py-1.5">JSON<br><span class="figcap">plano</span></div>
<div class="node py-1.5">SDF<br><span class="figcap">mundo</span></div>
<div class="node py-1.5">PGM<br><span class="figcap">mapa</span></div>
<div class="node py-1.5">YAML<br><span class="figcap">sitio</span></div>
</div>

<div class="carta mb-2 text-[0.7rem]">
<div class="carta-titulo">Decisiones de simulación</div>
Muros de <span class="mono">0.12 m</span>; muebles <strong>visuales sin colisión</strong>; el LiDAR ignora la decoración con una máscara de visibilidad. Así el mapa de Nav2 coincide con la casa y el robot no inventa obstáculos en un armario decorativo.
</div>

<div class="carta carta-verde mb-2 text-[0.7rem]">
<div class="carta-titulo">Escala</div>
Resolución <span class="mono">0.05 m/celda</span>. La casa 1 ocupa <span class="mono">216 × 224</span> celdas: 10.8 × 11.2 m de mapa.
</div>

<div class="grid grid-cols-2 gap-2">
<div class="figura p-1"><img src="/casa2_gazebo.png" class="w-full" /><div class="figcap">Casa 2</div></div>
<div class="figura p-1"><img src="/casa3_gazebo.png" class="w-full" /><div class="figcap">Casa 3</div></div>
</div>

</div>

</div>

---

<div class="kicker">Exploración · sin mapa</div>

# El robot entra a una casa que no conoce

<div class="grid grid-cols-[1.12fr_0.88fr] gap-5 items-start">

<div>
<div class="video-card">
<img src="/video_mapeo.jpg" alt="Mapeo autónomo en RViz y Gazebo" />
<div class="video-meta">MAPEO AUTÓNOMO · 7:22 · RViz a la izquierda, Gazebo a la derecha · youtube.com/watch?v=9y8qmBGDqDk</div>
</div>

<div class="grid grid-cols-4 gap-2 mt-2 text-center">
<div class="carta py-1.5"><div class="cifra text-base azul">188.5 m</div><div class="figcap">recorridos</div></div>
<div class="carta py-1.5"><div class="cifra text-base azul">1 704</div><div class="figcap">muestras</div></div>
<div class="carta py-1.5"><div class="cifra text-base azul">68.4 %</div><div class="figcap">cobertura</div></div>
<div class="carta py-1.5"><div class="cifra text-base azul">8 min</div><div class="figcap">corrida</div></div>
</div>
</div>

<div class="text-[0.72rem] leading-snug">

La ley es de **fronteras**: celdas libres que tocan lo desconocido. No hay una ruta fija por habitaciones.

<div class="carta mt-2 text-[0.68rem]">
<div class="carta-titulo">Cómo elige la próxima meta</div>
<strong>1.</strong> Detecta y agrupa fronteras.<br>
<strong>2.</strong> Descarta ruido de SLAM.<br>
<strong>3.</strong> Elige la celda con <strong>más holgura</strong>: el centro del hueco de la puerta, no una esquina.<br>
<strong>4.</strong> Planifica A* sobre lo conocido, con holguras 5/2/1 celdas.<br>
<strong>5.</strong> Puntúa novedad, profundidad y proporción de espacio abierto.
</div>

<div class="carta carta-roja mt-2 text-[0.68rem]">
<div class="carta-titulo">Lo que se corrigió</div>
La primera versión apuntaba a la frontera más cercana; en una puerta eso es el marco. El robot se trababa. Ahora la meta es el <strong>centro del hueco</strong>; la distancia solo desempata.
</div>

<div class="carta carta-verde mt-2 text-[0.68rem]">
<div class="carta-titulo">Herramientas</div>
<span class="mono">slam_toolbox</span> asíncrono · 4 Hz · sin loop closing · mapa alineado a los ejes · <span class="mono">/map</span> + <span class="mono">/scan</span> + TF.
</div>

</div>

</div>

---

<div class="kicker">Navegación · mapa conocido</div>

# La ruta va por el centro, no pegada a la pared

<div class="grid grid-cols-[1.12fr_0.88fr] gap-5 items-start">

<div>
<div class="video-card">
<img src="/video_navegacion.jpg" alt="Navegación por voz en RViz y Gazebo" />
<div class="video-meta">NAVEGACIÓN POR COMANDOS DE VOZ · RViz con mapa, láser y ruta · youtube.com/watch?v=1ngp6zhQDaE</div>
</div>

<div class="grid grid-cols-3 gap-2 mt-2 text-center">
<div class="carta py-1.5"><div class="cifra text-base azul">0.05 m</div><div class="figcap">celda A*</div></div>
<div class="carta py-1.5"><div class="cifra text-base azul">0.35 m</div><div class="figcap">holgura mínima</div></div>
<div class="carta py-1.5"><div class="cifra text-base azul">0.32 m</div><div class="figcap">lookahead</div></div>
</div>
</div>

<div class="text-[0.72rem] leading-snug">

<div class="carta mb-2 text-[0.68rem]">
<div class="carta-titulo">Planificador</div>
A* sobre la grilla de ocupación con costo suave de <strong>eje medial</strong>: prefiere el centro del pasillo (20 celdas ≈ 1.0 m), no el borde. Holgura dura de 8 celdas y mínimo continuo de 0.35 m.
</div>

<div class="carta mb-2 text-[0.68rem]">
<div class="carta-titulo">Seguidor</div>
Pure pursuit con <em>carrot</em> de 0.32 m, ganancia de rumbo 1.1, giro máximo 0.7 rad/s y parada de seguridad a 0.24 m del LiDAR. Si el frente se bloquea, intenta rodear antes de detenerse.
</div>

<div class="carta carta-verde mb-2 text-[0.68rem]">
<div class="carta-titulo">Herramientas</div>
<span class="mono">Nav2</span> + <span class="mono">AMCL</span> para localizar; <span class="mono">/arv/route</span> publica la ruta A* que se ve en RViz. Nav2 queda como respaldo.
</div>

<div class="carta carta-roja text-[0.68rem]">
<div class="carta-titulo">Resultado</div>
GOTO al baño: 4.62 m; a la sala: 6.14 m; vuelta a casa: 2.55 m. La línea roja se ve centrada en pasillos y puertas.
</div>

</div>

</div>

---

<div class="kicker">Navegación · imprevisto</div>

# Un armario aparece y la ruta cambia en vivo

<div class="grid grid-cols-[0.95fr_1.05fr] gap-6 items-start">

<div class="figura p-1">
<img src="/armario.jpg" class="w-full max-h-[330px] object-cover object-center" />
<div class="figcap mt-1">Gazebo: armario cuadrado de 0.6 × 0.6 × 1.8 m, visible y con colisión. El LiDAR lo detecta; no está en el mapa.</div>
</div>

<div class="text-[0.76rem] leading-snug">

El robot no necesita un mapa nuevo. El obstáculo entra por el LiDAR y se convierte en un disco transitorio en la memoria de obstáculos del <span class="mono">task_manager</span>.

<div class="grid grid-cols-4 gap-2 text-center mt-3 text-[0.56rem]">
<div class="node py-1.5">LiDAR<br><span class="figcap">/scan</span></div>
<div class="node py-1.5">costmap<br><span class="figcap">Nav2</span></div>
<div class="node py-1.5">memoria<br><span class="figcap">TTL</span></div>
<div class="node py-1.5">A*<br><span class="figcap">replan</span></div>
</div>

<div class="carta mt-3 text-[0.7rem]">
<div class="carta-titulo">La orden</div>
<span class="mono">scripts/arv_obstacle.sh add -2.55 -2.70</span><br>
Coordenadas del mapa; el script suma el <span class="mono">start_world</span> de la casa. Para quitarlo: <span class="mono">remove NOMBRE</span> o <span class="mono">clear</span>.
</div>

<div class="carta carta-verde mt-2 text-[0.7rem]">
<div class="carta-titulo">Lo importante</div>
La meta no cambia. Cambia la ruta. El robot rodea el armario, llega al mismo sitio y olvida el obstáculo cuando deja de verlo.
</div>

<div class="figcap mt-2">
Implementación: <span class="mono">arv_obstacle.sh</span> + <span class="mono">dynamic_object_radius_m</span> + <span class="mono">ObstacleMemory</span> en <span class="mono">task_manager.py</span>.
</div>

</div>

</div>

---

<div class="kicker">Voz · el canal humano</div>

# Whisper: hablarle al robot sin mandar audio a la nube

<div class="grid grid-cols-[1.02fr_0.98fr] gap-6 items-start">

<div class="text-[0.78rem] leading-snug">

El demo de voz usa **Whisper (OpenAI)** para pasar audio a texto; el texto entra a CORTEX. Todo corre en la máquina.

<div class="grid grid-cols-5 gap-1 text-center text-[0.52rem] mt-3">
<div class="node node-rojo py-1.5">mic<br><span class="figcap">audio</span></div>
<div class="node py-1.5">Whisper<br><span class="figcap">STT local</span></div>
<div class="node py-1.5">texto<br><span class="figcap">español</span></div>
<div class="node py-1.5">CORTEX<br><span class="figcap">JSON</span></div>
<div class="node node-verde py-1.5">ARV<br><span class="figcap">acci</span></div>
</div>

<div class="carta mt-3 text-[0.7rem]">
<div class="carta-titulo">Por qué Whisper</div>
<strong>1.</strong> Multilingüe y fuerte en español, con acentos y ruido.<br>
<strong>2.</strong> Puntúa y separa frases: el texto llega listo para el parser.<br>
<strong>3.</strong> Se ejecuta local y se cuantiza a int8: no hay API, no hay cuota, no hay audio fuera de la casa.
</div>

<div class="carta carta-roja mt-2 text-[0.7rem]">
<div class="carta-titulo">Por qué no Vosk o la nube</div>
Vosk es más liviano pero menos robusto con ruido y acentos. La nube resuelve precisión a cambio de latencia, costo y privacidad. Whisper local es el punto medio.
</div>

<div class="carta carta-verde mt-2 text-[0.7rem]">
<div class="carta-titulo">Instalación</div>
<span class="mono">python3 -m venv ~/venvs/whisper</span><br>
<span class="mono">. ~/venvs/whisper/bin/activate</span><br>
<span class="mono">pip install faster-whisper sounddevice</span>
</div>

</div>

<div>

<table class="text-[0.68rem]">
<thead><tr><th>Modelo</th><th>Parámetros</th><th>Uso sugerido</th></tr></thead>
<tbody>
<tr><td class="mono">tiny</td><td>39 M</td><td>pruebas, placa muy limitada</td></tr>
<tr><td class="mono">base</td><td>74 M</td><td>Raspberry Pi 4</td></tr>
<tr><td class="mono">small</td><td>244 M</td><td>Raspberry Pi 5 / PC</td></tr>
<tr><td class="mono">medium</td><td>769 M</td><td>PC con GPU</td></tr>
</tbody>
</table>

<div class="carta mt-2 text-[0.7rem]">
<div class="carta-titulo">En el robot</div>
Se usa <span class="mono">faster-whisper</span> (CTranslate2) con <span class="mono">compute_type="int8"</span>. El modelo <span class="mono">small</span> entra en una Raspberry Pi 5; en una Pi 4 conviene <span class="mono">base</span>.
</div>

<div class="carta carta-gris mt-2 text-[0.68rem]">
<div class="carta-titulo">El detalle que importa</div>
Whisper no se usa para “entender” la orden: solo para transcribir. La comprensión sigue siendo de CORTEX. Esa separación permite cambiar el micrófono, el modelo o el idioma sin tocar la navegación.
</div>

<div class="figcap mt-2">
Video de navegación por voz: <span class="mono">youtube.com/watch?v=1ngp6zhQDaE</span>
</div>

</div>

</div>

---

<div class="kicker">El sistema en uso</div>

# Órdenes que el robot entiende (y las que rechaza)

<div class="grid grid-cols-[1.05fr_0.95fr] gap-5 items-start">

<div>

<table class="tabla-compacta">
<thead><tr><th>Orden en español</th><th>Skill</th><th>Resultado observado</th></tr></thead>
<tbody>
<tr><td>«ve a la sala»</td><td class="mono">GOTO</td><td>reached sala_comedor</td></tr>
<tr><td>«acercate al baño»</td><td class="mono">APPROACH</td><td>reached bano_1</td></tr>
<tr><td>«andá a la sala y después volvé»</td><td class="mono">GOTO + RETURN_HOME</td><td>2 pasos, vuelve a home</td></tr>
<tr><td>«girá noventa grados»</td><td class="mono">ROTATE</td><td>rotated 89.7°</td></tr>
<tr><td>«avanzá medio metro»</td><td class="mono">MOVE_DISTANCE</td><td>moved 0.50 m</td></tr>
<tr><td>«avanzá hasta que veas algo»</td><td class="mono">MOVE_UNTIL</td><td>obstacle at 0.29 m</td></tr>
<tr><td>«date cinco vueltas»</td><td class="mono">SPIN</td><td>1800°</td></tr>
<tr><td>«patrullá la sala y la cocina»</td><td class="mono">PATROL</td><td>4 waypoints</td></tr>
<tr><td>«pará»</td><td class="mono">STOP</td><td>cero en 0.26 ms</td></tr>
<tr><td>«abrí la puerta»</td><td class="mono">—</td><td>rechazo seguro</td></tr>
</tbody>
</table>

<div class="figcap mt-1">13 habilidades del contrato + <span class="mono">SPIN</span> de ARV. STOP no pasa por la red.</div>

</div>

<div>

<div class="grid grid-cols-2 gap-2">
<div class="video-card">
<img src="/video_mapeo.jpg" />
<div class="video-meta">01 · MAPEO<br>7:22<br>watch?v=9y8qmBGDqDk</div>
</div>
<div class="video-card">
<img src="/video_navegacion.jpg" />
<div class="video-meta">02 · VOZ<br>español<br>watch?v=1ngp6zhQDaE</div>
</div>
</div>

<div class="carta carta-verde mt-2 py-1.5 text-[0.66rem]">
<div class="carta-titulo">Repositorio</div>
<span class="mono">github.com/juan-villota-b/ARV</span><br>
README, mapas, evidencia, pruebas y esta presentación.
</div>

</div>

</div>

---

<div class="kicker">Cierre</div>

# Lo que sigue: de la simulación al asistente

<div class="grid grid-cols-2 gap-x-6 gap-y-3 text-[0.78rem] leading-snug mt-1">

<div class="flex gap-3">
<div class="cifra text-xl destacado">01</div>
<div><strong>Hardware real.</strong><br>
Raspberry Pi 5 + ROS 2 + TurtleBot3 físico; CORTEX int8 en el borde y benchmark en ESP32-S3.</div>
</div>

<div class="flex gap-3">
<div class="cifra text-xl destacado">02</div>
<div><strong>Voz natural.</strong><br>
Whisper <span class="mono">small</span> local, wake word, diálogo multi-turno y confirmación antes de actuar.</div>
</div>

<div class="flex gap-3">
<div class="cifra text-xl destacado">03</div>
<div><strong>Más allá del GOTO.</strong><br>
Navegación dinámica con personas, puertas, ascensores y carga; Nav2 en el robot real.</div>
</div>

<div class="flex gap-3">
<div class="cifra text-xl destacado">04</div>
<div><strong>Asistente doméstico.</strong><br>
Memoria de la casa, rutinas, “andá a la cocina y avisame si hay algo raro”; siempre local.</div>
</div>

</div>

<div class="grid grid-cols-3 gap-3 max-w-[760px] mx-auto mt-5 text-center">
<div class="carta py-2"><div class="cifra text-lg azul">306</div><div class="figcap">tests OK</div></div>
<div class="carta py-2"><div class="cifra text-lg azul">3</div><div class="figcap">casas reales</div></div>
<div class="carta py-2"><div class="cifra text-lg azul">0</div><div class="figcap">nube</div></div>
</div>

<div class="mt-4 p-3" style="border-left: 3px solid #b4532a; background: rgba(180,83,42,0.05)">
<div class="carta-titulo">La idea para llevarse</div>
<div class="text-[0.8rem] leading-snug">
La inteligencia no está en la nube: está en un modelo de <strong>322.7 KiB</strong>, un mapa de <strong>0.05 m</strong> y una ruta que pasa por el centro de la puerta. <strong>CORTEX entiende, ARV actúa.</strong>
</div>
</div>

<div class="mt-4 flex items-end justify-between text-[0.68rem] opacity-70">
<div>
<span class="mono azul">github.com/juan-villota-b/ARV</span><br>
<span class="mono">youtube.com/watch?v=9y8qmBGDqDk</span> · <span class="mono">youtube.com/watch?v=1ngp6zhQDaE</span>
</div>
<div class="text-right">
Robótica · UNAL Manizales · 2026-2<br>
Juan David Villota
</div>
</div>
