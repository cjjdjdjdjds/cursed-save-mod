"""Глубокий анализ файла: хеши, сигнатуры, строки, ссылки, архивы, EXIF. Текст без разметки (VK)."""
import hashlib
import mimetypes
import os
import re
import tarfile
import zipfile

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

SUSPICIOUS_KEYWORDS = [
    "password", "passwd", "pwd", "secret", "token", "api_key", "apikey",
    "private_key", "seed phrase", "mnemonic", "wallet", "crypto",
    "ransom", "decrypt", "encrypt", "keylogger", "stealer", "grabber",
    "discord", "telegram", "session", "cookie", "bypass", "crack",
    "keygen", "patch", "inject", "shellcode", "metasploit", "mimikatz",
    "powershell", "cmd.exe", "rundll32", "reg add", "schtasks",
]

URL_RE = re.compile(r"(https?://[^\s\"'<>]+|www\.[^\s\"'<>]+|t\.me/[^\s\"'<>]+|vk\.com/[^\s\"'<>]+)", re.I)
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
STRING_RE = re.compile(rb"[\x20-\x7e]{4,}")


def _hash_file(path):
    md5, sha256 = hashlib.md5(), hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            md5.update(chunk)
            sha256.update(chunk)
    return md5.hexdigest(), sha256.hexdigest()


def _magic(path):
    with open(path, "rb") as f:
        head = f.read(512)
    info = []
    checks = [
        (b"MZ", "MZ/PE (Windows-исполняемый)"),
        (b"\x7fELF", "ELF (Linux-исполняемый)"),
        (b"PK\x03\x04", "ZIP (ZIP/JAR/APK/Office)"),
        (b"\x1f\x8b", "GZIP"),
        (b"Rar!", "RAR"),
        (b"7z\xbc\xaf\x27\x1c", "7z"),
        (b"\xff\xd8\xff", "JPEG"),
        (b"\x89PNG", "PNG"),
        (b"GIF8", "GIF"),
        (b"%PDF", "PDF"),
        (b"\x1a\x45\xdf\xa3", "MKV/WebM"),
    ]
    for sig, name in checks:
        if head.startswith(sig):
            info.append(name)
    if b"ftyp" in head[:32]:
        info.append("MP4")
    if head.startswith(b"ID3"):
        info.append("MP3")
    return info


def _strings(path, limit=2_000_000):
    try:
        with open(path, "rb") as f:
            data = f.read(limit)
    except Exception:
        return []
    out = []
    for m in STRING_RE.finditer(data):
        s = m.group(0).decode("ascii", errors="ignore").strip()
        if len(s) >= 4:
            out.append(s)
    return out


def _archive(path, ext):
    names, dangerous, kind = [], [], None
    try:
        if ext == ".zip" or zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as z:
                names = z.namelist()[:100]
            kind = "ZIP"
        elif ext in (".tar", ".gz", ".tgz") or tarfile.is_tarfile(path):
            with tarfile.open(path) as t:
                names = [m.name for m in t.getmembers()[:100]]
            kind = "TAR"
    except Exception as e:  # noqa: BLE001
        return [], [], f"ошибка чтения архива: {e}"
    for n in names:
        if os.path.splitext(n.lower())[1] in DANGEROUS_EXTS:
            dangerous.append(n)
    return names, dangerous, kind


def _exif(path):
    lines = []
    try:
        from PIL import Image
        from PIL.ExifTags import TAGS

        with Image.open(path) as img:
            lines.append(f"Формат: {img.format}, размер: {img.size}, режим: {img.mode}")
            exif = None
            try:
                exif = img.getexif()
            except Exception:  # noqa: BLE001
                pass
            if exif:
                for tag_id, value in list(exif.items())[:20]:
                    tag = TAGS.get(tag_id, str(tag_id))
                    lines.append(f"EXIF {tag}: {str(value)[:120]}")
            else:
                lines.append("EXIF: нет данных")
    except ImportError:
        lines.append("EXIF: Pillow не установлен")
    except Exception as e:  # noqa: BLE001
        lines.append(f"EXIF: не прочитать ({e})")
    return lines


def analyze_file(path, filename="", size_hint=0):
    size = os.path.getsize(path) if os.path.exists(path) else size_hint
    name = filename or os.path.basename(path) or "file"
    ext = os.path.splitext(name.lower())[1]
    parts = name.lower().split(".")
    double_ext = len(parts) >= 3 and parts[-1] in (DANGEROUS_EXTS | SUSPICIOUS_EXTS)

    md5, sha256 = _hash_file(path)
    magic = _magic(path)
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"

    danger, susp, notes = [], [], []

    if ext in DANGEROUS_EXTS:
        danger.append(f"Опасное расширение: {ext}")
    elif ext in SUSPICIOUS_EXTS:
        susp.append(f"Подозрительное расширение: {ext}")
    if double_ext:
        susp.append("Двойное расширение (маскировка типа)")
    if not ext:
        susp.append("Нет расширения")

    if any("MZ" in m or "ELF" in m for m in magic):
        danger.append("Исполняемый файл (MZ/ELF)")
    notes.append("Сигнатуры: " + (", ".join(magic) if magic else "неизвестный/текстовый формат"))

    if size == 0:
        susp.append("Пустой файл (0 байт)")
    if size > 10 * 1024 * 1024:
        notes.append(f"Большой файл: {size / 1024 / 1024:.1f} МБ")

    blob = "\n".join(_strings(path)[:5000])
    body = blob[:1_000_000]
    urls = URL_RE.findall(body)[:10]
    ips = IP_RE.findall(body)[:10]
    if urls:
        susp.append(f"Ссылок внутри: {len(urls)}")
    if ips:
        susp.append(f"IP-адресов внутри: {len(ips)}")

    low = body.lower()
    kws = [k for k in SUSPICIOUS_KEYWORDS if k in low][:10]
    if kws:
        susp.append("Подозрительные слова: " + ", ".join(kws))

    names, dangerous_inside, kind = _archive(path, ext)
    if kind in ("ZIP", "TAR") and names:
        notes.append(f"{kind}: файлов внутри: {len(names)}")
        if dangerous_inside:
            danger.append("В архиве опасные файлы: " + ", ".join(dangerous_inside[:5]))
    elif ext in (".rar", ".7z"):
        notes.append("RAR/7z: содержимое без внешних утилит не читается")

    exif_lines = []
    if mime.startswith("image/") or ext in (".jpg", ".jpeg", ".png", ".webp", ".tiff"):
        exif_lines = _exif(path)

    preview = ""
    if mime.startswith("text/") or ext in (".txt", ".md", ".py", ".js", ".json", ".csv", ".log", ".html"):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                preview = f.read(500)
        except Exception:  # noqa: BLE001
            preview = ""

    verdict = "🔴 ОПАСНО" if danger else ("🟡 ПОДОЗРИТЕЛЬНО" if susp else "🟢 ВОЗМОЖНО БЕЗОПАСНО")

    out = [
        f"🔍 Анализ файла — {verdict}",
        "",
        f"📄 Имя: {name}",
        f"🧩 Расширение: {ext or '—'}",
        f"📐 MIME: {mime}",
        f"📦 Размер: {size} байт ({size / 1024:.1f} КБ)",
        f"🔑 MD5: {md5}",
        f"🔑 SHA256: {sha256}",
        "",
    ]
    if notes:
        out.append("ℹ️ Сигнатуры и заметки:")
        out += [f"• {n}" for n in notes]
        out.append("")
    if danger:
        out.append("⛔ Опасные признаки:")
        out += [f"• {d}" for d in danger]
        out.append("")
    if susp:
        out.append("⚠️ Подозрительные признаки:")
        out += [f"• {s}" for s in susp]
        out.append("")
    if urls:
        out.append("🔗 Ссылки внутри:")
        out += [f"• {u}" for u in urls]
        out.append("")
    if ips:
        out.append("🌐 IP внутри:")
        out += [f"• {i}" for i in ips]
        out.append("")
    if exif_lines:
        out.append("📷 EXIF:")
        out += [f"• {line}" for line in exif_lines]
        out.append("")
    if preview:
        out.append("📝 Превью:")
        out.append(preview)
        out.append("")
    out.append("⚠️ Это не антивирус. Для полной проверки прогони файл через VirusTotal.")
    return "\n".join(out)
