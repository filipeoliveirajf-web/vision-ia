"""Administração central de licenças do Vision IA (uso exclusivo do fornecedor).

Guarde a pasta do fornecedor (chave privada + registro de clientes) fora do repositório e com backup:
quem tem a chave privada consegue emitir licenças.

Comandos:
  gerar-chaves  --pasta PASTA
  emitir        --pasta PASTA --instalacao VIA-XXXX-XXXX-XXXX --cliente "Nome" [--documento CNPJ]
                --plano "Nome do plano" --modulos CORE,LPR,FLOW --cameras 128 --usuarios 50
                [--empresas 1] [--cameras-ia 64] --vencimento 2027-12-31
                [--modulo-vencimento LPR=2027-06-30 ...] [--obs "texto"] [--saida arquivo.vlic]
                [--face-recursos DETECTION,VERIFICATION,IDENTIFICATION,TRACKING,ALERTS,FORENSICS,DATABASE]
                [--face-cameras 32] [--face-cadastros 5000]
                (Vision Face: sem --face-recursos, todos os recursos; 0 = sem limite)
  emitir-central --pasta PASTA --central VIC1-... --cliente "Nome" [--documento CNPJ] --plano "Nome"
                [--modulos ...] --cameras 200 [--cameras-ia 64] [--usuarios 50] [--empresas 1]
                [--servidores 8] [--tolerancia 30] --vencimento 2027-12-31 [--face-...] [--obs] [--saida]
                (licença de central: o total vale para todos os servidores ligados àquela Central de
                Infraestrutura, que divide em cotas; --servidores 0 = sem limite; --tolerancia = dias que
                cada servidor funciona sem falar com a Central)
  ver           ARQUIVO.vlic [--pasta PASTA]      (confere a assinatura e mostra o conteúdo)
  clientes      --pasta PASTA                     (instalações, licenças vigentes e histórico)
  vencendo      --pasta PASTA [--dias 30]         (licenças que vencem nos próximos dias)

Planos prontos (use em --plano para preencher os módulos automaticamente, se --modulos for omitido):
  core, seguranca (CORE+FACE+LPR), varejo (CORE+FLOW+HEATMAP), estacionamento (CORE+LPR+FLOW), completo.
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import uuid
from datetime import date, datetime
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

MODULES = ["CORE", "FACE", "LPR", "FLOW", "HEATMAP"]
FACE_FEATURES = ["DETECTION", "VERIFICATION", "IDENTIFICATION", "TRACKING", "ALERTS", "FORENSICS", "DATABASE"]
PLANS = {
    "core": ["CORE"],
    "seguranca": ["CORE", "FACE", "LPR"],
    "varejo": ["CORE", "FLOW", "HEATMAP"],
    "estacionamento": ["CORE", "LPR", "FLOW"],
    "completo": MODULES,
}


def canonical(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def load_registry(folder: Path) -> dict:
    p = folder / "registro.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"instalacoes": {}}


def save_registry(folder: Path, reg: dict):
    (folder / "registro.json").write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")


def cmd_keys(a):
    folder = Path(a.pasta)
    folder.mkdir(parents=True, exist_ok=True)
    priv_file = folder / "chave_privada.pem"
    if priv_file.exists():
        sys.exit(f"Já existe {priv_file}: não sobrescrevo (as licenças emitidas deixariam de valer).")
    key = Ed25519PrivateKey.generate()
    priv_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))
    try:
        priv_file.chmod(0o600)
    except OSError:
        pass
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    (folder / "chave_publica.pem").write_bytes(pub)
    print(f"Chaves criadas em {folder}.\nCopie chave_publica.pem para app/licenca_publica.pem do Vision IA "
          "e gere o instalador. Guarde chave_privada.pem em local seguro, com backup.")


def cmd_check_pair(a):
    """Confere se a chave privada é o par de app/licenca_publica.pem (usado ao embutir a chave no Gerador)."""
    priv = serialization.load_pem_private_key(Path(a.chave).read_bytes(), password=None)
    pub = priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    oficial = (Path(__file__).resolve().parent.parent / "app" / "licenca_publica.pem").read_bytes()
    if pub.strip() != oficial.strip():
        sys.exit("A chave privada não corresponde a app/licenca_publica.pem desta versão.")
    print("Chave privada confere com app/licenca_publica.pem.")


def _private(folder: Path) -> Ed25519PrivateKey:
    return serialization.load_pem_private_key((folder / "chave_privada.pem").read_bytes(), password=None)


def _modulos(a) -> tuple[list[str], dict]:
    """Módulos pedidos (plano pronto ou --modulos), com vencimentos e os limites do Vision Face."""
    plan_key = (a.plano or "").strip().lower()
    mods = [m.strip().upper() for m in a.modulos.split(",")] if a.modulos else PLANS.get(plan_key)
    if not mods:
        sys.exit("Informe --modulos ou um plano pronto em --plano")
    bad = [m for m in mods if m not in MODULES]
    if bad:
        sys.exit(f"Módulos desconhecidos: {bad}. Use {MODULES}")
    if "CORE" not in mods:
        mods.insert(0, "CORE")
    try:
        datetime.strptime(a.vencimento, "%Y-%m-%d")
    except ValueError:
        sys.exit("--vencimento no formato AAAA-MM-DD")
    per = {}
    for item in a.modulo_vencimento or []:
        m, _, d = item.partition("=")
        per[m.strip().upper()] = d.strip()
    modules = {m: {"vencimento": per.get(m, a.vencimento)} for m in mods}
    if "FACE" in modules:
        if a.face_recursos:
            rec = [r.strip().upper().removeprefix("FACE_") for r in a.face_recursos.split(",") if r.strip()]
            bad = [r for r in rec if r not in FACE_FEATURES]
            if bad:
                sys.exit(f"Recursos do Vision Face desconhecidos: {bad}. Use {FACE_FEATURES}")
            modules["FACE"]["recursos"] = rec
        if a.face_cameras:
            modules["FACE"]["max_cameras"] = a.face_cameras
        if a.face_cadastros:
            modules["FACE"]["max_cadastros"] = a.face_cadastros
    return mods, modules


def cmd_issue(a):
    folder = Path(a.pasta)
    key = _private(folder)
    mods, modules = _modulos(a)
    data = {
        "id": "LIC-" + uuid.uuid4().hex[:10].upper(),
        "instalacao": a.instalacao.strip().upper(),
        "cliente": {"nome": a.cliente, "documento": a.documento or ""},
        "plano": a.plano or "Personalizado",
        "modulos": modules,
        "max_cameras": a.cameras, "max_usuarios": a.usuarios, "max_empresas": a.empresas,
        "max_cameras_ia": a.cameras_ia, "vencimento": a.vencimento,
        "emitida": datetime.now().strftime("%Y-%m-%d %H:%M"), "observacoes": a.obs or "",
    }
    sig = base64.b64encode(key.sign(canonical(data))).decode()
    doc = {"formato": "vision-ia-licenca/1", "dados": data, "assinatura": sig}
    out = Path(a.saida or folder / "emitidas" / f"{data['instalacao']}_{data['id']}.vlic")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    reg = load_registry(folder)
    inst = reg["instalacoes"].setdefault(data["instalacao"], {"cliente": a.cliente, "historico": []})
    inst["cliente"] = a.cliente
    inst["documento"] = a.documento or inst.get("documento", "")
    inst["licenca_atual"] = data
    inst["historico"].append({"ts": time.time(), "quando": data["emitida"], "licenca": data["id"],
                              "plano": data["plano"], "modulos": mods, "cameras": a.cameras,
                              "vencimento": a.vencimento, "arquivo": str(out)})
    save_registry(folder, reg)
    print(f"Licença {data['id']} emitida para {a.cliente} ({data['instalacao']}): {', '.join(mods)}, "
          f"{a.cameras} câmeras, vence {a.vencimento}.\nArquivo: {out}")


def cmd_issue_central(a):
    """Licença de central (D5): mesmo formato que o Gerador de Licenças emite e a Central confere."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.protocolo import cadeia_licenca as cadeia

    folder = Path(a.pasta)
    key = _private(folder)
    try:
        pub = cadeia.ler_codigo(a.central)
    except cadeia.ErroCadeia as e:
        sys.exit(str(e))
    if a.servidores < 0 or not 1 <= a.tolerancia <= 365 or a.cameras < 1:
        sys.exit("--servidores >= 0, --tolerancia de 1 a 365 e --cameras >= 1")
    mods, modules = _modulos(a)
    data = {
        "tipo": "central", "id": "LCC-" + uuid.uuid4().hex[:10].upper(), "central": cadeia.id_central(pub),
        "chave_central": cadeia.codigo_central(pub)[5:],
        "cliente": {"nome": a.cliente, "documento": a.documento or ""},
        "plano": a.plano or "Personalizado", "modulos": modules,
        "max_cameras": a.cameras, "max_cameras_ia": a.cameras_ia, "max_usuarios": a.usuarios, "max_empresas": a.empresas,
        "max_servidores": a.servidores, "tolerancia_dias": a.tolerancia, "vencimento": a.vencimento,
        "emitida": datetime.now().strftime("%Y-%m-%d %H:%M"), "observacoes": a.obs or "",
    }
    doc = cadeia.assinar(data, key, cadeia.FORMATO_CENTRAL)
    cadeia.verificar_licenca_central(doc, (folder / "chave_publica.pem").read_bytes())
    out = Path(a.saida or folder / "emitidas" / f"central_{data['central']}_{data['id']}.vlic")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    reg = load_registry(folder)
    cen = reg.setdefault("centrais", {}).setdefault(data["central"], {"cliente": a.cliente, "historico": []})
    cen["cliente"] = a.cliente
    cen["licenca_atual"] = data
    cen["historico"].append({"ts": time.time(), "quando": data["emitida"], "licenca": data["id"], "plano": data["plano"],
                             "modulos": mods, "cameras": a.cameras, "servidores": a.servidores,
                             "vencimento": a.vencimento, "arquivo": str(out)})
    save_registry(folder, reg)
    print(f"Licença de central {data['id']} emitida para {a.cliente} (Central {data['central']}): {', '.join(mods)}, "
          f"{a.cameras} câmeras no total, {a.servidores or 'sem limite de'} servidores, {a.tolerancia} dias sem a "
          f"Central, vence {a.vencimento}.\nArquivo: {out}")


def cmd_show(a):
    doc = json.loads(Path(a.arquivo).read_text(encoding="utf-8"))
    ok = "não conferida (informe --pasta)"
    if a.pasta:
        pub = serialization.load_pem_public_key((Path(a.pasta) / "chave_publica.pem").read_bytes())
        try:
            pub.verify(base64.b64decode(doc["assinatura"]), canonical(doc["dados"]))
            ok = "válida"
        except Exception:  # noqa: BLE001
            ok = "INVÁLIDA"
    print(f"Formato: {doc.get('formato')}\nAssinatura: {ok}")
    print(json.dumps(doc["dados"], ensure_ascii=False, indent=2))


def cmd_clients(a):
    reg = load_registry(Path(a.pasta))
    if not reg["instalacoes"] and not reg.get("centrais"):
        print("Nenhuma licença emitida ainda.")
    for cid, info in sorted(reg.get("centrais", {}).items(), key=lambda kv: kv[1].get("cliente", "")):
        cur = info.get("licenca_atual", {})
        print(f"{info.get('cliente')}  [Central {cid}]  plano {cur.get('plano')}  módulos "
              f"{','.join(cur.get('modulos', {}))}  {cur.get('max_cameras')} câmeras  "
              f"{cur.get('max_servidores') or 'sem limite de'} servidores  vence {cur.get('vencimento')}")
    for inst, info in sorted(reg["instalacoes"].items(), key=lambda kv: kv[1].get("cliente", "")):
        cur = info.get("licenca_atual", {})
        print(f"{info.get('cliente')}  [{inst}]  plano {cur.get('plano')}  módulos "
              f"{','.join(cur.get('modulos', {}))}  {cur.get('max_cameras')} câmeras  vence {cur.get('vencimento')}")
        for h in info.get("historico", []):
            print(f"    {h['quando']}  {h['licenca']}  {h['plano']}  {','.join(h['modulos'])}  "
                  f"{h['cameras']} câm.  até {h['vencimento']}")


def cmd_expiring(a):
    reg = load_registry(Path(a.pasta))
    today = date.today()
    found = False
    for inst, info in list(reg["instalacoes"].items()) + [(f"Central {k}", v) for k, v in reg.get("centrais", {}).items()]:
        cur = info.get("licenca_atual", {})
        for m, mi in cur.get("modulos", {}).items():
            d = (datetime.strptime(mi["vencimento"], "%Y-%m-%d").date() - today).days
            if d <= a.dias:
                found = True
                print(f"{info.get('cliente')} [{inst}] módulo {m}: {'vencido há ' + str(-d) if d < 0 else 'vence em ' + str(d)} dia(s)")
    if not found:
        print(f"Nenhuma licença vencendo nos próximos {a.dias} dias.")


def main():
    p = argparse.ArgumentParser(description="Licenças do Vision IA (fornecedor)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("gerar-chaves"); s.add_argument("--pasta", required=True); s.set_defaults(fn=cmd_keys)
    s = sub.add_parser("conferir-par"); s.add_argument("--chave", required=True); s.set_defaults(fn=cmd_check_pair)
    s = sub.add_parser("emitir")
    s.add_argument("--pasta", required=True); s.add_argument("--instalacao", required=True)
    s.add_argument("--cliente", required=True); s.add_argument("--documento")
    s.add_argument("--plano", default=""); s.add_argument("--modulos", default="")
    s.add_argument("--cameras", type=int, required=True); s.add_argument("--usuarios", type=int, default=20)
    s.add_argument("--empresas", type=int, default=1); s.add_argument("--cameras-ia", type=int, default=0)
    s.add_argument("--vencimento", required=True); s.add_argument("--modulo-vencimento", action="append")
    s.add_argument("--face-recursos", default=""); s.add_argument("--face-cameras", type=int, default=0)
    s.add_argument("--face-cadastros", type=int, default=0)
    s.add_argument("--obs"); s.add_argument("--saida"); s.set_defaults(fn=cmd_issue)
    s = sub.add_parser("emitir-central")
    s.add_argument("--pasta", required=True); s.add_argument("--central", required=True)
    s.add_argument("--cliente", required=True); s.add_argument("--documento")
    s.add_argument("--plano", default=""); s.add_argument("--modulos", default="")
    s.add_argument("--cameras", type=int, required=True); s.add_argument("--usuarios", type=int, default=20)
    s.add_argument("--empresas", type=int, default=1); s.add_argument("--cameras-ia", type=int, default=0)
    s.add_argument("--servidores", type=int, default=0); s.add_argument("--tolerancia", type=int, default=30)
    s.add_argument("--vencimento", required=True); s.add_argument("--modulo-vencimento", action="append")
    s.add_argument("--face-recursos", default=""); s.add_argument("--face-cameras", type=int, default=0)
    s.add_argument("--face-cadastros", type=int, default=0)
    s.add_argument("--obs"); s.add_argument("--saida"); s.set_defaults(fn=cmd_issue_central)
    s = sub.add_parser("ver"); s.add_argument("arquivo"); s.add_argument("--pasta"); s.set_defaults(fn=cmd_show)
    s = sub.add_parser("clientes"); s.add_argument("--pasta", required=True); s.set_defaults(fn=cmd_clients)
    s = sub.add_parser("vencendo"); s.add_argument("--pasta", required=True); s.add_argument("--dias", type=int, default=30)
    s.set_defaults(fn=cmd_expiring)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
