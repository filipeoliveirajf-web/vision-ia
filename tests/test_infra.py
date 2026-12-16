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
