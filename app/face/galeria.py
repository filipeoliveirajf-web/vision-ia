"""Face Matching e índice biométrico em memória.

Os templates ficam cifrados no banco; ao carregar, são decifrados só na memória do servidor e organizados
numa matriz (N x dimensão). A busca 1:N é um produto de matrizes (≈2 ms para 50 mil templates de 128
dimensões no processador), sem servidor de banco vetorial à parte. Cada busca é filtrada por empresa
(isolamento entre clientes) e, se informado, pelas coleções autorizadas.

Contrato:
- identify(emb, company_id, collections=None, k=3) -> [Candidate(person_id, similarity, template_id)]
  (uma candidata por pessoa, da mais parecida para a menos parecida);
- verify(emb, person_id) -> similaridade máxima com os templates da pessoa (1:1).
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import numpy as np

from .. import db
from . import cripto

log = logging.getLogger("vms.face")


@dataclass
class Candidate:
    person_id: int
    similarity: float
    template_id: int


class Gallery:
    def __init__(self, model: str, dim: int):
        self.model = model
        self.dim = dim
        self.lock = threading.RLock()
        self.matrix = np.zeros((0, dim), np.float32)
        self.template_ids = np.zeros(0, np.int64)
        self.person_ids = np.zeros(0, np.int64)
        self.company_ids = np.zeros(0, np.int64)
        self.collections: dict[int, set[int]] = {}
        self.expires: dict[int, float] = {}
        self.loaded_at = 0.0
        self.errors = 0

    # ------------------------------------------------------------------ carga
    def load(self):
        rows = db.query(
            "SELECT e.id, e.person_id, e.embedding, p.company_id, p.expires_at FROM face_embeddings e "
            "JOIN persons p ON p.id = e.person_id WHERE e.model = ? AND COALESCE(p.status, 'ativo') = 'ativo'",
            (self.model,))
        vecs, tids, pids, cids, errors = [], [], [], [], 0
        expires = {}
        for r in rows:
            try:
                v = cripto.open_template(r["embedding"], self.model)
            except cripto.CryptoError:
                errors += 1
                continue
            if v.shape[0] != self.dim:
                errors += 1
                continue
            vecs.append(v)
            tids.append(r["id"])
            pids.append(r["person_id"])
            cids.append(r["company_id"] or 0)
            if r["expires_at"]:
                expires[r["person_id"]] = r["expires_at"]
        members: dict[int, set[int]] = {}
        for r in db.query("SELECT collection_id, person_id FROM face_collection_members m "
                          "JOIN face_collections c ON c.id = m.collection_id WHERE c.active = 1"):
            members.setdefault(r["person_id"], set()).add(r["collection_id"])
        with self.lock:
            self.matrix = np.stack(vecs).astype(np.float32) if vecs else np.zeros((0, self.dim), np.float32)
            self.template_ids = np.array(tids, np.int64)
            self.person_ids = np.array(pids, np.int64)
            self.company_ids = np.array(cids, np.int64)
            self.collections = members
            self.expires = expires
            self.loaded_at = time.time()
            self.errors = errors
        if errors:
            log.warning("galeria facial: %d template(s) ilegível(is) ignorado(s)", errors)

    def size(self) -> int:
        return int(self.matrix.shape[0])

    def persons(self) -> int:
        return len(set(self.person_ids.tolist()))

    # ------------------------------------------------------------------ busca
    def _mask(self, company_id: int | None, collections: list[int] | None, now: float) -> np.ndarray:
        mask = np.ones(len(self.person_ids), bool)
        if company_id is not None:
            mask &= self.company_ids == company_id
        if collections:
            allowed = set(collections)
            mask &= np.array([bool(self.collections.get(int(p), set()) & allowed) for p in self.person_ids], bool)
        if self.expires:
            mask &= np.array([self.expires.get(int(p), now + 1) > now for p in self.person_ids], bool)
        return mask

    def identify(self, emb: np.ndarray, company_id: int | None, collections: list[int] | None = None,
                 k: int = 3) -> list[Candidate]:
        with self.lock:
            if not len(self.person_ids):
                return []
            mask = self._mask(company_id, collections, time.time())
            if not mask.any():
                return []
            idx = np.where(mask)[0]
            sims = self.matrix[idx] @ np.asarray(emb, np.float32)
            order = idx[np.argsort(-sims)]
            sims_sorted = np.sort(sims)[::-1]
            out: list[Candidate] = []
            seen: set[int] = set()
            for i, s in zip(order, sims_sorted):
                pid = int(self.person_ids[i])
                if pid in seen:
                    continue
                seen.add(pid)
                out.append(Candidate(pid, float(s), int(self.template_ids[i])))
                if len(out) >= k:
                    break
            return out

    def verify(self, emb: np.ndarray, person_id: int) -> float | None:
        with self.lock:
            idx = np.where(self.person_ids == person_id)[0]
            if not len(idx):
                return None
            return float((self.matrix[idx] @ np.asarray(emb, np.float32)).max())

    def person_collections(self, person_id: int) -> set[int]:
        return set(self.collections.get(person_id, set()))
