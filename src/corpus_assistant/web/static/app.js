"use strict";

const form = document.querySelector("#query-form");
const question = document.querySelector("#question");
const queryButton = document.querySelector("#query-button");
const fileInput = document.querySelector("#upload-file");
const documentFilter = document.querySelector("#document-filter");
const secondDocument = document.querySelector("#second-document");
const comparison = document.querySelector("#comparison");
const searchMode = document.querySelector("#search-mode");
const uploadFeedback = document.querySelector("#upload-feedback");
const result = document.querySelector("#result");
const resultTitle = document.querySelector("#result-title");
const answer = document.querySelector("#answer");
const sources = document.querySelector("#sources");
const matchLabels = {graph: "По связям", vector: "По вектору", text: "По словам", hybrid: "Оба способа"};

async function getJSON(url, options) {
  const response = await fetch(url, options);
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(typeof payload?.detail === "string" ? payload.detail : "Не удалось выполнить запрос.");
  }
  if (payload && response.headers.has("X-Turn-Id")) {
    payload.turnId = response.headers.get("X-Turn-Id");
  }
  return payload;
}

function pluralChunks(count) {
  const format = new Intl.PluralRules("ru").select(count);
  return `${count} ${{one: "фрагмент", few: "фрагмента", many: "фрагментов"}[format] || "фрагмента"}`;
}

async function refreshDocuments() {
  const documents = await getJSON("/api/documents");
  const list = document.querySelector("#document-list");
  const selected = documentFilter.value;
  const previousSecond = secondDocument.value;
  documentFilter.length = 1;
  secondDocument.length = 1;
  document.querySelector("#document-count").textContent = String(documents.length);
  document.querySelector("#library-empty").hidden = documents.length > 0;
  list.replaceChildren();
  for (const documentInfo of documents) {
    const row = document.createElement("li");
    const name = document.createElement("button");
    name.addEventListener("click", () => openProfile(documentInfo));
    const metadata = document.createElement("span");
    name.className = "document-name";
    name.textContent = documentInfo.filename;
    metadata.className = "document-meta";
    metadata.textContent = "Версия " + documentInfo.revision + " · " + pluralChunks(documentInfo.chunk_count);
    row.append(name, metadata);
    list.append(row);
    const duplicate = documents.some(item =>
      item.filename === documentInfo.filename && item.id !== documentInfo.id
    );
    const nameLabel = duplicate ? documentInfo.filename + " · " + documentInfo.id.slice(0, 8) : documentInfo.filename;
    documentFilter.add(new Option(nameLabel, documentInfo.id));
    secondDocument.add(new Option(nameLabel, documentInfo.id));
  }
  documentFilter.value = documents.some(item => item.id === selected) ? selected : "";
  secondDocument.value = documents.some(item => item.id === previousSecond) ? previousSecond : "";
  updateQueryButton();
}

async function refreshStatus() {
  const badge = document.querySelector("#app-status");
  try {
    const status = await getJSON("/api/health");
    const mode = status.provider === "local" ? "Локальный режим" : "Языковая модель";
    badge.textContent = `${mode} · PostgreSQL`;
    badge.dataset.state = "ready";
  } catch {
    badge.textContent = "Сервер недоступен";
    badge.dataset.state = "error";
  }
}

function showUploadFeedback(text, isError = false) {
  uploadFeedback.textContent = text;
  uploadFeedback.dataset.state = isError ? "error" : "ready";
  uploadFeedback.hidden = false;
}

function chooseUpload(file, matches) {
  const dialog = document.querySelector("#similar-upload");
  const candidates = document.querySelector("#similar-candidates");
  candidates.replaceChildren(element("legend", "Действующие версии"));
  document.querySelector("#similar-filename").textContent = file.name;
  for (const [index, match] of matches.entries()) {
    const row = element("div", "", "similar-candidate");
    const label = element("label", "");
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "previous";
    radio.value = match.document_id;
    radio.checked = index === 0;
    label.append(radio, document.createTextNode(
      " " + match.filename + " · v" + match.revision + " · " +
      Math.round(match.score * 100) + "% совпадения слов"
    ));
    const evidence = document.createElement("details");
    evidence.append(element("summary", "Сопоставить фрагменты"),
      element("strong", "Загружаемый файл"), element("p", match.uploaded_excerpt),
      element("strong", "Файл в базе"), element("p", match.matched_excerpt));
    row.append(label, evidence);
    candidates.append(row);
  }
  dialog.returnValue = "";
  return new Promise(resolve => {
    dialog.addEventListener("close", () => {
      if (dialog.returnValue === "revision") {
        resolve(candidates.querySelector("input:checked").value);
      } else {
        resolve(dialog.returnValue === "separate" ? "" : null);
      }
    }, {once: true});
    dialog.showModal();
  });
}

fileInput.addEventListener("change", async () => {
  const file = fileInput.files[0];
  if (!file) return;
  fileInput.disabled = true;
  showUploadFeedback("Проверяем похожие документы…");
  try {
    const body = new FormData();
    body.append("file", file);
    const preview = await getJSON("/api/documents/preview", {method: "POST", body});
    if (preview.duplicate) {
      await getJSON("/api/documents", {method: "POST", body});
      showUploadFeedback("Такой файл уже есть в базе. " + preview.duplicate.filename);
      return;
    }
    const previous = preview.similar.length ? await chooseUpload(file, preview.similar) : "";
    if (previous === null) {
      showUploadFeedback("Загрузка отменена.");
      return;
    }
    showUploadFeedback("Индексируем документ…");
    const endpoint = previous ? "/api/documents?previous_id=" + encodeURIComponent(previous) : "/api/documents";
    const indexed = await getJSON(endpoint, {method: "POST", body});
    showUploadFeedback(!indexed.created ? "Такой файл уже есть в базе." :
      previous ? "Действующая версия — " + indexed.document.revision : "Документ добавлен.");
    try {
      await refreshDocuments();
    } catch (error) {
      showUploadFeedback(`Файл обработан. Список документов недоступен. ${error.message}`, true);
    }
  } catch (error) {
    showUploadFeedback(error.message, true);
  } finally {
    fileInput.value = "";
    fileInput.disabled = false;
  }
});

function showSources(items, open, onCitationClick, container = sources, evidence = []) {
  for (const source of items) {
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    const excerpt = document.createElement("p");
    details.className = "source";
    details.open = open;
    summary.textContent = `[${source.number}] ${source.filename} · ${source.location} · фрагмент ${source.chunk}`;
    const method = document.createElement("span");
    method.className = "source-method";
    method.textContent = matchLabels[source.match] + " · v" + (source.revision || 1);
    if (source.initial_rank && source.initial_rank !== source.number) {
      method.textContent += " · место " + source.initial_rank + " → " + source.number;
    }
    summary.append(method);
    excerpt.textContent = source.excerpt;
    details.append(summary, excerpt, citationButton(source, evidence, "Открыть в документе"));
    container.append(details);
    onCitationClick?.set(source.number, () => openCitation(source, evidence));
  }
}

function renderComparison(payload, names) {
  answer.textContent = payload.summary;
  for (const [index, side] of [payload.left, payload.right].entries()) {
    const card = document.createElement("article");
    const title = document.createElement("h3");
    const text = document.createElement("p");
    const excerpts = document.createElement("div");
    const citations = new Map();
    title.textContent = names[index];
    showSources(side.sources, false, citations, excerpts, side.evidence);
    renderCitedText(side.text, citations, text);
    card.append(title, text, excerpts);
    comparison.append(card);
  }
  comparison.hidden = false;
}

function updateQueryButton() {
  const mode = form.elements.mode.value;
  const comparing = mode === "compare";
  const labels = {ask: "Ответить", search: "Найти", compare: "Сравнить"};
  queryButton.firstChild.textContent = labels[mode] + " ";
  document.querySelector("#second-filter").hidden = !comparing;
  document.querySelector('label[for="document-filter"]').textContent = comparing ? "Первый документ" : "Документ";
  documentFilter.options[0].text = comparing ? "Выберите документ" : "Все документы";
  documentFilter.required = comparing;
  secondDocument.required = comparing;
  secondDocument.disabled = !comparing;
  for (const option of secondDocument.options) {
    option.disabled = Boolean(option.value && option.value === documentFilter.value);
  }
  if (secondDocument.value === documentFilter.value) secondDocument.value = "";
  form.classList.toggle("comparing", comparing);
}

form.addEventListener("change", updateQueryButton);
question.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !queryButton.disabled) {
    event.preventDefault();
    form.requestSubmit();
  }
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (queryButton.disabled) return;
  const query = question.value.trim();
  if (query.length < 2) {
    question.setCustomValidity("Введите как минимум два символа.");
    question.reportValidity();
    return;
  }
  const mode = form.elements.mode.value;
  queryButton.disabled = true;
  document.querySelector("#asked").hidden = true;
  document.querySelector("#plan").replaceChildren();
  document.querySelector("#rating").replaceChildren();
  result.hidden = false;
  result.setAttribute("aria-busy", "true");
  const names = [documentFilter, secondDocument].map(select => select.selectedOptions[0]?.text);
  comparison.hidden = true;
  comparison.replaceChildren();
  sources.replaceChildren();
  answer.replaceChildren();
  answer.hidden = false;
  answer.dataset.state = "ready";
  resultTitle.textContent = {ask: "Ответ", search: "Результаты поиска", compare: "Сравнение"}[mode];
  answer.textContent = "Ищем в документах…";
  try {
    const scope = mode === "compare"
      ? {left_id: documentFilter.value, right_id: secondDocument.value}
      : {document_id: documentFilter.value || null};
    if (mode === "ask" && !activeChat) await createChat();
    const endpoint = mode === "ask" ? "/api/chats/" + activeChat + "/messages" : "/api/" + mode;
    const payload = await getJSON(endpoint, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        question: query,
        mode: searchMode.value,
        rerank: document.querySelector("#rerank").checked,
        ...scope,
      }),
    });
    if (mode === "compare") {
      renderComparison(payload, names);
      feedbackControls(document.querySelector("#rating"), {id: payload.turnId});
    } else if (mode === "ask") {
      await loadChat(activeChat);
      await refreshChats();
      question.value = "";
    } else {
      answer.textContent = "Подходящие фрагменты не найдены.";
      answer.hidden = payload.length > 0;
      showSources(payload, true);
    }
  } catch (error) {
    answer.textContent = error.message;
    answer.dataset.state = "error";
  } finally {
    queryButton.disabled = false;
    result.setAttribute("aria-busy", "false");
  }
});

question.addEventListener("input", () => question.setCustomValidity(""));
const chatItems = document.querySelector("#chat-items");
const historyPanel = document.querySelector("#history");
let activeChat = localStorage.getItem("corpus-chat");

function element(tag, text, className) {
  const item = document.createElement(tag);
  item.textContent = text;
  if (className) item.className = className;
  return item;
}

function report(error) {
  showUploadFeedback(error.message, true);
}

function setActive(id) {
  activeChat = id;
  if (id) localStorage.setItem("corpus-chat", id);
  else localStorage.removeItem("corpus-chat");
}

async function createChat() {
  const chat = await getJSON("/api/chats", {method: "POST"});
  setActive(chat.id);
}

async function refreshChats() {
  const chats = await getJSON("/api/chats");
  if (!chats.some(chat => chat.id === activeChat)) setActive(null);
  chatItems.replaceChildren();
  for (const chat of chats) {
    const row = element("div", "", "chat-row");
    const open = element("button", chat.title);
    open.setAttribute("aria-current", String(chat.id === activeChat));
    open.addEventListener("click", async () => {
      if (queryButton.disabled) return;
      setActive(chat.id);
      try {
        await loadChat(chat.id);
        await refreshChats();
      } catch (error) { report(error); }
    });
    const remove = element("button", "×");
    remove.setAttribute("aria-label", "Удалить диалог " + chat.title);
    remove.addEventListener("click", async () => {
      if (queryButton.disabled || !confirm("Удалить диалог вместе с сообщениями и оценками?")) return;
      try {
        await getJSON("/api/chats/" + chat.id, {method: "DELETE"});
        if (activeChat === chat.id) {
          setActive(null);
          historyPanel.hidden = result.hidden = true;
          historyPanel.replaceChildren();
        }
        await refreshChats();
      } catch (error) { report(error); }
    });
    row.append(open, remove);
    chatItems.append(row);
  }
}

function feedbackControls(target, turn) {
  const bar = element("div", "", "feedback-bar");
  const comment = document.createElement("input");
  comment.placeholder = "Комментарий к ответу";
  comment.maxLength = 1000;
  comment.setAttribute("aria-label", comment.placeholder);
  comment.value = turn.comment || "";
  const status = element("small", "");
  status.setAttribute("role", "status");
  const save = element("button", "Сохранить");
  const good = element("button", "👍");
  const bad = element("button", "👎");
  good.setAttribute("aria-label", "Ответ полезен");
  bad.setAttribute("aria-label", "Ответ не помог");
  function paint() {
    good.setAttribute("aria-pressed", String(turn.rating === true));
    bad.setAttribute("aria-pressed", String(turn.rating === false));
  }
  async function submit(rating) {
    good.disabled = bad.disabled = save.disabled = true;
    try {
      const updated = await getJSON("/api/turns/" + turn.id + "/feedback", {
        method: "PUT", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({rating: rating ?? null, comment: comment.value}),
      });
      turn.rating = updated.rating;
      paint();
      status.textContent = "Сохранено";
    } catch (error) { status.textContent = error.message; }
    finally { good.disabled = bad.disabled = save.disabled = false; }
  }
  good.onclick = () => submit(turn.rating === true ? null : true);
  bad.onclick = () => submit(turn.rating === false ? null : false);
  save.onclick = () => submit(turn.rating);
  paint();
  bar.append(good, bad, comment, save, status);
  target.replaceChildren(bar);
}

function renderTurn(turn, text, excerpts, plan, rating) {
  const citations = new Map();
  excerpts.replaceChildren();
  showSources(turn.result.sources, false, citations, excerpts, turn.result.evidence);
  text.replaceChildren();
  renderCitedText(turn.result.text, citations, text);
  plan.replaceChildren();
  const details = element("details", "", "trace");
  details.append(element("summary", "План поиска · " + turn.elapsed_ms + " мс"));
  for (const step of turn.steps) {
    const retry = step.query !== step.used_query ? " → " + step.used_query : "";
    const check = step.checked === undefined ? "" :
      " · Подходящих фрагментов " + step.relevant + " из " + step.checked +
      " · Попыток ответа " + step.attempts;
    details.append(element("p", (step.found ? "✓ " : "Нет данных · ") + step.query + retry + check));
  }
  plan.append(details);
  feedbackControls(rating, turn);
}

async function loadChat(id) {
  const chat = await getJSON("/api/chats/" + id);
  if (activeChat !== id) return;
  const messages = chat.messages;
  historyPanel.replaceChildren();
  historyPanel.hidden = messages.length < 2;
  if (chat.summary) {
    const folded = element("details", "", "trace");
    folded.append(element("summary", "Краткая история"), element("p", chat.summary));
    historyPanel.append(folded);
  }
  for (const message of messages.slice(0, -1)) {
    const item = element("details", "", "past-turn");
    const parts = ["plan", "answer", "excerpts", "feedback"].map(name => element("div", "", name));
    item.append(element("summary", message.question), ...parts);
    renderTurn(message, parts[1], parts[2], parts[0], parts[3]);
    historyPanel.append(item);
  }
  const last = messages.at(-1);
  result.hidden = !last;
  if (last) {
    resultTitle.textContent = "Ответ";
    comparison.hidden = true;
    const asked = document.querySelector("#asked");
    asked.hidden = false;
    asked.textContent = last.question;
    answer.hidden = false;
    answer.dataset.state = "ready";
    renderTurn(last, answer, sources, document.querySelector("#plan"), document.querySelector("#rating"));
  }
}

document.querySelector("#new-chat").onclick = async () => {
  if (queryButton.disabled) return;
  try {
    await createChat();
    question.value = "";
    documentFilter.value = "";
    form.elements.mode.value = "ask";
    updateQueryButton();
    await loadChat(activeChat);
    await refreshChats();
    question.focus();
  } catch (error) { report(error); }
};

async function openProfile(info) {
  const dialog = document.querySelector("#profile");
  const content = document.querySelector("#profile-content");
  content.replaceChildren(element("h2", info.filename), element("p", "Загружаем карточку…"));
  dialog.showModal();
  try {
    const base = "/api/documents/" + info.id;
    const [profile, versions] = await Promise.all([getJSON(base + "/analysis"), getJSON(base + "/versions")]);
    content.replaceChildren(element("h2", info.filename), element("p", profile.summary));
    for (const [label, value] of [["Категория", profile.category],
      ["Предполагаемое подразделение", profile.department],
      ["Ключевые слова", profile.keywords.join(", ")],
      ["Даты и сроки", profile.deadlines.join(", ")]]) {
      content.append(element("h3", label), element("p", value || "Нет данных"));
    }
    renderVersions(content, dialog, info, versions);
    if (profile.questions.length) content.append(element("h3", "Вопросы по документу"));
    for (const prompt of profile.questions) {
      const button = element("button", prompt);
      button.onclick = () => {
        form.elements.mode.value = "ask";
        documentFilter.value = info.id;
        updateQueryButton();
        question.value = prompt;
        dialog.close();
        question.focus();
      };
      content.append(button);
    }
  } catch (error) { content.append(element("p", error.message)); }
}

refreshChats().then(() => activeChat && loadChat(activeChat)).catch(report);
refreshStatus();
refreshDocuments().catch((error) => showUploadFeedback(error.message, true));

function renderVersions(content, dialog, info, versions) {
  const section = element("section", "", "versions");
  const heading = element("h3", "Редакции документа");
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".txt,.md,.docx,.pdf";
  input.hidden = true;
  const upload = element("button", "Загрузить новую редакцию");
  const output = element("div", "");
  output.setAttribute("role", "status");
  const base = "/api/documents/" + info.id + "/versions/";
  let pending = false;
  async function change(action) {
    if (pending) return;
    pending = true;
    output.textContent = "Обновляем индекс…";
    try {
      const updated = await action();
      dialog.close();
      await refreshDocuments();
      showUploadFeedback("Действующая версия — " + updated.revision + " · " + updated.filename);
      if (updated.id !== info.id) {
        result.hidden = true;
        await openProfile(updated);
      }
    } catch (error) {
      output.textContent = error.message;
    } finally { pending = false; }
  }
  upload.onclick = () => input.click();
  input.onchange = () => {
    if (!input.files[0]) return;
    const formData = new FormData();
    formData.append("file", input.files[0]);
    input.value = "";
    change(async () => {
      const reply = await getJSON("/api/documents?previous_id=" + info.id,
        {method: "POST", body: formData});
      return reply.document;
    });
  };
  section.append(heading, upload, input);
  for (const version of versions) {
    const row = element("div", "", "version-row");
    const when = new Date(version.activated).toLocaleString("ru-RU");
    row.append(element("strong", "v" + version.revision + " · " + version.filename),
      element("small", (version.active ? "Действует с " : "Архив · применялась с ") + when));
    if (!version.active) {
      const diff = element("button", "Сравнить с текущей");
      diff.onclick = async () => {
        if (pending) return;
        pending = true;
        output.textContent = "Сравниваем…";
        try {
          const data = await getJSON(base + version.id + "/diff");
          output.replaceChildren(element("h3", "v" + version.revision + " → v" + info.revision),
            element("p", data.summary));
          for (const line of data.removed) output.append(element("p", "− " + line, "removed"));
          for (const line of data.added) output.append(element("p", "+ " + line, "added"));
          output.scrollIntoView({block: "nearest"});
        } catch (error) { output.textContent = error.message; }
        finally { pending = false; }
      };
      const restore = element("button", "Восстановить");
      restore.onclick = () => {
        if (confirm("Сделать действующей версию " + version.revision + "?")) {
          change(() => getJSON(base + version.id + "/restore", {method: "POST"}));
        }
      };
      row.append(diff, restore);
    }
    section.append(row);
  }
  section.append(output);
  content.append(section);
}
