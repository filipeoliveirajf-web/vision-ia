"""Gera o ícone do Vision IA (lente de câmera estilizada) em vários tamanhos."""
import sys

from PIL import Image, ImageDraw


def draw(size: int) -> Image.Image:
    """Usa o olho do logotipo (web/img/logo-olho.png); sem ele, desenha a lente."""
    from pathlib import Path

    eye = Path(__file__).resolve().parent.parent / "web" / "img" / "logo-olho.png"
    if eye.exists():
        return Image.open(eye).convert("RGBA").resize((size, size), Image.LANCZOS)
    s = 1024
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((32, 32, s - 32, s - 32), radius=220, fill=(14, 17, 22, 255))
    # Lente
    d.ellipse((192, 192, s - 192, s - 192), fill=(47, 129, 247, 255))
    d.ellipse((292, 292, s - 292, s - 292), fill=(14, 17, 22, 255))
    d.ellipse((392, 392, s - 392, s - 392), fill=(248, 81, 73, 255))
    # Brilho
    d.ellipse((430, 420, 500, 490), fill=(255, 255, 255, 220))
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "vision-ia.ico"
    sizes = [16, 24, 32, 48, 64, 128, 256]
    draw(256).save(out, sizes=[(n, n) for n in sizes])
    print("ícone salvo em", out)
