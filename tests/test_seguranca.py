"""Funções de segurança: cifragem, TOTP, política de senha e detecção RTSP (parte offline)."""
from app import seguranca


def test_encrypt_roundtrip():
    c = seguranca.encrypt("minha senha")
    assert c.startswith(seguranca.PREFIX) and "minha" not in c
    assert seguranca.decrypt(c) == "minha senha"
    assert seguranca.decrypt("texto antigo") == "texto antigo"


def test_url_sealing_special_chars():
    url = "rtsp://admin:p%40ss:w0rd@10.0.0.5:554/Streaming/Channels/101"
    sealed = seguranca.seal_url(url)
    assert "p%40ss" not in sealed
    assert seguranca.open_url(sealed) == url
    assert seguranca.mask_url(sealed) == "rtsp://admin:********@10.0.0.5:554/Streaming/Channels/101"
    assert seguranca.keep_password(seguranca.mask_url(url), sealed) == url
    assert seguranca.seal_url("rtsp://10.0.0.5/x") == "rtsp://10.0.0.5/x"


def test_totp_rfc6238():
    # Vetor do RFC 6238 (SHA1, segredo "12345678901234567890", T=59 -> 94287082, 6 dígitos: 287082)
    import base64

    secret = base64.b32encode(b"12345678901234567890").decode()
    assert seguranca.totp(secret, 59) == "287082"
    assert seguranca.verify_totp(secret, seguranca.totp(secret))


def test_password_policy():
    assert seguranca.password_problem("curta1")
    assert seguranca.password_problem("somenteletras")
    assert seguranca.password_problem("joao2026xx", "joao")
    assert seguranca.password_problem("Senha2026ok") is None


def test_rate_limiter():
    rl = seguranca.RateLimiter(3)
    assert [rl.allow("x") for _ in range(4)] == [True, True, True, False]


def test_rtsp_auth_header():
    from app import rtsp_detect

    names = [n for n in dir(rtsp_detect) if not n.startswith("__")]
    assert "detect" in names
