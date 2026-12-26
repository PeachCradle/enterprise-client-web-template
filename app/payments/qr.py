"""生成收款地址二维码。"""
from __future__ import annotations

import io

import qrcode
from qrcode.image.pure import PyPNGImage


def address_qr_png(data: str) -> bytes:
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    try:
        image = qr.make_image(fill_color="#1d1d1f", back_color="white")
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        image = qr.make_image(image_factory=PyPNGImage)
        buf = io.BytesIO()
        image.save(buf)
        return buf.getvalue()
