# CORTEX — modelo de lenguaje del robot ARV

**CORTEX entiende, ARV actúa.** Este repositorio contiene solo el modelo que
convierte una orden en español en el JSON del contrato. El robot, el mapa, Nav2 y
las habilidades viven en ARV.

Este es el **checkpoint congelado `runs/cortex-v4-lite`**: una CNN pequeña,
cuantizable y sin dependencias de nube, elegida entre v1, v2, v4 y v4-lite por
tamaño y exactitud. No es un LLM y no usa atención ni recurrencia.

| Dato | Valor |
|---|---:|
| Parámetros | 330 431 |
| Pesos fp32 | 1 290,75 KiB |
| Pesos int8 (solo pesos) | 322,69 KiB |
| Vocabulario | 2 705 palabras |
| Latencia en host, batch 1 | 0,8–1,6 ms media según carga |
| Entrada | hasta 3 cláusulas de 32 tokens |
| Salida | contrato `1.1.0`, hasta 3 comandos |
| Habilidades | 13 |
| Licencia | sin licencia declarada |

---

## Probarlo en 30 segundos

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install --index-url https://download.pytorch.org/whl/cpu torch==2.14.1
pip install numpy==2.5.4

python cortex_model.py "ve a la cocina despacio"
```

```json
{
  "contract_version": "1.1.0",
  "status": "accepted",
  "noul": 1.0,
  "n_cmds": 1,
  "relation": null,
  "commands": [
    {
      "skill": "GOTO",
      "place": "cocina",
      "places": [],
      "distance_m": null,
      "angle_deg": null,
      "direction": null,
      "standoff_m": null,
      "magnitude": null,
      "condition": "none",
      "target": null,
      "heading": null,
      "repetitions": null,
      "mods": ["slow"],
      "conf": 1.0
    }
  ],
  "model": {"version": "1.0.0", "target": "python"}
}
```

La consola interactiva acepta `/prev <frase>` para resolver elipsis, `/noise
light|moderate|harsh` para simular ruido de ASR y `/metrics` para ver la corrida:

```bash
python -m src.model.repl
```

---

## Usarlo cuando llegue el mapa

El modelo **no conoce coordenadas ni poses**. Emite un nombre de lugar; ARV lo
resuelve contra `site.yaml`. Esa es toda la integración:

```python
from cortex_model import Cortex

cortex = Cortex(site_path="configs/site.json")   # el sitio del mapa
result = cortex.parse("ve a la cocina y después vuelve")

if result["status"] != "accepted":
    ...  # revisar, preguntar o descartar; no ejecutar a ciegas

for command in result["commands"]:
    pose = arv_site[command["place"]]            # responsabilidad de ARV
    arv.execute(command, pose)
```

`configs/site.json` declara los lugares del mapa y sus alias. Se edita sin
reentrenar:

```json
{
  "places": [
    {"id": "cocina", "aliases": ["cocina", "la cocina", "kitchen"]},
    {"id": "bano",   "aliases": ["bano", "el baño", "el baño de arriba"]},
    {"id": "sala",   "aliases": ["sala", "la sala", "living"]}
  ]
}
```

El `id` es exactamente lo que sale en `commands[].place`; ARV lo mapea a la pose
del `site.yaml`. El modelo nunca ve la pose. Si el nombre no está declarado, la
salida queda en `review` con el candidato extraído, nunca se inventa un destino.

Los diez lugares que el modelo aprendió de fábrica son: `cocina`, `bano`,
`sala`, `dormitorio`, `pasillo`, `oficina`, `deposito`, `entrada`, `patio` y
`comedor`. Los alias permiten renombrarlos en el mapa. Un nombre nuevo que no
sea ninguno de esos (por ejemplo una estación de carga) puede quedar en
`review`: el decode es conservador a propósito. `RETURN_HOME` no lleva lugar.

### Estados del contrato

| `status` | Qué significa | Qué hace ARV |
|---|---|---|
| `accepted` | orden completa y dentro del sitio | validar afordancias y ejecutar |
| `review` | falta un dato, el lugar no está declarado o hay ambigüedad | preguntar, no moverse |
| `rejected` | es una acción de robot que el catálogo no tiene | rechazar con motivo |
| `out_of_scope` | no es una orden de robot | ignorar |

`conf` es una probabilidad calibrada sobre el corpus sintético; en frases humanas
el modelo es sobreconfiado (ECE ≈ 0,10). **No uses `conf` como única puerta de
seguridad**: el `status` y la validación de ARV mandan.

---

## Qué hay en el repositorio

| Artefacto | Dónde |
|---|---|
| Contrato de entrada y salida | `contract/contract.json` |
| API pública y CLI | `cortex_model.py` |
| Pesos, vocabulario y umbrales congelados | `runs/cortex-v4-lite/` |
| Métricas completas de la corrida | `runs/cortex-v4-lite/REPORT.md`, `metrics.json` |
| Dataset exacto usado por la corrida | `data/generated/dataset-v4-lite.jsonl.gz` |
| Test humano (99 frases, retenido) | `data/human/test.jsonl` |
| Léxico y habilidades | `data/spec/` |
| Sitio de ejemplo | `configs/site.json` |
| Código del modelo | `src/model/` |
| Generador del corpus | `src/corpus/` |
| Tests | `tests/` |

### Por qué se dejó fuera

Se excluyeron las diapositivas, los informes, las corridas v1/v2/v4, los
datasets de 190 MB, el paquete de Kaggle y las figuras. Nada de eso hace falta
para inferir, entrenar o evaluar este checkpoint.

---

## Resultados del sistema actual

Exactitud de **estructura completa**: toda la salida tiene que coincidir, no una
cabeza suelta. Pesos de `runs/cortex-v4-lite`, semilla 2026, con el decode y el
preprocesamiento actuales.

| Split | Estructura | Estado | Intent | n_cmds |
|---|---:|---:|---:|---:|
| dev | 0,8129 | 0,9017 | 0,9831 | 0,9146 |
| test sintético | 0,8241 | 0,8970 | 0,9827 | 0,9320 |
| humano limpio | 0,8990 | 0,9899 | 0,9596 | 0,9596 |
| humano con typos de lugar | 0,6869 | 0,7576 | 0,7980 | 0,7980 |
| humano con ruido leve | 0,8485 | 0,9495 | 0,9394 | 0,9293 |
| humano con ruido moderado | 0,7576 | 0,8990 | 0,9192 | 0,8990 |
| humano con ruido fuerte | 0,6970 | 0,8485 | 0,8687 | 0,8081 |

El reporte original de la corrida, antes de los arreglos de decode de la fase 0,
mostraba 0,8635 en test sintético y 0,8687 en humano limpio. El sistema que se
entrega prioriza las frases humanas: 0,8241 en test sintético y 0,8990 en humano
limpio, a cambio de que las reglas de decode resten puntos en el corpus
sintético. La decisión está documentada en la auditoría v5 del proyecto
original.

El test humano se escribió una vez y se congeló antes de la corrida final. El
dataset sintético tiene 123 060 filas (115 393 train / 3 784 dev / 3 883 test),
0 fuga de estructura de comando entre particiones (las 4 estructuras vacías de
rechazo cruzan por diseño) y 2 705 palabras de vocabulario.

### Evidencia de robustez

Además del test retenido, el checkpoint se sometió a **561 frases ciegas**
escritas por cinco agentes independientes (formal, coloquial, con faltas de
ortografía, condicionales largas y adversarial). Después de los arreglos de
decode y preprocesamiento de la fase 0:

| Medición | Resultado |
|---|---:|
| Frases correctas | 534 / 561 = **0,952** |
| Fallos anteriores resueltos | 202 / 207 |
| Regresiones | 22 |
| Fallos nuevos | 27 |

La auditoría completa vive en el proyecto CORTEX original; este repositorio
conserva el checkpoint y las métricas oficiales, no el historial de las cinco
agentes.

### Límites declarados

- Las órdenes de tres comandos son la clase más débil.
- La calibración se ajustó en dev sintético; el ECE humano es mayor.
- La cuantización int8 y la latencia en placa todavía no se midieron. `322,69 KiB`
  es una cota de pesos, no del runtime.
- Un lugar fuera del sitio se detecta por superficie; un nombre compuesto puede
  recortarse.
- `conf` no es una garantía de verdad: es una probabilidad del corpus.

---

## Reproducir

### Dataset

El dataset exacto está comprimido porque el JSONL pesa 106 MB (GitHub rechaza
archivos de más de 100 MB). Se descomprime con:

```bash
make data
sha256sum data/generated/dataset-v4-lite.jsonl
# 28d611a4701892fe91c480f962a0d97383b4835fef7fc1cfbec48bdac4ee2986
```

El `sha256` es el mismo que quedó registrado en
`runs/cortex-v4-lite/train_report.json`. No se versiona el JSONL sin comprimir
porque se regenera con `make data`.

### Tests

```bash
make test
# 179 tests, OK
```

### Inferencia

```bash
python cortex_model.py "anda a la cocina y después vuelve rápido"
python -m src.model.repl --text "gira 90 grados a la izquierda"
python -m src.model.sanity
```

### Evaluación

```bash
make eval
```

Escribe `runs/cortex-v4-lite-eval/metrics.json` y `REPORT.md` a partir del
dataset congelado y del test humano, sin tocar el checkpoint oficial. Tarda
unos minutos en CPU.

### Entrenamiento

```bash
make train          # escribe en runs/cortex-v4-lite-repro, no toca el congelado
```

La corrida oficial usó una GPU de Kaggle (20 épocas; la mejor fue la 14).
En CPU tarda horas. El dataset, la semilla y la configuración están fijados; la
reproducción bit a bit no está garantizada por la no determinación de PyTorch y
porque el decode evolucionó después de la corrida. El artefacto oficial es el
que está en `runs/cortex-v4-lite`.

### Corpus desde cero (opcional)

```bash
make corpus
```

Genera un corpus nuevo con `configs/corpus-lite.toml`. El código actual del
generador incluye familias que se agregaron después de la corrida oficial, así
que **no reproduce byte a byte** el dataset congelado. Para reproducir la
corrida, usá el `.jsonl.gz` versionado.

---

## Estructura del modelo

```
texto crudo
   │
   ├─ preprocess.py     normaliza voseo, muletillas, typos y ruido de ASR
   ├─ splitter          hasta 3 cláusulas; cada una conserva su conector
   │
   ├─ embeddings        palabra + caracteres (robusto a palabras fuera del vocabulario)
   ├─ 3 × Conv1d + ReLU + BatchNorm + pooling (media ‖ máximo)
   ├─ cabezas por comando: skill, place, place2, place3, condition,
   │   magnitude, distance, angle, direction, standoff, target, heading,
   │   repetitions, mods
   └─ cabezas globales: n_cmds, relation, intent
   │
   └─ decode.py         logits → valores, máscaras del catálogo, confianza
```

Sin atención, sin recurrencia, formas estáticas y batch 1: diseñado para
cuantizar a int8 y correr en un ESP32-S3. La convolución 1D se exporta como 2D
con altura 1 porque ESP-DL no tiene Conv1D nativo.

---

## Referencias

- Contrato completo: [`contract/contract.json`](contract/contract.json)
- Métricas: [`runs/cortex-v4-lite/REPORT.md`](runs/cortex-v4-lite/REPORT.md)
- Corpus: [`src/corpus/build.py`](src/corpus/build.py)
- Plan del robot: repositorio ARV (no incluido en este repo)
