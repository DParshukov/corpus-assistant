"use strict";

const statusBox = document.querySelector("#training-status");
const startForm = document.querySelector("#start-training");
const result = document.querySelector("#training-result");
const editor = document.querySelector("#exercise-form");
const documents = document.querySelector("#exercise-document");
const chunks = document.querySelector("#exercise-chunk");
const preview = document.querySelector("#exercise-preview");
const excerpt = document.querySelector("#exercise-excerpt");
const runTab = document.querySelector("#open-run");
const catalogTab = document.querySelector("#open-catalog");
const storageKey = "corpus-training";
let library = [];
let editing = null;
let sourceRequest = 0;
let working = false;

function el(tag, value) {
  const item = document.createElement(tag);
  item.textContent = value;
  return item;
}

async function request(path, data, method = "POST") {
  const options = data === undefined ? {} : {
    method,
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(data),
  };
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) {
    const details = payload.detail;
    throw new Error(typeof details === "string" ? details : "Проверь поля формы.");
  }
  return payload;
}

function setTab(catalog) {
  catalogTab.setAttribute("aria-pressed", String(catalog));
  runTab.setAttribute("aria-pressed", String(!catalog));
  document.querySelector("#training-play").hidden = catalog;
  document.querySelector("#training-catalog").hidden = !catalog;
  statusBox.textContent = "";
}

runTab.onclick = () => setTab(false);
catalogTab.onclick = () => setTab(true);

function fillChunks(selected = 1) {
  const document = library.find(item => item.id === documents.value);
  const options = [];
  for (let index = 1; index <= (document?.chunk_count || 0); index++) {
    options.push(new Option(String(index), String(index), false, index === selected));
  }
  chunks.replaceChildren(...options);
  loadExcerpt();
}

async function loadExcerpt() {
  const sequence = ++sourceRequest;
  preview.hidden = true;
  excerpt.textContent = "";
  if (!documents.value || !chunks.value) return;
  try {
    const source = await request("/api/documents/" + documents.value + "/sources/" + chunks.value);
    if (sequence !== sourceRequest) return;
    excerpt.textContent = source.passage;
    preview.hidden = false;
  } catch (error) {
    if (sequence === sourceRequest) statusBox.textContent = error.message;
  }
}

documents.onchange = () => { editor.elements.quote.value = ""; fillChunks(); };
chunks.onchange = () => { editor.elements.quote.value = ""; loadExcerpt(); };
document.querySelector("#take-quote").onclick = () => {
  const selection = window.getSelection();
  if (!excerpt.contains(selection.anchorNode) || !excerpt.contains(selection.focusNode)) {
    statusBox.textContent = "Выдели нужное предложение в тексте фрагмента.";
    return;
  }
  editor.elements.quote.value = selection.toString().trim().slice(0, 1000);
  statusBox.textContent = "";
};

function edit(caseData) {
  editing = caseData?.id || null;
  editor.reset();
  document.querySelector("#editor-title").textContent = editing ? "Редактирование задания" : "Новое задание";
  if (caseData) {
    for (const key of ["title", "topic", "question", "explanation"]) {
      editor.elements.namedItem(key).value = caseData[key];
    }
    editor.elements.answers.value = caseData.answers.join("\n");
    if (caseData.active) {
      documents.value = caseData.source.document_id;
      editor.elements.quote.value = caseData.quote;
    } else {
      documents.value = "";
      statusBox.textContent = "Источник ушёл в архив. Выбери действующую редакцию и новую цитату.";
    }
  }
  fillChunks(caseData?.active ? caseData.source.chunk : 1);
}

async function loadCases() {
  const cases = await request("/api/training/cases");
  const list = document.querySelector("#exercise-list");
  list.replaceChildren();
  const topics = document.querySelector("#training-topic");
  const selected = topics.value;
  const active = cases.filter(item => item.active);
  topics.replaceChildren(new Option("Все темы", ""), ...[...new Set(active.map(item => item.topic))]
    .sort((a, b) => a.localeCompare(b, "ru")).map(topic => new Option(topic)));
  if ([...topics.options].some(option => option.value === selected)) topics.value = selected;
  for (const item of cases) {
    const article = document.createElement("article");
    article.className = "exercise-card";
    article.append(el("h3", item.title), el("p", item.topic + " · " + item.source.filename + " · v" + item.source.revision));
    if (!item.active) article.append(el("strong", "Требует пересмотра"));
    const button = el("button", "Редактировать");
    button.type = "button";
    button.className = "quiet-button";
    button.onclick = () => edit(item);
    article.append(button);
    list.append(article);
  }
  if (!cases.length) list.append(el("p", "Добавь первое задание по документу."));
}

document.querySelector("#clear-exercise").onclick = () => { statusBox.textContent = ""; edit(null); };
editor.onsubmit = async event => {
  event.preventDefault();
  const submit = editor.querySelector('[type="submit"]');
  submit.disabled = true;
  try {
    const values = Object.fromEntries(new FormData(editor));
    values.chunk = Number(values.chunk);
    values.answers = values.answers.split("\n").map(line => line.trim()).filter(Boolean);
    const url = "/api/training/cases" + (editing ? "/" + editing : "");
    const saved = await request(url, values, editing ? "PUT" : "POST");
    await loadCases();
    edit(saved);
    statusBox.textContent = "Задание сохранено.";
  } catch (error) {
    statusBox.textContent = error.message;
  } finally { submit.disabled = false; }
};

function review(record) {
  const card = document.createElement("article");
  card.className = "exercise-card";
  card.append(el("h3", record.case.title));
  for (const attempt of record.attempts) {
    card.append(el("p", (attempt.correct ? "Верно · " : "Ошибка · ") + attempt.answer));
  }
  card.append(el("p", "Эталон — " + record.case.answers.join(" / ")),
    el("p", record.case.explanation),
    citationButton(record.case.source, [{number: 1, quote: record.case.quote}], "Открыть источник"));
  return card;
}

function render(view) {
  localStorage.setItem(storageKey, view.id);
  result.hidden = false;
  result.replaceChildren();
  const mode = view.mode === "practice" ? "Тренировка" : "Проверка знаний";
  const progress = document.createElement("progress");
  progress.max = view.total;
  progress.value = view.status === "complete" ? view.total : view.position - 1;
  progress.setAttribute("aria-label", "Прогресс прохождения");
  result.append(el("h2", mode), progress);
  if (view.status === "complete") {
    result.append(el("h3", `Верно ${view.correct} из ${view.total}`),
      el("p", "С первой попытки — " + view.first_try),
      ...view.results.map(review));
    return;
  }
  result.append(el("small", `Задание ${view.position} из ${view.total} · ${view.current.topic}`),
    el("h3", view.current.title), el("p", view.current.question));
  if (view.status === "review") {
    result.append(review(view.review));
    const actions = document.createElement("div");
    actions.className = "screenshot-actions";
    for (const [action, label] of [
      ["next", view.position === view.total ? "Посмотреть итог" : "Дальше"],
      ...(view.can_retry ? [["retry", "Ответить ещё раз"]] : []),
    ]) {
      const button = el("button", label);
      button.className = action === "next" ? "screenshot-primary" : "quiet-button";
      button.onclick = () => respond(view, action);
      actions.append(button);
    }
    result.append(actions);
    return;
  }
  const answerForm = document.createElement("form");
  const input = document.createElement("input");
  input.required = true;
  input.maxLength = 300;
  input.id = "training-answer";
  const label = el("label", "Ваш ответ");
  label.htmlFor = input.id;
  const send = el("button", "Проверить");
  if (view.mode === "exam") send.textContent = "Отправить ответ";
  send.className = "screenshot-primary";
  answerForm.append(label, input, send);
  answerForm.onsubmit = event => {
    event.preventDefault();
    respond(view, "answer", input.value);
  };
  result.append(answerForm);
}

async function run(path, data) {
  if (working) return;
  working = true;
  const buttons = [...document.querySelectorAll("#start-training button, #training-result button")];
  const disabled = buttons.map(button => button.disabled);
  buttons.forEach(button => { button.disabled = true; });
  try {
    render(await request(path, data));
    statusBox.textContent = "";
  } catch (error) {
    statusBox.textContent = error.message;
  } finally {
    working = false;
    buttons.forEach((button, index) => { button.disabled = disabled[index]; });
  }
}

function respond(view, action, answer = "") {
  run("/api/training/runs/" + view.id + "/resume", {prompt_id: view.prompt_id, action, answer});
}

startForm.onsubmit = event => {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(startForm));
  values.count = Number(values.count);
  run("/api/training/runs", values);
};

Promise.all([request("/api/documents"), loadCases()]).then(([items]) => {
  library = items;
  documents.replaceChildren(new Option("Выбрать документ", ""), ...items.map(
    item => new Option(item.filename + " · v" + item.revision, item.id)
  ));
}).catch(error => { statusBox.textContent = error.message; });

const saved = localStorage.getItem(storageKey);
if (saved) run("/api/training/runs/" + encodeURIComponent(saved));
