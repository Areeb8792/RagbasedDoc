import logging
import time
from pathlib import Path
from django.conf import settings

logger = logging.getLogger(__name__)


class DocumentExtractor:
    """
    Extracts text and structural metadata (page numbers, section headings, slides)
    from validated PDF, DOCX, PPTX, TXT, and MD documents with explicit resource bounds.
    """

    @classmethod
    def _timeout_seconds(cls) -> int:
        return int(getattr(settings, 'DOCUMENT_PARSER_TIMEOUT_SECONDS', 60))

    @classmethod
    def _max_chars(cls) -> int:
        return int(getattr(settings, 'MAX_EXTRACTED_CHARS', 2_000_000))

    @classmethod
    def _check_deadline(cls, started_at: float) -> None:
        if (time.monotonic() - started_at) > cls._timeout_seconds():
            raise TimeoutError('Document parsing exceeded maximum execution time limit.')

    @classmethod
    def extract(cls, file_path, original_filename=''):
        ext = Path(original_filename or file_path).suffix.lower()

        if ext == '.pdf':
            return cls.extract_pdf(file_path)
        if ext == '.docx':
            return cls.extract_docx(file_path)
        if ext == '.pptx':
            return cls.extract_pptx(file_path)
        if ext in ('.txt', '.md'):
            return cls.extract_txt(file_path)
        raise ValueError(f'Unsupported file format: {ext}')

    @classmethod
    def extract_pdf(cls, file_path):
        import fitz  # PyMuPDF

        started_at = time.monotonic()
        max_pages = int(getattr(settings, 'MAX_PDF_PAGES', 400))
        max_chars = cls._max_chars()

        doc = fitz.open(file_path)
        extracted_pages = []
        total_text_chars = 0

        try:
            page_count = len(doc)
            if page_count > max_pages:
                raise ValueError(f'PDF exceeds maximum allowed page limit ({max_pages} pages).')

            for page_idx in range(page_count):
                cls._check_deadline(started_at)
                page = doc[page_idx]
                page_num = page_idx + 1
                text = page.get_text('text').strip()
                if text:
                    if total_text_chars + len(text) > max_chars:
                        remaining = max(0, max_chars - total_text_chars)
                        text = text[:remaining]
                    total_text_chars += len(text)
                    extracted_pages.append({
                        'content': text,
                        'page_number': page_num,
                        'section_title': f'Page {page_num}',
                        'extraction_method': 'pymupdf_pdf',
                        'metadata': {
                            'page': page_num,
                            'total_pages': page_count,
                            'width': page.rect.width,
                            'height': page.rect.height,
                        },
                    })
                if total_text_chars >= max_chars:
                    break

            if page_count > 0 and total_text_chars < 50:
                logger.warning('PDF appears scanned or has minimal selectable text.')
                if not extracted_pages:
                    extracted_pages.append({
                        'content': '[Scanned Document / Non-selectable text detected. OCR recommended for full extraction]',
                        'page_number': 1,
                        'section_title': 'Notice',
                        'extraction_method': 'scanned_fallback',
                        'metadata': {'scanned': True, 'total_pages': page_count},
                    })
        finally:
            doc.close()

        return extracted_pages

    @classmethod
    def extract_docx(cls, file_path):
        from docx import Document

        started_at = time.monotonic()
        max_chars = cls._max_chars()
        doc = Document(file_path)
        extracted_sections = []
        current_section_title = 'Introduction'
        current_buffer = []
        total_chars = 0

        for para in doc.paragraphs:
            cls._check_deadline(started_at)
            text = para.text.strip()
            if not text:
                continue

            if total_chars + len(text) > max_chars:
                break

            if para.style and para.style.name and 'Heading' in para.style.name:
                if current_buffer:
                    extracted_sections.append({
                        'content': '\n'.join(current_buffer),
                        'page_number': None,
                        'section_title': current_section_title,
                        'extraction_method': 'docx_structure',
                        'metadata': {'section': current_section_title},
                    })
                    current_buffer = []
                current_section_title = text[:255]
            else:
                current_buffer.append(text)
                total_chars += len(text)

        for table_idx, table in enumerate(doc.tables):
            cls._check_deadline(started_at)
            if total_chars >= max_chars:
                break
            table_rows = []
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                table_rows.append(' | '.join(cells))
            if table_rows:
                table_text = f'Table {table_idx + 1}:\n' + '\n'.join(table_rows)
                if total_chars + len(table_text) <= max_chars:
                    current_buffer.append(table_text)
                    total_chars += len(table_text)

        if current_buffer:
            extracted_sections.append({
                'content': '\n'.join(current_buffer),
                'page_number': None,
                'section_title': current_section_title,
                'extraction_method': 'docx_structure',
                'metadata': {'section': current_section_title},
            })

        return extracted_sections

    @classmethod
    def extract_pptx(cls, file_path):
        from pptx import Presentation

        started_at = time.monotonic()
        max_chars = cls._max_chars()
        prs = Presentation(file_path)
        extracted_slides = []
        total_chars = 0

        for slide_idx, slide in enumerate(prs.slides):
            cls._check_deadline(started_at)
            slide_num = slide_idx + 1
            slide_texts = []
            slide_title = f'Slide {slide_num}'

            for shape in slide.shapes:
                if hasattr(shape, 'text') and shape.text.strip():
                    text = shape.text.strip()
                    if shape == slide.shapes[0] and len(text) < 100:
                        slide_title = text
                    slide_texts.append(text)

            if slide_texts:
                joined = '\n'.join(slide_texts)
                if total_chars + len(joined) > max_chars:
                    joined = joined[:max(0, max_chars - total_chars)]
                total_chars += len(joined)
                extracted_slides.append({
                    'content': joined,
                    'page_number': slide_num,
                    'section_title': slide_title[:255],
                    'extraction_method': 'pptx_slide',
                    'metadata': {'slide_number': slide_num, 'slide_title': slide_title[:255]},
                })
            if total_chars >= max_chars:
                break

        return extracted_slides

    @classmethod
    def extract_txt(cls, file_path):
        max_chars = cls._max_chars()
        with open(file_path, 'r', encoding='utf-8', errors='replace') as fh:
            text = fh.read(max_chars).strip()
        if not text:
            return []
        return [{
            'content': text,
            'page_number': 1,
            'section_title': 'Document Content',
            'extraction_method': 'plain_text',
            'metadata': {'page': 1},
        }]
