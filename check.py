import hashlib
import mimetypes
import os
import re
import tarfile
import zipfile

from utils import esc

# Опасные расширения
DANGEROUS_EXTS = {
    ".exe", ".scr", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse",
    ".jar", ".war", ".apk", ".msi", ".dll", ".com", ".pif", ".hta", ".lnk",
    ".sh", ".bash", ".zsh", ".run", ".elf", ".so", ".dylib", ".gadget",
    ".wsf", ".wsh", ".scf", ".cpl", ".inf", ".reg", ".msh", ".msc",
}

SUSPICIOUS_EXTS = {
    ".zip", ".rar", ".7z", ".tar", ".gz", ".iso", ".img", ".dmg",
    ".docm", ".xlsm", ".pptm", ".dotm", ".xltm", ".html", ".htm", ".svg",
    ".py", ".rb", ".php", ".pl", ".lua", ".swf", ".xap",
}

# Подозрительные слова в строках
SUSPICIOUS_KEYWORDS = [
    "password", "passwd", "pwd", "secret", "token", "api_key", "apikey",
    "private_key", "seed phrase", "mnemonic", "wallet", "crypto",
    "ransom", "decrypt", "encrypt", "keylogger", "stealer", "grabber",
    "discord", "telegram", "session", "cookie", "bypass", "crack",
    "keygen", "patch", "inject", "shellcode", "metasploit", "mimikatz",
    "powershell", "cmd.exe", "rundll32", "reg add", "schtasks",
    "http://", "https://", "ftp://", "ws://", "wss://",
]

URL_RE = re.compile(r"(https?://[^\s\"'<>]+|www\.[^\s\"'<>]+|t\.me/[^\s\"'<>]+|ftp://[^\s\"'<>]+)", re.IGNORECASE)
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
STRING_RE = re.compile(rb"[\x20-\x7e]{4,}")
# Кириллические строки тоже
STRING_RE_U = re.compile(r"[А-Яа-яЁёA-Za-z0-9 _\-./\\:;@#%+=]{4,}")


def _hash_file(path: str):
    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            md5.update(chunk)
            sha256.update(chunk)
    return md5.hexdigest(), sha256.hexdigest()


def _magic_info(path: str):
    with open(path, "rb") as f:
        head = f.read(512)
    info = []
    if head.startswith(b"MZ"):
        info.append("MZ/PE заголовок (Windows-исполняемый)")
    if head.startswith(b"\x7fELF"):
        info.append("ELF-заголовок (Linux-исполняемый)")
    if head.startswith(b"PK\x03\x04"):
        info.append("ZIP-сигнатура (ZIP/JAR/APK/Office)")
    if head.startswith(b"\x1f\x8b"):
        info.append("GZIP-сигнатура")
    if head.startswith(b"Rar!"):
        info.append("RAR-сигнатура")
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        info.append("7z-сигнатура")
    if head.startswith(b"\xff\xd8\xff"):
        info.append("JPEG-сигнатура")
    if head.startswith(b"\x89PNG"):
        info.append("PNG-сигнатура")
    if head.startswith(b"GIF8"):
        info.append("GIF-сигнатура")
    if head.startswith(b"%PDF"):
        info.append("PDF-сигнатура")
    if head.startswith(b"ID3") or head[0:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        info.append("MP3-сигнатура")
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        info.append("MKV/WebM-сигнатура")
    if head.startswith(b"\x00\x00\x00\x18ftyp") or b"ftyp" in head[:32]:
        info.append("MP4-сигнатура")
    return info, head


def _extract_strings(path: str, limit: int = 2000000):
    strings = []
    try:
        with open(path, "rb") as f:
            data = f.read(limit)
        for m in STRING_RE.finditer(data):
            try:
                s = m.group(0).decode("ascii", errors="ignore").strip()
                if len(s) >= 4:
                    strings.append(s)
            except Exception:
                continue
    except Exception:
        pass
    return strings


def _archive_listing(path: str, ext: str):
    names = []
    dangerous_inside = []
    try:
        if ext == ".zip" or zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                names = z.namelist()[:100]
                for n in names:
                    _, e = os.path.splitext(n.lower())
                    if e in DANGEROUS_EXTS:
                        dangerous_inside.append(n)
            return names, dangerous_inside, "ZIP"
        if ext in (".tar", ".gz", ".tgz") or tarfile.is_tarfile(path):
            with tarfile.open(path) as t:
                members = t.getmembers()[:100]
                names = [m.name for m in members]
                for n in names:
                    _, e = os.path.splitext(n.lower())
                    if e in DANGEROUS_EXTS:
                        dangerous_inside.append(n)
            return names, dangerous_inside, "TAR"
    except Exception as e:
        return [], [], f"ошибка чтения архива: {e}"
    return [], [], None


def _exif_info(path: str):
    lines = []
    try:
        from PIL import Image
        from PIL.ExifTags import TAGS, GPSTAGS

        with Image.open(path) as img:
            lines.append(f"Формат: {img.format}, размер: {img.size}, режим: {img.mode}")
            exif = None
            try:
                exif = img.getexif()
            except Exception:
                exif = None
            if exif:
                for tag_id, value in exif.items():
                    tag = TAGS.get(tag_id, str(tag_id))
                    val = str(value)[:200]
                    lines.append(f"EXIF {tag}: {val}")
                    if tag == "GPSInfo":
                        try:
                            gps = {}
                            for gps_tag_id, gps_val in value.items():
                                gps[GPSTAGS.get(gps_tag_id, str(gps_tag_id))] = gps_val
                            lines.append(f"GPS: {gps}")
                        except Exception:
                            pass
            else:
                lines.append("EXIF: нет данных")
    except ImportError:
        lines.append("EXIF: Pillow не установлен, пропуск")
    except Exception as e:
        lines.append(f"EXIF: не удалось прочитать ({e})")
    return lines


def analyze_file(path: str, filename: str = "", mime_hint: str = "", size_hint: int = 0) -> str:
    """Глубокий анализ файла. Возвращает HTML-отчёт."""
    size = os.path.getsize(path) if os.path.exists(path) else size_hint
    name = filename or os.path.basename(path) or "file"
    _, ext = os.path.splitext(name.lower())
    # Двойное расширение: file.pdf.exe
    parts = name.lower().split(".")
    double_ext = len(parts) >= 3 and parts[-1] in DANGEROUS_EXTS | SUSPICIOUS_EXTS

    md5, sha256 = _hash_file(path)
    magic, head = _magic_info(path)
    guessed_mime, _ = mimetypes.guess_type(name)
    mime = mime_hint or guessed_mime or "application/octet-stream"

    reasons_danger = []
    reasons_susp = []
    notes = []

    # --- Расширение ---
    if ext in DANGEROUS_EXTS:
        reasons_danger.append(f"Опасное расширение: <code>{esc(ext)}</code>")
    elif ext in SUSPICIOUS_EXTS:
        reasons_susp.append(f"Подозрительное расширение: <code>{esc(ext)}</code>")
    if double_ext:
        reasons_susp.append("Двойное расширение (маскировка типа)")
    if not ext:
        reasons_susp.append("Нет расширения")

    # --- Magic ---
    is_exe = any("MZ/PE" in m or "ELF" in m for m in magic)
    if is_exe:
        reasons_danger.append("Исполняемый файл (MZ/ELF)")
    if magic:
        notes.append("Сигнатуры: " + ", ".join(esc(m) for m in magic))
    else:
        notes.append("Сигнатуры: неизвестный/текстовый формат")

    # --- Размер ---
    if size == 0:
        reasons_susp.append("Пустой файл (0 байт)")
    if size > 10 * 1024 * 1024:
        notes.append(f"Большой файл: {size / 1024 / 1024:.1f} МБ")

    # --- Строки и ссылки ---
    strings = _extract_strings(path)
    text_blob = "\n".join(strings[:5000])
    urls = URL_RE.findall(text_blob)[:20]
    ips = IP_RE.findall(text_blob)[:10]
    if urls:
        reasons_susp.append(f"Найдено ссылок: {len(urls)}")
    if ips:
        reasons_susp.append(f"Найдено IP-адресов: {len(ips)}")

    found_keywords = []
    low_blob = text_blob.lower()
    for kw in SUSPICIOUS_KEYWORDS:
        if kw in low_blob:
            found_keywords.append(kw)
    if found_keywords:
        # URL сами по себе не делают файл опасным, но подсвечиваем
        real_kw = [k for k in found_keywords if not k.startswith("http")]
        if real_kw:
            reasons_susp.append("Подозрительные слова: " + ", ".join(esc(k) for k in real_kw[:10]))

    # --- Архив ---
    archive_names = []
    archive_danger = []
    archive_kind = None
    if ext in (".zip", ".jar", ".apk", ".docx", ".xlsx", ".pptx", ".odt") or any("ZIP" in m for m in magic):
        archive_names, archive_danger, archive_kind = _archive_listing(path, ext)
        if archive_kind == "ZIP" and archive_names:
            notes.append(f"ZIP: файлов внутри: {len(archive_names)}")
            if archive_danger:
                reasons_danger.append("В архиве есть опасные файлы: " + ", ".join(esc(x) for x in archive_danger[:5]))
    elif ext in (".tar", ".gz", ".tgz"):
        archive_names, archive_danger, archive_kind = _archive_listing(path, ext)
        if archive_kind == "TAR" and archive_names:
            notes.append(f"TAR: файлов внутри: {len(archive_names)}")
            if archive_danger:
                reasons_danger.append("В архиве есть опасные файлы: " + ", ".join(esc(x) for x in archive_danger[:5]))
    elif ext in (".rar", ".7z"):
        notes.append("RAR/7z: содержимое без внешних утилит не читается")

    # --- EXIF для изображений ---
    exif_lines = []
    if mime.startswith("image/") or ext in (".jpg", ".jpeg", ".png", ".webp", ".tiff", ".heic"):
        exif_lines = _exif_info(path)

    # --- Текстовый превью ---
    preview = ""
    if mime.startswith("text/") or ext in (".txt", ".md", ".py", ".js", ".json", ".csv", ".log", ".html", ".css"):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                preview = f.read(800)
        except Exception:
            preview = ""

    # --- Вердикт ---
    if reasons_danger:
        verdict = "🔴 ОПАСНО"
    elif reasons_susp:
        verdict = "🟡 ПОДОЗРИТЕЛЬНО"
    else:
        verdict = "🟢 ВОЗМОЖНО БЕЗОПАСНО"

    # --- Отчёт ---
    lines = []
    lines.append(f"🔍 <b>Анализ файла</b> — {verdict}")
    lines.append("")
    lines.append(f"📄 Имя: <code>{esc(name)}</code>")
    lines.append(f"🧩 Расширение: <code>{esc(ext or '—')}</code>")
    lines.append(f"📐 MIME: <code>{esc(mime)}</code>")
    lines.append(f"📦 Размер: <b>{size} байт</b> ({size / 1024:.1f} КБ)")
    lines.append(f"🔑 MD5: <code>{md5}</code>")
    lines.append(f"🔑 SHA256: <code>{sha256}</code>")
    if notes:
        lines.append("")
        lines.append("ℹ️ <b>Сигнатуры и заметки:</b>")
        for n in notes:
            lines.append(f"• {n}")
    if reasons_danger:
        lines.append("")
        lines.append("⛔ <b>Опасные признаки:</b>")
        for r in reasons_danger:
            lines.append(f"• {r}")
    if reasons_susp:
        lines.append("")
        lines.append("⚠️ <b>Подозрительные признаки:</b>")
        for r in reasons_susp:
            lines.append(f"• {r}")
    if urls:
        lines.append("")
        lines.append("🔗 <b>Ссылки внутри (до 10):</b>")
        for u in urls[:10]:
            lines.append(f"• <code>{esc(u[:120])}</code>")
    if ips:
        lines.append("")
        lines.append("🌐 <b>IP-адреса (до 10):</b>")
        for ip in ips[:10]:
            lines.append(f"• <code>{esc(ip)}</code>")
    if archive_names:
        lines.append("")
        lines.append("🗂 <b>Содержимое архива (до 20):</b>")
        for n in archive_names[:20]:
            lines.append(f"• <code>{esc(n[:120])}</code>")
    if exif_lines:
        lines.append("")
        lines.append("📷 <b>EXIF:</b>")
        for e in exif_lines[:15]:
            lines.append(f"• {esc(e[:200])}")
    if preview:
        lines.append("")
        lines.append("📝 <b>Текстовое превью (до 800 символов):</b>")
        lines.append(f"<code>{esc(preview[:800])}</code>")
    lines.append("")
    lines.append("⚠️ <i>Это не антивирус. Для полной проверки прогони файл через VirusTotal.</i>")
    return "\n".join(lines)