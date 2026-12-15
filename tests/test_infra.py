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
