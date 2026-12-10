"use strict";

const fileInput = document.querySelector("#screenshot-file");
const preview = document.querySelector("#screenshot-preview");
const recognize = document.querySelector("#recognize");
const example = document.querySelector("#example");
const recognitionStatus = document.querySelector("#recognition-status");
const text = document.querySelector("#screenshot-text");
const question = document.querySelector("#screenshot-question");
const form = document.querySelector("#screenshot-form");
const findAnswer = document.querySelector("#find-answer");
const result = document.querySelector("#screenshot-result");
const answer = document.querySelector("#screenshot-answer");
const sources = document.querySelector("#screenshot-sources");
let selected = null;
let previewUrl = null;
let recognizing = false;

function selectFile(file) {
  if (recognizing || findAnswer.disabled || !file) return false;
  if (!["image/png", "image/jpeg"].includes(file.type) || file.size > 8 * 1024 * 1024) {
    recognitionStatus.textContent = "Выберите PNG или JPEG размером до 8 МБ.";
    return false;
  }
  selected = file;
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = URL.createObjectURL(file);
  preview.src = previewUrl;
  preview.hidden = false;
  recognize.disabled = false;
  text.value = "";
  result.hidden = true;
  recognitionStatus.textContent = "Снимок готов к распознаванию.";
  return true;
}

async function post(url, body, headers = {}) {
  const response = await fetch(url, {method: "POST", headers, body});
  const data = await response.json();
  if (!response.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Проверьте введённые данные.");
  }
  return data;
}

fileInput.onchange = () => {
  selectFile(fileInput.files[0]);
  fileInput.value = "";
};

document.addEventListener("paste", event => {
  const item = [...event.clipboardData.items].find(entry => entry.type.startsWith("image/"));
  if (item && selectFile(item.getAsFile())) event.preventDefault();
});

example.onclick = async () => {
  example.disabled = true;
  try {
    const response = await fetch("/static/example-vpn.png");
    if (!response.ok) throw new Error("Не удалось загрузить учебный снимок.");
    if (selectFile(await response.blob())) question.value = "Что выбрать в поле «Категория»?";
  } catch (error) {
    recognitionStatus.textContent = error.message;
  } finally {
    example.disabled = false;
  }
};

recognize.onclick = async () => {
  if (!selected || findAnswer.disabled) return;
  recognizing = true;
  recognize.disabled = fileInput.disabled = example.disabled = findAnswer.disabled = true;
  text.readOnly = true;
  recognitionStatus.textContent = "Распознаём текст…";
  const data = new FormData();
  data.append("file", selected, selected.name || "screenshot.png");
  try {
    const payload = await post("/api/screenshots/recognize", data);
    text.value = payload.text;
    recognitionStatus.textContent = payload.text
      ? "Проверьте распознанный текст перед поиском."
      : "Текст не читается. Попробуйте обрезать снимок или введите подписи вручную.";
  } catch (error) {
    recognitionStatus.textContent = error.message;
  } finally {
    recognizing = false;
    recognize.disabled = fileInput.disabled = example.disabled = findAnswer.disabled = false;
    text.readOnly = false;
  }
};

form.onsubmit = async event => {
  event.preventDefault();
  if (findAnswer.disabled) return;
  findAnswer.disabled = true;
  result.hidden = false;
  answer.textContent = "Ищем инструкцию…";
  sources.replaceChildren();
  try {
    const payload = await post("/api/screenshots/ask",
      JSON.stringify({question: question.value, text: text.value}), {"Content-Type": "application/json"});
    answer.replaceChildren();
    const evidence = payload.evidence || [];
    const citations = new Map(payload.sources.map(source =>
      [source.number, () => openCitation(source, evidence)]
    ));
    renderCitedText(payload.text, citations, answer);
    for (const source of payload.sources) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      const excerpt = document.createElement("p");
      details.className = "source";
      details.open = true;
      summary.textContent = `[${source.number}] ${source.filename} · ${source.location} · v${source.revision}`;
      excerpt.textContent = source.excerpt;
      details.append(summary, excerpt, citationButton(source, evidence, "Открыть в документе"));
      sources.append(details);
    }
  } catch (error) {
    answer.textContent = error.message;
  } finally {
    findAnswer.disabled = false;
  }
};
