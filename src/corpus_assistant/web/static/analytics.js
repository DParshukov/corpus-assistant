"use strict";

const notice = document.querySelector("#notice");
const refresh = document.querySelector("#refresh");
const labels = {graph: "По графу", hybrid: "Гибридный", text: "По словам", vector: "По векторам"};

function item(tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  return node;
}

function list(id, values) {
  document.getElementById(id).replaceChildren(...(values.length ? values : ["Пока нет данных"]).map(value => item("li", value)));
}

async function update() {
  refresh.disabled = true;
  try {
    const response = await fetch("/api/analytics");
    if (!response.ok) throw new Error();
    const data = await response.json();
    notice.textContent = data.total ? "" : "Задайте первый вопрос в Корпусе, чтобы увидеть статистику.";
    const metrics = [
      ["Запросы", data.total], ["Среднее время", data.average_ms + " мс"],
      ["Оценки", data.rated], ["Положительные", data.rated ? data.positive_percent + "%" : "—"],
    ];
    document.querySelector("#metrics").replaceChildren(...metrics.map(([caption, value]) => {
      const card = item("div", caption);
      card.append(item("strong", value));
      return card;
    }));
    const rows = Object.entries(data.modes).map(([key, stats]) => {
      const row = document.createElement("tr");
      const values = [labels[key], stats.count, stats.answered, stats.count ? stats.ms + " мс" : "—",
        stats.count ? stats.coverage + "%" : "—"];
      row.append(...values.map(value => item("td", value)));
      return row;
    });
    document.querySelector("#modes").replaceChildren(...rows);
    list("popular", data.popular.map(([name, count]) => name + " · " + count));
    list("missing", data.missing);
    list("reviews", data.reviews.map(entry => entry.question + " — " + entry.comment));
  } catch {
    notice.textContent = "Не удалось получить статистику. Попробуйте обновить данные.";
  } finally { refresh.disabled = false; }
}

refresh.onclick = update;
update();
