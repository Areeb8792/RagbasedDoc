import io
import logging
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
DEFAULT_MAX_ARCHIVE_ENTRIES = 5000
DEFAULT_MAX_ARCHIVE_UNCOMPRESSED_BYTES = 150 * 1024 * 1024  # 150 MB
DEFAULT_MAX_PLAIN_TEXT_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_ZIP_BOMB_RATIO = 100
MAX_XML_SCAN_BYTES = 512 * 1024
logger = logging.getLogger(__name__)

_BLOCKED_MAGIC_PREFIXES = (
    b'MZ',           # PE/DOS executable / DLL
    b'\x7fELF',      # Linux ELF executable
    b'#!/',          # Shell/script shebang
    b'#! /',
)

_DANGEROUS_PDF_TOKENS_RE = re.compile(
    rb'/(?:JavaScript|JS|Launch|RichMedia|EmbeddedFile|SubmitForm|ImportData)\b'
)
_SUSPICIOUS_RELS_TARGET_RE = re.compile(
    rb'TargetMode=["\']External["\'][^>]*Target=["\']\s*(?:file:|smb:|ftp:|\\\\|javascript:|vbscript:)',
    re.IGNORECASE,
)


def scan_uploaded_file_for_malware(uploaded_file) -> None:
    """
    Optional external ClamAV socket hook (disabled by default on 1.9 GiB EC2 hosts
    because clamav databases require ~1.2-1.6 GiB RAM). Active-content and polyglot
    inspection runs synchronously on all uploads inside <5 MiB memory.
    """
    if not getattr(settings, 'ENABLE_CLAMAV_SCAN', False):
        return
    socket_path = getattr(settings, 'CLAMD_SOCKET_PATH', '/var/run/clamav/clamd.ctl')
    try:
        import clamd
        cd = clamd.ClamdUnixSocket(path=socket_path)
        pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else 0
        uploaded_file.seek(0)
        res = cd.instream(uploaded_file)
        uploaded_file.seek(pos)
        status = res.get('stream', ('OK', None)) if isinstance(res, dict) else ('OK', None)
        if status[0] == 'FOUND':
            raise ValidationError(f"Uploaded file rejected by malware scanner ({status[1]}).")
    except ValidationError:
        raise
    except ImportError:
        logger.warning('[UPLOAD-SCAN] ENABLE_CLAMAV_SCAN=True but clamd package is not installed.')
    except Exception as exc:
        raise ValidationError('Malware scanning service is unavailable; upload rejected fail-closed.') from exc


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

    uploaded_file.seek(0)
    raw = uploaded_file.read()
    uploaded_file.seek(0)
    if _DANGEROUS_PDF_TOKENS_RE.search(raw):
        raise ValidationError('PDF active scripting, launch actions, or embedded payload objects are prohibited.')

    # Verify structural readability when PyMuPDF is installed without unbounded parsing
    try:
        import fitz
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
        max_entries = int(getattr(settings, 'MAX_ARCHIVE_ENTRIES', DEFAULT_MAX_ARCHIVE_ENTRIES))
        max_uncompressed = int(getattr(settings, 'MAX_ARCHIVE_UNCOMPRESSED_BYTES', DEFAULT_MAX_ARCHIVE_UNCOMPRESSED_BYTES))
        with zipfile.ZipFile(io.BytesIO(raw), 'r') as zf:
            infos = zf.infolist()
            if len(infos) > max_entries:
                raise ValidationError(f'Archive exceeds maximum allowed entry count ({max_entries}).')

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
                if total_uncompressed > max_uncompressed:
                    raise ValidationError(
                        f'Document archive exceeds safe decompressed size limit ({max_uncompressed // (1024 * 1024)}MB).'
                    )

            if total_uncompressed > 5 * 1024 * 1024 and total_compressed > 0:
                if (total_uncompressed / total_compressed) > MAX_ZIP_BOMB_RATIO:
                    raise ValidationError('Suspicious archive compression ratio rejected.')

            if '[Content_Types].xml' not in names:
                raise ValidationError(f'Invalid {ext.upper()} package: missing [Content_Types].xml.')
            if ext == '.docx' and 'word/document.xml' not in names:
                raise ValidationError('Invalid .DOCX package structure.')
            if ext == '.pptx' and 'ppt/presentation.xml' not in names:
                raise ValidationError('Invalid .PPTX package structure.')

            # Reject VBA macros, ActiveX controls, embedded binaries, XML DTD/XXE, and unsafe external links
            for info in infos:
                lower_name = info.filename.lower()
                if lower_name.endswith('vbaproject.bin') or '/activex/' in lower_name:
                    raise ValidationError(f'Macro or ActiveX payloads inside {ext.upper()} archives are prohibited.')
                if '/embeddings/' in lower_name and info.file_size <= 5 * 1024 * 1024:
                    member_bytes = zf.read(info.filename)
                    if any(member_bytes.lstrip().startswith(sig) for sig in _BLOCKED_MAGIC_PREFIXES):
                        raise ValidationError('Embedded executable binary detected inside document archive.')
                if (lower_name.endswith('.xml') or lower_name.endswith('.rels')) and info.file_size <= MAX_XML_SCAN_BYTES:
                    chunk = zf.read(info.filename)
                    if re.search(rb'<!(?:DOCTYPE|ENTITY)\b', chunk, re.IGNORECASE):
                        raise ValidationError('Unsafe XML DTD/ENTITY declaration detected in archive.')
                    if lower_name.endswith('.rels') and _SUSPICIOUS_RELS_TARGET_RE.search(chunk):
                        raise ValidationError('Unsafe external relationship URI detected in document archive.')
    except ValidationError:
        raise
    except zipfile.BadZipFile:
        raise ValidationError(f'Corrupted or invalid {ext.upper()} archive.')


def _validate_plain_text(uploaded_file) -> None:
    max_txt_bytes = int(getattr(settings, 'MAX_PLAIN_TEXT_UPLOAD_BYTES', DEFAULT_MAX_PLAIN_TEXT_BYTES))
    if getattr(uploaded_file, 'size', 0) > max_txt_bytes:
        raise ValidationError(
            f'Plain-text and Markdown uploads cannot exceed {max_txt_bytes // (1024 * 1024)}MB.'
        )
    uploaded_file.seek(0)
    raw = uploaded_file.read(max_txt_bytes + 1)
    uploaded_file.seek(0)
    if len(raw) > max_txt_bytes:
        raise ValidationError(
            f'Plain-text and Markdown uploads cannot exceed {max_txt_bytes // (1024 * 1024)}MB.'
        )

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

    scan_uploaded_file_for_malware(uploaded_file)
    uploaded_file.seek(0)
    return safe_name, ext.lstrip('.')
