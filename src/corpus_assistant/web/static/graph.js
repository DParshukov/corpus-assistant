"use strict";

const topic = document.querySelector("#topic");
const network = document.querySelector("#network");
const facts = document.querySelector("#facts");
const notice = document.querySelector("#notice");
let edges = [];

function node(tag, value, style) {
  const el = document.createElement(tag);
  el.textContent = value;
  if (style) el.className = style;
  return el;
}

function render() {
  const selected = topic.value;
  const links = edges.filter(edge => edge.from === selected || edge.to === selected);
  const related = new Set(links.map(edge => edge.from === selected ? edge.to : edge.from));
  related.delete("");
  const items = [...related];
  const count = new Set(links.map(edge => edge.document_id)).size;
  notice.textContent = "Документов — " + count + " · Связанных тем — " + items.length;
  network.hidden = false;
  network.replaceChildren();
  const root = node("strong", selected);
  const branches = node("div", "", "branches");
  network.append(root, branches);
  for (const name of items) {
    const button = node("button", name);
    button.onclick = () => { topic.value = name; render(); };
    branches.append(button);
  }
  if (!items.length) branches.append(node("span", "Упоминания в документах"));
  facts.replaceChildren();
  for (const edge of links) {
    const card = node("article", "", "result");
    const subject = edge.from || edge.filename;
    card.append(node("h2", [subject, edge.relation, edge.to].join(" → ")),
      node("p", edge.quote, "answer"),
      node("p", edge.filename + " · v" + edge.revision + " · фрагмент " + edge.chunk, "note"));
    facts.append(card);
  }
}

topic.onchange = render;
fetch("/api/graph").then(response => {
  if (!response.ok) throw new Error();
  return response.json();
}).then(data => {
  edges = data;
  const names = new Set(edges.flatMap(edge => [edge.from, edge.to]).filter(Boolean));
  if (!names.size) {
    notice.textContent = "В базе пока нет распознанных тем.";
    return;
  }
  for (const name of [...names].sort((a,b) => a.localeCompare(b,"ru"))) {
    topic.add(new Option(name, name));
  }
  if (names.has("Отпуск")) topic.value = "Отпуск";
  render();
}).catch(() => { notice.textContent = "Не удалось получить граф знаний."; });
