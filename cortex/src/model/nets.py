"""Red convolucional por cláusula con rama de caracteres.

Dos decisiones sostienen la robustez:

1. **Rama de caracteres.** Cada token se representa con su embedding de palabra
   más un vector calculado sobre sus caracteres. Una palabra mal escrita que no
   está en el vocabulario ya no es `<unk>` puro: sus caracteres la acercan a la
   palabra correcta.
2. **Codificador por cláusula.** El mismo codificador se aplica a cada una de las
   hasta tres cláusulas. Las cabezas por comando leen solo su cláusula, así que
   el binding es exacto por construcción.

Todo sigue siendo cuantizable: embeddings, Conv1d, ReLU, BatchNorm y pooling.
Sin atención, sin recurrencia, sin formas dinámicas.
"""

from __future__ import annotations

from typing import Any

import torch
from torch import nn
from torch.nn import functional as F

from text import PAD_INDEX, TURN_INDEX

N_SLOTS = 3
N_SKILLS = 13

SLOT_HEADS = frozenset(
    {
        "skill",
        "place",
        "mods",
        "condition",
        "magnitude",
        "distance",
        "angle",
        "direction",
        "standoff",
        "target",
        "heading",
        "repetitions",
        "place2",
        "place3",
    }
)


class CortexNet(nn.Module):
    """Codificador compartido por cláusula + cabezas por comando y globales."""

    def __init__(
        self,
        vocab_size: int,
        char_vocab_size: int,
        n_places: int = 10,
        n_mods: int = 6,
        n_conditions: int = 4,
        n_magnitudes: int = 6,
        n_distances: int = 8,
        n_angles: int = 7,
        n_standoffs: int = 5,
        n_targets: int = 3,
        n_headings: int = 5,
        n_repetitions: int = 5,
        n_cmds_classes: int = 4,
        n_relations: int = 3,
        n_intents: int = 4,
        emb_dim: int = 32,
        char_emb: int = 12,
        char_dim: int = 24,
        char_len: int = 16,
        channels: tuple[int, ...] = (64, 80, 96),
        hidden: int = 128,
        max_len: int = 32,
        n_clauses: int = 3,
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        if not channels:
            raise ValueError("channels must contain at least one width")
        self.vocab_size = vocab_size
        self.char_vocab_size = char_vocab_size
        self.n_places = n_places
        self.n_mods = n_mods
        self.n_conditions = n_conditions
        self.n_magnitudes = n_magnitudes
        self.n_distances = n_distances
        self.n_angles = n_angles
        self.n_standoffs = n_standoffs
        self.n_targets = n_targets
        self.n_headings = n_headings
        self.n_repetitions = n_repetitions
        self.n_cmds_classes = n_cmds_classes
        self.n_relations = n_relations
        self.n_intents = n_intents
        self.emb_dim = emb_dim
        self.char_emb = char_emb
        self.char_dim = char_dim
        self.char_len = char_len
        self.channels = tuple(channels)
        self.hidden = hidden
        self.max_len = max_len
        self.n_clauses = n_clauses
        self.dropout_p = dropout

        self.token_embed = nn.Embedding(vocab_size, emb_dim, padding_idx=PAD_INDEX)
        self.char_embed = nn.Embedding(char_vocab_size, char_emb, padding_idx=0)
        self.char_conv = nn.Conv1d(char_emb, char_dim, kernel_size=3, padding=1, bias=True)
        width_in = emb_dim + char_dim
        self.pos_embed = nn.Embedding(max_len, width_in)

        self.convs = nn.ModuleList()
        self.norms = nn.ModuleList()
        for width in self.channels:
            self.convs.append(nn.Conv1d(width_in, width, kernel_size=3, padding=1, bias=True))
            self.norms.append(nn.BatchNorm1d(width))
            width_in = width
        self.pooled_dim = 2 * self.channels[-1]
        self.trunk = nn.Linear(self.pooled_dim, hidden)
        self.global_trunk = nn.Linear(2 * self.pooled_dim, hidden)
        self.drop = nn.Dropout(dropout)

        head_out = {
            "skill": N_SKILLS,
            "place": n_places + 1,
            "place2": n_places + 2,
            "place3": n_places + 2,
            "mods": n_mods,
            "condition": n_conditions,
            "magnitude": n_magnitudes,
            "distance": n_distances,
            "angle": n_angles,
            "direction": 2,
            "standoff": n_standoffs,
            "target": n_targets,
            "heading": n_headings,
            "repetitions": n_repetitions,
        }
        self.head_out = head_out
        self.heads = nn.ModuleDict()
        for name, size in head_out.items():
            self.heads[name] = nn.Linear(hidden, size)
        self.global_heads = nn.ModuleDict(
            {
                "n_cmds": nn.Linear(hidden, n_cmds_classes),
                "relation": nn.Linear(hidden, n_relations),
                "intent": nn.Linear(hidden, n_intents),
            }
        )

    def _encode(self, tokens: torch.Tensor, chars: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        batch, clauses, length = tokens.shape
        flat_tokens = tokens.reshape(batch * clauses, length)
        flat_chars = chars.reshape(batch * clauses, length, self.char_len)
        mask = (flat_tokens != PAD_INDEX).unsqueeze(-1).float()

        word = self.token_embed(flat_tokens) * mask
        char_vectors = self.char_embed(flat_chars)
        char_vectors = char_vectors.reshape(-1, char_vectors.shape[-2], self.char_emb)
        char_vectors = char_vectors.transpose(1, 2)
        char_vectors = F.relu(self.char_conv(char_vectors)).amax(dim=-1)
        char_vectors = char_vectors.reshape(batch * clauses, length, self.char_dim) * mask

        hidden = torch.cat((word, char_vectors), dim=-1)
        positions = torch.arange(length, device=tokens.device)
        hidden = hidden + self.pos_embed(positions).unsqueeze(0) * mask
        hidden = hidden.transpose(1, 2)
        for conv, norm in zip(self.convs, self.norms, strict=True):
            hidden = F.relu(norm(conv(hidden)))
        hidden = hidden.transpose(1, 2)

        # Pooling del turno actual: la cláusula ve su contexto, pero el vector que
        # decide no lo incluye.
        turn_positions = (flat_tokens == TURN_INDEX)
        last_turn = torch.where(
            turn_positions, positions.unsqueeze(0), torch.full_like(flat_tokens, -1)
        ).max(dim=1).values
        current = (positions.unsqueeze(0) > last_turn.unsqueeze(1)).float().unsqueeze(-1)
        token_mask = mask * current
        hidden = hidden * token_mask

        lengths = token_mask.sum(dim=1).clamp(min=1.0)
        mean = hidden.sum(dim=1) / lengths
        maximum = hidden.amax(dim=1)
        pooled = torch.cat((mean, maximum), dim=1)
        return pooled.reshape(batch, clauses, self.pooled_dim), mask.reshape(batch, clauses, length).squeeze(-1)

    def forward(
        self,
        tokens: torch.Tensor,
        chars: torch.Tensor,
        clause_mask: torch.Tensor,
    ) -> dict[str, torch.Tensor]:
        if tokens.dim() != 3 or tokens.shape[1] != self.n_clauses:
            raise ValueError(
                f"tokens must be int64[B, {self.n_clauses}, {self.max_len}], got {tuple(tokens.shape)}"
            )
        pooled, pad_mask = self._encode(tokens, chars)
        clause_weights = clause_mask.unsqueeze(-1)
        shared = F.relu(self.trunk(self.drop(pooled)))

        out: dict[str, torch.Tensor] = {}
        for name, head in self.heads.items():
            out[name] = head(shared)

        # Global: media y máximo sobre las cláusulas reales.
        lengths = clause_weights.sum(dim=1).clamp(min=1.0)
        mean = (pooled * clause_weights).sum(dim=1) / lengths
        maximum = (pooled * clause_weights + (clause_weights - 1.0) * 1e9).amax(dim=1)
        global_vector = torch.cat((mean, maximum), dim=1)
        global_shared = F.relu(self.global_trunk(self.drop(global_vector)))
        for name, head in self.global_heads.items():
            out[name] = head(global_shared)
        del pad_mask
        return out

    @property
    def n_params(self) -> int:
        return sum(parameter.numel() for parameter in self.parameters())

    @property
    def int8_kb(self) -> float:
        return self.n_params / 1024

    def to_config(self) -> dict[str, Any]:
        return {
            "vocab_size": self.vocab_size,
            "char_vocab_size": self.char_vocab_size,
            "n_places": self.n_places,
            "n_mods": self.n_mods,
            "n_conditions": self.n_conditions,
            "n_magnitudes": self.n_magnitudes,
            "n_distances": self.n_distances,
            "n_angles": self.n_angles,
            "n_standoffs": self.n_standoffs,
            "n_targets": self.n_targets,
            "n_headings": self.n_headings,
            "n_repetitions": self.n_repetitions,
            "n_cmds_classes": self.n_cmds_classes,
            "n_relations": self.n_relations,
            "n_intents": self.n_intents,
            "emb_dim": self.emb_dim,
            "char_emb": self.char_emb,
            "char_dim": self.char_dim,
            "char_len": self.char_len,
            "channels": list(self.channels),
            "hidden": self.hidden,
            "max_len": self.max_len,
            "n_clauses": self.n_clauses,
            "dropout": self.dropout_p,
        }

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> CortexNet:
        return cls(**config)
