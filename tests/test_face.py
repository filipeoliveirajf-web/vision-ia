"""Vision Face (reconhecimento facial): os 23 testes obrigatórios.

Usam os modelos comerciais reais (YuNet BSD-3/MIT e SFace Apache-2.0, baixados por scripts/baixar_modelos.sh)
e quadros do vídeo público face-demographics-walking-and-pause (Intel IoT DevKit sample-videos, CC-BY 4.0).
Sem os modelos ou o vídeo, os testes que dependem deles são pulados (com o motivo).

 1 detecção NVIDIA            9 assinatura normalizada e estável   17 exclusão segura (LGPD)
 2 detecção Intel/OpenVINO   10 verificação 1:1                    18 retenção
 3 fallback para CPU          11 identificação 1:N e "sem match"    19 auditoria das consultas
 4 falha do backend           12 isolamento entre empresas          20 criptografia e rotação de chave
 5 modelos: licença e hash    13 cadastro exige finalidade          21 backup com senha
 6 qualidade recusa rosto ruim 14 licença: recursos e limites       22 sem biometria nos logs
 7 oclusão                    15 permissões (operador, leitura)     23 fila, atrasos, sem duplicidade, 32 câmeras
 8 alinhamento e pose         16 revisão humana (estados)
"""
import io
import json
import logging
import threading
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest

from conftest import ADMIN, ROOT, login, make_license, new_user

PW = "Senha2026ok"
VIDEO = ROOT / "testdata" / "face-demographics-walking-and-pause.mp4"
MODELS = ROOT / "models"
NEED = ["face_detection_yunet.onnx", "face_recognition_sface_2021dec.onnx"]
POLICY = {"finalidade": "Controle de acesso (teste automatizado)", "base_legal": "Consentimento do titular (art. 11, I)",
          "responsavel": "Encarregado de teste", "retencao_eventos_dias": 30, "retencao_cadastro_dias": 0}

needs_models = pytest.mark.skipif(not all((MODELS / m).exists() for m in NEED),
                                  reason="modelos faciais ausentes (rode scripts/baixar_modelos.sh)")
needs_video = pytest.mark.skipif(not VIDEO.exists(), reason="vídeo de teste ausente (testdata/)")


def frame(t: float, path: Path = VIDEO) -> np.ndarray:
    cap = cv2.VideoCapture(str(path))
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
    ok, img = cap.read()
    cap.release()
    assert ok, f"sem quadro em {t}s"
    return img


def jpg(img) -> bytes:
    return cv2.imencode(".jpg", img)[1].tobytes()


# Quadros do vídeo: mesma pessoa em 9 s e 15 s; outras pessoas em 35 s e 41 s
SAME_A, SAME_B, OTHER = 9, 15, 41


@pytest.fixture(scope="module")
def face(app_client, full_license):
    from app import db
    from app.face import ajustes

    before = {r["id"]: r["face_policy"] for r in db.query("SELECT id, face_policy FROM companies")}
    settings = ajustes.get()
    login(app_client, *ADMIN)
    r = app_client.put("/api/face/policy", json=POLICY)
    assert r.status_code == 200, r.text
    yield app_client
    # Não deixa estado para os outros arquivos de teste (o banco é compartilhado na sessão)
    for cid, pol in before.items():
        db.execute("UPDATE companies SET face_policy = ? WHERE id = ?", (pol, cid))
    for t in ("face_collection_members", "face_collections", "face_matches", "face_embeddings", "face_person_history",
              "face_requests", "persons"):
        db.execute(f"DELETE FROM {t}")
    ajustes.save(settings)


def best(img, **kw):
    from app.face.servico import service

    res = service.analyze(img, min_face_px=32, only_best=True, **kw)
    assert res, "nenhum rosto encontrado"
    return res[0]


def enroll(client, name, t=SAME_A, extra=None):
    r = client.post("/api/persons", data={"name": name, "list": "conhecido", **(extra or {})},
                    files=[("photos", ("a.jpg", jpg(frame(t)), "image/jpeg"))])
    return r


# ====================================================================== 1-4 hardware
def _fake_inventory(monkeypatch, gpus, providers, ov=()):
    from app.face import hardware

    inv = {"gpus": gpus, "nvidia": [g for g in gpus if g["vendor"] == "nvidia"],
           "intel": [g for g in gpus if g["vendor"] == "intel"], "providers": list(providers), "onnxruntime": "x",
           "openvino_devices": list(ov), "nvidia_smi": False, "cpu": "CPU de teste", "cpu_count": 8,
           "decode_accel": "processador"}
    monkeypatch.setattr(hardware, "inventory", lambda force=False: inv)
    monkeypatch.setattr(hardware, "available_providers", lambda: list(providers))
    return hardware


def test_01_nvidia_detectada_usa_tensorrt_cuda_sem_cpu_escondida(monkeypatch):
    hw = _fake_inventory(monkeypatch, [{"name": "RTX 4060", "vendor": "nvidia", "vram_mb": 8188, "driver": "560"},
                                       {"name": "RTX 4060", "vendor": "nvidia", "vram_mb": 8188, "driver": "560"}],
                         ["TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"])
    c = hw.choose({"backend": "auto", "cpu_fallback": True, "gpu_devices": []})
    assert c.backend == "nvidia" and c.provider == "TensorrtExecutionProvider" and c.devices == [0, 1]
    provs = hw.providers_for(c, 1)
    assert provs[0] == ("TensorrtExecutionProvider", {"device_id": "1"})
    assert "CPUExecutionProvider" not in [p if isinstance(p, str) else p[0] for p in provs]
    # escolha manual de placas
    assert hw.choose({"backend": "nvidia", "gpu_devices": [1]}).devices == [1]


def test_02_intel_detectada_usa_openvino_na_gpu(monkeypatch):
    hw = _fake_inventory(monkeypatch, [{"name": "Intel Arc A380", "vendor": "intel", "vram_mb": 6000, "driver": "31"}],
                         ["OpenVINOExecutionProvider", "CPUExecutionProvider"], ov=["CPU", "GPU.0"])
    c = hw.choose({"backend": "auto", "cpu_fallback": True})
    assert c.backend == "intel" and c.provider == "OpenVINOExecutionProvider"
    assert c.provider_options == {"device_type": "GPU"}
    assert hw.providers_for(c, 0)[0] == ("OpenVINOExecutionProvider", {"device_type": "GPU"})
    av = hw.backends()
    assert not av["nvidia"]["ok"] and "NVIDIA" in av["nvidia"]["detail"]


def test_03_sem_placa_cai_para_cpu_ou_recusa_se_proibido(monkeypatch):
    hw = _fake_inventory(monkeypatch, [{"name": "RTX", "vendor": "nvidia", "vram_mb": 1, "driver": ""}],
                         ["CPUExecutionProvider"])
    c = hw.choose({"backend": "nvidia", "cpu_fallback": True})
    assert c.backend == "cpu" and c.fallback_used and "runtime" in c.reason
    with pytest.raises(hw.BackendUnavailable):
        hw.choose({"backend": "nvidia", "cpu_fallback": False})


def test_04_falha_do_backend_passa_ao_seguinte(monkeypatch):
    hw = _fake_inventory(monkeypatch, [{"name": "RTX", "vendor": "nvidia", "vram_mb": 1, "driver": ""},
                                       {"name": "UHD 770", "vendor": "intel", "vram_mb": 1, "driver": ""}],
                         ["CUDAExecutionProvider", "OpenVINOExecutionProvider", "CPUExecutionProvider"], ov=["GPU"])
    assert hw.choose({"backend": "auto"}).backend == "nvidia"
    assert hw.choose({"backend": "auto"}, failed={"nvidia"}).backend == "intel"
    assert hw.choose({"backend": "auto"}, failed={"nvidia", "intel"}).backend == "cpu"


@needs_models
def test_04b_servico_recarrega_no_backend_seguinte_quando_a_placa_falha(app_client, monkeypatch):
    """Placa NVIDIA e Intel presentes mas falhando ao criar a sessão: o serviço registra e carrega na CPU."""
    _fake_inventory(monkeypatch, [{"name": "RTX", "vendor": "nvidia", "vram_mb": 1, "driver": ""},
                                  {"name": "UHD 770", "vendor": "intel", "vram_mb": 1, "driver": ""}],
                    ["CUDAExecutionProvider", "OpenVINOExecutionProvider", "CPUExecutionProvider"], ov=["GPU"])
    from app.face import servico

    svc = servico.FaceService()
    real = svc._session_factory

    def factory(model, choice, threads):
        if choice.backend != "cpu":
            raise RuntimeError(f"sem memória na placa {choice.backend} (simulado)")
        return real(model, choice, threads)

    monkeypatch.setattr(svc, "_session_factory", factory)
    svc.ensure()
    assert svc.choice.backend == "cpu"
    assert [r["backend"] for r in svc.recoveries] == ["nvidia", "intel"]
    assert svc.failed_backends == {"nvidia", "intel"}
    assert svc.status()["loaded"]
    svc.reset()


# ====================================================================== 5 modelos
@needs_models
def test_05_modelos_so_com_licenca_comercial_e_hash_conferido(app_client, tmp_path, monkeypatch):
    from app.face import modelos

    for m in modelos.CATALOG.values():
        assert m["commercial"] and m["license"] in modelos.PERMISSIVE, m
    assert modelos.validate("face_recognition_sface_2021dec.onnx")["license"] == "Apache-2.0"
    # arquivo adulterado: hash diferente é recusado
    fake = tmp_path / "face_detection_yunet.onnx"
    fake.write_bytes((MODELS / "face_detection_yunet.onnx").read_bytes() + b"x")
    monkeypatch.setattr(modelos, "MODELS_DIR", tmp_path)
    modelos.sha256.cache_clear() if hasattr(modelos.sha256, "cache_clear") else None
    with pytest.raises(modelos.ModelError):
        modelos.validate("face_detection_yunet.onnx")
    monkeypatch.undo()
    # modelo próprio sem licença comercial declarada é recusado; pesos InsightFace não estão no catálogo
    with pytest.raises(modelos.ModelError):
        modelos.register("meu.onnx", "reconhecimento", "arcface", "X", "1", "Non-commercial research", "github",
                         commercial_declared=False, username="t")
    assert not any("w600k" in f or "det_10g" in f or "edgeface" in f for f in modelos.CATALOG)


# ====================================================================== 6-8 qualidade, oclusão e alinhamento
@needs_models
@needs_video
def test_06_qualidade_recusa_rosto_borrado_pequeno_e_escuro(app_client):
    img = frame(SAME_A)
    assert best(img, embed=False).quality.ok
    from app.face.servico import service

    blur = cv2.GaussianBlur(img, (0, 0), 6)
    res = service.analyze(blur, min_face_px=32, only_best=True, conf=0.3, embed=False)
    assert not res or (not res[0].quality.ok and any("nitidez" in r for r in res[0].quality.reasons))
    small = cv2.resize(img, None, fx=0.35, fy=0.35)

    res = service.analyze(small, min_face_px=40, conf=0.3)
    assert not res or not any(a.quality.ok for a in res)
    dark = (img.astype(np.float32) * 0.12).astype(np.uint8)
    res = service.analyze(dark, min_face_px=32, conf=0.3)
    assert not res or not any(a.quality.ok for a in res)


@needs_models
@needs_video
def test_07_oclusao_dos_olhos_e_recusada(app_client):
    from app.face.servico import service

    img = frame(SAME_A)
    a = best(img, embed=False)
    lm = a.face.landmarks.astype(int)
    covered = img.copy()
    (x1, y1), (x2, y2) = lm[0], lm[1]
    cv2.rectangle(covered, (min(x1, x2) - 14, min(y1, y2) - 9), (max(x1, x2) + 14, max(y1, y2) + 9), (20, 20, 20), -1)
    res = service.analyze(covered, min_face_px=32, only_best=True, conf=0.3)
    assert not res or not res[0].quality.ok


@needs_models
@needs_video
def test_08_alinhamento_e_pose(app_client):
    from app.face import qualidade

    img = frame(SAME_A)
    a = best(img, embed=False)
    assert a.aligned.shape == (112, 112, 3) and a.align_error < 0.12
    yaw, pitch, _ = qualidade.pose(a.face.landmarks)
    assert abs(yaw) < 35 and abs(pitch) < 30
    # rosto girado no plano continua alinhando (erro baixo após a transformação)
    h, w = img.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), 15, 1.0)
    rot = cv2.warpAffine(img, M, (w, h))
    b = best(rot, embed=False, conf=0.4)
    assert b.aligned.shape == (112, 112, 3) and b.align_error < 0.15


# ====================================================================== 9 assinatura
@needs_models
@needs_video
def test_09_assinatura_normalizada_estavel_e_discriminante(app_client):
    a, b, c = best(frame(SAME_A)), best(frame(SAME_B)), best(frame(OTHER))
    for x in (a, b, c):
        assert abs(float(np.linalg.norm(x.embedding)) - 1.0) < 1e-3
    from app.face import ajustes

    thr = ajustes.threshold()
    assert float(a.embedding @ b.embedding) >= thr + 0.2      # mesma pessoa, outro momento
    assert float(a.embedding @ c.embedding) < thr             # outra pessoa
    again = best(frame(SAME_A))
    assert float(a.embedding @ again.embedding) > 0.999       # determinístico


# ====================================================================== 10-13 API
@needs_models
@needs_video
def test_10_e_11_verificacao_1_1_e_identificacao_1_n(face):
    r = enroll(face, "Pessoa Teste API")
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    r = face.post("/api/face/verify", data={"person_id": pid, "reason": "conferência de acesso"},
                  files={"photo": ("b.jpg", jpg(frame(SAME_B)), "image/jpeg")})
    assert r.status_code == 200, r.text
    assert r.json()["result"] == "compativel" and "não confirma" in r.json()["note"]
    r = face.post("/api/face/verify", data={"person_id": pid}, files={"photo": ("c.jpg", jpg(frame(OTHER)), "image/jpeg")})
    assert r.status_code == 400  # motivo obrigatório
    r = face.post("/api/face/verify", data={"person_id": pid, "reason": "conferência de acesso"},
                  files={"photo": ("c.jpg", jpg(frame(OTHER)), "image/jpeg")})
    assert r.json()["result"] == "nao_compativel"
    # 1:N exige justificativa
    r = face.post("/api/face/identify", data={"reason": "curta"}, files={"photo": ("b.jpg", jpg(frame(SAME_B)), "image/jpeg")})
    assert r.status_code == 400
    r = face.post("/api/face/identify", data={"reason": "Teste automatizado de identificação"},
                  files={"photo": ("b.jpg", jpg(frame(SAME_B)), "image/jpeg")})
    assert r.status_code == 200, r.text
    top = r.json()["candidates"][0]
    assert top["person_id"] == pid and top["above_threshold"] and not r.json()["no_match"]
    r = face.post("/api/face/identify", data={"reason": "Teste automatizado sem correspondência"},
                  files={"photo": ("c.jpg", jpg(frame(OTHER)), "image/jpeg")})
    assert r.json()["no_match"]


@needs_models
@needs_video
def test_12_isolamento_entre_empresas(face):
    from app import db
    from app.face import cripto
    from app.face.galeria import Gallery
    from app.face.servico import service

    emb = best(frame(SAME_A)).embedding
    now = time.time()
    cid2 = db.execute("INSERT INTO companies (name, created_at) VALUES (?, ?)", ("Empresa B (teste)", now))
    pid = db.execute("INSERT INTO persons (name, list, created_at, company_id, purpose, legal_basis, status) "
                     "VALUES ('Só da empresa B', 'conhecido', ?, ?, 'x', 'y', 'ativo')", (now, cid2))
    db.execute("INSERT INTO face_embeddings (person_id, model, embedding, created_at) VALUES (?,?,?,?)",
               (pid, service.model, cripto.seal_template(emb, service.model), now))
    g = Gallery(service.model, emb.shape[0])
    g.load()
    assert any(c.person_id == pid for c in g.identify(emb, cid2, k=5))
    others = db.one("SELECT id FROM companies WHERE id != ? ORDER BY id LIMIT 1", (cid2,))["id"]
    assert all(c.person_id != pid for c in g.identify(emb, others, k=20))
    db.execute("DELETE FROM persons WHERE id = ?", (pid,))


@needs_models
@needs_video
def test_13_cadastro_exige_finalidade_e_nao_importa_das_gravacoes(face, app_client):
    from app import db

    pol = db.one("SELECT face_policy FROM companies ORDER BY id LIMIT 1")["face_policy"]
    db.execute("UPDATE companies SET face_policy = '{}'")
    try:
        r = enroll(face, "Sem Finalidade")
        assert r.status_code == 400 and "finalidade" in r.text.lower()
    finally:
        db.execute("UPDATE companies SET face_policy = ?", (pol,))
    # não há rota de importação automática de rostos das gravações
    from test_rotas import _todas

    paths = {getattr(r, "path", "") for r in _todas(app_client.app.routes)}
    assert "/api/persons" in paths
    assert not any("import" in p and ("face" in p or "persons" in p) for p in paths)
    # foto ruim é recusada no cadastro (sem criar a pessoa)
    blur = cv2.GaussianBlur(frame(SAME_A), (0, 0), 7)
    n = db.one("SELECT COUNT(*) AS n FROM persons")["n"]
    r = face.post("/api/persons", data={"name": "Foto Ruim"}, files=[("photos", ("x.jpg", jpg(blur), "image/jpeg"))])
    assert r.status_code == 400
    assert db.one("SELECT COUNT(*) AS n FROM persons")["n"] == n


# ====================================================================== 14 licença
def _face_license(key, recursos=None, cameras=0, cadastros=0, venc="2099-12-31"):
    from app import licenca

    text = json.loads(make_license(key, {m: None for m in licenca.MODULES}))
    data = text["dados"]
    f = data["modulos"]["FACE"]
    if recursos is not None:
        f["recursos"] = recursos
    if cameras:
        f["max_cameras"] = cameras
    if cadastros:
        f["max_cadastros"] = cadastros
    f["vencimento"] = venc
    import base64

    text["assinatura"] = base64.b64encode(key.sign(licenca.canonical(data))).decode()
    return json.dumps(text)


@needs_models
@needs_video
def test_14_licenca_por_recurso_limites_e_vencimento_sem_apagar(face, license_key, full_license):
    from app import db
    from app.face import licenca as fl

    try:
        r = face.post("/api/license", json={"content": _face_license(license_key, recursos=["DETECTION", "DATABASE"])})
        assert r.status_code == 200, r.text
        assert fl.feature_ok("DETECTION") and not fl.feature_ok("FORENSICS")
        r = face.post("/api/face/identify", data={"reason": "Teste de recurso não licenciado"},
                      files={"photo": ("b.jpg", jpg(frame(SAME_B)), "image/jpeg")})
        assert r.status_code in (402, 403)
        n = db.one("SELECT COUNT(*) AS n FROM persons")["n"]
        face.post("/api/license", json={"content": _face_license(license_key, cadastros=n)})
        r = enroll(face, "Acima do limite")
        assert r.status_code in (402, 403) and "limite" in r.text.lower()
        face.post("/api/license", json={"content": _face_license(license_key, cameras=1)})
        assert fl.limits()["max_cameras"] == 1
        # vencida: bloqueia, mas não apaga nada
        before = db.one("SELECT COUNT(*) AS n FROM persons")["n"]
        face.post("/api/license", json={"content": _face_license(license_key, venc="2020-01-01")})
        assert not fl.feature_ok("DETECTION")
        assert db.one("SELECT COUNT(*) AS n FROM persons")["n"] == before
    finally:
        r = face.post("/api/license", json={"content": full_license})
        assert r.status_code == 200


# ====================================================================== 15-16 permissões e revisão
@needs_models
@needs_video
def test_15_permissoes_do_operador_e_da_leitura(face):
    # Operador de CFTV (desde a 1.3.2): monitora, cadastra e faz a busca forense; não mexe nas configurações
    new_user(face, "op_face", "operador", PW)
    login(face, "op_face", PW)
    try:
        assert face.get("/api/persons").status_code == 200
        assert face.get("/api/face/collections").status_code == 200
        assert face.post("/api/face/identify", data={"reason": ""},
                         files={"photo": ("b.jpg", jpg(frame(SAME_B)), "image/jpeg")}).status_code in (400, 422)
        r = face.post("/api/face/identify", data={"reason": "Operador conferindo um visitante"},
                      files={"photo": ("b.jpg", jpg(frame(SAME_B)), "image/jpeg")})
        assert r.status_code == 200, r.text
        assert face.get("/api/face/settings").status_code == 403
        assert face.get("/api/face/matches").status_code == 200       # vê as ocorrências das suas câmeras
    finally:
        login(face, *ADMIN)
    # Somente leitura: não navega no cadastro nem busca
    new_user(face, "leit_face", "leitura", PW)
    login(face, "leit_face", PW)
    try:
        assert face.get("/api/persons").status_code == 403
        assert face.get("/api/face/collections").status_code == 403
        r = face.post("/api/face/identify", data={"reason": "Tentando buscar"},
                      files={"photo": ("b.jpg", jpg(frame(SAME_B)), "image/jpeg")})
        assert r.status_code == 403
        assert face.get("/api/face/settings").status_code == 403
    finally:
        login(face, *ADMIN)


def _fake_match(company=None, person=None, status="pendente", ts=None, emb=None):
    from app import db
    from app.face import cripto
    from app.face.servico import service

    ev = db.execute("INSERT INTO events (ts, camera_id, type, title, data, company_id, category, priority, status) "
                    "VALUES (?, NULL, 'rosto_conhecido', 't', '{}', ?, 'analitico', 'media', 'novo')",
                    (ts or time.time(), company))
    tpl = cripto.seal_template(emb, service.model) if emb is not None else None
    return db.execute("INSERT INTO face_matches (ts, camera_id, company_id, event_id, person_id, kind, similarity, "
                      "threshold, quality, candidates, model, template, status) VALUES (?,NULL,?,?,?,?,0.8,0.42,'{}','[]',?,?,?)",
                      (ts or time.time(), company, ev, person, "correspondencia" if person else "desconhecido",
                       service.model, tpl, status))


@needs_models
def test_16_revisao_humana_e_estados(face):
    mid = _fake_match()
    r = face.post(f"/api/face/matches/{mid}/review", json={"status": "encerrado"})
    assert r.status_code == 400                                       # não encerra sem concluir
    r = face.post(f"/api/face/matches/{mid}/review", json={"status": "em_analise"})
    assert r.status_code == 200 and r.json()["status"] == "em_analise"
    r = face.post(f"/api/face/matches/{mid}/review", json={"status": "confirmado", "notes": "Conferido"})
    assert r.json()["status"] == "confirmado" and r.json()["operator"] == "admin"
    assert face.post(f"/api/face/matches/{mid}/review", json={"status": "encerrado"}).status_code == 200
    assert face.post(f"/api/face/matches/{mid}/review", json={"status": "inconclusivo"}).status_code == 400
    assert face.post(f"/api/face/matches/{mid}/review", json={"status": "pendente"}).status_code == 400


# ====================================================================== 17-19 LGPD
@needs_models
@needs_video
def test_17_exclusao_segura_apaga_fotos_e_anonimiza(face):
    from app import config, db

    r = enroll(face, "Titular a excluir")
    pid = r.json()["id"]
    photos = [x["photo"] for x in db.query("SELECT photo FROM face_embeddings WHERE person_id = ?", (pid,))]
    assert photos and all((config.FACES_DIR / p).exists() for p in photos)
    mid = _fake_match(person=pid, emb=np.ones(128, np.float32) / np.sqrt(128))
    exp = face.get(f"/api/persons/{pid}/export")
    assert exp.status_code == 200 and zipfile.ZipFile(io.BytesIO(exp.content)).namelist()
    r = face.delete(f"/api/persons/{pid}")
    assert r.status_code == 200
    assert not any((config.FACES_DIR / p).exists() for p in photos)
    assert not db.one("SELECT 1 FROM persons WHERE id = ?", (pid,))
    m = db.one("SELECT person_id, template FROM face_matches WHERE id = ?", (mid,))
    assert m["person_id"] is None and m["template"] is None


@needs_models
def test_18_retencao_remove_ocorrencias_vencidas(face):
    from app import db
    from app.face import lgpd

    comp = db.one("SELECT id FROM companies ORDER BY id LIMIT 1")["id"]
    old = _fake_match(company=comp, ts=time.time() - 400 * 86400)
    new = _fake_match(company=comp)
    lgpd.retention()
    assert not db.one("SELECT 1 FROM face_matches WHERE id = ?", (old,))
    assert db.one("SELECT 1 FROM face_matches WHERE id = ?", (new,))


@needs_models
def test_19_consultas_ficam_na_auditoria(face):
    from app import db

    t = time.time() - 1
    face.get("/api/face/matches")
    face.get("/api/persons?q=ninguem")
    acts = {r["action"] for r in db.query("SELECT action FROM audit WHERE ts >= ?", (t,))}
    assert "face_consulta" in acts
    r = face.get("/api/face/lgpd/ripd")
    assert r.status_code == 200 and "Relatório de Impacto" in r.text


# ====================================================================== 20-22 segurança
@needs_models
@needs_video
def test_20_dados_biometricos_cifrados_e_rotacao_de_chave(face):
    from app import config, db
    from app.face import cripto
    from app.face.servico import service

    r = enroll(face, "Titular cifrado")
    pid = r.json()["id"]
    row = db.one("SELECT embedding, photo FROM face_embeddings WHERE person_id = ?", (pid,))
    assert row["embedding"][:3] == b"VFT"
    raw = (config.FACES_DIR / row["photo"]).read_bytes()
    assert raw[:3] == b"VFI" and b"JFIF" not in raw[:64]
    with pytest.raises(cripto.CryptoError):                          # assinatura amarrada ao modelo
        cripto.open_template(row["embedding"], "outro_modelo.onnx")
    v1 = cripto.current_version()
    r = face.post("/api/face/keys/rotate")
    assert r.status_code == 200, r.text
    assert cripto.current_version() == v1 + 1
    row2 = db.one("SELECT embedding, key_version FROM face_embeddings WHERE person_id = ?", (pid,))
    assert row2["embedding"] != row["embedding"]
    assert cripto.open_template(row2["embedding"], service.model).shape == (128,)
    t = time.time() - 1
    assert face.get(f"/api/face/photos/{db.one('SELECT id FROM face_embeddings WHERE person_id = ?', (pid,))['id']}").content[:2] == b"\xff\xd8"
    assert db.one("SELECT 1 FROM audit WHERE action = 'face_foto_vista' AND ts >= ?", (t,))  # acesso à foto auditado


def test_21_backup_com_senha_protege_a_chave_mestra(face, monkeypatch):
    from app import api_operacao, config, manutencao

    monkeypatch.setattr(manutencao, "backup_passphrase", lambda: "senha-do-backup-1")
    r = api_operacao.make_backup("teste", keep=50)
    path = api_operacao.BACKUP_DIR / r["name"]
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        assert "secret.key.enc" in names and "secret.key" not in names and "face_keys.json" in names
        blob = z.read("secret.key.enc")
    assert api_operacao.unwrap_key(blob, "senha-do-backup-1") == (config.DATA_DIR / "secret.key").read_bytes()
    with pytest.raises(ValueError):
        api_operacao.unwrap_key(blob, "senha errada")
    v = manutencao.verify_backup(path)
    assert v["ok"] and v["chave_protegida"] and v["chaves_faciais"]
    path.unlink()


@needs_models
@needs_video
def test_22_logs_sem_dados_biometricos(face, caplog):
    from app.face.pipeline import FacePipeline

    caplog.set_level(logging.DEBUG)
    p = FacePipeline()
    cfg = {"enabled": True, "mode": "direto", "fps": 25, "alert_unknown": True}
    for t in (SAME_A, SAME_B, OTHER, OTHER + 1):
        p.submit(9001, "Câmera de teste", frame(t), [], cfg)
        time.sleep(0.6)
    p.stop()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "Pessoa Teste API" not in text and "Titular" not in text
    import re

    assert not re.search(r"(-?0\.\d{3,},\s*){8,}", text), "vetor numérico apareceu no log"


# ====================================================================== 23 pipeline
@needs_models
@needs_video
def test_23_fila_limitada_descarta_atrasados_sem_duplicidade_e_32_cameras(face, monkeypatch):
    from app.face import pipeline as pl
    from app.face.servico import service

    p = pl.FacePipeline()
    cfg = {"enabled": True, "mode": "direto", "fps": 25}
    # sem duplicidade: conta processamentos simultâneos da mesma câmera
    active, max_active, lock = {}, {}, threading.Lock()
    orig = p._process

    def spy(st, *a):
        with lock:
            active[st.camera_id] = active.get(st.camera_id, 0) + 1
            max_active[st.camera_id] = max(max_active.get(st.camera_id, 0), active[st.camera_id])
        try:
            time.sleep(0.05)
            return orig(st, *a)
        finally:
            with lock:
                active[st.camera_id] -= 1

    monkeypatch.setattr(p, "_process", spy)
    img = cv2.resize(frame(SAME_A), (640, 360))
    t_end = time.time() + 6
    sent = 0
    while time.time() < t_end:          # 32 câmeras enviando o mais rápido possível
        for cid in range(1, 33):
            p.submit(10_000 + cid, f"Simulada {cid}", img, [], cfg)
            sent += 1
        time.sleep(0.04)
    time.sleep(1.5)
    p.stop()
    assert len(p.states) == 32
    assert max(max_active.values()) == 1, "uma câmera foi processada por dois trabalhadores ao mesmo tempo"
    for st in p.states.values():
        assert len(st.q) <= st.q.maxlen <= 8
        assert st.stats["analyzed"] >= 1, f"câmera {st.camera_id} nunca foi analisada"
    tot = sum(st.stats["analyzed"] for st in p.states.values())
    dropped = sum(st.stats["dropped"] for st in p.states.values())
    assert dropped > 0, "sem descarte: a fila não está limitando"
    s = p.summary()
    assert s["lat_p99"] >= s["lat_p50"] > 0
    # quadro atrasado não é processado
    st = p.states[10_001]
    before = st.stats["late"]
    p._process(st, time.time() - pl.LATE_S - 1, img, None)
    assert st.stats["late"] == before + 1
    # câmera sem imagem aparece como tal no status
    st.last_submit = time.time() - 60
    assert p.camera_status(10_001)["status"] == "sem_imagem"
    print(f"\n32 câmeras: {sent} quadros enviados, {tot} analisados, {dropped} descartados, "
          f"P50 {s['lat_p50']} ms, P95 {s['lat_p95']} ms, P99 {s['lat_p99']} ms, backend {service.choice.backend}")


# ====================================================================== 24 capturas (a foto de cada passagem)
CAP = {"enabled": True, "mode": "direto", "fps": 25}


def _run(p, cam, frames, cfg=None, people=None, hd=None):
    """Passa os quadros pelo pipeline sem depender do relógio dos trabalhadores."""
    from app import events
    from app.face import ajustes, pipeline as pl
    from app.face.servico import service

    service.ensure()
    st = p.states.setdefault(cam, pl.CamState(cam))
    st.cfg = ajustes.camera_cfg({**CAP, **(cfg or {})})
    st.company_id = events.camera_company(cam)
    for f in frames:
        p._process(st, time.time(), f, people, hd)
    return st


def _caps(cam):
    from app import db

    return db.query("SELECT * FROM face_captures WHERE camera_id = ? ORDER BY id", (cam,))


@pytest.fixture
def cams(face):
    """Câmeras cadastradas para as capturas deste teste (apagadas no fim, com as fotos)."""
    from app import db
    from app.face import capturas, lgpd

    for r in db.query("SELECT id FROM persons"):       # cadastros dos testes anteriores seriam reconhecidos
        lgpd.delete_person(r["id"])
    comp = db.one("SELECT id FROM companies ORDER BY id LIMIT 1")["id"]
    ids = [db.insert_camera(("name", "main_url", "enabled", "company_id", "created_at"),
                            (f"Captura {i}", "rtsp://127.0.0.1/x", 0, comp, time.time()))
           for i in range(2)]
    yield ids
    for c in ids:
        capturas.delete("camera_id = ?", (c,))
        db.execute("DELETE FROM cameras WHERE id = ?", (c,))


@needs_models
@needs_video
def test_24_toda_passagem_deixa_uma_foto_cifrada(face, cams):
    from app import config
    from app.face import cripto
    from app.face.pipeline import FacePipeline

    p = FacePipeline()
    _run(p, cams[0], [frame(SAME_A + i * 0.1) for i in range(6)])        # ninguém cadastrado, sem alerta ligado
    rows = _caps(cams[0])
    assert len(rows) == 1, "uma passagem tem de virar uma captura só"
    c = rows[0]
    assert c["comparable"] == 1 and c["person_id"] is None
    raw = (config.FACE_CAPTURES_DIR / c["photo"]).read_bytes()
    assert raw[:3] == b"VFI" and c["bytes"] == len(raw)
    assert cripto.open_template(c["template"], c["model"]).shape == (128,)
    files = list((config.FACE_CAPTURES_DIR).rglob(f"{cams[0]}_*.vfi"))
    assert len(files) == 1, "a foto trocada por outra melhor precisa ser apagada"
    # quadro com duas outras pessoas: uma captura de cada; desligada: nenhuma
    _run(p, cams[0], [frame(OTHER)])
    assert len(_caps(cams[0])) == 3
    _run(FacePipeline(), cams[1], [frame(SAME_A)], {"capture": False})
    assert _caps(cams[1]) == []
    # tela: lista, foto e filtros
    r = face.get(f"/api/face/captures?camera={cams[0]}").json()
    assert r["total"] == 3 and "template" not in r["rows"][0] and "photo" not in r["rows"][0]
    img = face.get(f"/api/face/captures/{c['id']}/photo")
    assert img.status_code == 200 and img.content[:2] == b"\xff\xd8"
    assert face.get(f"/api/face/captures?camera={cams[0]}&kind=sem_cadastro").json()["total"] == 3
    assert face.get(f"/api/face/captures?camera={cams[0]}&kind=reconhecidas").json()["total"] == 0


@needs_models
@needs_video
def test_25_rosto_ruim_so_vira_captura_se_nao_vier_outro(face, cams, monkeypatch):
    from app.face import ajustes
    from app.face.pipeline import FacePipeline

    s = ajustes.get()
    # padrão: o que não serve para comparar não é salvo
    p = FacePipeline()
    with monkeypatch.context() as m:
        m.setattr(ajustes, "get", lambda force=False: {**s, "quality": {**s["quality"], "min_sharpness": 1e9}})
        st = _run(p, cams[0], [frame(SAME_A), frame(SAME_A + 0.1)])
        for t in st.tracks.values():
            t.last_seen -= 10
        p._sweep()
    assert st.stats["faces"] >= 1 and _caps(cams[0]) == []
    # com a opção ligada
    hard = {**s, "capture_low_quality": True, "quality": {**s["quality"], "min_sharpness": 1e9}}
    p = FacePipeline()
    with monkeypatch.context() as m:
        m.setattr(ajustes, "get", lambda force=False: hard)
        st = _run(p, cams[0], [frame(SAME_A), frame(SAME_A + 0.1)])
        assert _caps(cams[0]) == []                                      # espera um quadro melhor
        for t in st.tracks.values():
            t.last_seen -= 10
        p._sweep()                                                        # cena parada: fecha a passagem
    rows = _caps(cams[0])
    assert len(rows) == 1 and rows[0]["comparable"] == 0 and rows[0]["template"] is None
    cid = rows[0]["id"]
    assert face.post(f"/api/face/captures/{cid}/compare", json={"reason": "teste automatizado"}).status_code == 400
    # com um quadro bom na mesma passagem, a foto ruim é descartada
    with monkeypatch.context() as m:
        m.setattr(ajustes, "get", lambda force=False: hard)
        st = _run(p, cams[1], [frame(SAME_A)])
    _run(p, cams[1], [frame(SAME_A + 0.1)])
    for t in st.tracks.values():
        t.last_seen -= 10
    p._sweep()
    assert [r["comparable"] for r in _caps(cams[1])] == [1]
    # apagar as que já estavam guardadas: só as sem qualidade que ninguém conferiu
    from app import config, db
    assert face.get("/api/face/captures").json()["low_quality"] == 1
    db.execute("UPDATE face_captures SET status = 'confirmado' WHERE id = ?", (cid,))
    assert face.delete("/api/face/captures/low-quality").json() == {"removed": 0}
    db.execute("UPDATE face_captures SET status = '' WHERE id = ?", (cid,))
    assert face.delete("/api/face/captures/low-quality").json() == {"removed": 1}
    assert _caps(cams[0]) == [] and len(_caps(cams[1])) == 1
    assert not list(config.FACE_CAPTURES_DIR.rglob(f"{cams[0]}_*.vfi")), "a foto sai do disco junto"


@needs_models
@needs_video
def test_25b_costas_e_braco_nao_passam_por_rosto(face, cams, monkeypatch):
    """O detector às vezes marca cabelo, nuca ou roupa como rosto: a segunda conferência barra antes de salvar."""
    from app.face.pipeline import FacePipeline
    from app.face.servico import service

    img = frame(SAME_A)
    (a, *_) = service.analyze(img, embed=False)
    assert service.confirm(img, a.face.box)
    x1, y1, x2, y2 = a.face.box
    low = np.array([x1, y2 + (y2 - y1) * 0.6, x2, y2 + (y2 - y1) * 1.6], np.float32)      # o peito
    assert not service.confirm(img, low)
    p = FacePipeline()
    with monkeypatch.context() as m:
        m.setattr(service, "confirm", lambda image, box: False)
        st = _run(p, cams[0], [img, frame(SAME_A + 0.1)])
    assert _caps(cams[0]) == [] and st.stats["matches"] == 0 and st.rejected["não parece um rosto"] == 2


@needs_models
@needs_video
def test_25c_quem_vem_de_longe_nao_gasta_as_tentativas(face, cams, monkeypatch):
    """O rosto pequeno ou borrado não consome tentativa: quando a pessoa chega perto, a captura sai na hora."""
    from app import events
    from app.face import ajustes
    from app.face.pipeline import FacePipeline

    sent = []
    monkeypatch.setattr(events.bus, "publish", sent.append)
    s = ajustes.get()
    p = FacePipeline()
    with monkeypatch.context() as m:
        m.setattr(ajustes, "get", lambda force=False: {**s, "quality": {**s["quality"], "min_sharpness": 1e9}})
        st = _run(p, cams[0], [frame(SAME_A)] * (s["max_attempts"] + 5))
    assert _caps(cams[0]) == [] and sent == []
    _run(p, cams[0], [frame(SAME_A)])                                   # o primeiro quadro bom
    assert len(_caps(cams[0])) == 1
    assert sent[0]["kind"] == "face" and sent[0]["camera_id"] == cams[0]  # avisa a tela sem esperar


@needs_models
@needs_video
def test_25d_liberado_suspeito_e_bloqueado(face, cams):
    """As três categorias do cadastro: suspeito e bloqueado geram alerta forte, liberado não."""
    from app import db
    from app.face.pipeline import FacePipeline

    r = face.post("/api/persons", data={"name": "X", "list": "outra"}, files=[("photos", ("a.jpg", jpg(frame(SAME_A)), "image/jpeg"))])
    assert r.status_code == 400 and "Categoria" in r.json()["detail"]
    pid = enroll(face, "Pessoa da lista").json()["id"]
    for lst, etype, prio in (("suspeito", "rosto_bloqueado", "alta"), ("bloqueado", "rosto_bloqueado", "alta"),
                             ("conhecido", "rosto_conhecido", "media")):
        assert face.put(f"/api/persons/{pid}", json={"name": "Pessoa da lista", "list": lst}).status_code == 200
        _run(FacePipeline(), cams[0], [frame(SAME_A)])
        e = db.one("SELECT type, priority, data FROM events WHERE camera_id = ? ORDER BY id DESC LIMIT 1", (cams[0],))
        assert (e["type"], e["priority"]) == (etype, prio) and f'"{lst}"' in e["data"]
    assert face.put(f"/api/persons/{pid}", json={"list": "outra"}).status_code == 400
    assert face.delete(f"/api/persons/{pid}").status_code == 200


@needs_models
@needs_video
def test_26_comparar_cadastrar_e_achar_outras_passagens(face, cams):
    from app import db
    from app.face.pipeline import FacePipeline

    p = FacePipeline()
    _run(p, cams[0], [frame(SAME_A)])
    _run(p, cams[1], [frame(SAME_B)])
    _run(p, cams[1], [frame(OTHER)])
    a, b, other = _caps(cams[0])[0]["id"], _caps(cams[1])[0]["id"], _caps(cams[1])[1]["id"]
    body = {"reason": "Conferência do teste automatizado"}
    assert face.post(f"/api/face/captures/{a}/similar", json={"reason": "curto"}).status_code == 400
    r = face.post(f"/api/face/captures/{a}/similar", json=body).json()
    ids = [x["id"] for x in r["results"] if x["above_threshold"]]
    assert b in ids and a not in ids and other not in ids
    # cadastra pela captura e a outra passagem passa a ter candidata no cadastro
    r = face.post(f"/api/face/captures/{a}/person", data={"name": "Pessoa da captura"})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert face.get(f"/api/face/captures/{a}").json()["status"] == "confirmado"
    r = face.post(f"/api/face/captures/{b}/compare", json=body).json()
    assert r["candidates"][0]["person_id"] == pid and r["candidates"][0]["above_threshold"]
    r = face.post(f"/api/face/captures/{b}/review", json={"person_id": pid})
    assert r.status_code == 200 and r.json()["person"] == "Pessoa da captura" and r.json()["operator"] == "admin"
    r = face.post(f"/api/face/captures/{b}/review", json={"person_id": None}).json()
    assert r["status"] == "descartado" and r["person"] is None
    assert face.get(f"/api/face/captures?camera={cams[1]}&kind=sem_cadastro").json()["total"] == 3
    # já cadastrada: a passagem seguinte nasce com a pessoa sugerida e a ocorrência ligada
    db.execute("DELETE FROM face_captures WHERE id = ?", (b,))
    _run(FacePipeline(), cams[1], [frame(SAME_B)])
    c = _caps(cams[1])[-1]
    assert c["person_id"] == pid and c["match_id"] and c["similarity"] > 0.3
    assert face.get(f"/api/face/captures?camera={cams[1]}&kind=reconhecidas").json()["total"] == 1
    # busca por foto enviada também procura nas capturas
    r = face.post("/api/face/forensics", data=body, files={"photo": ("x.jpg", jpg(frame(SAME_A)), "image/jpeg")}).json()
    assert c["id"] in [x["id"] for x in r["captures"]]
    # eliminação do cadastro tira o vínculo e a assinatura
    assert face.delete(f"/api/persons/{pid}").status_code == 200
    c = db.one("SELECT person_id, template FROM face_captures WHERE id = ?", (c["id"],))
    assert c["person_id"] is None and c["template"] is None


@needs_models
@needs_video
def test_27_prazo_espaco_e_chave_das_capturas(face, cams):
    from app import api_operacao, config, db
    from app.face import ajustes, capturas
    from app.face.pipeline import FacePipeline

    p = FacePipeline()
    _run(p, cams[0], [frame(SAME_A)])
    _run(FacePipeline(), cams[0], [frame(SAME_B)])
    old, new = _caps(cams[0])
    assert face.post("/api/face/keys/rotate").json()["capturas"] >= 2
    assert face.get(f"/api/face/captures/{new['id']}/photo").content[:2] == b"\xff\xd8"
    db.execute("UPDATE face_captures SET ts = ts - 31 * 86400, company_id = NULL WHERE id = ?", (old["id"],))
    capturas.retention(time.time())
    assert [r["id"] for r in _caps(cams[0])] == [new["id"]]
    assert not (config.FACE_CAPTURES_DIR / old["photo"]).exists()
    # foto sem registro (backup restaurado) sai com o dia vencido; o backup não leva os registros
    orphan = config.FACE_CAPTURES_DIR / "20200101" / "1_1_aa.vfi"
    orphan.parent.mkdir()
    orphan.write_bytes(b"VFI1")
    capturas.retention(time.time())
    assert not orphan.parent.exists() and len(_caps(cams[0])) == 1
    b = api_operacao.make_backup("capturas", keep=50)
    with zipfile.ZipFile(api_operacao.BACKUP_DIR / b["name"]) as z:
        assert json.loads(z.read("backup.json"))["tabelas"]["face_captures"] == 0
    s = ajustes.get()
    try:
        ajustes.save({**s, "capture_storage_mb": 64})
        db.execute("UPDATE face_captures SET bytes = ? WHERE id = ?", (65 * 1048576, new["id"]))
        assert capturas.enforce_storage() >= 1
        assert _caps(cams[0]) == [] and not (config.FACE_CAPTURES_DIR / new["photo"]).exists()
    finally:
        ajustes.save(s)


@needs_models
@needs_video
def test_28_foto_vem_do_fluxo_principal(face, cams):
    """A análise roda na imagem menor; o rosto é recortado e comparado na imagem em alta resolução."""
    from app.face.pipeline import FacePipeline

    big = cv2.resize(frame(SAME_A), None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
    small = cv2.resize(frame(SAME_A), (384, 216))
    _run(FacePipeline(), cams[0], [small], {"min_face_px": 24})
    p = FacePipeline()
    st = _run(p, cams[1], [small], {"min_face_px": 24}, hd=big)
    q = [json.loads(_caps(c)[0]["quality"])["face_px"] for c in cams]
    assert q[1] > q[0] * 3, q
    box = st.boxes[0][1]
    assert box[2] <= 384 and box[3] <= 216                               # na tela, na escala da imagem analisada
    # modo "pessoas": a região da pessoa também é levada para a imagem grande
    p2 = FacePipeline()
    whole = np.array([box[0] - 30, box[1] - 15, box[2] + 30, 216], np.float32)
    _run(p2, cams[1], [small], {"mode": "pessoas"}, people=[(1, whole)], hd=big)
    assert json.loads(_caps(cams[1])[-1]["quality"])["face_px"] > q[0] * 3


@needs_models
@needs_video
def test_29_capturas_respeitam_camera_e_permissao(face, cams):
    from app.face.pipeline import FacePipeline

    for c in cams:
        _run(FacePipeline(), c, [frame(SAME_A)])
    seen, hidden = (_caps(c)[0]["id"] for c in cams)
    new_user(face, "cap_leitura", "leitura", PW, scope={"cameras": [cams[0]]})
    new_user(face, "cap_operador", "operador", PW, scope={"cameras": [cams[0]]})
    body = {"reason": "Conferência do teste automatizado"}
    try:
        login(face, "cap_operador", PW)
        r = face.get("/api/face/captures")
        assert r.status_code == 200 and {x["camera_id"] for x in r.json()["rows"]} == {cams[0]}
        assert face.get(f"/api/face/captures/{seen}/photo").status_code == 200
        r = face.post(f"/api/face/captures/{seen}/similar", json=body)
        assert r.status_code == 200 and hidden not in [x["id"] for x in r.json()["results"]]
        for path in ("", "/photo"):
            assert face.get(f"/api/face/captures/{hidden}{path}").status_code == 404
        assert face.post(f"/api/face/captures/{hidden}/compare", json=body).status_code == 404
        login(face, "cap_leitura", PW)
        assert face.post(f"/api/face/captures/{seen}/compare", json=body).status_code == 403
        assert face.delete(f"/api/face/captures/{seen}").status_code == 403
    finally:
        login(face, *ADMIN)
    assert face.delete(f"/api/face/captures/{seen}").status_code == 200
    assert face.get(f"/api/face/captures/{seen}").status_code == 404


@needs_models
@needs_video
def test_30_mesma_pessoa_fica_com_a_melhor_foto(face, cams):
    from app import config, db
    from app.face import capturas
    from app.face.pipeline import FacePipeline

    def later(st, seconds):
        st.tracks.clear()
        st.face_tracks.clear()
        for c in st.recent_caps:
            c.ts, c.visit_ts = c.ts - seconds, c.visit_ts - seconds

    p = FacePipeline()
    blurred = cv2.GaussianBlur(frame(SAME_A), (0, 0), 0.6)
    st = _run(p, cams[0], [blurred])
    first = _caps(cams[0])
    assert len(first) == 1
    # volta 10 minutos depois, com imagem melhor: a mesma captura, com a foto trocada
    later(st, 600)
    _run(p, cams[0], [frame(SAME_B)])
    (c,) = _caps(cams[0])
    assert c["id"] == first[0]["id"] and c["seen"] == 2 and c["score"] > first[0]["score"]
    assert c["photo"] != first[0]["photo"] and c["photo_ts"] > first[0]["photo_ts"]
    assert not (config.FACE_CAPTURES_DIR / first[0]["photo"]).exists()
    # volta com imagem pior: a foto boa continua
    later(st, 600)
    _run(p, cams[0], [blurred])
    assert [(r["photo"], r["seen"]) for r in _caps(cams[0])] == [(c["photo"], 3)]
    # outras pessoas não entram na captura dela
    _run(p, cams[0], [frame(OTHER)])
    assert len(_caps(cams[0])) == 3
    # depois do tempo de junção é outra captura
    later(st, 31 * 60)
    _run(p, cams[0], [frame(SAME_B)])
    assert len(_caps(cams[0])) == 4
    # captura excluída pelo operador: a próxima passagem é gravada de novo, não some junto
    capturas.delete("camera_id = ?", (cams[0],))
    later(st, 60)
    _run(p, cams[0], [frame(SAME_B)])
    (c,) = _caps(cams[0])
    # captura já conferida pelo operador: a foto não muda mais
    db.execute("UPDATE face_captures SET status = 'confirmado' WHERE id = ?", (c["id"],))
    capturas.improve(c["id"], time.time(), b"x", {"score": 1}, None, "m", "1", comparable=True)
    assert _caps(cams[0])[0]["photo"] == c["photo"]


@needs_models
@needs_video
def test_31_juntar_as_fotos_repetidas_ja_guardadas(face, cams):
    from app import config, db
    from app.face import ajustes
    from app.face.pipeline import FacePipeline

    def merge():
        assert face.post("/api/face/captures/merge").status_code == 200
        end = time.time() + 30
        while (j := face.get("/api/face/captures/merge").json())["running"] and time.time() < end:
            time.sleep(0.1)
        assert not j["running"] and not j["error"], j
        return j

    blurred = cv2.GaussianBlur(frame(SAME_A), (0, 0), 0.6)
    for f in (blurred, frame(SAME_A), frame(SAME_B), frame(OTHER)):      # pipelines novos: não lembram das anteriores
        _run(FacePipeline(), cams[0], [f])
    _run(FacePipeline(), cams[1], [frame(SAME_A)])
    rows = _caps(cams[0])
    assert len(rows) == 5
    # como as gravadas na 2.0.4: sem o momento da foto e com a nota antiga; uma delas sem qualidade para comparar
    db.execute("UPDATE face_captures SET photo_ts = NULL, score = 0.99 WHERE id = ?", (rows[0]["id"],))
    db.execute("UPDATE face_captures SET comparable = 0, template = NULL WHERE id = ?", (rows[0]["id"],))
    best = max(rows[1:3], key=lambda r: r["score"])
    j = merge()
    assert j["removed"] == 2
    left = _caps(cams[0])
    assert len(left) == 3 and len(_caps(cams[1])) == 1, "junta por câmera e não mistura pessoas"
    c = left[0]
    assert c["photo"] == best["photo"] and c["comparable"] == 1 and c["template"] and c["seen"] == 3
    assert c["ts"] == rows[0]["ts"] and c["last_ts"] >= rows[2]["ts"]
    assert len(list(config.FACE_CAPTURES_DIR.rglob(f"{cams[0]}_*.vfi"))) == 3
    assert merge()["removed"] == 0
    # as que o operador conferiu não são juntadas entre si, nem as de períodos distantes
    _run(FacePipeline(), cams[0], [frame(SAME_A)])
    new = _caps(cams[0])[-1]
    db.execute("UPDATE face_captures SET status = 'confirmado' WHERE id IN (?, ?)", (c["id"], new["id"]))
    assert merge()["removed"] == 0
    db.execute("UPDATE face_captures SET status = '' WHERE id IN (?, ?)", (c["id"], new["id"]))
    db.execute("UPDATE face_captures SET ts = ts - 7200, last_ts = ts - 7200 WHERE id = ?", (c["id"],))
    assert merge()["removed"] == 0
    assert db.one("SELECT 1 FROM audit WHERE action = 'face_capturas_juntadas'")
    # só quem configura o módulo apaga em lote (o operador não); o tempo de junção é validado
    new_user(face, "cap_op2", "operador", PW)
    try:
        login(face, "cap_op2", PW)
        assert face.post("/api/face/captures/merge").status_code == 403
    finally:
        login(face, *ADMIN)
    with pytest.raises(ValueError):
        ajustes.validate({**ajustes.get(), "capture_merge_min": 0})
