"""Distribuição da capacidade da IA entre as câmeras.

Sem este distribuidor, quando a IA chega no limite todas as câmeras ficam igualmente lentas e a fila do
detector cresce: as análises saem cada vez mais atrasadas em relação ao vídeo (uma cerca virtual avisa
segundos depois da invasão). Com ele:

* a capacidade do detector é medida ao vivo (imagens por segundo / fração do tempo ocupado) ou, antes de
  haver carga, pela medição de capacidade (app/ai/capacidade.py);
* só uma parte dela é distribuída (carga máxima, padrão 85%): a fila fica curta e o atraso, baixo;
* cada câmera recebe um ritmo de análise efetivo, dividido por prioridade (alta, normal, baixa) com
  justiça máx-mín ponderada: ninguém recebe mais do que pediu e as sobras vão para quem pediu mais;
* o que se divide é o **detector** (a parte cara), não as análises: com a economia por movimento, a câmera
  continua conferindo a imagem no ritmo pedido (quase de graça) e só as execuções do detector contam na cota
  dela (balde de fichas). Quando algo começa a se mexer e há ficha, o detector roda na hora; sem ficha, a
  análise reaproveita o último resultado. Sem a economia por movimento, toda análise usa o detector e o
  ritmo das análises é a própria cota.

As câmeras se apresentam a cada ciclo (informar) e recebem de volta o ritmo efetivo; a divisão é refeita
no máximo a cada INTERVALO segundos. Nada aqui roda modelos: é só aritmética, barata para 128 câmeras.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

# Peso de cada prioridade na divisão (alta recebe o dobro de normal, que recebe o dobro de baixa)
PESOS = {"alta": 4.0, "normal": 2.0, "baixa": 1.0}
PRIORIDADES = tuple(PESOS)
INTERVALO = 2.0          # refaz a divisão no máximo a cada 2 s
EXPIRA = 10.0            # câmera que parou de se apresentar sai da conta
# Capacidade ao vivo = imagens feitas ÷ tempo ocupado das sessões: vale com qualquer carga, desde que haja
# algumas imagens na janela de 10 s e que o aquecimento (primeiras execuções, bem mais lentas) já tenha passado
AMOSTRAS_MIN = 0.3       # imagens/s mínimas na janela (~3 imagens)
AQUECIMENTO = 15.0       # segundos ignorados depois que o detector começa (ou volta) a trabalhar
SUAVIZACAO = 0.3         # média móvel da capacidade medida (evita oscilar a cada ciclo)
SONDAGEM = 0.03         # no limite e sem fila: sobe a capacidade estimada 3% por ciclo
FPS_MIN = 0.2            # cota mínima de detector (uma imagem a cada 5 s), para a câmera não sumir da análise


@dataclass
class _Camera:
    pedido: float          # análises por segundo pedidas na configuração da câmera
    prioridade: str
    razao: float           # fração das análises que precisa do detector (o resto: imagem parada)
    visto: float
    economia: bool = False  # economia por movimento ligada (análises sem detector quase de graça)
    efetivo: float = 0.0   # análises por segundo
    cota: float | None = None  # imagens/s de detector desta câmera (None = sem limite)


class Cota:
    """Balde de fichas: limita as execuções do detector de uma câmera à cota dela (rajada de até 1 s)."""

    def __init__(self):
        self.taxa: float | None = None
        self.fichas = 1.0
        self.t = time.monotonic()

    def definir(self, taxa: float | None):
        self.taxa = taxa

    def pegar(self) -> bool:
        if self.taxa is None:
            return True
        agora = time.monotonic()
        self.fichas = min(max(1.0, self.taxa), self.fichas + (agora - self.t) * self.taxa)
        self.t = agora
        if self.fichas >= 1.0:
            self.fichas -= 1.0
            return True
        return False


@dataclass
class Estado:
    capacidade: float = 0.0            # imagens/s que o detector aguenta (0 = ainda desconhecida)
    origem: str = ""                   # "ao_vivo", "medicao" ou ""
    orcamento: float = 0.0             # parte da capacidade distribuída (capacidade x carga máxima)
    demanda: float = 0.0               # imagens/s de detector que as câmeras pediram
    limitado: bool = False
    nivel: float = 0.0                 # nível da divisão por peso (para o diagnóstico)
    calculado: float = 0.0
    cameras: dict[int, dict] = field(default_factory=dict)


def dividir(demandas: dict, pesos: dict, orcamento: float) -> tuple[dict, float]:
    """Justiça máx-mín ponderada ("enchimento de água").

    Cada um recebe min(demanda, peso x nível), com o nível escolhido para gastar exatamente o orçamento.
    Devolve (parte de cada um, nível). Se o orçamento cobre tudo, cada um recebe o que pediu.
    """
    total = sum(demandas.values())
    if orcamento >= total or not demandas:
        return dict(demandas), float("inf")
    if orcamento <= 0:
        return {k: 0.0 for k in demandas}, 0.0
    # Em ordem de demanda/peso: quem pede pouco (para o seu peso) é atendido inteiro primeiro
    ordem = sorted(demandas, key=lambda k: demandas[k] / pesos[k])
    resto, peso_resto = orcamento, sum(pesos.values())
    nivel = 0.0
    for i, k in enumerate(ordem):
        nivel = resto / peso_resto
        if demandas[k] <= pesos[k] * nivel:
            resto -= demandas[k]
            peso_resto -= pesos[k]
            continue
        # Daqui em diante ninguém cabe inteiro: todos recebem peso x nível
        break
    else:
        return dict(demandas), float("inf")
    partes = {k: min(demandas[k], pesos[k] * nivel) for k in demandas}
    return partes, nivel


class Distribuidor:
    def __init__(self):
        self._lock = threading.Lock()
        self._cams: dict[int, _Camera] = {}
        self.estado = Estado()
        self._cap_viva = 0.0
        self._ativo_desde: float | None = None
        self.aquecimento = AQUECIMENTO
        self._fonte_metricas = None   # função que devolve as métricas do detector (definida em analytics)
        self._carga_max = None        # função que devolve a carga máxima (0.5 a 0.95)
        self._cap_medida = None       # função que devolve a capacidade medida (imagens/s) ou 0

    def configurar(self, metricas=None, carga_max=None, capacidade_medida=None):
        self._fonte_metricas = metricas or self._fonte_metricas
        self._carga_max = carga_max or self._carga_max
        self._cap_medida = capacidade_medida or self._cap_medida

    # ------------------------------------------------------------------ câmeras
    def informar(self, cid: int, pedido: float, prioridade: str = "normal", razao: float = 1.0,
                 economia: bool = False) -> float:
        """A câmera diz quanto quer; recebe o ritmo efetivo das análises (a cota do detector: cota())."""
        pedido = max(0.5, float(pedido))
        prioridade = prioridade if prioridade in PESOS else "normal"
        razao = min(1.0, max(0.05, float(razao)))
        agora = time.monotonic()
        with self._lock:
            c = self._cams.get(cid)
            novo = c is None or c.pedido != pedido or c.prioridade != prioridade or c.economia != economia
            if c is None:
                c = self._cams[cid] = _Camera(pedido, prioridade, razao, agora, economia, efetivo=pedido)
            c.pedido, c.prioridade, c.razao, c.visto, c.economia = pedido, prioridade, razao, agora, economia
            if novo or agora - self.estado.calculado >= INTERVALO:
                self._recalcular(agora)
            return c.efetivo

    def remover(self, cid: int):
        with self._lock:
            if self._cams.pop(cid, None) is not None:
                self._recalcular(time.monotonic())

    def efetivo(self, cid: int) -> float | None:
        with self._lock:
            c = self._cams.get(cid)
            return c.efetivo if c else None

    def cota(self, cid: int) -> float | None:
        """Imagens/s de detector da câmera; None = sem limite (a IA tem folga)."""
        with self._lock:
            c = self._cams.get(cid)
            return c.cota if c else None

    # ------------------------------------------------------------------ divisão
    def _capacidade(self) -> tuple[float, str]:
        m = None
        if self._fonte_metricas:
            try:
                m = self._fonte_metricas()
            except Exception:  # noqa: BLE001 - IA reiniciando: mantém a última capacidade conhecida
                m = None
        if m:
            util = float(m.get("utilization") or 0.0)
            ps = float(m.get("per_second") or 0.0)
            agora = time.monotonic()
            if ps <= 0:
                self._ativo_desde = None        # parado (ou processo de IA reiniciado): o próximo início aquece
            elif self._ativo_desde is None:
                self._ativo_desde = agora
            aquecido = self._ativo_desde is not None and agora - self._ativo_desde >= self.aquecimento
            if aquecido and ps >= AMOSTRAS_MIN and util > 0:
                cap = ps / util
                self._cap_viva = cap if not self._cap_viva else \
                    self._cap_viva * (1 - SUAVIZACAO) + cap * SUAVIZACAO
                # Limitando e sem fila: na placa de vídeo, lotes menores rendem menos imagens por segundo e a
                # conta acima sai abaixo da capacidade real. Sobe aos poucos; se passar, a fila cresce, o uso
                # vai a 100% e a medição (agora com lotes cheios) traz a estimativa de volta.
                wait, lote = float(m.get("wait_ms") or 0.0), float(m.get("avg_ms") or 0.0)
                if self.estado.limitado and lote > 0 and wait < lote:
                    self._cap_viva *= 1 + SONDAGEM
            elif aquecido and ps > self._cap_viva:
                # Fazendo mais do que a capacidade estimada: a estimativa estava baixa
                self._cap_viva = ps
        if self._cap_viva:
            return self._cap_viva, "ao_vivo"
        medida = 0.0
        if self._cap_medida:
            try:
                medida = float(self._cap_medida() or 0.0)
            except Exception:  # noqa: BLE001
                medida = 0.0
        return (medida, "medicao") if medida > 0 else (0.0, "")

    def _recalcular(self, agora: float):
        for cid in [k for k, c in self._cams.items() if agora - c.visto > EXPIRA]:
            del self._cams[cid]
        cap, origem = self._capacidade()
        carga = 0.85
        if self._carga_max:
            try:
                carga = min(0.95, max(0.5, float(self._carga_max())))
            except Exception:  # noqa: BLE001
                pass
        demandas = {cid: c.pedido * c.razao for cid, c in self._cams.items()}
        pesos = {cid: PESOS[c.prioridade] for cid, c in self._cams.items()}
        demanda = sum(demandas.values())
        orcamento = cap * carga if cap else 0.0
        from .. import config

        if not config.AI_SCHEDULER or not cap or orcamento >= demanda:
            partes, nivel, limitado = demandas, float("inf"), False
        else:
            partes, nivel = dividir(demandas, pesos, orcamento)
            limitado = True
        cams = {}
        for cid, c in self._cams.items():
            dem = demandas[cid]
            cota = min(dem, max(FPS_MIN, partes[cid]))
            lim = limitado and cota < dem - 0.01
            c.cota = round(cota, 2) if lim else None
            if c.economia:
                c.efetivo = c.pedido        # confere a imagem no ritmo pedido; só o detector é limitado
            else:
                c.efetivo = round(min(c.pedido, cota / c.razao), 2) if lim else c.pedido
            cams[cid] = {"pedido": c.pedido, "efetivo": c.efetivo, "prioridade": c.prioridade,
                         "razao": round(c.razao, 2), "detector_pedido": round(dem, 2),
                         "detector_cota": round(cota, 2), "limitada": lim}
        self.estado = Estado(round(cap, 1), origem, round(orcamento, 1), round(demanda, 1), limitado,
                             nivel if nivel != float("inf") else 0.0, agora, cams)

    def status(self) -> dict:
        with self._lock:
            if time.monotonic() - self.estado.calculado >= INTERVALO and self._cams:
                self._recalcular(time.monotonic())
            e = self.estado
            carga = 0.85
            if self._carga_max:
                try:
                    carga = min(0.95, max(0.5, float(self._carga_max())))
                except Exception:  # noqa: BLE001
                    pass
            from .. import config

            return {"ativo": config.AI_SCHEDULER, "capacidade": e.capacidade, "origem": e.origem, "carga_max": carga,
                    "orcamento": e.orcamento, "demanda": e.demanda, "limitado": e.limitado,
                    "cameras_limitadas": sum(1 for c in e.cameras.values() if c["limitada"]),
                    "cameras": {str(k): v for k, v in e.cameras.items()}}

    def reiniciar_medicao(self):
        """Modelo ou placas trocados: a capacidade ao vivo antiga não vale mais."""
        with self._lock:
            self._cap_viva = 0.0
            self._ativo_desde = None


distribuidor = Distribuidor()
