"""Face License Manager: recursos do Vision Face e limites da licença.

A licença assinada (Ed25519) traz, dentro do módulo FACE:
    {"vencimento": "...", "recursos": ["DETECTION", ...], "max_cameras": 32, "max_cadastros": 5000}
Sem "recursos", todos estão liberados (licenças anteriores à 1.2). 0 ou ausente = sem limite.
A conferência é local (funciona sem internet). Alterar o arquivo invalida a assinatura.
A licença vencida bloqueia o processamento e os cadastros novos, mas NUNCA apaga cadastros,
evidências ou dados do cliente.
"""
from __future__ import annotations

import json

from .. import db, licenca

FEATURES = {
    "DETECTION": "Face Detection — detecção e rastreio de rostos nas câmeras",
    "VERIFICATION": "Face Verification — verificação 1:1 (foto x cadastro)",
    "IDENTIFICATION": "Face Identification — identificação 1:N nas câmeras",
    "TRACKING": "Face Tracking — trajeto da pessoa pelas câmeras",
    "ALERTS": "Face Alerts — alertas de correspondência por coleção",
    "FORENSICS": "Face Forensics — busca por foto no histórico",
    "DATABASE": "Face Database — cadastro biométrico de pessoas",
}

# Permissão -> recurso exigido (além do módulo FACE ativo)
PERM_FEATURE = {
    "face.manage": "DATABASE", "face.database": "DATABASE", "face.validate": "IDENTIFICATION",
    "face.forensics": "FORENSICS", "face.verify": "VERIFICATION",
}


class FaceLicenseError(Exception):
    pass


def _face() -> dict:
    return licenca.state()["modulos"].get("FACE") or {}


def features() -> set[str]:
    f = _face()
    if not f.get("ativo"):
        return set()
    rec = f.get("recursos")
    return set(FEATURES) if rec is None else {r.upper().removeprefix("FACE_") for r in rec} & set(FEATURES)


def feature_ok(feature: str, company_id: int | None = None) -> bool:
    return licenca.module_ok("FACE", company_id) and feature in features()


def limits() -> dict:
    f = _face()
    return {"max_cameras": int(f.get("max_cameras") or 0), "max_cadastros": int(f.get("max_cadastros") or 0)}


def enabled_cameras() -> list[int]:
    ids = []
    for c in db.query("SELECT id, analytics FROM cameras WHERE enabled = 1 ORDER BY id"):
        a = json.loads(c["analytics"] or "{}")
        if a.get("enabled") and (a.get("face") or {}).get("enabled"):
            ids.append(c["id"])
    return ids


def camera_allowed(camera_id: int) -> bool:
    """As primeiras N câmeras com reconhecimento ligado (por ordem de cadastro) são processadas."""
    lim = limits()["max_cameras"]
    if not lim:
        return True
    return camera_id in enabled_cameras()[:lim]


def check_camera_enable(camera_id: int):
    lim = limits()["max_cameras"]
    if not lim:
        return
    others = [c for c in enabled_cameras() if c != camera_id]
    if len(others) + 1 > lim:
        raise FaceLicenseError(f"Limite da licença Vision Face: {lim} câmeras com reconhecimento facial ativo "
                               f"(hoje: {len(others)}). Fale com o fornecedor para ampliar.")


def persons_count() -> int:
    return (db.one("SELECT COUNT(*) AS n FROM persons") or {"n": 0})["n"]


def check_enroll(adding: int = 1):
    if not feature_ok("DATABASE"):
        raise FaceLicenseError("Recurso Face Database não licenciado ou licença vencida")
    lim = limits()["max_cadastros"]
    n = persons_count()
    if lim and n + adding > lim:
        raise FaceLicenseError(f"Limite da licença Vision Face: {lim} cadastros biométricos (hoje: {n})")


def usage() -> dict:
    lim = limits()
    f = _face()
    return {"ativo": bool(f.get("ativo")), "status": f.get("status"), "vencimento": f.get("vencimento"),
            "recursos": sorted(features()), "todos_recursos": FEATURES,
            "cameras": len(enabled_cameras()), "max_cameras": lim["max_cameras"],
            "cadastros": persons_count(), "max_cadastros": lim["max_cadastros"]}
