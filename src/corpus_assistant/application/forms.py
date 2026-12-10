import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, time
from typing import Literal

from corpus_assistant.domain.errors import DocumentError, RecordNotFound
from corpus_assistant.domain.models import Citation, SearchOptions

type FieldKind = Literal["text", "textarea", "date", "time"]


@dataclass(frozen=True, slots=True)
class FormField:
    name: str
    label: str
    kind: FieldKind = "text"
    max_length: int = 120


@dataclass(frozen=True, slots=True)
class FormTemplate:
    id: str
    title: str
    fields: tuple[FormField, ...]


@dataclass(frozen=True, slots=True)
class FormDetails:
    template: FormTemplate
    defaults: dict[str, str]
    hints: list[Citation]


TEMPLATES = {
    template.id: template
    for template in (
        FormTemplate(
            "vpn",
            "Заявка на доступ к VPN",
            (
                FormField("employee", "Сотрудник"),
                FormField("department", "Подразделение"),
                FormField("category", "Категория в сервисе поддержки"),
                FormField("reason", "Зачем нужен доступ", "textarea", 600),
            ),
        ),
        FormTemplate(
            "guest",
            "Заявка на гостевой пропуск",
            (
                FormField("guest", "Имя гостя"),
                FormField("host", "Встречающий сотрудник"),
                FormField("visit_date", "Дата визита", "date", 10),
                FormField("visit_time", "Время визита", "time", 5),
            ),
        ),
    )
}
CATEGORY = re.compile(r"категори\w*\s+[«\"]([^»\"\n]{1,120})[»\"]", re.I)


class FormWizard:
    def __init__(
        self,
        search: Callable[[str, SearchOptions], list[Citation]],
        render: Callable[[str, list[tuple[str, str]]], bytes],
    ) -> None:
        self.search = search
        self.render = render

    def templates(self) -> list[FormTemplate]:
        return list(TEMPLATES.values())

    @staticmethod
    def _template(template_id: str) -> FormTemplate:
        template = TEMPLATES.get(template_id)
        if template is None:
            raise RecordNotFound("Шаблон не найден.")
        return template

    def details(self, template_id: str) -> FormDetails:
        template = self._template(template_id)
        options = SearchOptions(mode="text")
        if template_id == "vpn":
            sources = self.search("VPN категория сервис поддержки", options)
            categories: dict[str, tuple[str, Citation]] = {}
            for source in sources:
                for sentence in re.split(r"(?<=[.!?])\s+|\n", source.excerpt):
                    category = CATEGORY.search(sentence)
                    if "vpn" in sentence.casefold() and category:
                        value = category[1].strip()
                        categories.setdefault(value.casefold(), (value, source))
            if len(categories) == 1:
                value, source = next(iter(categories.values()))
                return FormDetails(template, {"category": value}, [source])
            return FormDetails(template, {}, [source for _, source in categories.values()])

        sources = self.search("гостевой пропуск заявку визит", options)
        for source in sources:
            excerpt = source.excerpt.casefold()
            if "пропуск" in excerpt and "до визита" in excerpt:
                return FormDetails(template, {}, [source])
        return FormDetails(template, {}, [])

    def download(self, template_id: str, values: dict[str, str]) -> bytes:
        template = self._template(template_id)
        fields = {field.name for field in template.fields}
        if values.keys() - fields:
            raise DocumentError("В бланке есть неизвестное поле.")
        rows = []
        for field in template.fields:
            value = values.get(field.name, "").strip()
            if not value:
                raise DocumentError(f"Заполните поле «{field.label}».")
            if len(value) > field.max_length or re.search(
                r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", value
            ):
                raise DocumentError(f"Проверьте длину и формат поля «{field.label}».")
            if field.kind in ("date", "time"):
                try:
                    value = (
                        date.fromisoformat(value).strftime("%d.%m.%Y")
                        if field.kind == "date"
                        else time.fromisoformat(value).strftime("%H:%M")
                    )
                except ValueError as error:
                    raise DocumentError(f"Проверьте формат поля «{field.label}».") from error
            rows.append((field.label, value))
        return self.render(template.title, rows)
