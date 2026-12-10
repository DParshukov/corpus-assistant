from langsmith import tracing_context

from corpus_assistant.application.training import CaseInput
from corpus_assistant.application.use_cases import Services
from corpus_assistant.bootstrap import build_services
from corpus_assistant.settings import Settings

CASES = (
    (
        "otpusk.md",
        "Срок подачи",
        "Отпуск",
        "За сколько календарных дней подают заявку на плановый отпуск?",
        ["14", "14 дней", "14 календарных дней"],
        "Регламент требует подать заявку минимум за 14 календарных дней.",
        "Заявку на плановый отпуск нужно подать в кадровом портале минимум "
        "за 14 календарных дней до начала отпуска.",
    ),
    (
        "it-access.md",
        "Категория заявки на VPN",
        "Удалённый доступ",
        "Как называется категория заявки на VPN в сервисе поддержки?",
        ["Удалённый доступ"],
        "Для корпоративного VPN в сервисе поддержки есть категория «Удалённый доступ».",
        "Заявку на доступ к корпоративному VPN оформляют в сервисе поддержки "
        "в категории «Удалённый доступ».",
    ),
    (
        "otpusk.md",
        "Согласование отпуска",
        "Отпуск",
        "Кто согласует плановый отпуск? Назови обе стороны.",
        [
            "непосредственный руководитель и отдел кадров",
            "отдел кадров и непосредственный руководитель",
        ],
        "Заявку согласуют непосредственный руководитель и отдел кадров.",
        "Отпуск согласуют непосредственный руководитель и отдел кадров.",
    ),
    (
        "it-access.md",
        "Защита подключения",
        "Удалённый доступ",
        "Какой вид аутентификации обязателен для подключения к VPN?",
        ["двухфакторная аутентификация", "2FA"],
        "Для доступа к VPN инструкция требует двухфакторную аутентификацию.",
        "Для подключения к VPN обязательна двухфакторная аутентификация.",
    ),
    (
        "support.md",
        "Первая реакция на P1",
        "Поддержка",
        "Сколько минут отводится на первую реакцию на инцидент P1?",
        ["15", "15 минут"],
        "Для первой реакции на P1 отведено 15 минут.",
        "Срок первой реакции на инцидент P1 составляет 15 минут.",
    ),
    (
        "support.md",
        "Обновление статуса P1",
        "Поддержка",
        "Как часто команда сообщает о ходе устранения инцидента P1?",
        ["30 минут", "каждые 30 минут"],
        "Обновление о ходе устранения P1 отправляют каждые 30 минут.",
        "О ходе устранения инцидента P1 команда сообщает каждые 30 минут.",
    ),
)


def load_training_examples(services: Services) -> None:
    documents = {doc.filename: doc for doc in services.list_documents.execute()}
    titles = {case.title for case in services.training.cases()}
    for filename, title, topic, question, answers, explanation, quote in CASES:
        if title in titles:
            print(f"{title} — уже есть")
            continue
        document = documents.get(filename)
        if document is None:
            print(f"{title} — загрузите {filename}")
            continue
        for chunk in range(1, document.chunk_count + 1):
            source = services.list_documents.source(document.id, chunk)
            if quote in " ".join(source.passage.split()):
                services.training.save_case(
                    CaseInput(
                        title, topic, question, answers, explanation, document.id, chunk, quote
                    )
                )
                print(f"{title} — добавлено")
                break
        else:
            print(f"{title} — цитата отсутствует в действующей редакции")


if __name__ == "__main__":
    with tracing_context(enabled=False):
        load_training_examples(build_services(Settings()))
