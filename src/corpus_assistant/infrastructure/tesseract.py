import os
import subprocess
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from corpus_assistant.domain.errors import DocumentError, RecognitionUnavailable

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 12000000
MAX_RECOGNIZED_CHARS = 2000


def recognize(data: bytes) -> str:
    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG"]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise DocumentError("Поддерживаются снимки размером до 12 мегапикселей.")
            oriented = ImageOps.exif_transpose(image).convert("RGBA")
            page = Image.new("RGB", oriented.size, "white")
            page.paste(oriented, mask=oriented.getchannel("A"))
            normalized = BytesIO()
            page.save(normalized, format="PNG")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise DocumentError("Выберите читаемый скриншот в формате PNG или JPEG.") from error

    try:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "rus+eng", "--psm", "11"],
            input=normalized.getvalue(),
            capture_output=True,
            check=True,
            timeout=15,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
    except subprocess.TimeoutExpired as error:
        raise RecognitionUnavailable(
            "Распознавание заняло слишком много времени. Обрежьте снимок и повторите."
        ) from error
    except (OSError, subprocess.CalledProcessError) as error:
        raise RecognitionUnavailable(
            "Tesseract недоступен. Проверьте сборку и языковые пакеты в контейнере."
        ) from error
    text = result.stdout.decode("utf-8").strip()[:MAX_RECOGNIZED_CHARS]
    return text if any(char.isalnum() for char in text) else ""
