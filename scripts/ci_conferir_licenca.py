"""Usado só nos testes automáticos (CI): confere um .vlic feito pelo Gerador de Licenças (C#)
com a mesma regra do servidor (app/licenca.py). Uso: ci_conferir_licenca.py arquivo.vlic chave_publica.pem"""
import base64
import json
import sys

from cryptography.hazmat.primitives.serialization import load_pem_public_key


def canonical(data: dict) -> bytes:  # igual a app/licenca.py
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


raw = open(sys.argv[1], "rb").read()
assert not raw.startswith(b"\xef\xbb\xbf"), "arquivo com BOM"
doc = json.loads(raw.decode("utf-8"))
assert doc["formato"] == "vision-ia-licenca/1"
key = load_pem_public_key(open(sys.argv[2], "rb").read())
key.verify(base64.b64decode(doc["assinatura"]), canonical(doc["dados"]))
d = doc["dados"]
for k in ("id", "instalacao", "cliente", "plano", "modulos", "max_cameras", "max_cameras_ia", "max_usuarios",
          "max_empresas", "vencimento", "emitida", "observacoes"):
    assert k in d, k
assert "CORE" in d["modulos"]
d["max_cameras"] += 1
try:
    key.verify(base64.b64decode(doc["assinatura"]), canonical(d))
    raise SystemExit("licença adulterada foi aceita")
except Exception as e:
    if type(e).__name__ != "InvalidSignature":
        raise
print("OK:", d["id"], d["cliente"]["nome"], sorted(d["modulos"]), d["vencimento"])
