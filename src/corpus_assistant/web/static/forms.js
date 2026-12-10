"use strict";

const form = document.querySelector("#request-form");
const selector = document.querySelector("#template");
const fields = document.querySelector("#request-fields");
const guidance = document.querySelector("#form-guidance");
const download = document.querySelector("#download");
const message = document.querySelector("#form-status");

async function getDetails(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("Не удалось загрузить шаблон.");
  return response.json();
}

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

async function changeTemplate() {
  selector.disabled = download.disabled = true;
  fields.replaceChildren();
  guidance.replaceChildren();
  guidance.hidden = true;
  message.textContent = "Загружаем шаблон…";
  try {
    const {template, defaults, hints} = await getDetails("/api/forms/" + selector.value);
    for (const field of template.fields) {
      const row = document.createElement("div");
      const label = element("label", field.label);
      const input = document.createElement(field.kind === "textarea" ? "textarea" : "input");
      if (field.kind !== "textarea") input.type = field.kind;
      else input.rows = 3;
      input.name = field.name;
      input.id = "field-" + field.name;
      input.required = true;
      input.maxLength = field.max_length;
      input.value = defaults[field.name] || "";
      label.htmlFor = input.id;
      row.append(label, input);
      fields.append(row);
    }
    if (hints.length > 1) {
      guidance.append(element("p", "В инструкциях указаны разные категории. Сверьте источники перед заполнением."));
    }
    for (const hint of hints) {
      const details = document.createElement("details");
      details.className = "source";
      details.append(
        element("summary", "Инструкция · " + hint.filename + " · v" + hint.revision),
        element("p", hint.excerpt), citationButton(hint, [], "Открыть в документе")
      );
      guidance.append(details);
      guidance.hidden = false;
    }
    message.textContent = "";
    download.disabled = false;
  } catch (error) {
    message.textContent = error.message;
  } finally {
    selector.disabled = false;
  }
}

selector.onchange = changeTemplate;
form.onsubmit = async event => {
  event.preventDefault();
  if (download.disabled) return;
  const template = selector.value;
  const values = Object.fromEntries(new FormData(form));
  selector.disabled = download.disabled = true;
  message.textContent = "Готовим бланк…";
  try {
    const response = await fetch("/api/forms/" + template + "/download", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({values}),
    });
    if (!response.ok) {
      const error = await response.json();
      throw new Error(typeof error.detail === "string" ? error.detail : "Проверьте поля заявки.");
    }
    const link = document.createElement("a");
    const url = URL.createObjectURL(await response.blob());
    link.href = url;
    link.download = template + "-request.docx";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    message.textContent = "Бланк готов.";
  } catch (error) {
    message.textContent = error.message;
  } finally {
    selector.disabled = download.disabled = false;
  }
};

getDetails("/api/forms").then(templates => {
  for (const template of templates) selector.add(new Option(template.title, template.id));
  return changeTemplate();
}).catch(error => { message.textContent = error.message; });
