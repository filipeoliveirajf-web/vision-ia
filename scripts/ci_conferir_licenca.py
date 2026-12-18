"""Usado só nos testes automáticos (CI): confere um .vlic feito pelo Gerador de Licenças (C#)
com a mesma regra do servidor (app/licenca.py) e, para a licença de central (D5), a da Central
(app/protocolo/cadeia_licenca.py). Uso: ci_conferir_licenca.py arquivo.vlic chave_publica.pem [VIC1-código]"""
import base64
import hashlib
import json
import sys

from cryptography.hazmat.primitives.serialization import load_pem_public_key


def canonical(data: dict) -> bytes:  # igual a app/licenca.py
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


raw = open(sys.argv[1], "rb").read()
assert not raw.startswith(b"\xef\xbb\xbf"), "arquivo com BOM"
doc = json.loads(raw.decode("utf-8"))
central = doc["formato"] == "vision-ia-licenca-central/1"
assert central or doc["formato"] == "vision-ia-licenca/1", doc["formato"]
key = load_pem_public_key(open(sys.argv[2], "rb").read())
key.verify(base64.b64decode(doc["assinatura"]), canonical(doc["dados"]))
d = doc["dados"]
campos = ["id", "cliente", "plano", "modulos", "max_cameras", "max_cameras_ia", "max_usuarios", "max_empresas",
          "vencimento", "emitida", "observacoes"]
if central:
    campos += ["tipo", "central", "chave_central", "max_servidores", "tolerancia_dias"]
    assert d["tipo"] == "central" and d["id"].startswith("LCC-") and "instalacao" not in d
    pub = base64.urlsafe_b64decode(d["chave_central"] + "=" * (-len(d["chave_central"]) % 4))
    h = hashlib.sha256(pub).hexdigest().upper()
    assert len(pub) == 32 and d["central"] == f"VIC-{h[0:4]}-{h[4:8]}-{h[8:12]}", "identificador da Central"
    if len(sys.argv) > 3:
        assert "VIC1-" + d["chave_central"] == sys.argv[3], "licença para outra Central"
else:
    campos.append("instalacao")
for k in campos:
    assert k in d, k
assert "CORE" in d["modulos"]
d["max_cameras"] += 1
try:
    key.verify(base64.b64decode(doc["assinatura"]), canonical(d))
    raise SystemExit("licença adulterada foi aceita")
except Exception as e:
    if type(e).__name__ != "InvalidSignature":
        raise
print("OK:", "central" if central else "instalação", d["id"], d["cliente"]["nome"], sorted(d["modulos"]), d["vencimento"])
