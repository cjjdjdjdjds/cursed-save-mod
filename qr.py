"""Генерация QR-картинки для входа в аккаунт (родной диалог Telegram)."""
import io


def qr_png(data: str, box_size: int = 10, border: int = 2) -> bytes:
    """Возвращает PNG с QR-кодом, содержащим data (tg://login?token=...)."""
    import qrcode

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    # qrcode>=7 отдаёт обёртку PilImage, у неё есть .get_image()
    if hasattr(img, "get_image"):
        img = img.get_image()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
