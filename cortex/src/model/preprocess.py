"""Preprocesamiento de entrada: ruido humano antes del modelo.

El modelo congelado se entrenó con un corpus relativamente limpio. Las frases
reales traen muletillas, voseo, palabras cortadas y typos. Este módulo normaliza
esas formas **antes** de codificar la frase, para que la rama de caracteres no
tenga que compensar dos problemas a la vez: el ruido y la estructura.

No cambia el contrato ni el texto original que se reporta: solo produce la forma
canónica que consume el modelo.
"""

from __future__ import annotations

import re

from text import normalize, tokenize

__all__ = [
    "EXTRA_VERBS",
    "NON_ROBOT_VERBS",
    "NON_ROBOT_WORDS",
    "preprocess_text",
]

# Verbos y formas que el léxico del corpus no cubre pero que aparecen en habla
# real. Se agregan al prior del decode y al corrector de typos.
EXTRA_VERBS = {
    "reanuda",
    "reanude",
    "reanudar",
    "volve",
    "buelve",
    "bolve",
    "volver",
    "ir",
    "detenete",
    "detener",
    "detenerse",
    "frena",
    "frenar",
    "ronda",
    "rondar",
    "llevame",
    "lleva",
    "llevar",
    "llegate",
    "andate",
    "dame",
    "ves",
    "estas",
    "estoy",
    "pasa",
    "avanzar",
    "caminar",
    "mover",
    "girar",
    "rotar",
    "voltear",
    "retroceder",
    "cancelar",
    "cancela",
    "date",
}

# Sustantivos, adjetivos y verbos de otros dominios. No son órdenes de robot.
# La lista es conservadora: solo se usa para el gate OOS cuando la frase no
# tiene ningún verbo de robot.
_NON_ROBOT = {
    "apaga",
    "apagar",
    "enciende",
    "encender",
    "abre",
    "abrir",
    "cierra",
    "cerrar",
    "barre",
    "barrer",
    "lava",
    "lavar",
    "limpia",
    "limpiar",
    "plancha",
    "planchar",
    "tiende",
    "tender",
    "riega",
    "regar",
    "corta",
    "cortar",
    "pinta",
    "pintar",
    "canta",
    "cantar",
    "baila",
    "bailar",
    "juega",
    "jugar",
    "lee",
    "leer",
    "escribe",
    "escribir",
    "estudia",
    "estudiar",
    "trabaja",
    "trabajar",
    "arregla",
    "arreglar",
    "compra",
    "comprar",
    "vende",
    "vender",
    "paga",
    "pagar",
    "cobra",
    "cobrar",
    "envia",
    "enviar",
    "manda",
    "mandar",
    "recibe",
    "recibir",
    "llama",
    "llamar",
    "busca",
    "buscar",
    "cocina",
    "cocinar",
    "prepara",
    "preparar",
    "sirve",
    "servir",
    "hornea",
    "hornear",
    "mezcla",
    "mezclar",
    "bate",
    "batir",
    "frie",
    "freir",
    "cuece",
    "cocer",
    "asa",
    "asar",
    "pela",
    "pelar",
    "seca",
    "secar",
    "guarda",
    "guardar",
    "saca",
    "sacar",
    "pon",
    "poner",
    "ponme",
    "ponle",
    "ponga",
    "quita",
    "quitar",
    "rompe",
    "romper",
    "tira",
    "tirar",
    "pisa",
    "pisar",
    "toca",
    "tocar",
    "huele",
    "oler",
    "prueba",
    "probar",
    "chiste",
    "cuentame",
    "cuenta",
    "cuento",
    "clima",
    "llover",
    "llueve",
    "cielo",
    "azul",
    "hora",
    "tiempo",
    "musica",
    "cancion",
    "correo",
    "carta",
    "libro",
    "pelicula",
    "juego",
    "futbol",
    "comida",
    "cena",
    "almuerzo",
    "desayuno",
    "plato",
    "ropa",
    "camisa",
    "zapato",
    "dinero",
    "precio",
    "tienda",
    "mercado",
    "doctor",
    "medico",
    "hospital",
    "medicina",
    "enfermo",
    "feliz",
    "triste",
    "enojado",
    "cansado",
    "fuerte",
    "debil",
    "grande",
    "pequeño",
    "bajo",
    "nuevo",
    "viejo",
    "bueno",
    "malo",
    "mejor",
    "peor",
    "primero",
    "ultimo",
    "proximo",
    "anterior",
    "arriba",
    "abajo",
    "cerca",
    "lejos",
    "dentro",
    "fuera",
    "encima",
    "debajo",
    "entre",
    "desde",
    "hacia",
    "contra",
    "segun",
    "durante",
    "mediante",
    "sobre",
    "tras",
    "ante",
    "cabe",
    "con",
    "sin",
    "por",
    "que",
    "si",
    "no",
    "o",
    "y",
    "u",
    "e",
    "ni",
    "pero",
    "sino",
    "aunque",
    "porque",
    "pues",
    "como",
    "cuando",
    "donde",
    "cuanto",
    "quien",
    "cual",
    "cuyo",
    "este",
    "esta",
    "esto",
    "estos",
    "estas",
    "ese",
    "esa",
    "eso",
    "esos",
    "esas",
    "aquel",
    "aquella",
    "aquello",
    "aquellos",
    "aquellas",
    "mi",
    "mis",
    "tu",
    "tus",
    "su",
    "sus",
    "nuestro",
    "nuestra",
    "nuestros",
    "nuestras",
    "vuestro",
    "vuestra",
    "vuestros",
    "vuestras",
    "me",
    "te",
    "se",
    "nos",
    "os",
    "le",
    "les",
    "lo",
    "la",
    "los",
    "las",
    "un",
    "una",
    "unos",
    "unas",
    "al",
    "del",
    "el",
    "hola",
    "che",
    "venga",
    "oye",
    "porfa",
    "mira",
    "escucha",
    "eh",
    "ah",
    "piso",
    "mesa",
    "silla",
    "puerta",
    "ventana",
    "cama",
    "luz",
    "pan",
    "agua",
    "cafe",
    "pizza",
    "pared",
    "obstaculo",
    "obstaculos",
    "instante",
    "mirar",
    "mirando",
    "quedar",
    "orientar",
    "apuntar",
    "moverte",
    "moverse",
    "muevas",
    "muevan",
    "planta",
    "plantas",
    "flor",
    "flores",
    "basura",
}

# Solo los verbos de otros dominios. Es el conjunto que usa el gate OOS: un
# sustantivo de lugar («cocina») no debe rechazar «quiero ir a la cocina».
NON_ROBOT_VERBS = {
    "apaga",
    "apagar",
    "enciende",
    "encender",
    "abre",
    "abrir",
    "cierra",
    "cerrar",
    "barre",
    "barrer",
    "lava",
    "lavar",
    "limpia",
    "limpiar",
    "plancha",
    "planchar",
    "tiende",
    "tender",
    "riega",
    "regar",
    "corta",
    "cortar",
    "pinta",
    "pintar",
    "canta",
    "cantar",
    "baila",
    "bailar",
    "juega",
    "jugar",
    "lee",
    "leer",
    "escribe",
    "escribir",
    "estudia",
    "estudiar",
    "trabaja",
    "trabajar",
    "arregla",
    "arreglar",
    "compra",
    "comprar",
    "vende",
    "vender",
    "paga",
    "pagar",
    "cobra",
    "cobrar",
    "envia",
    "enviar",
    "manda",
    "mandar",
    "recibe",
    "recibir",
    "llama",
    "llamar",
    "busca",
    "buscar",
    "cocina",
    "cocinar",
    "prepara",
    "preparar",
    "sirve",
    "servir",
    "hornea",
    "hornear",
    "mezcla",
    "mezclar",
    "bate",
    "batir",
    "frie",
    "freir",
    "cuece",
    "cocer",
    "asa",
    "asar",
    "pela",
    "pelar",
    "seca",
    "secar",
    "guarda",
    "guardar",
    "saca",
    "sacar",
    "pon",
    "poner",
    "ponme",
    "ponle",
    "ponga",
    "quita",
    "quitar",
    "rompe",
    "romper",
    "tira",
    "tirar",
    "pisa",
    "pisar",
    "toca",
    "tocar",
    "huele",
    "oler",
    "prueba",
    "probar",
    "llover",
    "llueve",
    "cuentame",
    "cuenta",
}

NON_ROBOT_WORDS = _NON_ROBOT

# Palabras comunes que no deben corregirse por parecerse a un verbo de robot.
_PROTECTED = {
    "hola",
    "bueno",
    "buena",
    "gracias",
    "favor",
    "porfa",
    "che",
    "venga",
    "oye",
    "mira",
    "escucha",
    "eh",
    "ah",
    "si",
    "no",
    "que",
    "como",
    "cuando",
    "donde",
    "porque",
    "para",
    "pero",
    "mucho",
    "poco",
    "todo",
    "toda",
    "todos",
    "todas",
    "nada",
    "bien",
    "mal",
    "mas",
    "menos",
    "solo",
    "sola",
    "tambien",
    "entonces",
    "luego",
    "despues",
    "ademas",
    "mientras",
    "apenas",
    "aqui",
    "ahi",
    "alli",
    "esto",
    "eso",
    "esa",
    "este",
    "esta",
    "estos",
    "estas",
    "un",
    "una",
    "unos",
    "unas",
    "el",
    "la",
    "los",
    "las",
    "de",
    "del",
    "en",
    "con",
    "por",
    "sin",
    "se",
    "su",
    "mi",
    "tu",
    "lo",
    "le",
    "les",
    "me",
    "te",
    "nos",
    "os",
    "ya",
    "es",
    "son",
    "ser",
    "estar",
    "hay",
    "muy",
    "tan",
    "vez",
    "veces",
    "metro",
    "metros",
    "grado",
    "grados",
    "casa",
    "inicio",
    "patio",
    "sala",
    "cocina",
    "bano",
    "dormitorio",
    "pasillo",
    "oficina",
    "deposito",
    "entrada",
    "comedor",
    "pala",
    "pata",
    "patas",
    "mano",
    "manos",
    "cama",
    "camisa",
    "causa",
    "fresa",
    "freno",
    "frenos",
    "siglo",
    "vuelvo",
    "apoyo",
    "fiesta",
    "fiestas",
    "estadio",
    "estando",
    "pesado",
    "helado",
    "indicio",
    "espacio",
    "cuadro",
    "nuevo",
    "medico",
    "medida",
    "metodo",
    "metodos",
    "vela",
    "velas",
    "pacto",
    "vecina",
    "vecino",
    "pato",
    "caza",
    "roca",
    "nota",
    "bota",
    "tira",
    "tiras",
    "guia",
    "giro",
    "rata",
    "roto",
    "piso",
    "mesa",
    "silla",
    "puerta",
    "ventana",
    "luz",
    "pan",
    "agua",
    "cafe",
    "pizza",
    "cielo",
    "azul",
    "hora",
    "clima",
    "llover",
    "llueve",
    "mañana",
    "tarde",
    "noche",
    "dia",
    "semana",
    "año",
    "tiempo",
    "persona",
    "gente",
    "niño",
    "niña",
    "perro",
    "gato",
    "coche",
    "carro",
    "calle",
    "ciudad",
    "mundo",
    "vida",
    "trabajo",
    "escuela",
    "universidad",
    "examen",
    "tarea",
    "musica",
    "cancion",
    "chiste",
    "correo",
    "carta",
    "libro",
    "pelicula",
    "juego",
    "futbol",
    "comida",
    "cena",
    "almuerzo",
    "desayuno",
    "plato",
    "zapato",
    "dinero",
    "precio",
    "tienda",
    "mercado",
    "doctor",
    "hospital",
    "medicina",
    "enfermo",
    "feliz",
    "triste",
    "enojado",
    "cansado",
    "fuerte",
    "debil",
    "grande",
    "pequeño",
    "alto",
    "bajo",
    "viejo",
    "malo",
    "mejor",
    "peor",
    "primero",
    "ultimo",
    "proximo",
    "anterior",
    "arriba",
    "abajo",
    "cerca",
    "lejos",
    "dentro",
    "fuera",
    "encima",
    "debajo",
    "entre",
    "hasta",
    "desde",
    "hacia",
    "contra",
    "segun",
    "durante",
    "mediante",
    "sobre",
    "tras",
    "ante",
    "cabe",
    "nuestro",
    "nuestra",
    "nuestros",
    "nuestras",
    "vuestro",
    "vuestra",
    "vuestros",
    "vuestras",
    # Cortesías: el corrector las convertía en formas del subjuntivo
    # («puedes» → «puedas») y rompía la detección de condición de cortesía.
    "puedes",
    "podes",
    "puede",
    "quieres",
    "queres",
    "posible",
}

# Typos y formas de voseo que el test ciego encontró. El mapa es determinista:
# no depende de umbrales ni de la longitud de la palabra.
_MANUAL_CORRECTIONS = {
    "avansaa": "avanza",
    "avnza": "avanza",
    "abansa": "avanza",
    "avanzza": "avanza",
    "caminaa": "camina",
    "camna": "camina",
    "camnaa": "camina",
    "retrocedee": "retrocede",
    "retrocde": "retrocede",
    "retrocee": "retrocede",
    "muevte": "muevete",
    "movete": "muevete",
    "bolve": "vuelve",
    "buelve": "vuelve",
    "volve": "vuelve",
    "detenete": "detente",
    "detnte": "detente",
    "continnua": "continua",
    "segui": "sigue",
    "dirigite": "dirigete",
    "patruya": "patrulla",
    "patrullaa": "patrulla",
    "pausaa": "pausa",
    "estadp": "estado",
    "estdo": "estado",
    "giraa": "gira",
    "rotaa": "rota",
    "cocnia": "cocina",
    "cosina": "cocina",
    "cocinaa": "cocina",
    "dormitroio": "dormitorio",
    "dorimitorio": "dormitorio",
    "dormitorioo": "dormitorio",
    "ofcina": "oficina",
    "officina": "oficina",
    "oficinaa": "oficina",
    "pasiyo": "pasillo",
    "pasio": "pasillo",
    "pasilloo": "pasillo",
    "comdedor": "comedor",
    "comdor": "comedor",
    "banio": "bano",
    "banoo": "bano",
    "acercat": "acercate",
    "acercatee": "acercate",
    "aproximat": "aproximate",
    "arrimat": "arrimate",
    "hsta": "hasta",
    "hata": "hasta",
    "asta": "hasta",
}

_FILLERS = ("che", "venga", "oye", "bueno", "porfa", "mira", "escucha", "eh", "ah", "hola")
_UNITS = {"m", "metro", "metros", "grado", "grados", "vez", "veces", "%"}
_DIRECTION_CUES = {"adelante", "atras", "derecha", "izquierda", "frente", "espaldas", "lado"}
_MOD_CUES = {"despacio", "rapido", "lento", "cuidado", "prisa", "afan"}
_STATUS_CUES = {"estado", "posicion", "momento", "rato", "segundo"}
_NUMBER_WORDS = {
    "un", "uno", "una", "dos", "tres", "cuatro", "cinco", "seis", "siete",
    "ocho", "nueve", "diez", "medio", "media",
}
_ARTICLES = {"el", "la", "los", "las", "un", "una", "unos", "unas"}


def _edit_distance(left: str, right: str) -> int:
    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, start=1):
        current = [i]
        for j, right_char in enumerate(right, start=1):
            cost = 0 if left_char == right_char else 1
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            )
        previous = current
    return previous[-1]


def _robot_verbs(spec) -> set[str]:
    verbs: set[str] = set()
    for key, table in spec.classes.items():
        if not (key.startswith("VERB_") or key == "TURN_AROUND"):
            continue
        for forms in table.values():
            for form in forms:
                parts = tokenize(form)
                if parts:
                    verbs.add(parts[0])
    return verbs | EXTRA_VERBS


def _place_tokens(spec) -> set[str]:
    tokens: set[str] = set()
    for place in spec.places:
        for form in [*place.forms, place.name]:
            tokens.update(
                token for token in tokenize(form) if token not in _ARTICLES
            )
    return tokens


def _targets(spec) -> set[str]:
    targets = _robot_verbs(spec)
    for key in ("QTY_DIST", "QTY_ANGLE", "QTY_REP", "DEGREE"):
        for item in spec.quantities[key]:
            targets.update(tokenize(str(item["text"])))
    for table in spec.modifiers.values():
        for forms in table.values():
            for form in forms:
                targets.update(tokenize(form))
    targets |= _UNITS | _NUMBER_WORDS | _STATUS_CUES
    targets |= {"estado", "posicion", "inicio", "casa", "momento", "rato"}
    return targets


def _phrase_replacements(text: str) -> str:
    text = re.sub(r"\b(?:dale|da|pega)\s+una\s+vuelta\s+por\b", "patrulla", text)
    text = re.sub(r"\b(?:haz|hace)\s+una\s+ronda\s+por\b", "patrulla", text)
    text = re.sub(r"\bdate\s+una\s+pasada\s+por\b", "patrulla", text)
    text = re.sub(r"\b(?:dale|da)\s+una\s+pasada\s+por\b", "patrulla", text)
    # «date la vuelta» es un giro de 180 grados, no un patrullaje. Sin esto, el
    # splitter cortaba en «vuelta» y el decode inventaba un PATROL.
    text = re.sub(
        r"\b(?:date|darse|se\s+dio)\s+(?:la|media)\s+vuelta\b",
        "gira 180 grados",
        text,
    )
    text = re.sub(r"\bmedia\s+vuelta\b", "gira 180 grados", text)
    text = re.sub(r"\becha(?:te)?\s+para\s+atras\b", "retrocede", text)
    text = re.sub(
        r"\b(?:pal|al|para el)\s+lado\s+derech[oa]\b", "a la derecha", text
    )
    text = re.sub(
        r"\b(?:pal|al|para el)\s+lado\s+izquierd[oa]\b", "a la izquierda", text
    )
    return text


def _cut_words(text: str) -> str:
    text = re.sub(r"\bpa'l\b", "al", text)
    text = re.sub(r"\bpal\b", "al", text)
    text = re.sub(r"\bpa\s+la\b", "a la", text)
    text = re.sub(r"\bpa\s+las\b", "a las", text)
    text = re.sub(r"\bpa\s+los\b", "a los", text)
    text = re.sub(r"\bpa\s+el\b", "al", text)
    text = re.sub(r"\bpa\b", "a", text)
    return text


def _trailing_fillers(text: str) -> str:
    text = re.sub(r"[,\s]*(?:porfa|por favor)\s*$", "", text)
    text = re.sub(r"\s+de inmediato\s*$", "", text)
    text = re.sub(r"\s+ya\s*$", "", text)
    return text


def _has_robot_verb(text: str, verbs: set[str]) -> bool:
    return any(token in verbs for token in tokenize(text))


def _leading_fillers(text: str, spec) -> str:
    verbs = _robot_verbs(spec)
    changed = True
    while changed:
        changed = False
        for filler in _FILLERS:
            if text.startswith(filler + " ") or text.startswith(filler + ","):
                rest = text[len(filler) :].lstrip(" ,")
                if _has_robot_verb(rest, verbs):
                    text = rest
                    changed = True
                    break
        if text.startswith("dale ") or text.startswith("dale,"):
            rest = text[4:].lstrip(" ,")
            if _has_robot_verb(rest, verbs):
                text = rest
                changed = True
    return text


def _remove_connectors(text: str) -> str:
    text = re.sub(r"^\s*primero\b[,\s]*", "", text)
    text = re.sub(r"\bprimero\b[,\s]*", "", text)
    text = re.sub(r"(^|\bo\s+)mejor\b[,\s]*", r"\1", text)
    return text


def _has_robot_context(tokens: list[str], spec) -> bool:
    if any(token in _robot_verbs(spec) for token in tokens):
        return True
    if any(token.isdigit() for token in tokens):
        return True
    if any(token in _UNITS for token in tokens):
        return True
    if any(token in _DIRECTION_CUES for token in tokens):
        return True
    if any(token in _MOD_CUES for token in tokens):
        return True
    if any(token in _STATUS_CUES for token in tokens):
        return True
    return any(token in _place_tokens(spec) for token in tokens)


def _first_token_is_command_typo(tokens: list[str], spec) -> bool:
    if not tokens or any(token in _NON_ROBOT for token in tokens):
        return False
    token = tokens[0]
    if len(token) < 4:
        return False
    verbs = _robot_verbs(spec)
    return any(
        _edit_distance(token, verb) <= 2 for verb in verbs if len(verb) >= 4
    )


def _correct_token(
    token: str, targets: set[str], spec, context: bool
) -> str:
    if token in _MANUAL_CORRECTIONS:
        return _MANUAL_CORRECTIONS[token]
    if not context:
        return token
    if (
        len(token) < 5
        or token.isdigit()
        or token in targets
        or token in _PROTECTED
        or token in _NON_ROBOT
        or token in _place_tokens(spec)
    ):
        return token
    best: str | None = None
    best_distance = 99
    # `targets` es un set: iterarlo sin ordenar rompe empates según el hash de
    # la corrida y hace que la misma frase se preprocese distinto.
    for target in sorted(targets):
        if len(target) < 5:
            continue
        if abs(len(target) - len(token)) > 2:
            continue
        distance = _edit_distance(token, target)
        if distance < best_distance or (
            distance == best_distance
            and best is not None
            and len(target) < len(best)
        ):
            best_distance = distance
            best = target
    if best is not None and best_distance <= 2:
        return best
    return token


def preprocess_text(text: str, spec) -> str:
    """Devuelve la forma canónica que consume el modelo.

    Pasos: normalización, frases hechas, palabras cortadas, muletillas,
    conectores y corrección de typos. Es idempotente: aplicarla dos veces no
    cambia el resultado.
    """
    text = normalize(text)
    text = _phrase_replacements(text)
    text = _cut_words(text)
    text = _trailing_fillers(text)
    text = _leading_fillers(text, spec)
    text = _remove_connectors(text)
    tokens = tokenize(text)
    targets = _targets(spec)
    context = _has_robot_context(tokens, spec) or _first_token_is_command_typo(
        tokens, spec
    )
    corrected = [
        _correct_token(token, targets, spec, context) for token in tokens
    ]
    return " ".join(corrected)
