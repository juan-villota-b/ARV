"""Normalización y tokenización de texto del corpus y del modelo.

Este módulo es la única implementación activa del contrato en esta fase. Cuando
el modelo se exporte a firmware habrá una segunda implementación en C y las dos
tendrán que producir exactamente los mismos tokens; ese día se agrega la
verificación de paridad y este docstring se amplía. Mientras el proyecto esté en
Python, la referencia es esta.

Las reglas de plegado están escritas como rangos explícitos de puntos de código
en vez de usar NFD de unicodedata, porque el lado en C no tiene tablas Unicode.
Los rangos explícitos son más fáciles de replicar byte a byte. El español necesita
el bloque Latin-1 Supplement, que es exactamente lo que se cubre aquí.

Contrato
--------
1. Las letras ASCII se pasan a minúsculas.
2. Las vocales acentuadas de Latin-1 se pliegan a su letra base (a, e, i, o, u, y).
3. La ``n`` con tilde se CONSERVA como ``ñ`` (es una letra distinta).
4. Los dígitos ASCII y el signo ``%`` se conservan: ``%`` es parte del valor
   (``60 %``), no un separador, y el span de ``QUANTITY`` lo incluye.
5. Cualquier otro carácter se convierte en separador de tokens.
6. Los tokens son las secuencias máximas de caracteres que sobreviven.

La fase 1 agrega dos cosas al contrato, sin cambiar la normalización:

- ``tokenize_spans`` devuelve, por token, su intervalo ``(inicio, fin)`` en
  puntos de código del texto ORIGINAL. Es lo que permite proyectar los spans
  anotados sobre el texto original a posiciones de token (D11).
- ``encode`` construye la secuencia de índices con relleno a la IZQUIERDA y
  truncamiento por cola (D13). El último paso de una recurrencia queda así en
  un token real y la cabeza de intención no necesita máscara.
"""

from __future__ import annotations

from collections import Counter

from lemmas import resolve

# Puntos de código que se pliegan a una letra plana.
_FOLD_RANGES: tuple[tuple[int, int, str], ...] = (
    (0x00C0, 0x00C5, "a"),
    (0x00E0, 0x00E5, "a"),
    (0x00C7, 0x00C7, "c"),
    (0x00E7, 0x00E7, "c"),
    (0x00C8, 0x00CB, "e"),
    (0x00E8, 0x00EB, "e"),
    (0x00CC, 0x00CF, "i"),
    (0x00EC, 0x00EF, "i"),
    (0x00D2, 0x00D6, "o"),
    (0x00F2, 0x00F6, "o"),
    (0x00D9, 0x00DC, "u"),
    (0x00F9, 0x00FC, "u"),
    (0x00DD, 0x00DD, "y"),
    (0x00FD, 0x00FD, "y"),
    (0x00FF, 0x00FF, "y"),
)

# Puntos de código que sobreviven tal cual.
_KEEP_RANGES: tuple[tuple[int, int, str], ...] = (
    (0x00D1, 0x00D1, "ñ"),
    (0x00F1, 0x00F1, "ñ"),
)

UNK = "<unk>"
PAD = "<pad>"
# Separador de turno: el modelo recibe `prev + <turn> + texto`. Sin un token
# explícito, la elipsis ("y después al baño") no tiene dónde anclarse.
TURN = "<turn>"
UNK_INDEX = 0
PAD_INDEX = 1
TURN_INDEX = 2

# Dos turnos de conversación caben en 32 tokens: la elipsis ("y después al
# baño") necesita ver el turno anterior, y esa es la única razón por la que la
# secuencia no es de una sola frase. Se fija acá para que el corpus, el
# vocabulario y el modelo no discrepen.
SEQ_LEN = 32


def fold_char(ch: str) -> str | None:
    """Lleva un carácter a su forma normalizada.

    Devuelve la cadena de reemplazo, o ``None`` si el carácter separa tokens.
    """
    cp = ord(ch)
    for lo, hi, repl in _KEEP_RANGES:
        if lo <= cp <= hi:
            return repl
    if 0x41 <= cp <= 0x5A:  # A-Z
        return chr(cp + 32)
    if 0x61 <= cp <= 0x7A:  # a-z
        return ch
    if 0x30 <= cp <= 0x39:  # 0-9
        return ch
    if ch == "%":  # el porcentaje es parte del valor, no un separador
        return ch
    for lo, hi, repl in _FOLD_RANGES:
        if lo <= cp <= hi:
            return repl
    return None


def _decimal_separator(text: str, index: int) -> bool:
    """Un punto o coma entre dos dígitos es parte del número, no un separador."""
    return (
        text[index] in ".,"
        and 0 < index < len(text) - 1
        and text[index - 1].isdigit()
        and text[index + 1].isdigit()
    )


def normalize(text: str) -> str:
    """Pliega acentos, pasa ASCII a minúsculas y separa el porcentaje.

    ``%`` se conserva como carácter (es parte del valor de una cantidad) pero
    rodeado de espacios: ``60%`` y ``60 %`` normalizan igual. Sin esa regla, la
    misma cantidad escrita de dos formas produce tokens distintos.
    """
    out: list[str] = []
    for index, ch in enumerate(text):
        if ch == "%":
            out.append(" % ")
            continue
        if _decimal_separator(text, index):
            out.append(ch)
            continue
        repl = fold_char(ch)
        if repl is None:
            out.append(" ")
            continue
        if out:
            previous = out[-1]
            if (
                len(previous) == 1
                and previous.isalnum()
                and repl.isalnum()
                and previous.isdigit() != repl.isdigit()
            ):
                out.append(" ")
        out.append(repl)
    return "".join(out)


def tokenize_spans(text: str) -> list[tuple[str, int, int]]:
    """Tokeniza y devuelve ``(token, inicio, fin)`` en puntos de código del original.

    ``text[inicio:fin]`` es el substring original que produjo el token. El
    intervalo es semiabierto y sus extremos caen siempre en frontera de token:
    un span anotado que no coincida con esos extremos está desalineado.
    """
    out: list[tuple[str, int, int]] = []
    start: int | None = None
    buf: list[str] = []
    for index, ch in enumerate(text):
        if _decimal_separator(text, index):
            if start is None:
                start = index
            buf.append(ch)
            continue
        if ch == "%":
            # El porcentaje es su propio token, aunque venga pegado al número.
            # ``60%`` y ``60 %`` deben producir la misma secuencia; si no, el
            # vocabulario (que solo tiene ``%`` suelto) convierte ``60%`` en un
            # <unk> y el modelo lee fuera de dominio una cantidad válida.
            if buf:
                out.append(("".join(buf), start if start is not None else 0, index))
                buf = []
                start = None
            out.append(("%", index, index + 1))
            continue
        repl = fold_char(ch)
        if repl is None:
            if buf:
                out.append(("".join(buf), start if start is not None else 0, index))
                buf = []
                start = None
        else:
            if buf:
                previous = buf[-1]
                if (
                    previous.isalnum()
                    and repl.isalnum()
                    and previous.isdigit() != repl.isdigit()
                ):
                    out.append(("".join(buf), start if start is not None else 0, index))
                    buf = []
                    start = None
            if start is None:
                start = index
            buf.append(repl)
    if buf:
        out.append(("".join(buf), start if start is not None else 0, len(text)))
    return out


def tokenize(text: str) -> list[str]:
    """Normaliza y parte en tokens de palabra."""
    return [token for token, _, _ in tokenize_spans(text)]


def truncate(tokens: list[str]) -> list[str]:
    """Conserva los primeros SEQ_LEN tokens (truncamiento por cola) para F0."""
    return tokens[:SEQ_LEN]


def build_vocab(token_lists: list[list[str]]) -> list[str]:
    """Vocabulario de F0: índice 0 reservado para fuera de vocabulario, resto ordenado."""
    seen: set[str] = set()
    for toks in token_lists:
        seen.update(toks)
    return [UNK, *sorted(seen)]


def build_vocab_coverage(
    token_lists: list[list[str]],
    coverage: float = 0.95,
    mandatory: set[str] | None = None,
) -> tuple[list[str], float]:
    """Vocabulario mínimo que cubre ``coverage`` de los tokens de entrenamiento.

    Se ordena por frecuencia descendente y se corta cuando la cobertura acumulada
    alcanza el umbral. Todas las palabras empatadas en el conteo de corte entran
    juntas para no depender del orden alfabético. La lista de conservación
    obligatoria se agrega después del corte: un vocabulario que cubre el 95 % de
    los tokens pero no contiene ``no`` está roto.
    """
    counts: Counter[str] = Counter()
    for tokens in token_lists:
        counts.update(tokens)
    total = sum(counts.values())
    if total == 0:
        raise ValueError("empty training corpus")

    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    selected: set[str] = set()
    accumulated = 0
    cutoff_count: int | None = None
    for word, count in ordered:
        if cutoff_count is not None and count < cutoff_count:
            break
        selected.add(word)
        accumulated += count
        if accumulated / total >= coverage:
            cutoff_count = count

    if mandatory:
        selected |= set(mandatory)

    vocab = [UNK, PAD, *sorted(selected - {UNK, PAD})]
    covered = sum(counts.get(word, 0) for word in vocab)
    return vocab, covered / total


def seq_len_p95(lengths: list[int]) -> int:
    """Percentil 95 por rango más cercano, sin interpolar."""
    if not lengths:
        raise ValueError("empty length list")
    ordered = sorted(lengths)
    rank = int(-(-0.95 * len(ordered) // 1))  # ceil(0.95 * n)
    return ordered[max(rank - 1, 0)]


def pad_left_tokens(tokens: list[str], seq_len: int) -> list[str]:
    """Trunca por cola y rellena por delante con PAD."""
    kept = tokens[:seq_len]
    return [PAD] * (seq_len - len(kept)) + kept


def encode(text_or_tokens: str | list[str], vocab_index: dict[str, int], seq_len: int) -> list[int]:
    """Convierte una frase (o sus tokens) en índices con relleno a la izquierda."""
    tokens = tokenize(text_or_tokens) if isinstance(text_or_tokens, str) else text_or_tokens
    return [
        resolve(token, vocab_index, UNK_INDEX)
        for token in pad_left_tokens(tokens, seq_len)
    ]


def sequence_lengths(token_lists: list[list[str]]) -> list[int]:
    """Longitud en tokens de cada frase, sin truncar."""
    return [len(tokens) for tokens in token_lists]


def bag_of_words(
    tokens: list[str],
    vocab_index: dict[str, int],
    limit: int = SEQ_LEN,
    skip_negation: bool = False,
) -> list[float]:
    """Vector de conteos sobre el vocabulario.

    ``limit`` permite alinearlo con la ventana del firmware: el lado en C trunca
    con ``NLU_SEQ_LEN``, que desde F2 vale 15 y no el ``SEQ_LEN`` histórico de 16.
    Sin ese parámetro, la verificación de paridad compararía dos ventanas
    distintas y fallaría en cualquier frase de más de 15 tokens.

    ``skip_negation`` reproduce el contrato de F3: el token ``no`` no cuenta para
    la bolsa porque la negación es un fenómeno de la frase y no una clase. El
    firmware lo omite desde ``nlu_bag_of_words``, así que la verificación de
    paridad tiene que pedirlo explícitamente o compara dos contratos distintos.
    """
    vec = [0.0] * len(vocab_index)
    for tok in tokens[:limit]:
        if skip_negation and tok == "no":
            continue
        idx = resolve(tok, vocab_index, UNK_INDEX)
        vec[idx] += 1.0
    return vec
