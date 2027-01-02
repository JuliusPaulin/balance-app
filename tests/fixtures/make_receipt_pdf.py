"""Synthetic Flate-compressed receipt PDF for tests (no real merchant data)."""

from __future__ import annotations

import zlib


def make_flate_receipt_pdf(
    *,
    merchant: str = "TEST MARKET OY DEMO STORE",
    lines: list[tuple[str, str]] | None = None,
    total: str = "12.50",
    date: str = "2026-03-15",
    encoding: str = "latin-1",
    till_header: str | None = None,
) -> bytes:
    """Minimal one-page PDF whose content stream is Flate-compressed.

    Mirrors the packaged-app path for text supermarket PDFs: selectable text
    lives inside a ``/FlateDecode`` stream, so a raw ``(…)`` scrape of the
    file bytes finds nothing and the old code fell through to Vision.

    ``encoding`` of ``mac_roman`` writes Finnish letters the way K-Ruoka
    till PDFs do (``ä`` as 0x8A) and declares ``/MacRomanEncoding`` on the
    font — the regression the Latin-1 decoder used to miss.
    """
    if lines is None:
        lines = [("Demo Milk 1L", "1.50"), ("Demo Bread", "2.00"),
                 ("Demo Butter", "3.00"), ("Demo Juice", "6.00")]
    codec = "mac_roman" if encoding == "mac_roman" else "latin-1"

    def _lit(s: str) -> str:
        # PDF literal strings are raw bytes; escape the few specials.
        raw = s.encode(codec, errors="replace")
        out = bytearray()
        for b in raw:
            if b in (0x28, 0x29, 0x5C):  # ( ) \
                out.append(0x5C)
            out.append(b)
        return out.decode("latin-1")

    parts = [
        "BT",
        "/F1 12 Tf",
        "50 750 Td",
        f"({_lit(merchant)}) Tj",
    ]
    if till_header:
        parts.append("0 -18 Td")
        parts.append(f"({_lit(till_header)}) Tj")
    for name, price in lines:
        parts.append("0 -18 Td")
        parts.append(f"({_lit(f'{name} {price}')}) Tj")
    parts.extend([
        "0 -22 Td",
        f"({_lit(f'YHTEENSÄ {total}')}) Tj",
        "0 -18 Td",
        f"({_lit(f'Date {date}')}) Tj",
        "0 -18 Td",
        f"({_lit('Thank you for shopping with us today')}) Tj",
        "ET",
    ])
    content = ("\n".join(parts) + "\n").encode("latin-1")
    stream = zlib.compress(content)

    font_encoding = (
        b"/Encoding /MacRomanEncoding "
        if encoding == "mac_roman"
        else b""
    )
    objs: list[bytes] = [
        b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n",
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n",
        (
            b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 800] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n"
        ),
        (
            b"4 0 obj<< /Length %d /Filter /FlateDecode >>stream\n" % len(stream)
            + stream
            + b"\nendstream\nendobj\n"
        ),
        (
            b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            + font_encoding
            + b">>endobj\n"
        ),
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(b"xref\n0 %d\n" % len(offsets))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(b"%010d 00000 n \n" % off)
    out.extend(
        b"trailer<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(offsets), xref_pos)
    )
    return bytes(out)
