// SARFIX Mini App — صفحه‌ها را سرور از خود ربات می‌سازد؛ اینجا فقط نمایش است.
"use strict";

const tg = window.Telegram && window.Telegram.WebApp;
const initData = (tg && tg.initData) ||
  new URLSearchParams(location.hash.slice(1)).get("tgWebAppData") || "";
const bot = new URLSearchParams(location.search).get("bot") || "0";
const $ = (id) => document.getElementById(id);

let tabs = [];
let tab = "tutorial";
let section = null;
let busy = false;

const ERRORS = {
  401: "این صفحه را از داخل تلگرام و با دکمه‌ی «برنامه» باز کن.\nاگر باز است، ببند و دوباره باز کن.",
  403: "به این بخش دسترسی نداری.",
  404: "این ربات الان روشن نیست.",
  413: "فایل بزرگ‌تر از ۲۰ مگابایت است.",
  429: "درخواست‌ها زیاد است؛ یک دقیقه صبر کن.",
};

function toast(text, long) {
  const box = $("toast");
  box.textContent = text;
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { box.hidden = true; }, long ? 5000 : 2500);
}

async function call(action, body) {
  if (busy) return;
  busy = true;
  $("progress").hidden = false;
  document.querySelectorAll("button").forEach((b) => { b.disabled = true; });
  let status = 0;
  try {
    const form = body instanceof FormData;
    const response = await fetch(`/app/api/${action}?bot=${encodeURIComponent(bot)}`, {
      method: "POST",
      headers: { "X-Init-Data": initData, ...(form ? {} : { "Content-Type": "application/json" }) },
      body: form ? body : JSON.stringify(body),
    });
    status = response.status;
    if (response.ok) {
      render(await response.json());
      return;
    }
  } catch (error) {
    status = 0;
  } finally {
    busy = false;
    $("progress").hidden = true;
    document.querySelectorAll("button").forEach((b) => { b.disabled = false; });
  }
  if (status === 409) {  // صفحه‌ی کهنه (مثلاً پس از راه‌اندازی دوباره‌ی سرور)
    await open(tab, section);
    toast("صفحه به‌روز شد.");
  } else if (status === 401 || status === 404) {
    $("tabs").hidden = $("sections").hidden = $("composer").hidden = true;
    empty(ERRORS[status]);
  } else {
    toast(ERRORS[status] || "ارتباط برقرار نشد؛ دوباره امتحان کن.", true);
  }
}

function open(id, part) {
  tab = id;
  section = part || null;
  clearFile();
  $("text").value = "";
  return call("open", { tab: section || tab });
}

function empty(text) {
  const box = document.createElement("div");
  box.className = "empty";
  box.textContent = text;
  $("screen").replaceChildren(box);
}

// ---------------- متن و قالب‌بندی تلگرام ----------------
function element(entity, text) {
  const tags = {
    bold: "b", italic: "i", underline: "u", strikethrough: "s", code: "code", pre: "pre",
    blockquote: "blockquote", expandable_blockquote: "blockquote",
  };
  if (entity.type === "text_link" && /^(https?|tg):/i.test(entity.url || "")) {
    const link = document.createElement("a");
    link.href = entity.url;
    link.addEventListener("click", (event) => { event.preventDefault(); follow(entity.url); });
    return link;
  }
  if (entity.type === "spoiler") {
    const hidden = document.createElement("span");
    hidden.className = "spoiler";
    hidden.addEventListener("click", () => hidden.classList.add("shown"));
    return hidden;
  }
  return document.createElement(tags[entity.type] || "span");
}

function rich(parent, text, start, end, entities) {
  let position = start;
  let i = 0;
  while (i < entities.length) {
    const entity = entities[i];
    const stop = Math.min(entity.offset + entity.length, end);
    let next = i + 1;
    if (entity.offset >= position && entity.offset < end) {
      parent.append(text.slice(position, entity.offset));
      while (next < entities.length && entities[next].offset < stop) next += 1;
      const node = element(entity, text);
      rich(node, text, entity.offset, stop, entities.slice(i + 1, next));
      parent.append(node);
      position = stop;
    }
    i = next;
  }
  parent.append(text.slice(position, end));
}

function follow(url) {
  if (tg && /^https:\/\/t\.me\//i.test(url)) tg.openTelegramLink(url);
  else if (tg && tg.openLink && /^https?:/i.test(url)) tg.openLink(url);
  else window.open(url, "_blank", "noopener");
}

// ---------------- نمایش ----------------
function render(data) {
  tabs = data.tabs;
  drawNavigation();
  const nodes = data.notes.map((text) => {
    const note = document.createElement("div");
    note.className = "note";
    note.textContent = text;
    return note;
  });
  for (const message of data.screen) {
    const box = document.createElement("section");
    box.className = "message";
    const body = document.createElement("div");
    body.className = "body";
    rich(body, message.text, 0, message.text.length, message.entities);
    box.append(body);
    for (const row of message.buttons) {
      const line = document.createElement("div");
      line.className = "row";
      for (const item of row) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = item.text;
        if (item.style) button.className = item.style;
        button.addEventListener("click", () => {
          if (item.url) follow(item.url);
          else call("press", { msg: message.id, data: item.data });
        });
        line.append(button);
      }
      box.append(line);
    }
    nodes.push(box);
  }
  const changed = data.screen.length > 0;
  $("screen").replaceChildren(...nodes);
  if (data.alert) {
    if (data.alert.modal && tg && tg.showAlert && tg.initData) tg.showAlert(data.alert.text);
    else toast(data.alert.text, data.alert.modal);
  }
  const input = data.input;
  $("composer").hidden = !input;
  if (input) {
    $("text").hidden = !input.text;
    $("attach").hidden = !input.file;
  } else {
    $("text").value = "";
    clearFile();
  }
  if (changed) window.scrollTo(0, 0);
}

function drawNavigation() {
  $("tabs").replaceChildren(...tabs.map((item) => {
    const button = document.createElement("button");
    button.type = "button";
    // عنوان‌ها «نشان + نام» هستند
    const [icon, ...words] = item.title.split(" ");
    const mark = document.createElement("span");
    mark.textContent = words.length ? icon : "•";
    button.append(mark, words.length ? words.join(" ") : icon);
    button.setAttribute("aria-current", item.id === tab);
    button.addEventListener("click", () => open(item.id));
    return button;
  }));
  $("tabs").hidden = false;
  const parts = (tabs.find((item) => item.id === tab) || {}).sections || [];
  $("sections").replaceChildren(...parts.map((item) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = item.title;
    button.setAttribute("aria-current", item.id === (section || tab));
    button.addEventListener("click", () => open(tab, item.id));
    return button;
  }));
  $("sections").hidden = !parts.length;
}

// ---------------- ورودی ----------------
function clearFile() {
  $("file").value = "";
  $("chosen").hidden = true;
}

$("file").addEventListener("change", () => {
  const file = $("file").files[0];
  $("chosen").hidden = !file;
  $("chosen").textContent = file ? `📎 ${file.name}` : "";
});

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const file = $("file").files[0];
  const text = $("text").value.trim();
  if (file && !$("attach").hidden) {
    const form = new FormData();
    form.append("file", file);
    if (text) form.append("note", text);
    call("file", form);
  } else if (text) {
    call("text", { text });
  }
});

if (tg) {
  tg.ready();
  tg.expand();
}
const start = new URLSearchParams(location.search).get("tab");
open(["tutorial", "account", "plans", "admin"].includes(start) ? start : "tutorial");
