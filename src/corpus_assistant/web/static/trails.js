"use strict";

const form = document.querySelector("#trail-form");
const question = document.querySelector("#trail-question");
const first = document.querySelector("#trail-start");
const notice = document.querySelector("#trail-notice");
const result = document.querySelector("#trail-result");
const steps = document.querySelector("#trail-steps");
const outcome = document.querySelector("#trail-outcome");
let busy = false;

function el(tag, value) {
  const item = document.createElement(tag);
  item.textContent = value;
  return item;
}

async function request(path, data) {
  const options = data === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(data),
  };
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(typeof payload.detail === "string" ? payload.detail : "Проверьте поля запроса.");
  }
  return payload;
}

function render(view) {
  localStorage.setItem("corpus-document-trail", view.id);
  result.hidden = false;
  steps.replaceChildren();
  for (const step of view.steps) {
    const row = document.createElement("li");
    const {source} = step;
    row.append(el("h3", source.filename + " · v" + source.revision),
      el("small", step.entered_via), el("p", step.quote),
      citationButton(source, [{number: source.number, quote: step.quote}], "Открыть источник"));
    steps.append(row);
  }
  outcome.replaceChildren();
  if (view.clarification) {
    const prompt = view.clarification;
    outcome.append(el("h3", prompt.question));
    const choices = document.createElement("div");
    choices.className = "screenshot-actions";
    for (const option of prompt.options) {
      const button = el("button", option.label);
      button.type = "button";
      button.className = "quiet-button";
      button.onclick = () => run("/api/trails/" + view.id + "/resume", {
        prompt_id: prompt.id, filename: option.filename,
      });
      choices.append(button);
    }
    outcome.append(choices);
  } else {
    outcome.append(el("h3", view.status === "complete" ? "Результат" : "Поиск остановлен"),
      el("p", view.message));
  }
}

async function run(path, data) {
  if (busy) return;
  busy = true;
  const buttons = [...document.querySelectorAll("#trail-search, #trail-outcome button")];
  buttons.forEach(button => { button.disabled = true; });
  notice.textContent = "Ищем по связанным документам…";
  try {
    const view = await request(path, data);
    question.value = view.question;
    render(view);
    notice.textContent = "";
  } catch (error) {
    notice.textContent = error.message;
  } finally {
    busy = false;
    buttons.forEach(button => { button.disabled = false; });
  }
}

form.onsubmit = event => {
  event.preventDefault();
  run("/api/trails", {question: question.value, document_id: first.value || null});
};

request("/api/documents").then(documents => {
  for (const document of documents) first.add(new Option(document.filename, document.id));
}).catch(error => { notice.textContent = error.message; });

const saved = localStorage.getItem("corpus-document-trail");
if (saved) run("/api/trails/" + encodeURIComponent(saved));
