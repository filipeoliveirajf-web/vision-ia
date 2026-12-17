"""Vision Vehicle Intelligence: cor, qualidade, modelos ONNX reais, fila, cruzamento com o cadastro, Re-ID e segurança.

O modelo ONNX usado nos testes é um classificador MÍNIMO gerado aqui (pesos fixos, 4 classes) para provar o
caminho completo: instalar pacote → validar → carregar → inferir → camadas de confiança → gravar. Ele NÃO é um
modelo de marca/modelo real e nunca é distribuído com o produto.
"""
import hashlib
import io
import json
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import cv2
import numpy as np
import pytest

from conftest import ADMIN, login, new_user

PW = "Senha2026ok"
LABELS = ["Fiat|Argo|Geração 1", "Fiat|Mobi|", "Volkswagen|Gol|G5", "Volkswagen|Gol|G6"]


# ------------------------------------------------------------------ imagens sintéticas
def car_image(bgr, w=320, h=200, seed=1, bright=1.0, noise=6.0, night=False):
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), (95, 95, 95), np.uint8)
    img[int(h * .40):int(h * .86), int(w * .03):int(w * .97)] = bgr           # lataria
    img[int(h * .12):int(h * .40), int(w * .20):int(w * .80)] = (70, 60, 50)   # vidros
    for cx in (int(w * .22), int(w * .78)):
        cv2.circle(img, (cx, int(h * .88)), int(h * .11), (20, 20, 20), -1)    # rodas
    cv2.rectangle(img, (int(w * .04), int(h * .5)), (int(w * .14), int(h * .6)), (200, 255, 255), -1)   # farol
    cv2.rectangle(img, (int(w * .40), int(h * .60)), (int(w * .60), int(h * .68)), (230, 230, 230), -1)  # placa
    f = img.astype(np.float32) * bright
    # gradiente de luz horizontal (sol de um lado)
    f *= np.linspace(0.85, 1.1, w, dtype=np.float32)[None, :, None]
    f += rng.normal(0, noise, f.shape)
    if night:
        f *= 0.18
    return np.clip(f, 0, 255).astype(np.uint8)


COLORS_BGR = {"branco": (232, 232, 232), "preto": (28, 28, 30), "prata": (172, 172, 175), "cinza": (110, 110, 112),
              "vermelho": (35, 35, 185), "azul": (175, 75, 35), "verde": (65, 135, 45), "amarelo": (45, 215, 230),
              "marrom": (35, 65, 100), "bege": (175, 200, 215), "laranja": (35, 120, 235)}


def test_cor_da_carroceria_com_variacao_de_luz_ruido_e_vidros():
    from app.ai import vehicles as ai

    ok = total = 0
    for name, bgr in COLORS_BGR.items():
        for seed, bright in ((1, 1.0), (2, 0.92), (3, 1.08)):
            r = ai.body_color(car_image(bgr, seed=seed, bright=bright))
            total += 1
            ok += r["name"] == name
            assert r["conf"] > 0.45, (name, r)
    assert ok / total >= 0.9, f"acerto de cor {ok}/{total}"


def test_cor_de_noite_perde_confianca_e_nao_inventa_cor_viva():
    from app.ai import vehicles as ai

    day = ai.body_color(car_image(COLORS_BGR["vermelho"]))
    night = ai.body_color(car_image(COLORS_BGR["vermelho"], night=True))
    assert night["low_light"] is True and day["low_light"] is False
    assert night["conf"] < day["conf"] * 0.8


def test_qualidade_escolhe_quadro_nitido_inteiro_e_grande():
    from app.ai import vehicles as ai

    sharp = car_image(COLORS_BGR["azul"], w=480, h=300)
    blur = cv2.GaussianBlur(sharp, (0, 0), 6)
    small = cv2.resize(sharp, (60, 38))
    frame = (1280, 720)
    box = (100, 100, 580, 400)
    qs = ai.crop_quality(sharp, box, (720, 1280, 3))
    assert qs > ai.crop_quality(blur, box, (720, 1280, 3))
    assert qs > ai.crop_quality(small, (100, 100, 160, 138), (720, 1280, 3))
    assert qs > ai.crop_quality(sharp, (0, 100, 480, 400), (720, 1280, 3))   # cortado na borda
    del frame


def test_descritor_de_aparencia_distingue_veiculos():
    from app.ai import vehicles as ai

    a1 = ai.basic_descriptor(car_image(COLORS_BGR["azul"], seed=1))
    a2 = ai.basic_descriptor(car_image(COLORS_BGR["azul"], seed=7, bright=0.9))
    b = ai.basic_descriptor(car_image(COLORS_BGR["vermelho"], seed=3))
    assert ai.similarity(a1, a2) > 0.93 > ai.similarity(a1, b) + 0.05
    assert ai.similarity(a1, a1) > 0.999


# ------------------------------------------------------------------ pacote de modelo ONNX
def tiny_onnx(k=12.0) -> bytes:
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    w = np.zeros((3, 4), np.float32)
    w[0, 0] = k          # vermelho → Argo
    w[1, 1] = k          # verde → Mobi
    w[2, 2] = k          # azul → Gol G5
    w[2, 3] = 0.9 * k    # azul → Gol G6 (quase tão forte: geração incerta, modelo certo)
    nodes = [helper.make_node("GlobalAveragePool", ["x"], ["g"]), helper.make_node("Flatten", ["g"], ["f"], axis=1),
             helper.make_node("MatMul", ["f", "W"], ["m"]), helper.make_node("Add", ["m", "b"], ["y"])]
    graph = helper.make_graph(nodes, "tiny",
                              [helper.make_tensor_value_info("x", TensorProto.FLOAT, ["N", 3, 32, 32])],
                              [helper.make_tensor_value_info("y", TensorProto.FLOAT, ["N", 4])],
                              [numpy_helper.from_array(w, "W"), numpy_helper.from_array(np.zeros(4, np.float32), "b")])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.checker.check_model(model)
    return model.SerializeToString()


def package(version="1.0", labels=LABELS, task="vmmr", **over) -> bytes:
    blob = tiny_onnx()
    manifest = {"task": task, "id": "teste-vmmr", "name": "Classificador de teste", "version": version,
                "license": "MIT (somente teste)", "input": {"size": [32, 32], "mean": [0, 0, 0], "std": [1, 1, 1], "scale": 255.0},
                "output": "logits", "labels": labels, "sha256": hashlib.sha256(blob).hexdigest()}
    manifest.update(over)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        z.writestr("model.onnx", blob)
    return buf.getvalue()


def solid(bgr):
    return np.full((120, 200, 3), bgr, np.uint8)


@pytest.fixture(scope="module")
def vm(app_client, full_license):
    from app import db

    login(app_client, *ADMIN)
    cams = []
    for i in range(3):
        r = app_client.post("/api/cameras", json={"name": f"Veic {i + 1}", "main_url": f"rtsp://192.0.2.9{i}/x", "record": False})
        cams.append(r.json()["id"])
    new_user(app_client, "op_veic", "operador")
    new_user(app_client, "sup_veic", "supervisor")
    new_user(app_client, "ana_veic", "analista")
    db.execute("DELETE FROM vehicle_sightings")
    return {"cams": cams}


def test_pacote_invalido_e_instalacao_valida(app_client, vm):
    from app.ai import vehicles as ai

    login(app_client, *ADMIN)
    up = lambda data, **q: app_client.post("/api/veiculos-admin/modelos", files={"file": ("m.zip", data)}, params=q)  # noqa: E731
    assert up(b"nao e zip").status_code == 400
    bad = package(sha256="0" * 64)
    r = up(bad)
    assert r.status_code == 400 and "SHA-256" in r.json()["detail"]
    r = up(package(labels=LABELS[:3]))
    assert r.status_code == 400 and "classes" in r.json()["detail"]
    assert up(package(license="")).status_code == 400
    evil = io.BytesIO()
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../fora.txt", "x")
        z.writestr("manifest.json", "{}")
        z.writestr("model.onnx", b"x")
    assert up(evil.getvalue()).status_code == 400
    r = up(package(), activate="true")
    assert r.status_code == 200, r.text
    assert r.json()["key"] == "teste-vmmr@1.0"
    assert up(package()).status_code == 400                       # mesma versão: recusa
    assert ai.get_active()["vmmr"] == "teste-vmmr@1.0"
    inst = app_client.get("/api/veiculos-admin/modelos").json()["installed"]
    assert inst[0]["active"] and inst[0]["classes"] == 4 and len(inst[0]["sha256"]) == 64


def test_autoteste_do_pacote_roda_no_processo_de_ia(app_client, vm, monkeypatch):
    """O modelo novo é testado no processo de IA, nunca no servidor (um modelo defeituoso não derruba o servidor),
    e o processo de IA solta o modelo de teste antes de a pasta mudar de nome."""
    from app import config
    from app.ai import processo
    from app.ai import vehicles as ai

    assert config.AI_PROCESS
    def proibido(*a, **k):
        raise AssertionError("modelo carregado no servidor")
    monkeypatch.setattr(ai._Model, "__init__", proibido)
    pedidos = []
    original = processo.call
    monkeypatch.setattr(processo, "call", lambda name, *a, **k: (pedidos.append((name, a[0] if a else None)), original(name, *a, **k))[1])
    todos = processo.call_all   # soltar o modelo vai para todos os processos (um por placa de vídeo)
    monkeypatch.setattr(processo, "call_all", lambda name, *a, **k: (pedidos.append((name, a[0] if a else None)), todos(name, *a, **k))[1])
    login(app_client, *ADMIN)
    r = app_client.post("/api/veiculos-admin/modelos", files={"file": ("m.zip", package(version="1.1"))})
    assert r.status_code == 200, r.text
    tmp = str(ai.MODELS_DIR / "vmmr" / "teste-vmmr" / "1.1.tmp")
    assert ("veiculos.rodar", tmp) in pedidos and ("veiculos.esquecer", tmp) in pedidos
    assert original("veiculos.esquecer", tmp) is False                 # já tinha sido solto
    assert (ai.MODELS_DIR / "vmmr" / "teste-vmmr" / "1.1" / "model.onnx").exists()
    # Modelo que não roda: o erro vem do processo de IA e o pacote é recusado sem sobrar pasta
    r = app_client.post("/api/veiculos-admin/modelos", files={"file": ("m.zip", package(version="1.2", labels=LABELS[:3]))})
    assert r.status_code == 400 and "classes" in r.json()["detail"]
    assert not (ai.MODELS_DIR / "vmmr" / "teste-vmmr" / "1.2.tmp").exists()


def test_inferencia_camadas_de_confianca(app_client, vm):
    from app.ai import vehicles as ai

    th = {"high": 0.85, "medium": 0.60, "generation": 0.80}
    red = ai.predict_vmmr([solid((0, 0, 255))], th)[0]                   # BGR vermelho
    assert (red["make"], red["model"]) == ("Fiat", "Argo") and red["make_tier"] == "alta" and red["model_tier"] == "alta"
    assert red["generation"] == "Geração 1"
    blue = ai.predict_vmmr([solid((255, 0, 0))], th)[0]
    assert (blue["make"], blue["model"]) == ("Volkswagen", "Gol")
    assert blue["make_conf"] > 0.95 and blue["model_conf"] > 0.95
    assert blue["generation_conf"] < 0.80 and blue["generation_tier"] != "alta"    # G5 x G6: incerto
    dark = ai.predict_vmmr([solid((0, 0, 0))], th)[0]
    assert dark["make_tier"] == "baixa"
    # via serviço: baixa confiança vira "não identificado"; geração incerta nunca é afirmada
    from app.veiculos import service

    r = service.analyze_crop(solid((255, 0, 0)), "carro")
    assert r["make"] == "Volkswagen" and r["model"] == "Gol" and r["generation"] is None
    r = service.analyze_crop(solid((0, 0, 0)), "carro")
    assert r["make"] is None and r["model"] is None and r["tier"] == "baixa"
    assert r["vmmr_top"] and r["sources"]["make"].startswith("modelo_ia:teste-vmmr@1.0")


def test_versoes_ativar_e_remover(app_client, vm):
    login(app_client, *ADMIN)
    r = app_client.post("/api/veiculos-admin/modelos", files={"file": ("m.zip", package(version="2.0"))})
    assert r.status_code == 200
    assert app_client.delete("/api/veiculos-admin/modelos/vmmr/teste-vmmr@1.0").status_code == 400   # ativo
    assert app_client.post("/api/veiculos-admin/modelos/ativar", json={"task": "vmmr", "key": "teste-vmmr@2.0"}).status_code == 200
    assert app_client.delete("/api/veiculos-admin/modelos/vmmr/teste-vmmr@1.0").status_code == 200
    assert app_client.post("/api/veiculos-admin/modelos/ativar", json={"task": "vmmr", "key": "nao@existe"}).status_code == 400
    # volta para 1.0 não é possível (removida); instala de novo e ativa a 1.0 (reversão)
    assert app_client.post("/api/veiculos-admin/modelos", files={"file": ("m.zip", package(version="1.0"))}, params={"activate": "true"}).status_code == 200
    from app.ai import vehicles as ai

    assert ai.get_active()["vmmr"] == "teste-vmmr@1.0"


def test_testar_imagem_do_administrador(app_client, vm):
    login(app_client, *ADMIN)
    ok, buf = cv2.imencode(".jpg", car_image(COLORS_BGR["vermelho"]))
    r = app_client.post("/api/veiculos-admin/testar-imagem", files={"file": ("a.jpg", buf.tobytes())})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["color"] == "vermelho" and j["ms"] >= 0 and "vmmr_top" in j
    login(app_client, "op_veic", PW)
    assert app_client.post("/api/veiculos-admin/testar-imagem", files={"file": ("a.jpg", buf.tobytes())}).status_code == 403


# ------------------------------------------------------------------ cruzamento com o cadastro
def test_comparacao_com_cadastro():
    from app.veiculos import compare

    vis = {"make": "Volkswagen", "model": "Gol", "make_tier": "alta", "model_tier": "alta", "color": "branco",
           "color_conf": 0.95, "low_light": False}
    c = compare(vis, {"source": "api_externa", "make": "VOLKSWAGEN", "model": "GOL 1.6 MSI", "color": "BRANCA"})
    assert c["status"] == "compativel" and c["fields"]["cor"]["resultado"] == "compativel"
    c = compare(vis, {"model": "VW Gol", "color": "Preta"})
    assert c["status"] == "divergente" and c["fields"]["cor"]["resultado"] == "divergente"
    c = compare(vis, {"model": "Gol", "color": "Prata"})
    assert c["fields"]["cor"]["resultado"] == "proximo" and c["status"] == "compativel"     # branco x prata: confundível
    c = compare(vis, {"make": "Fiat", "model": "Argo", "color": "Branca"})
    assert c["status"] == "divergente" and c["fields"]["modelo"]["resultado"] == "divergente"
    assert compare({**vis, "low_light": True}, {"color": "Preta"})["status"] == "inconclusivo"
    low = {**vis, "make_tier": "baixa", "model_tier": "baixa"}
    assert compare(low, {"make": "Fiat", "model": "Argo"})["status"] == "inconclusivo"       # baixa confiança não conta
    assert compare(vis, None)["status"] == "sem_cadastro"


# ------------------------------------------------------------------ pipeline completo (fila, banco, imagens, API)
class FakeCam:
    def __init__(self, cid):
        self.camera_id, self.hd_source = cid, None


def _track(tid, box, label="carro", plate=None):
    from app.ai.tracker import Track

    t = Track(id=tid, label=label, box=np.array(box, float), score=0.9, first_seen=time.time(), last_seen=time.time(), hits=5)
    t.plate, t.plate_conf = plate, 0.93 if plate else 0.0
    return t


def scene(car_bgr, seed=1):
    frame = np.full((540, 960, 1 + 2), (110, 110, 110), np.uint8)
    car = car_image(car_bgr, w=420, h=260, seed=seed)
    frame[200:460, 250:670] = car
    return frame, (250, 200, 670, 460)


def wait_for(cond, timeout=12):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.1)
    return None


def enable(app_client, **kw):
    body = {"enabled": True, "cameras": [], "min_quality": 0.35, "max_analyses": 3, "fps_limit": 10,
            "max_pending_per_camera": 3, "workers": 1, "high": 0.85, "medium": 0.6, "generation": 0.8,
            "retention_days": 30, "store_images": True, "store_frame": True, "alert_divergence": True,
            "reid_possible": 0.8, "reid_probable": 0.9, "api_enabled": False}
    body.update(kw)
    r = app_client.put("/api/veiculos-admin/config", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_pipeline_ponta_a_ponta_com_divergencia_de_cadastro(app_client, vm):
    from app import db
    from app.veiculos import service

    login(app_client, *ADMIN)
    enable(app_client)
    cam = vm["cams"][0]
    # cadastro local diz: Volkswagen Gol PRETO; a imagem mostra um carro azul
    db.execute("INSERT INTO plates (plate, list, owner, created_at, model, color) VALUES (?,?,?,?,?,?)",
               ("VEH7K42", "permitida", "Cliente Teste", time.time(), "VW Gol", "Preta"))
    frame, box = scene(COLORS_BGR["azul"])
    # 1) veículo aparece sem placa: análise visual normal
    service.observe(FakeCam(cam), frame, [_track(901, box)])
    row = wait_for(lambda: db.one("SELECT * FROM vehicle_sightings WHERE camera_id = ? AND track_id = 901", (cam,)))
    assert row, f"a análise não chegou ao banco: {service.status()} {db.query('SELECT * FROM vehicle_failures')} states={[(k, s.best_q, s.analyses, s.pending) for k, s in service.states.items()]}"
    assert row["color"] == "azul" and row["category"] == "carro" and row["match_status"] is None
    assert row["crop_path"] and row["image_path"]
    sid = row["id"]
    # imagem cifrada em disco, legível só pela API
    from app.veiculos import IMAGES_DIR

    raw = (IMAGES_DIR / row["crop_path"]).read_bytes()
    assert raw.startswith(b"VIMG1") and b"\xff\xd8" not in raw[:20]
    img = app_client.get(f"/api/veiculos/{sid}/imagem")
    assert img.status_code == 200 and img.content[:2] == b"\xff\xd8"
    # 2) a placa é lida depois: o servidor cruza com o cadastro e abre conferência humana
    service.observe(FakeCam(cam), frame, [_track(901, box, plate="VEH7K42")])
    row = wait_for(lambda: (lambda r: r if r and r["match_status"] else None)(db.one("SELECT * FROM vehicle_sightings WHERE id = ?", (sid,))))
    assert row and row["plate"] == "VEH7K42" and row["match_status"] == "divergente"
    detail = json.loads(row["match_detail"])
    assert detail["fields"]["cor"]["visual"] == "azul" and detail["fields"]["cor"]["cadastro"] == "preto"
    ev = wait_for(lambda: db.one("SELECT * FROM events WHERE type = 'veiculo_divergencia' ORDER BY id DESC"))
    assert ev and "conferência humana" in ev["title"] and "fraude" not in ev["title"].lower()
    d = app_client.get(f"/api/veiculos/{sid}").json()
    assert d["match_status"] == "divergente" and d["sources"]["placa"] == "ocr_lpr" and d["sources"]["cor"] == "analise_de_pixels"
    assert d["registry"]["source"] == "cadastro_local" and d["camera_name"]
    assert d["color"]["value"] == "azul" and d["color"]["tier"] == "alta"


def test_busca_filtros_historico_e_revisao(app_client, vm):
    from app import db
    from app.veiculos import service

    login(app_client, *ADMIN)
    cam = vm["cams"][1]
    frame, box = scene(COLORS_BGR["vermelho"], seed=5)
    service.observe(FakeCam(cam), frame, [_track(910, box, plate="XYZ9K88")])
    wait_for(lambda: db.one("SELECT id FROM vehicle_sightings WHERE track_id = 910"))
    r = app_client.get("/api/veiculos", params={"color": "vermelho"}).json()
    assert r["total"] >= 1 and all(i["color"]["value"] == "vermelho" for i in r["items"])
    assert app_client.get("/api/veiculos", params={"plate": "xyz-9k88"}).json()["total"] >= 1
    assert app_client.get("/api/veiculos", params={"plate": "ZZZ0000"}).json()["total"] == 0
    assert app_client.get("/api/veiculos", params={"camera_id": cam, "category": "carro"}).json()["total"] >= 1
    assert app_client.get("/api/veiculos", params={"since": time.time() + 3600}).json()["total"] == 0
    f = app_client.get("/api/veiculos/filtros").json()
    assert "vermelho" in f["colors"] and "carro" in f["categories"]
    assert app_client.get("/api/veiculos/resumo").json()["total"] >= 2
    sid = db.one("SELECT id FROM vehicle_sightings WHERE track_id = 910")["id"]
    # mesma placa passa de novo: aparece no histórico
    service.observe(FakeCam(vm["cams"][2]), frame, [_track(911, box, plate="XYZ9K88")])
    sid2 = wait_for(lambda: (db.one("SELECT id FROM vehicle_sightings WHERE track_id = 911") or {}).get("id"))
    assert sid2 and app_client.get(f"/api/veiculos/{sid2}").json()["history"][0]["id"] == sid
    # revisão humana
    assert app_client.post(f"/api/veiculos/{sid}/revisao", json={"action": "corrigir"}).status_code == 400
    r = app_client.post(f"/api/veiculos/{sid}/revisao", json={"action": "corrigir", "color": "laranja", "note": "sol forte"})
    assert r.status_code == 200 and r.json()["review"] == "corrigido" and r.json()["correction"]["color"] == "laranja"
    assert app_client.post(f"/api/veiculos/{sid2}/revisao", json={"action": "confirmar"}).json()["review"] == "confirmado"
    acts = {a["action"] for a in app_client.get("/api/audit", params={"limit": 500}).json()["rows"]}
    assert {"veiculo_consulta", "veiculo_revisao", "veiculo_modelo"} <= acts


def test_reid_entre_cameras_nao_afirma_identidade(app_client, vm):
    from app import db
    from app.veiculos import service

    login(app_client, *ADMIN)
    db.execute("DELETE FROM vehicle_sightings")
    f1, b1 = scene(COLORS_BGR["azul"], seed=11)
    f2, b2 = scene(COLORS_BGR["azul"], seed=12)
    f3, b3 = scene(COLORS_BGR["vermelho"], seed=13)
    service.observe(FakeCam(vm["cams"][0]), f1, [_track(920, b1)])
    service.observe(FakeCam(vm["cams"][1]), f2, [_track(921, b2)])
    service.observe(FakeCam(vm["cams"][2]), f3, [_track(922, b3)])
    wait_for(lambda: db.one("SELECT COUNT(*) AS n FROM vehicle_sightings")["n"] == 3)
    ref = db.one("SELECT id FROM vehicle_sightings WHERE track_id = 920")["id"]
    login(app_client, "op_veic", PW)
    assert app_client.get(f"/api/veiculos/{ref}/semelhantes").status_code == 403          # operador não tem Re-ID
    login(app_client, "sup_veic", PW)
    r = app_client.get(f"/api/veiculos/{ref}/semelhantes").json()
    ids = {i["track_id"] for i in r["items"]}
    assert 921 in ids and 922 not in ids and 920 not in ids
    top = r["items"][0]
    assert top["level"] in ("possivel", "provavel") and top["similarity"] >= 0.8
    assert "não identidade" in r["notice"] and r["descriptor"] == "aparencia-basica@1"
    # placas diferentes lidas nos dois: nunca são o mesmo veículo
    db.execute("UPDATE vehicle_sightings SET plate = 'AAA1A11' WHERE track_id = 920")
    db.execute("UPDATE vehicle_sightings SET plate = 'BBB2B22' WHERE track_id = 921")
    assert 921 not in {i["track_id"] for i in app_client.get(f"/api/veiculos/{ref}/semelhantes").json()["items"]}


def test_permissoes_e_escopo(app_client, vm):
    from app import db

    sid = db.one("SELECT id FROM vehicle_sightings LIMIT 1")["id"]
    login(app_client, "op_veic", PW)
    assert app_client.get("/api/veiculos").status_code == 200
    assert app_client.post(f"/api/veiculos/{sid}/revisao", json={"action": "confirmar"}).status_code == 403
    assert app_client.get("/api/veiculos-admin/status").status_code == 403
    assert app_client.put("/api/veiculos-admin/config", json={}).status_code in (403, 422)
    login(app_client, "ana_veic", PW)
    assert app_client.get("/api/veiculos").status_code == 200
    # usuário restrito a uma câmera só vê registros dela
    login(app_client, *ADMIN)
    only = vm["cams"][1]
    new_user(app_client, "restr_veic", "operador", scope={"cameras": [only]})
    login(app_client, "restr_veic", PW)
    items = app_client.get("/api/veiculos").json()["items"]
    assert all(i["camera_id"] == only for i in items)
    other = db.one("SELECT id FROM vehicle_sightings WHERE camera_id != ?", (only,))
    if other:
        assert app_client.get(f"/api/veiculos/{other['id']}").status_code == 404
        assert app_client.get(f"/api/veiculos/{other['id']}/imagem").status_code == 404


def test_limite_por_camera_falhas_e_recuperacao(app_client, vm, monkeypatch):
    from app import db
    from app.ai import vehicles as ai
    from app.veiculos import service

    login(app_client, *ADMIN)
    enable(app_client, max_pending_per_camera=1, fps_limit=10, max_analyses=1)
    base_drop = service.metrics["dropped"]
    frame, box = scene(COLORS_BGR["verde"], seed=21)
    # falha de inferência: registrada, e o serviço continua vivo
    real = ai.body_color
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("falha simulada")
        return real(*a, **k)
    monkeypatch.setattr(ai, "body_color", boom)
    service.observe(FakeCam(vm["cams"][0]), frame, [_track(930, box)])
    assert wait_for(lambda: db.one("SELECT * FROM vehicle_failures WHERE error LIKE '%falha simulada%'"))
    f = app_client.get("/api/veiculos-admin/falhas").json()
    assert f and f[0]["stage"] in ("cor", "analise")
    # a falha é gravada antes de o trabalhador liberar a vaga da câmera: com limite de 1 pendente, o próximo
    # veículo só entra depois que a vaga volta (sem esta espera o teste falhava às vezes na CI)
    assert wait_for(lambda: service.pending.get(vm["cams"][0], 0) == 0)
    service.observe(FakeCam(vm["cams"][0]), frame, [_track(931, box)])
    assert wait_for(lambda: db.one("SELECT * FROM vehicle_sightings WHERE track_id = 931"))
    # fila lotada para uma câmera: descarta (não trava o vídeo)
    enable(app_client, max_pending_per_camera=1, fps_limit=10, max_analyses=3)
    gate = threading.Event()
    monkeypatch.setattr(ai, "body_color", lambda *a, **k: (gate.wait(5), real(*a, **k))[1])
    for tid in range(940, 946):
        service.observe(FakeCam(vm["cams"][1]), frame, [_track(tid, box)])
    assert service.metrics["dropped"] > base_drop
    gate.set()
    st = app_client.get("/api/veiculos-admin/status").json()
    assert st["service"]["workers"] >= 1 and st["service"]["failures"] >= 1
    assert "p95" in st["service"]["latency_ms"]


def test_so_reconhece_o_que_esta_na_lista_de_cameras_e_desligado(app_client, vm):
    from app.veiculos import service

    login(app_client, *ADMIN)
    enable(app_client, cameras=[vm["cams"][0]])
    assert service.active_for(vm["cams"][0]) and not service.active_for(vm["cams"][1])
    enable(app_client, enabled=False)
    assert not service.active_for(vm["cams"][0])


# ------------------------------------------------------------------ consulta externa (API contratada pelo cliente)
class _Api(BaseHTTPRequestHandler):
    hits = []

    def do_GET(self):  # noqa: N802
        _Api.hits.append((self.path, self.headers.get("Authorization")))
        if "ERR0000" in self.path:
            self.send_response(500)
            self.end_headers()
            return
        body = json.dumps({"dados": {"marca": "FIAT", "modelo": "ARGO DRIVE", "anoModelo": 2021, "cor": "Branca"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_consulta_externa_cache_chave_protegida_e_independencia(app_client, vm):
    from app import db
    from app.veiculos import get_config, service

    srv = HTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        login(app_client, *ADMIN)
        _Api.hits.clear()
        api = dict(api_enabled=True, api_url=f"http://127.0.0.1:{port}/v1/veiculo/{{placa}}", api_key="SEGREDO-123",
                   api_map={"make": "dados.marca", "model": "dados.modelo", "year_model": "dados.anoModelo", "color": "dados.cor"})
        cfg = enable(app_client, **api)
        # a chave nunca volta pela API nem aparece em claro no banco ou na auditoria
        assert cfg["registry_api"]["api_key"] == "" and cfg["registry_api"]["has_key"] is True
        stored = db.one("SELECT value FROM settings WHERE key = 'veiculos:config'")["value"]
        assert "SEGREDO-123" not in stored
        audit = json.dumps(app_client.get("/api/audit", params={"limit": 300}).json()["rows"])
        assert "SEGREDO-123" not in audit
        # endereço sem HTTPS (e que não seja desta máquina) é recusado
        base = {"enabled": True, "fps_limit": 2, "api_enabled": True, "api_url": "http://exemplo.com/{placa}"}
        assert app_client.put("/api/veiculos-admin/config", json=base).status_code == 400
        # teste do administrador: consulta, grava no cache e a segunda vez nem sai da máquina
        r = app_client.post("/api/veiculos-admin/testar-consulta", json={"plate": "QWE1R23"})
        assert r.status_code == 200 and r.json()["registry"]["model"] == "ARGO DRIVE"
        assert _Api.hits[-1][1] == "Bearer SEGREDO-123"
        n = len(_Api.hits)
        app_client.post("/api/veiculos-admin/testar-consulta", json={"plate": "QWE1R23"})
        assert len(_Api.hits) == n
        # API com erro: falha tratada, e a identificação visual continua funcionando
        assert app_client.post("/api/veiculos-admin/testar-consulta", json={"plate": "ERR0000"}).status_code == 502
        frame, box = scene(COLORS_BGR["azul"], seed=31)
        service.observe(FakeCam(vm["cams"][0]), frame, [_track(960, box, plate="ERR0000")])
        row = wait_for(lambda: db.one("SELECT * FROM vehicle_sightings WHERE track_id = 960"))
        assert row and row["color"] == "azul" and row["match_status"] == "sem_cadastro"
        # consulta em segundo plano completa o registro com o cadastro externo (placa válida)
        service.observe(FakeCam(vm["cams"][0]), frame, [_track(961, box, plate="QWE1R23")])
        row = wait_for(lambda: (lambda r: r if r and r["match_status"] == "divergente" else None)(db.one("SELECT * FROM vehicle_sightings WHERE track_id = 961")))
        assert row and row["match_status"] == "divergente"           # imagem azul × cadastro "Branca", Fiat Argo
        assert json.loads(row["registry"])["source"] == "api_externa"
        assert get_config()["registry_api"]["api_key"].startswith("enc.v1.")
    finally:
        srv.shutdown()


def test_retencao_apaga_registros_e_imagens(app_client, vm):
    from app import db
    from app.veiculos import IMAGES_DIR, cleanup

    login(app_client, *ADMIN)
    enable(app_client, retention_days=1)
    row = db.one("SELECT * FROM vehicle_sightings WHERE crop_path IS NOT NULL LIMIT 1")
    assert row
    old = time.time() - 5 * 86400
    db.execute("UPDATE vehicle_sightings SET ts_last = ?, ts_first = ? WHERE id = ?", (old, old, row["id"]))
    f = IMAGES_DIR / row["crop_path"]
    assert f.exists()
    db.execute("INSERT OR REPLACE INTO vehicle_registry_cache (plate, data, source, fetched_ts) VALUES (?,?,?,?)",
               ("RET0A00", "{}", "teste", time.time() - 400 * 86400))
    db.execute("INSERT OR REPLACE INTO vehicle_registry_cache (plate, data, source, fetched_ts) VALUES (?,?,?,?)",
               ("RET0A01", "{}", "teste", time.time()))
    cleanup()
    assert not f.exists() and not db.one("SELECT id FROM vehicle_sightings WHERE id = ?", (row["id"],))
    # cache vencido da consulta ao cadastro sai; o recente fica
    assert {r["plate"] for r in db.query("SELECT plate FROM vehicle_registry_cache WHERE plate LIKE 'RET0A0%'")} == {"RET0A01"}


def test_precisao_so_com_conferencia_humana(app_client, vm):
    login(app_client, *ADMIN)
    s = app_client.get("/api/veiculos-admin/status").json()
    assert "rate" in s["accuracy"] and "conferidas" in s["accuracy"]["note"]
    assert s["models"]["active"]["vmmr"].startswith("teste-vmmr")
    assert s["models"]["reid"] == "aparencia-basica@1" and "gpus" in s["hardware"]
