"use strict";

const viewer = document.createElement("dialog");
viewer.id = "source-viewer";
viewer.setAttribute("aria-labelledby", "source-viewer-title");

const viewerHeader = document.createElement("header");
const viewerTitle = document.createElement("h2");
viewerTitle.id = "source-viewer-title";
const viewerClose = document.createElement("button");
viewerClose.type = "button";
viewerClose.className = "quiet-button";
viewerClose.textContent = "Закрыть";
viewerClose.onclick = () => viewer.close();
viewerHeader.append(viewerTitle, viewerClose);

const viewerLocation = document.createElement("p");
viewerLocation.className = "note";
const viewerDownload = document.createElement("a");
viewerDownload.textContent = "Скачать оригинал";
const viewerText = document.createElement("div");
viewerText.className = "source-context";
viewerText.tabIndex = 0;
viewerText.setAttribute("aria-label", "Текст источника");
viewerText.setAttribute("aria-live", "polite");
viewer.append(viewerHeader, viewerLocation, viewerDownload, viewerText);
document.body.append(viewer);

let activeSourceRequest = null;
viewer.addEventListener("close", () => { if (!viewer.open) activeSourceRequest?.abort(); });

function appendMarkedText(container, passage, quotes) {
  const ranges = [];
  for (const quote of quotes) {
    const pattern = quote.trim().split(/\s+/)
      .map(word => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("\\s+");
    if (!pattern) continue;
    for (const match of passage.matchAll(new RegExp(pattern, "gu"))) {
      ranges.push([match.index, match.index + match[0].length]);
    }
  }
  if (!ranges.length) ranges.push([0, passage.length]);
  const merged = [];
  for (const range of ranges.sort((left, right) => left[0] - right[0])) {
    const last = merged.at(-1);
    if (last && last[1] >= range[0]) last[1] = Math.max(last[1], range[1]);
    else merged.push(range);
  }
  let offset = 0;
  for (const [start, end] of merged) {
    const mark = document.createElement("mark");
    mark.textContent = passage.slice(start, end);
    container.append(document.createTextNode(passage.slice(offset, start)), mark);
    offset = end;
  }
  container.append(document.createTextNode(passage.slice(offset)));
}

async function openCitation(source, evidence = []) {
  activeSourceRequest?.abort();
  const request = new AbortController();
  activeSourceRequest = request;
  viewerTitle.textContent = source.filename;
  viewerLocation.textContent = "";
  viewerDownload.hidden = true;
  viewerText.textContent = "Загружаем источник…";
  viewerText.scrollTop = 0;
  if (!viewer.open) viewer.showModal();
  const url = "/api/documents/" + encodeURIComponent(source.document_id);
  try {
    const response = await fetch(url + "/sources/" + source.chunk, {signal: request.signal});
    if (!response.ok) throw new Error("Не удалось открыть этот фрагмент.");
    const view = await response.json();
    if (request.signal.aborted) return;
    viewerTitle.textContent = view.document.filename;
    const location = [view.location, "Фрагмент " + view.chunk,
      (view.active ? "Действующая версия " : "Архивная версия ") + view.document.revision];
    if (view.reconstructed) location.push("Контекст из сохранённых фрагментов");
    viewerLocation.textContent = location.join(" · ");
    viewerDownload.hidden = !view.has_original;
    viewerDownload.href = url + "/original";
    viewerText.replaceChildren(document.createTextNode(view.before));
    const quotes = evidence.filter(item => item.number === source.number).map(item => item.quote);
    appendMarkedText(viewerText, view.passage, quotes);
    viewerText.append(document.createTextNode(view.after));
    viewerText.querySelector("mark")?.scrollIntoView({block: "center"});
  } catch (error) {
    if (!request.signal.aborted) viewerText.textContent = error.message;
  }
}

function citationButton(source, evidence, label) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "quiet-button";
  button.textContent = label;
  button.onclick = () => openCitation(source, evidence);
  return button;
}

function renderCitedText(text, citations, container) {
  for (const token of text.split(/(\[\d+\])/)) {
    const number = Number(token.slice(1, -1));
    if (/^\[\d+\]$/.test(token) && citations.has(number)) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "citation-link";
      button.textContent = token;
      button.setAttribute("aria-label", `Открыть источник ${number}`);
      button.addEventListener("click", citations.get(number));
      container.append(button);
    } else {
      container.append(document.createTextNode(token));
    }
  }
}
