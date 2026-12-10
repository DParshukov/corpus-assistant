from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from docx import Document as WordDocument
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from langchain_core.documents import Document as LangChainDocument
from langchain_text_splitters import RecursiveCharacterTextSplitter
from lxml.etree import XMLSyntaxError
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from corpus_assistant.domain.errors import DocumentError
from corpus_assistant.domain.models import DocumentText, ParsedDocument, Passage

SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx"}
MAX_EXTRACTED_CHARACTERS = 1_000_000


class LangChainDocumentParser:
    def __init__(self, chunk_size: int, chunk_overlap: int) -> None:
        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", " ", ""],
            add_start_index=True,
        )

    def parse(self, filename: str, data: bytes) -> ParsedDocument:
        suffix = PurePosixPath(filename).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise DocumentError("Поддерживаются форматы TXT, MD, PDF и DOCX.")

        try:
            if suffix == ".pdf":
                sections = self._pdf_sections(data)
            elif suffix == ".docx":
                sections = self._word_sections(data)
            else:
                sections = [
                    LangChainDocument(
                        page_content=data.decode("utf-8-sig"), metadata={"location": "Текст"}
                    )
                ]
        except DocumentError:
            raise
        except (
            BadZipFile,
            PyPdfError,
            XMLSyntaxError,
            PackageNotFoundError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            NotImplementedError,
            RecursionError,
        ) as exc:
            raise DocumentError(
                "Не удалось прочитать файл. Проверьте формат и кодировку UTF-8 для TXT и MD."
            ) from exc

        for section in sections:
            section.page_content = section.page_content.replace("\x00", "")
        if sum(len(section.page_content) for section in sections) > MAX_EXTRACTED_CHARACTERS:
            raise DocumentError("В документе больше 1 000 000 символов.")
        passages = []
        anchors = []
        full_text = []
        for index, section in enumerate(sections):
            location = section.metadata["location"]
            full_text.append(Passage(section.page_content, location))
            for chunk in self.splitter.split_documents([section]):
                if chunk.page_content.strip():
                    passages.append(Passage(chunk.page_content, location))
                    anchors.append((index, chunk.metadata["start_index"]))
        return ParsedDocument(passages, DocumentText(full_text, anchors))

    @staticmethod
    def _pdf_sections(data: bytes) -> list[LangChainDocument]:
        reader = PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise DocumentError("Снимите защиту с PDF перед загрузкой.")
        if len(reader.pages) > 200:
            raise DocumentError("Загрузите PDF объёмом до 200 страниц.")
        return [
            LangChainDocument(
                page_content=page.extract_text() or "", metadata={"location": f"Страница {number}"}
            )
            for number, page in enumerate(reader.pages, start=1)
        ]

    @staticmethod
    def _word_sections(data: bytes) -> list[LangChainDocument]:
        with ZipFile(BytesIO(data)) as package:
            if sum(entry.file_size for entry in package.infolist()) > 30 * 1024 * 1024:
                raise DocumentError("Распакованный DOCX превышает 30 МБ.")
        document = WordDocument(BytesIO(data))
        sections: list[LangChainDocument] = []
        location = "Текст"
        paragraphs: list[str] = []
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                paragraphs.extend(" | ".join(cell.text for cell in row.cells) for row in block.rows)
            elif block.style and block.style.name.startswith("Heading"):
                if paragraphs:
                    sections.append(
                        LangChainDocument(
                            page_content="\n\n".join(paragraphs), metadata={"location": location}
                        )
                    )
                location = block.text.strip()[:160] or "Текст"
                paragraphs = [block.text]
            else:
                paragraphs.append(block.text)
        if paragraphs:
            sections.append(
                LangChainDocument(
                    page_content="\n\n".join(paragraphs), metadata={"location": location}
                )
            )
        return sections
