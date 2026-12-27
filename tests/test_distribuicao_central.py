"""D4 — distribuição de câmeras na Central.

* Planejamento (função pura): servidor cheio recusa; ninguém passa do limite de câmeras nem do teto da IA (com a
  reserva); capacidade não medida não recebe câmera com analíticos; prioridade alta primeiro; IA acima do teto.
* Central com PostgreSQL de verdade e servidores simulados (as mensagens que o canal entregaria): transferência
  manual com a configuração cifrada no banco; servidor cheio recusa; queda de servidor redistribui no modo
  automático sem passar dos limites; destino que recusa (licença) não é tentado de novo; falha de IA (placa de vídeo)
  no modo assistido vira sugestão, que aplicada vira transferência.
"""
from __future__ import annotations

import json
import uuid

import pytest

from apoio_central import _csr, _token, central, cweb, instalacao, postgres  # noqa: F401
from central.distribuicao import Camera, Servidor, excesso_de_ia, motivo_recusa, planejar


# ====================================================================== planejamento (sem banco)
def test_servidor_cheio_recusa():
    cheio = Servidor("a", "A", max_cameras=2, cameras=2, capacidade=50)
    assert "servidor cheio" in motivo_recusa(cheio, Camera("c"), 0.2)
    assert "não definido" in motivo_recusa(Servidor("b", "B", max_cameras=None), Camera("c"), 0.2)
    assert "fora do ar" in motivo_recusa(Servidor("b", "B", online=False, max_cameras=9), Camera("c"), 0.2)
    assert "função de vídeo" in motivo_recusa(Servidor("b", "B", video=False, max_cameras=9), Camera("c"), 0.2)
    plano = planejar([Camera("c", "Portão", servidor="x")], [cheio], 0.2)
    assert not plano.movimentos and "servidor cheio" in plano.sem_lugar[0][1]


def test_ia_capacidade_medida_e_reserva():
    so_video = Servidor("b", "B", max_cameras=10, capacidade=0)   # IA sem medição
    assert motivo_recusa(so_video, Camera("v"), 0.2) is None                    # câmera só de vídeo: pode
    assert "não medida" in motivo_recusa(so_video, Camera("i", carga=2), 0.2)   # com analíticos: não
    medido = Servidor("c", "C", max_cameras=10, capacidade=10, carga=6)
    assert motivo_recusa(medido, Camera("i", carga=2), 0.2) is None            # 8 <= 10 * 0,8
    assert "sem folga" in motivo_recusa(medido, Camera("i", carga=2.5), 0.2)   # 8,5 > 8
    assert "indisponível" in motivo_recusa(Servidor("d", "D", max_cameras=9, capacidade=10, ia_estado="falhou"),
                                           Camera("i", carga=1), 0.2)


def test_redistribui_sem_passar_dos_limites_e_prioridade_primeiro():
    srvs = [Servidor("b", "B", max_cameras=3, cameras=1, capacidade=10, carga=0),
            Servidor("c", "C", max_cameras=2, cameras=0, capacidade=5, carga=0)]
    cams = [Camera(f"k{i}", f"Câmera {i}", servidor="a", carga=2, prioridade="baixa") for i in range(5)]
    cams.append(Camera("vip", "Entrada", servidor="a", carga=3, prioridade="alta"))
    plano = planejar(cams, srvs, 0.2)
    assert plano.movimentos[0][0].uid == "vip"                     # a mais importante primeiro
    por_destino: dict[str, list[Camera]] = {}
    for cam, s in plano.movimentos:
        por_destino.setdefault(s.uid, []).append(cam)
    for s in srvs:   # nenhum destino passa do limite de câmeras nem do teto da IA (capacidade x 0,8)
        novas = por_destino.get(s.uid, [])
        assert s.cameras + len(novas) <= s.max_cameras
        assert s.carga + sum(c.carga for c in novas) <= s.capacidade * 0.8 + 1e-9
    assert len(plano.movimentos) + len(plano.sem_lugar) == len(cams)
    assert plano.sem_lugar and all(c.prioridade == "baixa" for c, _ in plano.sem_lugar)
    # o servidor de origem e os destinos a evitar ficam de fora
    p2 = planejar([Camera("x", servidor="b")], srvs, 0.2, evitar={"x": {"c"}})
    assert not p2.movimentos and p2.sem_lugar


def test_ia_acima_do_teto_libera_as_de_menor_prioridade():
    srv = Servidor("a", "A", max_cameras=10, capacidade=10, carga=12, ia_estado="so_processador")
    cams = [Camera("alta", carga=4, prioridade="alta"), Camera("b1", carga=3, prioridade="baixa"),
            Camera("n1", carga=3, prioridade="normal"), Camera("fixa", carga=2, prioridade="baixa", fixa=True)]
    saem = excesso_de_ia(cams, srv, 0.2)
    assert [c.uid for c in saem] == ["b1", "n1"]      # 12 - 3 = 9 > 8; 9 - 3 = 6 <= 8; a fixa nunca sai
    assert excesso_de_ia(cams, Servidor("a", capacidade=20, carga=12), 0.2) == []


# ====================================================================== Central com banco
SENHA = "SenhaDaCamera#123"


def _servidor(c, inst, nome, max_cameras=None, capacidade=0.0, ia_estado="ok"):
    uid = str(uuid.uuid4())
    _, csr = _csr(uid)
    c.registrar({"token": _token(c.criar_codigo(inst, "teste")["codigo"]), "csr_pem": csr, "servidor_uid": uid,
                 "nome": nome})
    c.banco.executar("UPDATE servidores SET funcoes = %s WHERE uid = %s", (["video", "gravacao", "ia"], uid))
    _metricas(c, uid, capacidade, ia_estado)
    if max_cameras is not None:
        c.distribuicao.definir_limites(uid, max_cameras, "teste")
    return uid


def _metricas(c, uid, capacidade, ia_estado="ok"):
    c.metricas(uid, {"cpu": 10, "ram": 20, "disco": 30, "capacidade_ia": capacidade, "capacidade_origem": "medida",
                     "ia_estado": ia_estado, "demanda_ia": 0})


def _cam(nome, carga=0.0, prioridade="normal", transferida_para=""):
    return {"uid": str(uuid.uuid4()), "nome": nome, "ativa": not transferida_para, "online": True, "grava": True,
            "ia": carga > 0, "carga": carga, "transferida_para": transferida_para,
            "tarefas": [{"analitico": "deteccao", "prioridade": prioridade, "ritmo": carga, "estado": "rodando"}]
            if carga else []}


def _anunciar(c, uid, cams):
    """O que o servidor manda: inventário e configurações completas (com senha)."""
    from app.protocolo import agente_pb2 as pb

    c.inventario(uid, {"cameras": cams})
    c.configs(uid, pb.ConfigCameras(completo=True, cameras=[
        pb.ConfigCamera(uid=k["uid"], json=json.dumps({"name": k["nome"], "enabled": 1,
                                                        "main_url": f"rtsp://admin:{SENHA}@10.0.0.9/{k['nome']}"}),
                        hash="h" + k["uid"][:8]) for k in cams if k["ativa"]]))


def _cmd(c, uid, tipo):
    return c.banco.todos("SELECT id, dados FROM comandos WHERE servidor_uid = %s AND tipo = %s AND concluido_em IS NULL "
                         "ORDER BY criado", (uid, tipo))


def _onde(c, cuid):
    r = c.banco.um("SELECT servidor_uid FROM cameras WHERE uid = %s", (cuid,))
    return str(r["servidor_uid"]) if r and r["servidor_uid"] else None


@pytest.fixture(scope="module")
def inst_d4(central):
    c = central["central"]
    r = c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Distribuição (teste)') RETURNING uid")
    return str(r["uid"])


def test_transferencia_manual_config_cifrada_e_servidor_cheio(central, inst_d4):
    c = central["central"]
    a = _servidor(c, inst_d4, "srv-a", max_cameras=10, capacidade=20)
    b = _servidor(c, inst_d4, "srv-b", max_cameras=1, capacidade=0)      # IA não medida
    k1, k2 = _cam("Portaria", carga=4), _cam("Pátio")
    _anunciar(c, a, [k1, k2])
    assert _onde(c, k1["uid"]) == a
    # a senha da câmera nunca fica legível no banco da Central
    blob = c.banco.um("SELECT config_cifrada FROM cameras WHERE uid = %s", (k2["uid"],))["config_cifrada"]
    assert SENHA.encode() not in bytes(blob)
    d = c.distribuicao
    from central.distribuicao import ErroDistribuicao

    with pytest.raises(ErroDistribuicao, match="não medida"):     # câmera com analíticos para IA sem medição
        d.transferir(k1["uid"], b, "teste", "admin")
    t = d.transferir(k2["uid"], b, "teste", "admin")
    assert t["estado"] == "importando"
    (imp,) = _cmd(c, b, "camera.importar")
    assert SENHA not in json.dumps(imp["dados"])                   # o comando também guarda só o cifrado
    enviado = d.para_envio("camera.importar", imp["dados"])        # aberto só na hora de mandar pelo canal mTLS
    assert SENHA in enviado["config"]["main_url"] and enviado["origem"] == "srv-a"
    with pytest.raises(ErroDistribuicao, match="em andamento|cheio"):
        d.transferir(k2["uid"], b, "de novo", "admin")
    # o destino confirmou: o catálogo aponta para ele e a origem recebe o pedido de desligar
    c.comando_concluido(b, str(imp["id"]), True, "câmera recebida", {"id": 7})
    assert _onde(c, k2["uid"]) == b
    (lib,) = _cmd(c, a, "camera.liberar")
    assert lib["dados"]["uid"] == k2["uid"] and lib["dados"]["destino"] == "srv-b"
    # antes de a origem desligar, o inventário dela ainda mostra a câmera ligada: não toma a câmera de volta
    _anunciar(c, a, [k1, k2])
    assert _onde(c, k2["uid"]) == b
    c.comando_concluido(a, str(lib["id"]), True, "câmera desligada")
    c.comando_concluido(a, str(lib["id"]), True, "repetida")       # resposta repetida não faz nada
    assert d.transferencia(t["id"])["estado"] == "concluida"
    _anunciar(c, a, [k1, {**k2, "ativa": False, "transferida_para": "srv-b"}])
    _anunciar(c, b, [k2])
    assert _onde(c, k2["uid"]) == b
    # servidor cheio (1 de 1) recusa a próxima
    k3 = _cam("Doca")
    _anunciar(c, a, [k1, {**k2, "ativa": False, "transferida_para": "srv-b"}, k3])
    with pytest.raises(ErroDistribuicao, match="servidor cheio"):
        d.transferir(k3["uid"], b, "teste", "admin")
    destinos = {x["nome"]: x["recusa"] for x in d.destinos(k3["uid"])}
    assert "servidor cheio" in destinos["srv-b"]
    # a câmera religada à mão na origem (ativa nos dois) abre alerta
    _anunciar(c, a, [k1, k2, k3])
    assert c.banco.um("SELECT 1 FROM alertas WHERE servidor_uid = %s AND tipo = 'camera_duplicada' AND "
                      "resolvido_em IS NULL", (a,))
    assert _onde(c, k2["uid"]) == b


def test_inventario_antigo_durante_a_troca_nao_toma_a_camera_de_volta(central, inst_d4):
    """O destino confirmou e a câmera já é dele no catálogo, mas a transferência ainda não passou a 'liberando': um
    inventário da origem montado antes chega nesse instante. A câmera continua no destino e não some do catálogo."""
    c = central["central"]
    d = c.distribuicao
    a, b = _servidor(c, inst_d4, "corrida-a", 10), _servidor(c, inst_d4, "corrida-b", 10)
    k = _cam("Cam corrida")
    _anunciar(c, a, [k])
    t = d.transferir(k["uid"], b, "teste", "admin")
    assert d.transferencia(t["id"])["estado"] == "importando"
    c.banco.executar("UPDATE cameras SET servidor_uid = %s WHERE uid = %s", (b, k["uid"]))
    c.inventario(a, {"cameras": [k]})
    assert _onde(c, k["uid"]) == b
    c.inventario(a, {"cameras": [{**k, "ativa": False, "transferida_para": "corrida-b"}]})
    assert _onde(c, k["uid"]) == b


def test_queda_redistribui_automatico_sem_passar_do_limite_e_recusa_do_destino(central):
    c = central["central"]
    inst = str(c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Queda (teste)') RETURNING uid")["uid"])
    a = _servidor(c, inst, "q-a", max_cameras=10, capacidade=30)
    b = _servidor(c, inst, "q-b", max_cameras=3, capacidade=10)     # teto da IA: 10 x 0,8 = 8 análises/s
    vip, normal, baixa = _cam("Entrada", 5, "alta"), _cam("Corredor", 3, "normal"), _cam("Muro", 2, "baixa")
    video = _cam("Estoque")
    _anunciar(c, a, [vip, normal, baixa, video])
    d = c.distribuicao
    d.definir_modo(inst, "automatico", 0.2, 1, "admin")
    # nada a fazer com o servidor no ar
    assert d.vigiar()["transferencias"] == 0
    # o servidor A cai: além da tolerância, a Central redistribui
    c.banco.executar("UPDATE servidores SET conectado = FALSE, ultimo_contato = now() - interval '10 minutes' "
                     "WHERE uid = %s", (a,))
    r = d.vigiar()
    assert r["transferencias"] == 3 and r["sem_lugar"] == 1
    assert len(_cmd(c, b, "camera.importar")) == 3
    ts = c.banco.todos("SELECT camera_uid, estado FROM transferencias WHERE instalacao_uid = %s", (inst,))
    ids = {str(x["camera_uid"]) for x in ts}
    # IA: 5 + 3 = 8, no teto; a só de vídeo ocupa a 3ª vaga; a de prioridade baixa não cabe (nem IA nem vaga)
    assert ids == {vip["uid"], normal["uid"], video["uid"]}
    srv_b = next(s for s in d.servidores(inst) if s["uid"] == b)
    assert srv_b["cameras"] <= 3 and srv_b["carga"] <= 8 + 1e-9
    al = c.banco.um("SELECT mensagem FROM alertas WHERE tipo = %s AND resolvido_em IS NULL", (f"sem_lugar:{inst}",))
    assert al and "sem servidor com folga" in al["mensagem"]
    # o ciclo seguinte não repete as que estão a caminho
    assert d.vigiar()["transferencias"] == 0
    # o destino recusa uma (licença cheia): falha, alerta e o destino não é tentado de novo para ela
    imp_vip = next(x for x in _cmd(c, b, "camera.importar") if d.para_envio("camera.importar", x["dados"])
                   ["config"]["name"] == "Entrada")
    c.comando_concluido(b, str(imp_vip["id"]), False, "limite de câmeras da licença atingido")
    t = c.banco.um("SELECT estado, detalhe FROM transferencias WHERE cmd_importar = %s", (imp_vip["id"],))
    assert t["estado"] == "falhou" and "licença" in t["detalhe"]
    assert c.banco.um("SELECT 1 FROM alertas WHERE servidor_uid = %s AND tipo = %s AND resolvido_em IS NULL",
                      (b, f"transferencia:{vip['uid']}"))
    # a vaga que sobrou vai para a que antes não cabia; a recusada fica de fora (sem lugar, com alerta)
    r = d.vigiar()
    assert r["transferencias"] == 1 and r["sem_lugar"] == 1
    assert c.banco.um("SELECT 1 FROM transferencias WHERE camera_uid = %s AND destino_uid = %s AND estado = "
                      "'importando'", (baixa["uid"], b))
    assert not c.banco.um("SELECT 1 FROM transferencias WHERE camera_uid = %s AND estado = 'importando'", (vip["uid"],))
    assert _onde(c, vip["uid"]) == a
    # a outra chega: catálogo no destino, liberar fica esperando a origem fora do ar
    imp_n = next(x for x in _cmd(c, b, "camera.importar") if d.para_envio("camera.importar", x["dados"])
                 ["config"]["name"] == "Corredor")
    c.comando_concluido(b, str(imp_n["id"]), True, "ok")
    assert _onde(c, normal["uid"]) == b and len(_cmd(c, a, "camera.liberar")) == 1


def test_falha_de_ia_no_modo_assistido_vira_sugestao(central):
    c = central["central"]
    inst = str(c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Placa de vídeo (teste)') RETURNING uid")["uid"])
    a = _servidor(c, inst, "g-a", max_cameras=10, capacidade=20)
    b = _servidor(c, inst, "g-b", max_cameras=10, capacidade=20)
    ia1, ia2, so_video = _cam("Rampa", 4), _cam("Garagem", 3), _cam("Hall")
    _anunciar(c, a, [ia1, ia2, so_video])
    d = c.distribuicao
    d.definir_modo(inst, "assistido", 0.2, 1, "admin")
    # a placa de vídeo do servidor A falhou e a IA não voltou
    _metricas(c, a, 20, "falhou")
    d.vigiar()
    assert c.banco.um("SELECT ia_problema_desde FROM servidores WHERE uid = %s", (a,))["ia_problema_desde"]
    c.banco.executar("UPDATE servidores SET ia_problema_desde = now() - interval '5 minutes' WHERE uid = %s", (a,))
    r = d.vigiar()
    assert r["transferencias"] == 0 and r["sugestoes"] == 2          # assistido: só sugere
    painel = d.painel(inst)
    sug = {s["camera"]: s for s in painel["sugestoes"]}
    assert set(sug) == {"Rampa", "Garagem"} and all(s["destino"] == "g-b" for s in sug.values())
    assert d.vigiar()["sugestoes"] == 2 and len(d.painel(inst)["sugestoes"]) == 2   # não duplica
    d.descartar_sugestao(sug["Garagem"]["id"], "admin")
    t = d.aplicar_sugestao(sug["Rampa"]["id"], "admin")
    assert t["estado"] == "importando" and t["destino_nome"] == "g-b"
    # a IA voltou: a sugestão que sobrou (recriada pelo ciclo) vence
    _metricas(c, a, 20, "ok")
    d.vigiar()
    assert not d.painel(inst)["sugestoes"]
    # câmera fixa nunca entra no plano automático
    d.fixar(ia2["uid"], True, "admin")
    _metricas(c, a, 20, "remota_indisponivel")
    c.banco.executar("UPDATE servidores SET ia_problema_desde = now() - interval '5 minutes' WHERE uid = %s", (a,))
    d.vigiar()
    assert [s["camera"] for s in d.painel(inst)["sugestoes"]] == []   # Rampa já em transferência, Garagem fixa


def test_api_das_telas(central, cweb):
    c = central["central"]
    inst = str(c.banco.um("INSERT INTO instalacoes (nome) VALUES ('Telas (teste)') RETURNING uid")["uid"])
    a = _servidor(c, inst, "t-a", max_cameras=4, capacidade=12)
    b = _servidor(c, inst, "t-b")
    k = _cam("Recepção", 2, "alta")
    _anunciar(c, a, [k])
    mapa = {i["nome"]: i for i in cweb.get("/api/mapa").json()}["Telas (teste)"]
    srv = {s["nome"]: s for s in mapa["servidores"]}
    assert srv["t-a"]["cameras"] == 1 and srv["t-a"]["max_cameras"] == 4 and srv["t-a"]["capacidade"] == 12
    assert [x["nome"] for x in srv["t-a"]["cameras_lista"]] == ["Recepção"]
    cams = cweb.get(f"/api/cameras?instalacao={inst}").json()
    assert cams[0]["tem_config"] and "config_cifrada" not in cams[0]
    tarefas = cweb.get(f"/api/tarefas?instalacao={inst}").json()
    assert tarefas[0]["analitico"] == "deteccao" and tarefas[0]["servidor"] == "t-a"
    # sem limite definido, t-b não pode receber; com limite, pode (câmera com IA: capacidade não medida recusa)
    dest = {x["nome"]: x["recusa"] for x in cweb.get(f"/api/cameras/{k['uid']}/destinos").json()}
    assert "não definido" in dest["t-b"]
    assert cweb.put(f"/api/servidores/{b}/limites", json={"max_cameras": 5}).status_code == 200
    r = cweb.post(f"/api/cameras/{k['uid']}/transferir", json={"destino": b})
    assert r.status_code == 409 and "não medida" in r.json()["detail"]
    # ritmo vira comando para o servidor dono da câmera
    r = cweb.post(f"/api/cameras/{k['uid']}/ritmo", json={"analitico": "placas", "ritmo": 1.5})
    assert r.status_code == 200
    (cmd,) = _cmd(c, a, "camera.ritmo")
    assert cmd["dados"] == {"uid": k["uid"], "analitico": "placas", "ritmo": 1.5}
    assert cweb.post(f"/api/cameras/{k['uid']}/ritmo", json={"analitico": "x", "ritmo": 1}).status_code == 422
    # modo e sugestões
    assert cweb.put(f"/api/distribuicao/{inst}", json={"modo": "assistido", "reserva": 0.3, "tolerancia_min": 3}
                    ).json()["modo"] == "assistido"
    assert cweb.put(f"/api/distribuicao/{inst}", json={"modo": "x"}).status_code == 422
    p = cweb.get(f"/api/distribuicao/{inst}").json()
    assert p["config"]["reserva"] == 0.3 and len(p["servidores"]) == 2
    assert cweb.post(f"/api/sugestoes/{uuid.uuid4()}/aplicar").status_code == 404
