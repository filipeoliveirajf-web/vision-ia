"""Gerencia cada câmera: leitura do vídeo, imagem ao vivo, analíticos e gravação."""
from __future__ import annotations

import json
import math
import logging
import threading
import time
import unicodedata

import cv2
import numpy as np

from . import config, db, desempenho, events, vigia, webcam
from .ai.agenda import Cota, distribuidor
from .ai.engine import IAIndisponivel
from .analytics import CameraAnalytics
from .stream import MainStream, StreamReader, keyframe_jpeg
from .video import FFmpegReader, is_network_error, probe

log = logging.getLogger("vms.camera")

OFFLINE_AFTER = 15  # segundos sem imagem para considerar a câmera offline
LIVE_FPS = 15       # quadros por segundo do vídeo ao vivo (quadros pequenos e mosaicos)
SUB_RETRY = 300     # depois de cair para o fluxo principal, tenta o extra de novo após esse tempo
HD_KEEP_AI = 30   # segundos com o fluxo principal aberto depois da última pessoa ou veículo


def _ascii(text: str) -> str:
    """O desenho do OpenCV não tem letras acentuadas."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def presence_text(present: dict[str, int]) -> str:
    """"No local agora: 4 pessoas, 1 veículo" (veículos só quando há)."""
    parts = []
    if "pessoa" in present:
        parts.append(f"{present['pessoa']} pessoa" + ("" if present["pessoa"] == 1 else "s"))
    if present.get("veiculo"):
        parts.append(f"{present['veiculo']} veículo" + ("" if present["veiculo"] == 1 else "s"))
    return "No local agora: " + ", ".join(parts) if parts else ""



class CameraWorker:
    def __init__(self, cam: dict):
        self.id = cam["id"]
        self.name = cam["name"]
        from .seguranca import open_url

        self.main_url = open_url(cam["main_url"])
        self.sub_url = open_url(cam.get("sub_url")) or ""
        # Fluxo usado pelos analíticos e pelos quadros pequenos: o extra (mais leve), se configurado e existente
        self.analytics_stream = cam.get("analytics_stream") or "sub"
        self.view_url = self.sub_url if (self.analytics_stream == "sub" and self.sub_url) else self.main_url
        self.sub_fallback_until = 0.0  # usando o principal porque o extra falhou (temporário)
        # Fluxo principal em alta qualidade, aberto só enquanto alguém assiste em HD
        self.hd_frame: np.ndarray | None = None
        self.hd_ts = 0.0
        self.hd_seq = 0
        self.hd_wanted_until = 0.0
        self.hd_view_until = 0.0  # alguém assistindo em HD (senão só placas e rostos usam: menos quadros)
        self.hd_thread: threading.Thread | None = None
        self.hd_error = ""
        self.live_error = ""
        self.live_note = ""
        # O vídeo só é decodificado quando alguém assiste ou os analíticos estão ligados
        self.want_until = 0.0
        self.decoding = False
        self.last_check = 0.0
        from . import funcoes

        self.record_enabled = bool(cam["record"]) and funcoes.tem("gravacao")   # servidor sem gravação: só ao vivo
        self.direct_viewers = 0  # ao vivo direto (vídeo sem recodificar) sendo assistido agora
        self.codecs: dict[str, str] = {}  # endereço -> codec (h264/hevc), lido na verificação da câmera
        self.analytics = CameraAnalytics(self.id, self.name, json.loads(cam["analytics"] or "{}"))
        self.ai_erro, self.ai_erro_ts = "", 0.0   # último erro dos analíticos (tarefas de IA na Central)
        self.analytics.hd_source = self._hd_for_analytics

        self.frame: np.ndarray | None = None
        self.frame_ts = 0.0
        self.seen_ts = 0.0  # última vez que a câmera respondeu (imagem ou verificação)
        self.frame_seq = 0
        self.online = False
        self.offline_reported = False
        self.fps = 0.0
        self.resolution = (0, 0)
        self.stop_event = threading.Event()
        self.cond = threading.Condition()
        self._jpeg_cache: dict[tuple, tuple[int, bytes]] = {}
        self._jpeg_lock = threading.Lock()
        self._thumb_lock = threading.Lock()
        self._thumb: tuple = (None, None, 0.0)  # (marca, JPEG, quando foi feito)

        # Threads só enquanto há trabalho: a de leitura enquanto há vídeo para decodificar (alguém assistindo ou
        # analíticos ligados) e a de análise enquanto os analíticos estão ligados. Em espera (só gravando ou
        # parada), a câmera é conferida a cada 1 s pela thread compartilhada (vigia)
        self.reader: threading.Thread | None = None
        self.ai_thread: threading.Thread | None = None
        self._threads_lock = threading.Lock()
        self._started = False
        self._standby_busy = False
        self._standby_tid = 0
        # Fluxo principal: uma conexão só, para gravação, HD e leitura de placas
        self.main = MainStream(self.id, self.main_url, self.record_enabled)
        # Fluxo extra: também uma conexão só, para os analíticos, os quadros pequenos e o ao vivo direto.
        # Só conecta enquanto alguém usa (sem gravação, fecha sozinho depois de alguns segundos sem uso).
        self.sub = MainStream(self.id, self.sub_url, False, label="extra") \
            if self.sub_url and self.sub_url != self.main_url else None

    # ------------------------------------------------------------------ ciclo de vida
    def start(self):
        self._started = True
        self.main.start()
        if self.sub:
            self.sub.start()
        self.ensure_threads()
        self._standby_tid = vigia.tarefa(self._standby_tick, 1)

    def ensure_threads(self):
        """Cria a thread de leitura e a de análise quando passam a ter trabalho (chamado ao assistir, ao ligar os
        analíticos e a cada segundo pela verificação de espera)."""
        with self._threads_lock:
            if not self._started or self.stop_event.is_set():
                return
            if self.needs_video() and (self.reader is None or not self.reader.is_alive()):
                self.reader = threading.Thread(target=self._read_loop, name=f"cam-{self.id}", daemon=True)
                self.reader.start()
            if self.analytics.cfg.get("enabled") and (self.ai_thread is None or not self.ai_thread.is_alive()):
                self.ai_thread = threading.Thread(target=self._ai_loop, name=f"ai-{self.id}", daemon=True)
                self.ai_thread.start()

    def leitor_ok(self) -> bool:
        """Para o diagnóstico: com vídeo para decodificar, a thread de leitura precisa estar viva."""
        return not self.needs_video() or (self.reader is not None and self.reader.is_alive())

    def stop(self):
        self.stop_event.set()
        vigia.cancelar(self._standby_tid)
        threading.Thread(target=self.main.stop, daemon=True).start()
        if self.sub:
            threading.Thread(target=self.sub.stop, daemon=True).start()
        with self.cond:
            self.cond.notify_all()

    # ------------------------------------------------------------------ leitura
    def touch(self, seconds: float | None = None):
        """Alguém está assistindo: mantém (ou começa) a decodificação por mais alguns segundos."""
        self.want_until = max(self.want_until, time.time() + (seconds or config.LIVE_IDLE_SECONDS))
        self.ensure_threads()

    def needs_video(self) -> bool:
        return bool(self.analytics.cfg.get("enabled")) or time.time() < self.want_until

    def _wanted_fps(self) -> int:
        """Quadros por segundo que valem a pena decodificar agora.

        Com alguém assistindo: vídeo fluido. Só com os analíticos: perto do ritmo da análise.
        Com 100 câmeras isso corta mais da metade do trabalho de conversão e de leitura das imagens.
        """
        if time.time() < self.want_until:
            return LIVE_FPS
        fps = float(self.analytics.cfg.get("fps", 5))
        # Servidor no limite: decodifica só o que a IA vai conseguir analisar (ritmo efetivo da distribuição)
        ef = distribuidor.efetivo(self.id)
        if ef is not None:
            fps = min(fps, ef)
        # Um pouco acima do ritmo da análise: com exatamente o mesmo ritmo, qualquer atraso na
        # análise faz perder o quadro seguinte e a câmera acaba analisada na metade do pedido
        return int(min(LIVE_FPS, max(3, math.ceil(fps) + 2)))

    def _standby_tick(self):
        """A cada 1 s, na thread compartilhada. Só olha o estado em memória; o que faz I/O (conferir a câmera
        com o ffprobe, registrar queda ou volta) roda numa thread curta, uma por vez."""
        if self.stop_event.is_set():
            return False
        if self.needs_video():
            self.ensure_threads()
            return True
        if self._standby_busy:
            return True
        now = time.time()
        if self.main.alive or (self.sub and self.sub.alive):
            if self.online:
                self.live_error = ""
                self.seen_ts = now
                return True
        elif self.main.running and self.record_enabled:
            return True
        elif now - self.last_check < 60:
            if not (self.record_enabled and self.main.last_error and now - self.seen_ts > OFFLINE_AFTER) or \
                    (self.live_error == self.main.last_error and self.offline_reported):
                return True
        self._standby_busy = True
        vigia.em_segundo_plano(self._standby_bg)
        return True

    def _standby_bg(self):
        try:
            if not self.needs_video() and not self.stop_event.is_set():
                self._standby_check()
        except Exception:  # noqa: BLE001
            log.exception("câmera %s: verificação em espera", self.id)
        finally:
            self._standby_busy = False

    def _standby_check(self):
        """Em espera: só confere de tempos em tempos se a câmera responde (sem decodificar vídeo)."""
        if self.main.alive or (self.sub and self.sub.alive):  # recebendo vídeo (gravação ou ao vivo direto)
            self.live_error = ""
            self.seen_ts = time.time()
            self._mark_online()
            return
        if self.main.running and self.record_enabled:
            return  # gravação reconectando: não abre outra conexão só para conferir
        if time.time() - self.last_check < 60:
            if self.record_enabled and self.main.last_error and time.time() - self.seen_ts > OFFLINE_AFTER:
                self._fail(self.main.last_error)
            return
        self.last_check = time.time()
        if webcam.is_webcam(self.view_url):      # só confere se está ligada (abrir acenderia a luz a cada minuto)
            err = webcam.present(self.view_url)
            info = {} if err else {"codec_name": "h264"}
        else:
            info, err = probe(self.view_url)
        if info:
            if info.get("codec_name"):
                self.codecs[self.view_url] = info["codec_name"]
            self.live_error = ""
            self.resolution = (int(info.get("width") or 0), int(info.get("height") or 0)) if not self.resolution[0] else self.resolution
            self.seen_ts = time.time()
            self._mark_online()
        else:
            self._fail(err)

    def _open_view(self, fps: int) -> FFmpegReader:
        if self.view_url == self.main_url:
            # Sem fluxo extra: a imagem vem da mesma conexão da gravação
            return StreamReader(self.main, max_width=1920, max_fps=fps)
        if self.sub and self.view_url == self.sub.url:
            # Fluxo extra: a mesma conexão serve os analíticos e o ao vivo direto no navegador
            return StreamReader(self.sub, max_width=1280, max_fps=fps)
        return FFmpegReader(self.view_url, max_width=1280, max_fps=fps)

    def _avoid_bad_sub(self):
        """Fluxo extra que cai logo, várias vezes seguidas, com o principal em ordem: usa o principal por um tempo.
        Acontece com aparelhos que recusam ou derrubam a segunda conexão (limite de conexões do DVR ou da câmera)."""
        if self.sub_fallback_until and time.time() > self.sub_fallback_until:      # hora de tentar o extra de novo
            self.sub_fallback_until = 0.0
            self.view_url, self.live_note = self.sub_url, ""
            if self.sub:
                self.sub.short_drops = 0
            return
        if self.sub and self.view_url == self.sub_url and self.sub.unstable and \
                (self.main.alive or not (self.record_enabled or any(
                    k in self.sub.last_error for k in ("tempo esgotado", "inacessível", "recusada")))):
            self.live_note = f"fluxo extra indisponível ({self.sub.last_error or 'cai a toda hora'}); usando o principal por enquanto"
            log.warning("câmera %s: %s", self.id, self.live_note)
            self.view_url = self.main_url
            self.sub_fallback_until = time.time() + SUB_RETRY

    # ------------------------------------------------------------------ ao vivo direto (sem recodificar)
    def ts_source(self, hd: bool = False) -> MainStream:
        """Fluxo repassado ao navegador: o extra (leve) ou o principal (HD, ou quando o extra falhou)."""
        self._avoid_bad_sub()
        if hd or not self.sub or self.view_url == self.main_url:
            return self.main
        return self.sub

    def codec(self, hd: bool = False) -> str:
        """Codec do vídeo direto (h264/hevc; "" enquanto não se sabe)."""
        src = self.ts_source(hd)
        return src.codec or self.codecs.get(src.url, "")

    def _read_loop(self):
        backoff = 1
        failures = 0
        while not self.stop_event.is_set():
            if not self.needs_video():
                with self._threads_lock:      # sem vídeo para ler: a thread sai (a espera fica com o vigia)
                    if not self.needs_video():
                        self.decoding = False
                        self.fps = 0.0
                        self.reader = None
                        return
                continue
            self.decoding = True
            self._avoid_bad_sub()
            fps = self._wanted_fps()
            reader = self._open_view(fps)
            if not reader.open():
                self._fail(reader.error)
                self.stop_event.wait(backoff)
                backoff = min(backoff * 2, 4)
                continue
            count, t_count = 0, time.time()
            change = False
            while not self.stop_event.is_set() and self.needs_video():
                if self._wanted_fps() != fps:
                    change = True  # alguém começou (ou parou) de assistir: reabre no novo ritmo
                    break
                frame = reader.read()
                if frame is None:
                    break
                with self.cond:
                    self.frame = frame
                    self.frame_ts = time.time()
                    self.frame_seq += 1
                    self.cond.notify_all()
                self.resolution = (frame.shape[1], frame.shape[0])
                self.seen_ts = self.frame_ts
                self.live_error = ""
                self._mark_online()
                count += 1
                if time.time() - t_count >= 2:
                    self.fps = count / (time.time() - t_count)
                    count, t_count = 0, time.time()
            reader.close()
            if not self.needs_video():
                self.last_check = time.time()  # acabou de ver vídeo: está online
                continue
            if change:
                backoff, failures = 1, 0
                continue
            if self.stop_event.is_set():
                break
            if reader.frames:
                backoff, failures = 1, 0
            else:
                failures += 1
                # Fluxo extra não funciona, mas a câmera responde: usa o principal por um tempo
                if (self.view_url == self.sub_url and self.sub_url != self.main_url and failures >= 3
                        and not is_network_error(reader.error) and (self.main.alive or not self.record_enabled)):
                    self.live_note = f"fluxo extra indisponível ({reader.error}); usando o principal por enquanto"
                    log.warning("câmera %s: %s", self.id, self.live_note)
                    self.view_url = self.main_url
                    self.sub_fallback_until = time.time() + SUB_RETRY
                    failures = 0
                    continue
            self._fail(reader.error)
            self.stop_event.wait(backoff)
            backoff = min(backoff * 2, 4)

    def _fail(self, error: str):
        if error and error != self.live_error:
            log.warning("câmera %s: ao vivo sem imagem: %s", self.id, error)
        self.live_error = error
        self._mark_offline()

    def _health(self, online: bool, error: str | None = None):
        """Histórico de disponibilidade (só nas mudanças de estado)."""
        if getattr(self, "_health_state", None) is online:
            return
        self._health_state = online
        try:
            from . import db

            db.execute("INSERT INTO camera_health (camera_id, ts, online, error) VALUES (?,?,?,?)",
                       (self.id, time.time(), int(online), (error or "")[:300] or None))
        except Exception:  # noqa: BLE001 - câmera removida ou banco ocupado: o vídeo não pode parar por isso
            pass

    def _close_offline(self):
        try:
            events.close_offline(self.id)
        except Exception:  # noqa: BLE001 - banco ocupado: o vídeo não pode parar por isso
            log.exception("câmera %s: encerrar alertas sem sinal", self.id)

    def _mark_online(self):
        if not self.online:
            self.online = True
            self._health(True)
            self._close_offline()
            if self.offline_reported:
                self.offline_reported = False
                events.record(self.id, "camera_online", f"{self.name}: sinal restabelecido")

    def _mark_offline(self):
        if time.time() - max(self.frame_ts, self.seen_ts) <= OFFLINE_AFTER:
            return                         # reconexão rápida: a câmera não pisca como "sem sinal"
        self.online = False
        if not self.offline_reported:
            self.offline_reported = True
            self._health(False, self.live_error)
            self._close_offline()          # um alerta aberto por câmera, mesmo que ela caia várias vezes
            events.record(self.id, "camera_offline", f"{self.name}: sem sinal")

    # ------------------------------------------------------------------ analíticos
    def _ai_loop(self):
        last_seq = -1
        razao, razao_t = 1.0, 0.0
        self._cota = Cota()
        try:
            self._ai_loop_inner(last_seq, razao, razao_t)
        finally:
            distribuidor.remover(self.id)

    def _ai_loop_inner(self, last_seq: int, razao: float, razao_t: float):
        while not self.stop_event.is_set():
            cfg = self.analytics.cfg
            if not cfg.get("enabled"):
                self.analytics.clear_live()
                distribuidor.remover(self.id)
                with self._threads_lock:      # analíticos desligados: a thread sai (volta ao ligar)
                    if not self.analytics.cfg.get("enabled"):
                        self.ai_thread = None
                        return
                continue
            if time.time() - razao_t >= 2:
                # Fração das análises em que a imagem mudou e o detector deveria rodar (o resto: imagem parada)
                razao, razao_t = self.analytics.need_ratio(), time.time()
            t0 = time.time()
            with self.cond:
                self.cond.wait_for(lambda: self.frame_seq != last_seq or self.stop_event.is_set(), timeout=2)
                frame, last_seq = self.frame, self.frame_seq
            if frame is None or time.time() - self.frame_ts > 3:
                # Sem imagem (câmera fora do ar ou conectando): não ocupa parte da capacidade da IA
                distribuidor.remover(self.id)
                self.analytics.clear_live()
                continue
            # Ritmo efetivo: o pedido, ou a parte da capacidade da IA que cabe a esta câmera (app/ai/agenda.py)
            efetivo = distribuidor.informar(self.id, float(cfg.get("fps", 5)), cfg.get("prioridade", "normal"),
                                            razao, economia=desempenho.motion_saver())
            self._cota.definir(distribuidor.cota(self.id))
            interval = 1.0 / max(0.2, efetivo)
            try:
                self.analytics.process(frame, self._cota)
                self.ai_erro = ""
            except IAIndisponivel as e:
                # Processo de IA reiniciando: pula as análises por um instante; o vídeo e a gravação seguem
                self.analytics.clear_live()
                self.ai_erro, self.ai_erro_ts = f"IA indisponível: {e}"[:300], time.time()
                self.stop_event.wait(1)
            except Exception as e:
                log.exception("câmera %s: erro nos analíticos", self.id)
                self.ai_erro, self.ai_erro_ts = f"{type(e).__name__}: {e}"[:300], time.time()
                self.stop_event.wait(2)
            self.stop_event.wait(max(0.0, interval - (time.time() - t0)))

    # ------------------------------------------------------------------ fluxo principal (HD) sob demanda
    def request_hd(self, viewer: bool = True, keep: float = 10):
        """Mantém o fluxo principal aberto por mais alguns segundos (enquanto há quem assista ou leia placas)."""
        if self.view_url == self.main_url:
            return  # o fluxo dos analíticos já é o principal
        self.hd_wanted_until = max(self.hd_wanted_until, time.time() + keep)
        if viewer:
            self.hd_view_until = time.time() + 10
        if not self.hd_thread or not self.hd_thread.is_alive():
            self.hd_thread = threading.Thread(target=self._hd_loop, name=f"hd-{self.id}", daemon=True)
            self.hd_thread.start()

    def _hd_fps(self) -> int:
        return 20 if time.time() < self.hd_view_until else 8

    def _hd_loop(self):
        while not self.stop_event.is_set() and time.time() < self.hd_wanted_until:
            fps = self._hd_fps()
            # Decodificador local sobre a conexão da gravação (não abre outra conexão com a câmera).
            # Só para a leitura de placas: resolução total (placas pequenas) e poucos quadros por segundo
            reader = StreamReader(self.main, max_width=1920 if fps > 8 else 2688, max_fps=fps)
            if not reader.open():
                self.hd_error = reader.error
                self.stop_event.wait(3)
                continue
            self.hd_error = ""
            while not self.stop_event.is_set() and time.time() < self.hd_wanted_until and self._hd_fps() == fps:
                frame = reader.read()
                if frame is None:
                    self.hd_error = reader.error
                    break
                self.hd_frame, self.hd_ts = frame, time.time()
                self.hd_seq += 1
            reader.close()
            if not reader.frames and not self.stop_event.is_set():
                self.hd_error = reader.error
                self.stop_event.wait(3)
        self.hd_frame = None

    def _hd_for_analytics(self):
        """Quadro do fluxo principal para ler placas e rostos (None = usar o quadro analisado)."""
        if self.view_url == self.main_url:
            return None
        # abrir leva alguns segundos: fica aberto um pouco mais para quem passa logo em seguida
        self.request_hd(viewer=False, keep=HD_KEEP_AI)
        return self.hd_frame if self.hd_ready() else None

    def hd_ready(self) -> bool:
        if self.view_url == self.main_url:
            return self.frame is not None
        return self.hd_frame is not None and time.time() - self.hd_ts < 3

    def fresh(self, hd: bool = False) -> bool:
        """Há imagem recente para mostrar (não manda imagem velha de quando a câmera estava em espera)."""
        if hd and self.view_url != self.main_url and self.hd_ready():
            return True
        return self.frame is not None and self.decoding and time.time() - self.frame_ts < 4

    def seq(self, hd: bool) -> int:
        return self.hd_seq if hd and self.view_url != self.main_url and self.hd_ready() else self.frame_seq

    # ------------------------------------------------------------------ ao vivo
    def jpeg(self, overlay: bool = True, quality: int = 75, hd: bool = False) -> bytes | None:
        use_hd = hd and self.view_url != self.main_url and self.hd_ready()
        key = (overlay, use_hd)
        with self._jpeg_lock:
            frame, seq = (self.hd_frame, self.hd_seq) if use_hd else (self.frame, self.frame_seq)
            cached = self._jpeg_cache.get(key)
            if cached and cached[0] == seq:
                return cached[1]
            if frame is None:
                return None
            img = self._draw(frame) if overlay else frame
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88 if hd else quality])
            if not ok:
                return None
            data = buf.tobytes()
            self._jpeg_cache[key] = (seq, data)
            return data

    THUMB_INTERVAL = 2.0  # no máximo uma miniatura nova a cada 2 s por câmera

    @staticmethod
    def _settled_keyframe(src) -> tuple[int, bytes]:
        """Quadro-chave inteiro para a miniatura, esperando o que acabou de chegar em vez de desistir.

        O quadro-chave só é usado 0,5 s depois de chegar. Com a câmera mandando um por segundo e o painel pedindo
        uma miniatura por segundo, os dois ritmos podiam casar: todo pedido caía nesse meio segundo e a miniatura
        ficava parada na imagem antiga por dezenas de segundos. Aqui o pedido espera o que falta (no máximo 0,5 s,
        fora do laço do servidor). Câmera com quadro-chave a cada menos de 0,5 s: usa o mais recente como está."""
        seq, ts = src.keyframe()
        if seq:
            return seq, ts
        age = src.key_age()
        if age is None:            # ainda não chegou nenhum quadro-chave
            return 0, b""
        time.sleep(min(src.KEY_SETTLE, max(0.0, src.KEY_SETTLE - age)) + 0.02)
        seq, ts = src.keyframe()
        return (seq, ts) if seq else src.keyframe(min_age=0.1)

    def thumb(self) -> tuple[object, bytes | None]:
        """Miniatura do painel sem ligar o decodificador da câmera.

        Com a câmera já decodificando (analíticos ligados ou alguém assistindo em JPEG), usa a imagem pronta.
        Senão, decodifica só o último quadro-chave do vídeo que já chega (o mesmo guardado para o ao vivo direto):
        um FFmpeg curto a cada quadro-chave novo, no máximo a cada 2 s, em vez de decodificar 15 quadros por
        segundo enquanto o painel está aberto. Devolve (marca, JPEG); a marca muda quando a imagem muda."""
        if self.fresh():
            return ("d", self.frame_seq), self.jpeg(False, 70)
        src = self.ts_source(False)
        src.keep_open()
        if not src.alive:  # sem vídeo chegando: nada de mostrar o último quadro-chave de antes da queda
            return None, None
        mark, data, t = self._thumb
        if time.monotonic() - t < self.THUMB_INTERVAL or not self._thumb_lock.acquire(blocking=False):
            return mark, data
        try:
            seq, ts = self._settled_keyframe(src)
            if not seq or ("k", src.url, seq) == mark:
                return mark, data
            jpg = keyframe_jpeg(ts)
            if jpg:
                mark, data = ("k", src.url, seq), jpg
            self._thumb = (mark, data, time.monotonic())
            return mark, data
        finally:
            self._thumb_lock.release()

    def _draw(self, frame: np.ndarray) -> np.ndarray:
        img = frame.copy()
        h, w = img.shape[:2]
        cfg = self.analytics.cfg
        if not cfg.get("enabled"):
            return img
        for z in cfg.get("zones", []):
            pts = (np.array(z["points"]) * [w, h]).astype(np.int32)
            if len(pts) >= 3:
                layer = img.copy()
                cv2.fillPoly(layer, [pts], (0, 0, 255))
                img = cv2.addWeighted(layer, 0.15, img, 0.85, 0)
                cv2.polylines(img, [pts], True, (0, 0, 255), 2)
                n = self.analytics.zone_counts.get(z["id"], 0)
                cv2.putText(img, _ascii(f"{z['name']}: {n} agora"), tuple(pts[0]), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                            (255, 255, 255), 2)
        for ln in cfg.get("lines", []):
            a = (int(ln["a"][0] * w), int(ln["a"][1] * h))
            b = (int(ln["b"][0] * w), int(ln["b"][1] * h))
            cv2.line(img, a, b, (255, 0, 255), 2)
            tot = events.line_today(self.id, ln["id"])
            text = ln["name"] + (f": {tot[0]} entraram, {tot[1]} sairam hoje" if ln.get("count", True) else "")
            cv2.putText(img, _ascii(text), a, cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 255), 2)
        # As caixas dos analíticos vêm na resolução do fluxo analisado: ajusta à imagem desenhada
        aw, ah = self.resolution if self.resolution[0] else (w, h)
        sx, sy = w / aw, h / ah
        for o in self.analytics.overlay:
            b = o["box"]
            x1, y1, x2, y2 = int(b[0] * sx), int(b[1] * sy), int(b[2] * sx), int(b[3] * sy)
            cv2.rectangle(img, (x1, y1), (x2, y2), o["color"], 2)
            cv2.putText(img, _ascii(o["text"]), (x1, max(12, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, o["color"], 1)
        present = _ascii(presence_text(self.analytics.present))
        if present:
            (tw, th), _ = cv2.getTextSize(present, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 1)
            cv2.rectangle(img, (6, h - th - 18), (tw + 18, h - 6), (24, 16, 10), -1)
            cv2.putText(img, present, (12, h - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
        return img

    def status(self) -> dict:
        drops = sorted(self.main.recent_drops() + (self.sub.recent_drops() if self.sub else []))
        return {
            "drops_1h": len(drops), "drop_reason": drops[-1][1] if drops else "",
            "audio_off": self.record_enabled and not self.main.audio,
            "id": self.id, "online": self.online, "fps": round(self.fps, 1),
            "resolution": list(self.resolution), "last_frame": self.frame_ts,
            "recording": self.main.recording,
            "record_error": self.main.last_error if self.record_enabled and not self.main.recording else "",
            "live_error": self.live_error,
            "live_note": self.live_note,
            "live_source": "secundário" if self.view_url == self.sub_url and self.sub_url else "principal",
            "hd_active": self.hd_ready() and self.view_url != self.main_url,
            "decoding": self.decoding,
            "hd_error": self.hd_error,
            # Ao vivo direto no navegador: codec de cada fluxo (o navegador confere se consegue tocar)
            "codec_sd": self.codec(False),
            "codec_hd": self.codec(True),
            "direct_viewers": self.direct_viewers,
            "analytics_ms": round(self.analytics.stats["last_ms"], 1),
            # Análises por segundo de fato (pedido x conseguido) e quantas passaram pelo detector
            "analytics_fps": self.analytics.rates() if self.analytics.cfg.get("enabled") else None,
            "analytics_target": float(self.analytics.cfg.get("fps", 5)) if self.analytics.cfg.get("enabled") else None,
            "analytics_effective": distribuidor.efetivo(self.id) if self.analytics.cfg.get("enabled") else None,
            "analytics_priority": self.analytics.cfg.get("prioridade", "normal"),
            # Imagens/s de detector que cabem a esta câmera com a IA no limite (None = sem limite)
            "analytics_quota": distribuidor.cota(self.id) if self.analytics.cfg.get("enabled") else None,
            "zone_counts": self.analytics.zone_counts,
            "present": self.analytics.present,
            "lpr": self.analytics.lpr_info if self.analytics.cfg["lpr"].get("enabled") else None,
        }


class CameraManager:
    def __init__(self):
        self.workers: dict[int, CameraWorker] = {}
        self.lock = threading.Lock()

    def start_all(self):
        for cam in db.query("SELECT * FROM cameras WHERE enabled = 1"):
            self.start(cam)

    def start(self, cam: dict):
        with self.lock:
            old = self.workers.pop(cam["id"], None)
        if old:
            old.stop()
        if not cam["enabled"]:
            return
        from . import funcoes

        if not funcoes.tem("video"):   # servidor só de IA: nenhuma câmera é aberta aqui
            return
        w = CameraWorker(cam)
        with self.lock:
            self.workers[cam["id"]] = w
        w.start()

    def restart(self, cam_id: int):
        cam = db.one("SELECT * FROM cameras WHERE id = ?", (cam_id,))
        if cam:
            self.start(cam)
        else:
            self.remove(cam_id)

    def remove(self, cam_id: int):
        with self.lock:
            w = self.workers.pop(cam_id, None)
        if w:
            w.stop()

    def get(self, cam_id: int) -> CameraWorker | None:
        return self.workers.get(cam_id)

    def stop_all(self):
        for w in list(self.workers.values()):
            w.stop()


manager = CameraManager()
