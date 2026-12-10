"""Exportação de relatórios em CSV, Excel (.xlsx) e PDF (sem dependências pesadas)."""
from __future__ import annotations

import csv
import io
import time
from datetime import datetime


def to_csv(columns: list[tuple[str, str]], rows: list[dict]) -> bytes:
    buf = io.StringIO()
    wr = csv.writer(buf, delimiter=";")
    wr.writerow([label for _, label in columns])
    for r in rows:
        wr.writerow([_cell(r.get(k)) for k, _ in columns])
    # BOM: o Excel abre com acentos corretos
    return ("﻿" + buf.getvalue()).encode("utf-8")


def to_xlsx(title: str, columns: list[tuple[str, str]], rows: list[dict], subtitle: str = "") -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = title[:30] or "Relatório"
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([subtitle or f"Gerado em {datetime.now():%d/%m/%Y %H:%M}"])
    ws.append([])
    ws.append([label for _, label in columns])
    head = ws.max_row
    for c in ws[head]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F3A5F")
        c.alignment = Alignment(vertical="center")
    for r in rows:
        ws.append([_xl(r.get(k)) for k, _ in columns])
    for i, (k, label) in enumerate(columns, 1):
        width = max([len(str(label))] + [len(str(_cell(r.get(k)))) for r in rows[:500]]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(60, max(10, width))
    ws.freeze_panes = ws.cell(row=head + 1, column=1)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.2f}".replace(".", ",") if v != int(v) else str(int(v))
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v)
    return str(v)


def _xl(v):
    if v is None:
        return ""
    if isinstance(v, (list, tuple, dict)):
        return _cell(v)
    return v


# ------------------------------------------------------------------ PDF simples (texto em tabela, páginas A4 paisagem)
def _pdf_text(s: str) -> str:
    s = str(s).encode("cp1252", "replace").decode("cp1252")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def to_pdf(title: str, columns: list[tuple[str, str]], rows: list[dict], subtitle: str = "") -> bytes:
    W, H = 842, 595            # A4 paisagem (pontos)
    margin, line_h, size = 36, 13, 8
    usable = W - 2 * margin
    # Largura de cada coluna proporcional ao conteúdo
    lens = []
    for k, label in columns:
        sample = [len(_cell(r.get(k))) for r in rows[:300]]
        lens.append(max(4, min(40, max([len(label)] + sample))))
    total = sum(lens)
    widths = [usable * n / total for n in lens]
    max_chars = [max(3, int(w / (size * 0.5))) for w in widths]

    def fit(text, n):
        text = _cell(text)
        return text if len(text) <= n else text[: n - 1] + "…"

    pages: list[list[str]] = []
    per_page = int((H - 2 * margin - 60) / line_h)
    chunks = [rows[i:i + per_page] for i in range(0, max(1, len(rows)), per_page)] or [[]]
    stamp = f"Gerado em {datetime.now():%d/%m/%Y %H:%M} - Vision IA"
    for pi, chunk in enumerate(chunks):
        ops = []
        y = H - margin
        ops.append(f"BT /F2 14 Tf {margin} {y - 14} Td ({_pdf_text(title)}) Tj ET")
        y -= 30
        if subtitle:
            ops.append(f"BT /F1 9 Tf {margin} {y} Td ({_pdf_text(subtitle)}) Tj ET")
            y -= 16
        ops.append(f"0.12 0.23 0.37 rg {margin} {y - 4} {usable} {line_h + 2} re f 1 1 1 rg")
        x = margin + 2
        for (k, label), w, n in zip(columns, widths, max_chars):
            ops.append(f"BT /F2 {size} Tf {x:.1f} {y} Td ({_pdf_text(fit(label, n))}) Tj ET")
            x += w
        ops.append("0 0 0 rg")
        y -= line_h + 2
        for ri, r in enumerate(chunk):
            if ri % 2:
                ops.append(f"0.94 0.95 0.97 rg {margin} {y - 3} {usable} {line_h} re f 0 0 0 rg")
            x = margin + 2
            for (k, _), w, n in zip(columns, widths, max_chars):
                ops.append(f"BT /F1 {size} Tf {x:.1f} {y} Td ({_pdf_text(fit(r.get(k), n))}) Tj ET")
                x += w
            y -= line_h
        if not rows:
            ops.append(f"BT /F1 10 Tf {margin} {y} Td (Nenhum registro no período.) Tj ET")
        ops.append(f"0.4 0.4 0.4 rg BT /F1 7 Tf {margin} 20 Td ({_pdf_text(stamp)} - página {pi + 1} de "
                   f"{len(chunks)}) Tj ET")
        pages.append(ops)

    objs: list[bytes] = []

    def add(b: str | bytes) -> int:
        objs.append(b.encode("latin-1") if isinstance(b, str) else b)
        return len(objs)

    add("<< /Type /Catalog /Pages 2 0 R >>")
    add("")  # páginas (preenchido depois)
    f1 = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    f2 = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    kids = []
    for ops in pages:
        stream = "\n".join(ops).encode("cp1252", "replace")
        c = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        p = add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {W} {H}] /Contents {c} 0 R "
                f"/Resources << /Font << /F1 {f1} 0 R /F2 {f2} 0 R >> >> >>")
        kids.append(p)
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
    info = add(f"<< /Title ({_pdf_text(title)}) /Producer (Vision IA) /CreationDate (D:{time.strftime('%Y%m%d%H%M%S')}) >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info {info} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def render(fmt: str, title: str, columns: list[tuple[str, str]], rows: list[dict], subtitle: str = ""):
    """Devolve (conteúdo, tipo, extensão)."""
    if fmt == "xlsx":
        return (to_xlsx(title, columns, rows, subtitle),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx")
    if fmt == "pdf":
        return to_pdf(title, columns, rows, subtitle), "application/pdf", "pdf"
    return to_csv(columns, rows), "text/csv; charset=utf-8", "csv"
