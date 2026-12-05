import io
import os
import re
import uuid
import zipfile
from pathlib import Path
from typing import Tuple

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.text import get_valid_filename


ALLOWED_EXTENSIONS = ('.pdf', '.docx', '.pptx', '.txt', '.md')
MAX_ARCHIVE_ENTRIES = 2000
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_ZIP_BOMB_RATIO = 100
MAX_XML_SCAN_BYTES = 512 * 1024

_BLOCKED_MAGIC_PREFIXES = (
    b'MZ',           # PE/DOS executable / DLL
    b'\x7fELF',      # Linux ELF executable
    b'#!/',          # Shell/script shebang
    b'#! /',
)


def sanitize_upload_filename(filename: str) -> Tuple[str, str]:
    """
    Normalizes an uploaded filename to strip directory traversal segments,
    null bytes, and unsafe characters while preserving its lowercased extension.
    """
    raw = str(filename or 'document').replace('\x00', '').replace('\\', '/')
    base = os.path.basename(raw).strip()
    if not base or base in ('.', '..'):
        base = 'document'
    safe_name = get_valid_filename(base)
    if not safe_name or safe_name.startswith('.'):
        safe_name = f"document{Path(base).suffix.lower()}"
    ext = Path(safe_name).suffix.lower()
    return safe_name[:255], ext


def secure_document_upload_path(instance, filename: str) -> str:
    """
    Generates a randomized, traversal-proof internal object/disk storage path
    decoupled from the client-supplied filename.
    """
    _, ext = sanitize_upload_filename(filename)
    safe_ext = ext if ext in ALLOWED_EXTENSIONS else '.bin'
    now = timezone.now()
    return f"documents/{now:%Y}/{now:%m}/{uuid.uuid4().hex}{safe_ext}"


def _read_header(uploaded_file, size: int = 2048) -> bytes:
    pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else 0
    uploaded_file.seek(0)
    header = uploaded_file.read(size)
    uploaded_file.seek(pos)
    return header or b''


def _validate_pdf_bytes(uploaded_file) -> None:
    header = _read_header(uploaded_file, 1024)
    # Strip optional UTF-8 BOM or leading ASCII whitespace
    stripped = header.lstrip(b'\xef\xbb\xbf \t\r\n')
    if any(stripped.startswith(sig) for sig in _BLOCKED_MAGIC_PREFIXES):
        raise ValidationError('Executable or script payloads cannot be uploaded as PDF.')
    if b'%PDF-' not in header[:1024]:
        raise ValidationError('Invalid PDF file signature (%PDF- header missing).')

    # Verify structural readability when PyMuPDF is installed without unbounded parsing
    try:
        import fitz
        uploaded_file.seek(0)
        raw = uploaded_file.read()
        uploaded_file.seek(0)
        doc = fitz.open(stream=raw, filetype='pdf')
        try:
            max_pages = getattr(settings, 'MAX_PDF_PAGES', 400)
            if len(doc) == 0:
                raise ValidationError('PDF document contains zero pages.')
            if len(doc) > max_pages:
                raise ValidationError(f'PDF exceeds maximum allowed page limit ({max_pages} pages).')
        finally:
            doc.close()
    except ImportError:
        uploaded_file.seek(0)
    except ValidationError:
        uploaded_file.seek(0)
        raise
    except Exception:
        uploaded_file.seek(0)
        raise ValidationError('Uploaded PDF could not be parsed as a valid PDF structure.')


def _validate_ooxml_archive(uploaded_file, ext: str) -> None:
    header = _read_header(uploaded_file, 16)
    if not header.startswith((b'PK\x03\x04', b'PK\x05\x06')):
        raise ValidationError(f'Invalid {ext.upper()} archive signature.')

    uploaded_file.seek(0)
    raw = uploaded_file.read()
    uploaded_file.seek(0)

    try:
        with zipfile.ZipFile(io.BytesIO(raw), 'r') as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                raise ValidationError(f'Archive exceeds maximum allowed entry count ({MAX_ARCHIVE_ENTRIES}).')

            total_uncompressed = 0
            total_compressed = 0
            names = set()
            for info in infos:
                name = info.filename
                if name.startswith('/') or '..' in Path(name).parts or '\\' in name:
                    raise ValidationError('Unsafe path traversal entry detected inside document archive.')
                names.add(name)
                total_uncompressed += max(0, info.file_size)
                total_compressed += max(0, info.compress_size)
                if total_uncompressed > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                    raise ValidationError('Document archive exceeds safe decompressed size limit (100MB).')

            if total_uncompressed > 5 * 1024 * 1024 and total_compressed > 0:
                if (total_uncompressed / total_compressed) > MAX_ZIP_BOMB_RATIO:
                    raise ValidationError('Suspicious archive compression ratio rejected.')

            if '[Content_Types].xml' not in names:
                raise ValidationError(f'Invalid {ext.upper()} package: missing [Content_Types].xml.')
            if ext == '.docx' and 'word/document.xml' not in names:
                raise ValidationError('Invalid .DOCX package structure.')
            if ext == '.pptx' and 'ppt/presentation.xml' not in names:
                raise ValidationError('Invalid .PPTX package structure.')

            # Check XML members for dangerous DTD / XXE constructs
            for info in infos:
                if info.filename.lower().endswith('.xml') and info.file_size <= MAX_XML_SCAN_BYTES:
                    chunk = zf.read(info.filename)
                    if re.search(rb'<!(?:DOCTYPE|ENTITY)\b', chunk, re.IGNORECASE):
                        raise ValidationError('Unsafe XML DTD/ENTITY declaration detected in archive.')
    except ValidationError:
        raise
    except zipfile.BadZipFile:
        raise ValidationError(f'Corrupted or invalid {ext.upper()} archive.')


def _validate_plain_text(uploaded_file) -> None:
    uploaded_file.seek(0)
    raw = uploaded_file.read()
    uploaded_file.seek(0)

    if b'\x00' in raw:
        raise ValidationError('Binary NUL bytes are not permitted in text or Markdown documents.')
    stripped = raw[:64].lstrip()
    if any(stripped.startswith(sig) for sig in _BLOCKED_MAGIC_PREFIXES):
        raise ValidationError('Executable or script payloads cannot be uploaded as text documents.')
    try:
        raw.decode('utf-8')
    except UnicodeDecodeError:
        raise ValidationError('Text and Markdown files must be valid UTF-8.')


def validate_uploaded_document_file(uploaded_file) -> Tuple[str, str]:
    """
    Centralized validation for all document uploads:
    - Size cap & non-empty check
    - Filename sanitization & strict extension allowlist
    - File-signature / OOXML / UTF-8 structural verification independent of browser MIME
    Returns (sanitized_original_filename, extension_without_dot).
    """
    if not uploaded_file:
        raise ValidationError('No document file supplied.')

    max_size = getattr(settings, 'MAX_UPLOAD_SIZE', 25 * 1024 * 1024)
    if uploaded_file.size <= 0:
        raise ValidationError('Uploaded file cannot be empty.')
    if uploaded_file.size > max_size:
        raise ValidationError(f'File size exceeds maximum allowed size ({max_size // (1024 * 1024)}MB).')

    safe_name, ext = sanitize_upload_filename(getattr(uploaded_file, 'name', 'document'))
    allowed_exts = tuple(e.lower() for e in getattr(settings, 'ALLOWED_UPLOAD_EXTENSIONS', ALLOWED_EXTENSIONS))
    if ext not in allowed_exts:
        raise ValidationError(f"Unsupported file type. Allowed: {', '.join(allowed_exts)}")

    if ext == '.pdf':
        _validate_pdf_bytes(uploaded_file)
    elif ext in ('.docx', '.pptx'):
        _validate_ooxml_archive(uploaded_file, ext)
    elif ext in ('.txt', '.md'):
        _validate_plain_text(uploaded_file)

    uploaded_file.seek(0)
    return safe_name, ext.lstrip('.')
