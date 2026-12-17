"""HTTPS, senha da instalação e cópia de vídeo de arquivos locais."""
import shutil
import subprocess

import pytest


def test_self_signed_certificate(tmp_path, monkeypatch):
    from cryptography import x509

    from app import tls

    cert, key = tls.self_signed(tmp_path / "tls")
    c = x509.load_pem_x509_certificate(cert.read_bytes())
    names = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "localhost" in names.get_values_for_type(x509.DNSName)
    assert key.stat().st_size > 100
    assert tls.self_signed(tmp_path / "tls") == (cert, key)  # não recria
    monkeypatch.delenv("VMS_HTTPS", raising=False)
    assert tls.uvicorn_options() == {}
    monkeypatch.setenv("VMS_HTTPS", "1")
    monkeypatch.setenv("VMS_TLS_CERT", str(cert))
    monkeypatch.setenv("VMS_TLS_KEY", str(key))
    assert tls.uvicorn_options() == {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}


def test_install_password_removed_from_config(tmp_path, monkeypatch):
    from app import auth

    cfg = tmp_path / "vision-ia.env"
    cfg.write_text("VMS_PORT=8080\r\nVMS_ADMIN_PASSWORD=Instala2026x\r\nVMS_ADMIN_USER=admin\r\n", encoding="utf-8")
    monkeypatch.setenv("VMS_CONFIG", str(cfg))
    auth._forget_install_password()
    text = cfg.read_text(encoding="utf-8")
    assert "Instala2026x" not in text and "VMS_PORT=8080" in text and "VMS_ADMIN_USER=admin" in text


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sem FFmpeg")
def test_local_file_copy_filter(tmp_path):
    """Vídeo MP4 local (demonstração) passa pela cópia para os decodificadores sem erro."""
    from app import config, stream

    src = tmp_path / "v.mp4"
    subprocess.run([config.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10", "-t", "2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)], check=True)
    # Câmera: descarta pacotes sem marca de tempo e repete as configurações do vídeo a cada quadro-chave
    assert stream._copy_filter("rtsp://x/1") == r"noise=drop=eq(pts\,nopts)+eq(dts\,nopts),dump_extra=freq=keyframe"
    bsf = stream._copy_filter(str(src))
    assert bsf.startswith("h264_mp4toannexb")
    r = subprocess.run([config.FFMPEG, "-v", "error", "-i", str(src), "-map", "0:v:0", "-c:v", "copy", "-bsf:v", bsf,
                        "-f", "mpegts", "-"], capture_output=True)
    assert r.returncode == 0 and not r.stderr and len(r.stdout) > 1000


# ------------------------------------------------------------------ H.264 no processador (FFmpeg LGPL sem libx264)
def test_codificador_h264_conforme_o_ffmpeg(monkeypatch):
    """O FFmpeg do instalador (LGPL) não tem libx264: usa o OpenH264; o libx264 só quando existe."""
    from app import compat, hardware

    def fake(lista):
        def run(cmd, timeout=20):
            return 0, "Encoders:\n" + "".join(f" V....D {e}  descricao\n" for e in lista), ""
        return run

    for lista, esperado in ((["libopenh264", "h264_mf", "h264_nvenc"], "libopenh264"),
                            (["libx264", "libopenh264"], "libx264"),
                            (["h264_mf"], "h264_mf")):
        monkeypatch.setattr(hardware, "_run", fake(lista))
        monkeypatch.setattr(hardware, "_cpu_h264", [])
        monkeypatch.setattr(hardware, "last_result", lambda: {"codificadores": {}})
        assert hardware.cpu_h264() == esperado
        assert compat.encoder()[:2] == ["-c:v", esperado]
        assert compat.export_args()[compat.export_args().index("-c:v") + 1] == esperado
    # placa de vídeo aprovada no teste continua tendo preferência
    monkeypatch.setattr(hardware, "last_result", lambda: {"codificadores": {"h264_nvenc": {"ok": True}}})
    assert compat.encoder()[1] == "h264_nvenc"
    # nenhum codificador por software: comando com libx264 (o FFmpeg dá o erro claro)
    monkeypatch.setattr(hardware, "_run", fake([]))
    monkeypatch.setattr(hardware, "_cpu_h264", [])
    assert hardware.cpu_h264() is None and hardware.cpu_h264_args("arquivo")[1] == "libx264"


def test_ffmpeg_lgpl_real_gera_amostra_e_exporta(tmp_path, monkeypatch):
    """Com um FFmpeg LGPL de verdade (VMS_TEST_FFMPEG_LGPL), a amostra, a exportação e a conversão funcionam."""
    import os
    import subprocess

    ff = os.environ.get("VMS_TEST_FFMPEG_LGPL")
    if not ff:
        pytest.skip("defina VMS_TEST_FFMPEG_LGPL com o ffmpeg da compilação LGPL")
    from app import compat, config, hardware

    monkeypatch.setattr(config, "FFMPEG", ff)
    monkeypatch.setattr(hardware, "_cpu_h264", [])
    monkeypatch.setattr(hardware, "last_result", lambda: {"codificadores": {}})
    assert hardware.cpu_h264() == "libopenh264"
    s = tmp_path / "a.mp4"
    assert hardware._make_sample(str(s)) == "" and s.stat().st_size > 10000
    out = tmp_path / "e.mp4"
    r = subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(s), *compat.export_args(), str(out)])
    assert r.returncode == 0 and out.stat().st_size > 10000
    r = subprocess.run(compat.command(s), capture_output=True)
    assert r.returncode == 0 and len(r.stdout) > 10000


def test_conexao_fechada_pela_estacao_nao_vira_erro_no_registro(caplog):
    """No Windows, cada conexão fechada de forma abrupta pela estação virava um ERROR com rastreamento no registro
    do servidor. Não é erro do servidor: vira depuração. Os outros erros do laço de eventos continuam registrados."""
    import asyncio
    import logging

    from app.main import quiet_disconnects

    loop = asyncio.new_event_loop()
    try:
        quiet_disconnects(loop)
        with caplog.at_level(logging.DEBUG):
            for exc in (ConnectionResetError(10054, "fechada pela estação"), ConnectionAbortedError(), BrokenPipeError()):
                loop.call_exception_handler({"message": "Exception in callback _call_connection_lost()", "exception": exc})
            assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
            assert sum("conexão encerrada pela estação" in r.getMessage() for r in caplog.records) == 3
            loop.call_exception_handler({"message": "erro de verdade", "exception": ValueError("x")})
            erros = [r for r in caplog.records if r.levelno >= logging.ERROR]
            assert len(erros) == 1 and "erro de verdade" in erros[0].getMessage()
    finally:
        loop.close()


def test_servidor_pede_ao_windows_para_nao_suspender(monkeypatch):
    """Enquanto o servidor está no ar, a suspensão por inatividade fica bloqueada; ao parar, o pedido é desfeito."""
    from app import config, energia

    class Kernel32:
        def __init__(self, resposta):
            self.resposta, self.pedidos = resposta, []

        def SetThreadExecutionState(self, flags):  # noqa: N802 - nome da função do Windows
            self.pedidos.append(flags)
            return self.resposta

    monkeypatch.setattr(config, "KEEP_AWAKE", True)
    assert energia.start() is False                      # fora do Windows não faz nada
    k = Kernel32(energia.ES_CONTINUOUS)
    try:
        assert energia.start(k) is True
        for _ in range(100):
            if energia._state["ativo"]:
                break
            __import__("time").sleep(0.02)
        assert k.pedidos == [energia.ES_CONTINUOUS | energia.ES_SYSTEM_REQUIRED]
        ok, texto = energia.probe()
        assert ok and texto.startswith("bloqueada")
    finally:
        energia.stop()
    assert k.pedidos[-1] == energia.ES_CONTINUOUS and not energia._state["ativo"]   # pedido desfeito
    # O Windows recusou: o servidor segue e o painel avisa
    recusado = Kernel32(0)
    try:
        energia.start(recusado)
        energia._thread.join(5)
        ok, texto = energia.probe()
        assert not ok and "plano de energia" in texto
    finally:
        energia.stop()
    monkeypatch.setattr(config, "KEEP_AWAKE", False)
    ok, texto = energia.probe()
    assert ok and "VMS_MANTER_ACORDADO=0" in texto
