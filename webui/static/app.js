// Web UI. No build step and no innerHTML: every text goes in as a text node.

const TYPES = [[3, "在看"], [1, "想看"], [2, "看过"]];
const KINDS = { scheduled: "定时运行", auto: "手动运行", preview: "预览", scan: "扫描云盘", show: "下载单部番" };
const STATES = { present: "已有", downloading: "下载中", missing: "缺", upcoming: "未播出", unknown: "未知" };
const RUN_STATUS = { done: ["完成", "good"], failed: ["有问题", "bad"], stopped: ["已停止", ""], running: ["进行中", "info"] };
const TASK_TONE = { completed: "good", failed: "bad", rejected: "bad", file_missing: "bad", quota_rejected: "warn", stalled: "warn" };
const ICONS = {
  home: "M3 11l9-8 9 8M5 9.5V21h5v-6h4v6h5V9.5", library: "M4 4h6v7H4zM14 4h6v7h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  todo: "M9 11l3 3 8-8M20 12v7a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h9",
  history: "M12 7v5l3 2M4.5 9A8 8 0 1 1 4 12M4 4v5h5",
  settings: "M4 7h10M18 7h2M4 17h2M10 17h10M14 7a2 2 0 1 0 4 0 2 2 0 1 0-4 0M6 17a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
};

// --- small helpers ------------------------------------------------------
function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && typeof value !== "string") node[key] = value;
    else if (key === "value") node.value = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat(3).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  for (const [key, value] of Object.entries({ viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "2",
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) svg.setAttribute(key, value);
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

class SignedOut extends Error {}

async function api(path, body) {
  let response;
  try {
    response = await fetch("/api/" + path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch {
    throw new Error("连不上程序，它可能已经关闭");
  }
  const payload = await response.json().catch(() => ({}));
  if (response.status === 401) {
    boot();
    throw new SignedOut("请先登录");
  }
  if (!response.ok) throw new Error(payload.error || "没有完成，稍后再试");
  return payload;
}

const toasts = document.getElementById("toasts");
function toast(text, bad = false) {
  const node = h("div", { class: "toast" + (bad ? " bad" : "") }, text);
  // Inside an open dialog the page behind it is covered, so show it there.
  const dialog = document.querySelector("dialog[open]");
  (dialog || document.body).append(toasts);
  toasts.append(node);
  setTimeout(() => node.remove(), bad ? 7000 : 3500);
}

function button(label, work, kind = "") {
  const node = h("button", { type: "button", class: "btn " + kind }, label);
  node.addEventListener("click", async () => {
    node.disabled = true;
    node.setAttribute("aria-busy", "true");
    toasts.replaceChildren();
    try {
      await work();
    } catch (error) {
      if (!(error instanceof SignedOut)) toast(error.message, true);
    } finally {
      node.disabled = false;
      node.removeAttribute("aria-busy");
    }
  });
  return node;
}

function modal(title, body, foot) {
  const node = h("dialog", { "aria-label": title },
    h("div", { class: "dialog-head" }, h("h2", {}, title), h("button", { type: "button", class: "btn plain", onclick: () => node.close() }, "关闭")),
    h("div", { class: "dialog-body" }, body), foot ? h("div", { class: "dialog-foot" }, foot) : null);
  node.addEventListener("close", () => {
    document.body.append(toasts);
    node.remove();
  });
  node.addEventListener("click", (event) => event.target === node && node.close());
  document.body.append(node);
  node.showModal();
  return node;
}

function ago(value) {
  if (!value) return "";
  const minutes = Math.round((Date.now() - new Date(value)) / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  if (minutes < 60 * 24) return `${Math.floor(minutes / 60)} 小时前`;
  return new Date(value).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function clock(value) {
  const date = new Date(value);
  const time = date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  return date.toDateString() === new Date().toDateString() ? time : `${date.getMonth() + 1} 月 ${date.getDate()} 日 ${time}`;
}

const epName = (key) => (key || "").replace(/^EP0*(?=\d)/, "");
function epText(keys) {
  const names = (keys || []).filter(Boolean).map(epName);
  if (!names.length) return "";
  return names.length > 2 ? `第 ${names[0]}–${names.at(-1)} 集` : `第 ${names.join("、")} 集`;
}
const tag = (text, tone = "") => h("span", { class: "tag " + tone }, text);
const bytes = (size) => (size ? (size / 1024 ** 3 >= 1 ? (size / 1024 ** 3).toFixed(1) + " GB" : Math.round(size / 1024 ** 2) + " MB") : "");

function poster(show, note) {
  const image = h("img", { src: `https://api.bgm.tv/v0/subjects/${encodeURIComponent(show.id)}/image?type=medium`, alt: "", loading: "lazy",
    onerror: () => image.remove() });
  return h("div", { class: "poster" }, (show.name || "?").slice(0, 1), image, note);
}

/** Replaces a part of the page only when its own data changed. */
function part(build) {
  const box = h("div");
  let last;
  return { box, update(data) {
    const stamp = JSON.stringify(data);
    if (stamp === last) return;
    last = stamp;
    box.replaceChildren(...[build(data)].flat().filter(Boolean));
    box.hidden = !box.childNodes.length;
  } };
}

// --- frame and routing --------------------------------------------------
const root = document.getElementById("app");
let session = {};
let timer = 0;
let view = 0;       // bumped on every navigation; late answers of an old page are dropped
let badge;
let main;

const PAGES = [["", "总览", "home", overviewPage], ["library", "番剧", "library", libraryPage], ["todo", "待处理", "todo", todoPage],
  ["history", "记录", "history", historyPage], ["settings", "设置", "settings", settingsPage]];

function frame() {
  badge = h("span", { class: "badge", hidden: true });
  main = h("main", { id: "main" });
  root.replaceChildren(h("div", { class: "frame" },
    h("nav", { class: "nav", "aria-label": "主导航" }, h("div", { class: "brand" }, h("img", { src: "/icon.svg", alt: "" }), "bmguangya"),
      PAGES.map(([path, label, name]) => h("a", { href: "#/" + path, "data-page": path }, icon(name), h("span", {}, label), path === "todo" ? badge : null))),
    main));
}

function setBadge(count) {
  badge.hidden = !count;
  badge.textContent = count > 99 ? "99+" : count;
}

async function navigate() {
  clearTimeout(timer);
  const mine = ++view;
  document.querySelectorAll("dialog[open]").forEach((node) => node.close());
  const [path, id] = location.hash.replace(/^#\//, "").split("/");
  const page = path === "show" ? null : PAGES.find(([name]) => name === path) || PAGES[0];
  document.querySelectorAll(".nav a").forEach((node) => {
    if (node.dataset.page === (page ? page[0] : "library")) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  });
  document.title = (page ? page[1] : "番剧") + " · bmguangya";
  try {
    const content = page ? await page[3]() : await showPage(decodeURIComponent(id || ""));
    if (mine === view) {
      main.replaceChildren(...content);
      scrollTo(0, 0);
    }
  } catch (error) {
    if (mine === view && !(error instanceof SignedOut)) {
      main.replaceChildren(h("div", { class: "card empty stack" }, h("p", {}, error.message), h("div", {}, button("重试", navigate))));
    }
  }
}

const heading = (title, ...extra) => h("div", { class: "head" }, h("h1", {}, title), extra);

// --- overview -----------------------------------------------------------
async function overviewPage() {
  const mine = view;
  const act = async (path, body, text) => {
    await api(path, body);
    if (text) toast(text);
    await refresh();
  };

  const controls = part(({ running, mode, planned: waiting }) => (running
    ? button("停止", () => act("stop", {}, "正在停止"), "bad")
    : [button("预览", () => act("run", { kind: "preview" }), mode === "preview" && !waiting ? "primary" : ""),
       button("开始下载", () => act("run", { kind: "auto" }), mode === "auto" ? "primary" : "")]));
  controls.box.className = "row";

  const status = part(({ current, progress, last, next_run, mode, scanned_at }) => {
    if (current) {
      const known = progress && progress.total;
      const bar = h("div", { class: "bar" + (known ? "" : " wait") }, h("i"));
      if (known) bar.firstChild.style.width = Math.min(100, (100 * (progress.done || 0)) / progress.total) + "%";
      return h("div", { class: "card stack" },
        h("div", { class: "tight" }, h("h2", {}, KINDS[current.kind] + (current.title ? `：${current.title}` : "") + (current.preview && current.kind !== "preview" ? "（预览）" : "")),
          h("p", { class: "soft wrap nums" }, progress ? progress.text : "准备中")),
        bar,
        h("ol", { class: "steps small" }, current.stages.map((row) => h("li", {}, row.label, " ",
          h("span", { class: "soft" }, row.status === "running" ? "进行中" : row.message)))));
    }
    const next = next_run ? (new Date(next_run) > new Date() ? `下次运行 ${clock(next_run)}` : "点上面的按钮开始第一次运行") : "没有开启定时运行";
    return h("div", { class: "card stack" },
      last ? h("div", { class: "tight" },
        h("div", { class: "row" }, h("h2", {}, last.status === "done" ? "一切正常" : last.status === "stopped" ? "上次运行已停止" : "上次运行有问题"), tag(...RUN_STATUS[last.status])),
        h("p", { class: last.status === "failed" ? "" : "soft" }, `${KINDS[last.kind]}：${last.message}（${ago(last.finished_at)}）`))
        : h("div", { class: "tight" }, h("h2", {}, "准备好了"), h("p", { class: "soft" }, "先预览一次，看看会下载什么。预览不会改动云盘。")),
      h("p", { class: "soft small" }, next + (scanned_at ? `，云盘清单更新于${ago(scanned_at)}` : "")),
      mode === "preview" ? h("div", { class: "note warn row" }, h("span", { class: "grow" }, "定时运行现在只预览，不会真的下载。确认没问题后可以打开自动下载。"),
        button("打开自动下载", () => act("settings", { app: { mode: "auto" } }, "以后会定时自动下载"))) : null);
  });

  const stats = part(({ stats: row, quota, todo }) => h("div", { class: "stats nums" },
    h("a", { class: "stat", href: "#/library" }, h("b", {}, row.shows), "追的番"),
    h("a", { class: "stat", href: "#/library/missing" }, h("b", {}, row.missing), "缺的集数"),
    h("a", { class: "stat", href: "#/history" }, h("b", {}, row.active), "下载中"),
    todo ? h("a", { class: "stat", href: "#/todo" }, h("b", {}, todo), "等你处理")
      : h("div", { class: "stat" }, h("b", {}, quota.used ?? 0), quota.limit ? `今天已下载，上限 ${quota.limit}` : "今天已下载")));

  const planned = part((rows) => rows.length && h("section", { class: "card" },
    h("div", { class: "row" }, h("h2", { class: "grow" }, `预览结果：会下载 ${rows.length}${rows.length >= 60 ? "+" : ""} 项`), button("就按这个下载", () => act("run", { kind: "auto" }), "primary")),
    h("ul", { class: "list" }, rows.map((row) => h("li", { class: "tight" },
      h("div", { class: "row" }, h("a", { href: "#/show/" + row.subject_id, class: "wrap" }, row.show), h("strong", {}, epText(row.episode_keys))),
      h("p", { class: "soft small wrap" }, row.title))))));

  const active = part((rows) => rows.length && h("section", { class: "card" }, h("h2", {}, "正在下载"),
    h("ul", { class: "list" }, rows.map((row) => h("li", { class: "row" },
      h("span", { class: "grow wrap" }, row.show, " ", epText(row.episodes)), tag(row.label, "info"))))));

  const latest = part((run) => run && run.submitted.length && h("section", { class: "card" }, h("h2", {}, "上次提交的下载"),
    h("ul", { class: "list" }, run.submitted.slice(0, 12).map((row) => h("li", { class: "wrap" }, row.show, " ", epText(row.episodes))))));

  async function refresh() {
    clearTimeout(timer);
    let data;
    try {
      data = await api("overview");
    } finally {
      if (mine === view) timer = setTimeout(() => (document.hidden ? (timer = setTimeout(refresh, 5000)) : refresh().catch(() => {})), data && data.current ? 1500 : 10000);
    }
    if (mine !== view) return;
    const { current, progress, last, next_run, mode, scanned_at, stats: numbers, quota, todo } = data;
    controls.update({ running: Boolean(current), mode, planned: data.planned.length > 0 });
    // "3 minutes ago" has to move on even when nothing else changed.
    status.update({ current, progress, last, next_run, mode, scanned_at, minute: Math.floor(Date.now() / 60000) });
    stats.update({ stats: numbers, quota, todo });
    planned.update(current ? [] : data.planned);
    active.update(data.active);
    latest.update(last);
    setBadge(todo);
  }
  await refresh();
  return [heading("总览", controls.box), h("div", { class: "stack" }, status.box, stats.box, planned.box, h("div", { class: "two" }, active.box, latest.box))];
}

// --- library ------------------------------------------------------------
const filterState = { text: "", only: "all" };

async function libraryPage() {
  const data = await api("library");
  if (location.hash.endsWith("/missing")) filterState.only = "missing";
  const grid = h("div", { class: "shows" });
  const none = h("div", { class: "empty card", hidden: true }, "没有符合条件的番");
  const count = h("p", { class: "soft small nums" });
  const filters = { all: ["全部", () => true], missing: ["缺集", (row) => row.missing > 0 && !row.ignored],
    ...Object.fromEntries(TYPES.map(([type, label]) => ["type" + type, [label, (row) => row.type === type]])) };
  const chips = Object.entries(filters).map(([key, [label]]) => h("button", { type: "button", class: "chip", "data-key": key, onclick: () => {
    filterState.only = key;
    draw();
  } }, label));

  function draw() {
    const text = filterState.text.trim().toLowerCase();
    const rows = data.shows.filter((row) => filters[filterState.only][1](row) && (!text || row.name.toLowerCase().includes(text)));
    chips.forEach((chip) => chip.setAttribute("aria-pressed", String(chip.dataset.key === filterState.only)));
    grid.replaceChildren(...rows.map((row) => h("a", { class: "show", href: "#/show/" + row.id },
      poster(row, row.ignored ? tag("不下载") : row.problem ? tag("需要看一下", "warn") : row.missing ? tag(`缺 ${row.missing} 集`, "warn") : null),
      h("strong", {}, row.name),
      h("span", { class: "soft small nums" }, `${row.present} / ${row.total || row.present + row.missing + row.upcoming || "?"} 集`))));
    none.hidden = rows.length > 0;
    count.textContent = `${rows.length} 部，清单更新于${ago(data.scanned_at)}`;
  }

  if (!data.scanned_at) {
    return [heading("番剧"), h("div", { class: "card empty stack" }, h("p", {}, "还没有扫描过云盘"),
      h("div", {}, button("现在扫描", async () => { await api("run", { kind: "scan" }); location.hash = "#/"; }, "primary")))];
  }
  draw();
  return [heading("番剧", h("input", { type: "search", class: "search", placeholder: "搜索番名", "aria-label": "搜索番名", value: filterState.text,
    oninput: (event) => { filterState.text = event.target.value; draw(); } })),
  h("div", { class: "stack" }, h("div", { class: "row", role: "group", "aria-label": "筛选" }, chips), count, grid, none)];
}

async function startDownload(id, guids, text, search = "") {
  await api(`show/${encodeURIComponent(id)}/download`, { guids, search });
  toast(text);
  location.hash = "#/";
}

async function showPage(id) {
  const show = await api("show/" + encodeURIComponent(id));
  const path = "show/" + encodeURIComponent(id);
  const missing = show.episodes.filter((row) => row.state === "missing").length;
  const counts = Object.entries(STATES).map(([state, label]) => [label, state, show.episodes.filter((row) => row.state === state).length]).filter((row) => row[2]);

  const actions = h("div", { class: "row actions" },
    missing ? button(`下载缺的 ${missing} 集`, () => startDownload(id, [], "开始查找资源"), "primary") : null,
    button("选资源", () => releasesDialog(show)),
    button(show.mikan ? "更换 Mikan 条目" : "选 Mikan 条目", async () => matchDialog(show)),
    button(show.ignored ? "恢复自动下载" : "不再自动下载", async () => {
      await api(path + "/ignore", { ignored: !show.ignored });
      toast(show.ignored ? "已恢复自动下载" : "以后不会自动下载这部番");
      await navigate();
    }, "plain"));

  const episode = (row) => h("button", { type: "button", class: "ep " + row.state, "aria-label": `${epText([row.key])}，${STATES[row.state]}`,
    title: row.title || "", onclick: () => modal(epText([row.key]), h("div", { class: "stack" },
      h("div", { class: "row" }, tag(row.task || STATES[row.state], row.state === "present" ? "good" : row.state === "missing" ? "warn" : row.state === "downloading" ? "info" : ""),
        row.title ? h("strong", { class: "wrap" }, row.title) : null),
      row.airdate ? h("p", { class: "soft" }, "播出日期：" + row.airdate) : null,
      row.files.map((file) => h("p", { class: "note wrap" }, file.path || file.name, " ", h("span", { class: "soft" }, bytes(file.size)))))) }, epName(row.key));

  return [h("p", { class: "back small" }, h("a", { href: "#/library" }, "← 番剧")), h("div", { class: "stack" },
    h("div", { class: "hero" }, poster(show), h("div", { class: "stack" },
      h("div", { class: "tight" }, h("h1", { class: "wrap" }, show.name),
        h("p", { class: "soft wrap" }, show.category, show.folder ? `，云盘位置 ${show.folder}` : "，云盘里还没有"),
        h("p", { class: "small" }, h("a", { href: "https://bgm.tv/subject/" + encodeURIComponent(id), target: "_blank", rel: "noreferrer" }, "Bangumi 页面"),
          show.mikan ? [h("span", { class: "soft wrap" }, `　Mikan：${show.mikan.title || show.mikan.id}${show.mikan.manual ? "（手动选的）" : ""}`)] : null))),
      actions),
    show.problem === "ambiguous" ? h("div", { class: "note warn row" }, h("span", { class: "grow" }, "分不清云盘里哪个文件夹是这部番，所以暂停处理。"),
      show.candidates.length ? button("选文件夹", () => folderDialog(show)) : null) : null,
    show.problem === "coverage_unknown" ? h("p", { class: "note warn" }, "Bangumi 的集数资料不完整或编号重叠，无法判断缺哪几集，所以不会下载。") : null,
    h("section", { class: "card" }, h("div", { class: "row" }, h("h2", { class: "grow" }, "剧集"),
      h("span", { class: "soft small nums" }, counts.map(([label, , number]) => `${label} ${number}`).join("　"))),
    show.episodes.length ? h("div", { class: "eps" }, show.episodes.map(episode)) : h("p", { class: "soft" }, "Bangumi 还没有集数信息")),
    show.tasks.length ? h("section", { class: "card" }, h("h2", {}, "下载记录"), taskList(show.tasks, false)) : null)];
}

function taskList(rows, withShow = true) {
  return h("ul", { class: "list" }, rows.map((row) => h("li", { class: "row top" }, h("div", { class: "grow tight" },
    h("span", { class: "wrap" }, withShow ? h("a", { href: "#/show/" + row.subject_id }, row.show) : null, " ", epText(row.episodes)),
    h("span", { class: "soft small wrap" }, `${row.title || ""}　${ago(row.at)}`)), tag(row.label, TASK_TONE[row.status] || "info"))));
}

// Shows what the Mikan entry has. Without an entry, or on request, it searches
// all release sites: many older shows have releases there but no entry.
async function releasesDialog(show, query = show.mikan ? "" : show.name) {
  let data = { releases: [] };
  let searched = "";
  const picked = new Set();
  const go = button("下载所选", async () => {
    await startDownload(show.id, [...picked], `开始下载 ${picked.size} 个资源`, searched);
  }, "primary");
  const input = h("input", { type: "search", class: "search grow", value: query || show.name, "aria-label": "搜索词" });
  const search = button("搜全部资源站", async () => load(input.value.trim()));
  const back = show.mikan ? button("回到它的条目", async () => load(""), "plain") : null;
  const note = h("p", { class: "soft" });
  input.addEventListener("keydown", (event) => event.key === "Enter" && !event.isComposing && search.click());
  async function load(text) {
    data = await api(`show/${encodeURIComponent(show.id)}/releases` + (text ? "?q=" + encodeURIComponent(text) : ""));
    searched = text;
    picked.clear();
    go.disabled = true;
    if (back) back.hidden = !text;
    note.textContent = !text ? "这是它的 Mikan 条目里的资源。没有想要的，可以搜全部资源站。"
      : "“第二季”“第2季”这类写法会自动都搜一遍。结果可能混有剧场版或别的番，选之前看清标题。";
    draw();
  }
  const list = h("div");
  const all = h("input", { type: "checkbox", onchange: () => draw() });
  function draw() {
    const rows = data.releases.filter((row) => all.checked || row.needed);
    list.replaceChildren(...(rows.length ? rows.map((row) => h("label", { class: "pick" },
      h("input", { type: "checkbox", checked: picked.has(row.guid), disabled: !row.needed, onchange: (event) => {
        if (event.target.checked) picked.add(row.guid); else picked.delete(row.guid);
        go.disabled = !picked.size;
      } }),
      h("span", { class: "grow tight" }, h("span", { class: "wrap" }, row.title), h("span", { class: "row small" },
        h("strong", {}, epText(row.episodes) || "集数不明"), row.batch ? tag("合集") : null, row.format ? tag(row.format, "warn") : null, row.season === "unclear" ? tag("没写第几季", "warn") : null, row.site ? h("span", { class: "soft" }, row.site) : null, row.needed ? null : h("span", { class: "soft" }, row.season === "other" ? "是别的季" : row.episodes.length ? "不缺这集" : "看不出是第几集，不能选"), row.recommended ? tag("符合偏好", "good") : row.subtitles ? h("span", { class: "soft" }, row.subtitles) : null, row.used ? tag(row.used, "info") : null))))
      : [h("p", { class: "empty" }, data.releases.length ? "没有缺集的资源，可以显示全部看看" : searched ? "没搜到，换个短一点的名字或日文名试试" : "它的 Mikan 条目里还没有资源")]));
  }
  await load(query);
  modal("选资源：" + show.name, h("div", { class: "stack" }, h("div", { class: "row" }, input, search, back), note, h("label", { class: "row" }, all, "显示全部，包括已有的集"), list), go);
}

function folderDialog(show) {
  const dialog = modal("哪个是它：" + show.name, h("div", { class: "stack" },
    h("p", { class: "soft" }, `选中的文件夹会改名，末尾加上 [bgm-${show.id}] 作标记。里面的文件不变，其他文件夹也不动。`),
    show.candidates.map((path) => h("div", { class: "row top" }, h("span", { class: "grow wrap" }, path), button("用这个", async () => {
      await api(`show/${encodeURIComponent(show.id)}/folder`, { path });
      dialog.close();
      toast("已标记，正在重新扫描");
      location.hash = "#/";
    })))));
}

function matchDialog(show) {
  const results = h("div", { class: "stack" });
  const input = h("input", { type: "search", class: "search grow", value: show.name, "aria-label": "番名或 Mikan 链接" });
  const save = async (row) => {
    await api(`show/${encodeURIComponent(show.id)}/match`, row);
    toast(row.id ? "已选好，下次运行会用它" : "已恢复自动匹配");
    dialog.close();
    await navigate();
  };
  const search = button("搜索", async () => {
    const { results: rows } = await api("mikan?q=" + encodeURIComponent(input.value));
    results.replaceChildren(...(rows.length ? rows.map((row) => h("div", { class: "row top" }, h("span", { class: "grow wrap" }, row.title, " ",
      h("a", { class: "small", href: "https://mikanani.me/Home/Bangumi/" + row.id, target: "_blank", rel: "noreferrer" }, "查看")), button("就是它", () => save(row))))
      : [h("p", { class: "empty" }, "没搜到。换个短一点的名字，或直接粘贴 Mikan 条目链接")]));
  }, "primary");
  input.addEventListener("keydown", (event) => event.key === "Enter" && !event.isComposing && search.click());
  const dialog = modal("选 Mikan 条目：" + show.name, h("div", { class: "stack" }, h("p", { class: "soft" }, "搜番名，或粘贴 Mikan 条目链接。只列出剧场版或别的季，说明 Mikan 没给它建条目，别选它们，直接搜资源。"),
    h("div", { class: "row" }, input, search), results), [show.mikan && show.mikan.manual ? button("恢复自动匹配", () => save({ id: null }), "plain") : null,
    button("没有它，直接搜资源", async () => {
      const text = input.value.trim();
      await releasesDialog(show, /^https?:/.test(text) || !text ? show.name : text);
      dialog.close();
    })]);
  search.click();
}

// --- to-do --------------------------------------------------------------
async function todoPage() {
  const { items } = await api("todo");
  setBadge(items.length);
  if (!items.length) return [heading("待处理"), h("div", { class: "card empty" }, "没有需要你处理的事")];
  const act = { match: ["选条目", matchDialog], folder: ["选文件夹", folderDialog], releases: ["选资源", releasesDialog] };
  const groups = new Map();
  for (const item of items) {
    if (!groups.has(item.title)) groups.set(item.title, []);
    groups.get(item.title).push(item);
  }
  return [heading("待处理"), h("div", { class: "stack" }, [...groups].map(([title, rows]) => h("section", { class: "card" },
    h("div", { class: "tight" }, h("h2", {}, `${title}（${rows.length}）`), h("p", { class: "soft" }, rows[0].help)),
    h("ul", { class: "list" }, h("li", { hidden: true }), rows.map((row) => h("li", { class: "row top fold" },
      h("div", { class: "grow tight" }, row.subject_id ? h("a", { class: "wrap", href: "#/show/" + row.subject_id }, row.name) : h("span", { class: "wrap" }, row.name),
        row.details.slice(0, 5).map((text) => h("span", { class: "soft small wrap" }, /^EP\d/.test(text) ? epText([text]) : text)),
        row.details.length > 5 ? h("span", { class: "soft small" }, `还有 ${row.details.length - 5} 项`) : null),
      row.action ? button(act[row.action][0], async () => act[row.action][1](await api("show/" + encodeURIComponent(row.subject_id)))) : null,
      row.action ? button("不再下载", async () => {
        await api(`show/${encodeURIComponent(row.subject_id)}/ignore`, { ignored: true });
        toast("以后不会自动下载这部番，可以在番剧页恢复");
        await navigate();
      }, "plain") : null))))))];
}

// --- history ------------------------------------------------------------
async function historyPage() {
  const { runs, tasks } = await api("history");
  const log = h("pre", { class: "log", tabindex: "0" });
  const details = h("details", { class: "card", ontoggle: async () => {
    if (!details.open) return;
    try {
      log.textContent = (await api("log")).lines.join("\n") || "还没有日志";
      log.scrollTop = log.scrollHeight;
    } catch (error) {
      log.textContent = error.message;
    }
  } }, h("summary", {}, "最近一次运行的日志"), log);
  return [heading("记录"), h("div", { class: "stack" },
    h("div", { class: "two" },
      h("section", { class: "card" }, h("h2", {}, "下载"), tasks.length ? taskList(tasks) : h("p", { class: "soft" }, "还没有下载过")),
      h("section", { class: "card" }, h("h2", {}, "运行"), runs.length ? h("ul", { class: "list" }, runs.map((run) => h("li", {},
        h("details", {}, h("summary", {}, h("span", { class: "row" }, h("span", { class: "grow" }, KINDS[run.kind] + (run.title ? `：${run.title}` : "") + (run.preview && run.kind !== "preview" ? "（预览）" : "")),
          h("span", { class: "soft small" }, ago(run.started_at)), tag(...(RUN_STATUS[run.status] || ["", ""])))),
        h("div", { class: "tight small" }, h("p", {}, run.message), run.stages.map((row) => h("p", { class: "soft" }, `${row.label}：${row.message || "没有完成"}`)))))))
        : h("p", { class: "soft" }, "还没有运行过"))),
    details)];
}

// --- forms --------------------------------------------------------------
function field(label, control, hint) {
  return h("label", { class: "field" }, h("span", {}, label), control, hint ? h("span", { class: "soft small" }, hint) : null);
}
const text = (value, extra = {}) => h("input", { type: "text", value: value || "", spellcheck: "false", autocapitalize: "off", autocomplete: "off", ...extra });
const secret = (saved) => h("input", { type: "password", autocomplete: "new-password", placeholder: saved && saved.set ? "已保存，不改就留空" : "" });
const number = (value, min, max) => h("input", { type: "number", inputmode: "numeric", min: String(min), max: String(max), value: String(value) });
const toggle = (checked, label, hint) => {
  const input = h("input", { type: "checkbox", role: "switch", checked });
  return { input, box: h("label", { class: "switch" }, input, h("span", { class: "tight" }, h("strong", {}, label), hint ? h("span", { class: "soft small" }, hint) : null)) };
};
function typeChips(selected) {
  const inputs = TYPES.map(([key, label]) => [key, h("input", { type: "checkbox", checked: selected.includes(key) }), label]);
  return { box: h("fieldset", { class: "checks" }, h("legend", {}, "自动下载这些收藏"), inputs.map(([, input, label]) => h("label", { class: "chip" }, input, label))),
    get: () => inputs.filter(([, input]) => input.checked).map(([key]) => key) };
}
function modeChoice(mode) {
  const make = (value, title, hint) => h("label", { class: "choice" }, h("input", { type: "radio", name: "mode", value, checked: mode === value }),
    h("span", { class: "tight" }, h("strong", {}, title), h("span", { class: "soft small" }, hint)));
  const box = h("div", { class: "stack", role: "radiogroup", "aria-label": "定时运行方式" },
    make("preview", "只预览", "列出会下载什么，由你点开始"), make("auto", "自动下载", "缺的集出了资源就下载到云盘"));
  return { box, get: () => box.querySelector(":checked").value };
}
const ORGANIZE_HINT = "把视频改成 EP01、EP02 这样的统一名字，并按收藏状态移动番剧文件夹。不会删除文件。";

/** AList address, token and folder; used by the guide and the settings page. */
function alistForm(settings, guided) {
  const address = text(settings.alist.api_base || "http://localhost:5244", { inputmode: "url" });
  const token = secret(settings.alist.token);
  const picker = h("div", { class: "stack" });
  let mount = settings.alist.guangya_mount_path;
  let chosen = settings.alist.root;
  const patch = () => ({ api_base: address.value, token: token.value });

  async function pickFolder() {
    const { folders } = await api("folders", { settings: { alist: patch() }, path: mount });
    const current = chosen && chosen.startsWith(mount + "/") ? chosen.slice(mount.length + 1) : folders.find((name) => /番|anime/i.test(name)) || "";
    const fresh = text("番剧", { "aria-label": "新文件夹名字" });
    const option = (value, label, extra) => h("label", { class: "choice" }, h("input", { type: "radio", name: "folder", value, checked: value === current || (!current && value === ""),
      onchange: () => choose() }), h("span", { class: "grow wrap" }, label), extra);
    const choose = () => {
      const value = list.querySelector(":checked").value || fresh.value.trim();
      chosen = value ? `${mount}/${value}` : "";
    };
    fresh.addEventListener("input", choose);
    fresh.addEventListener("focus", () => { list.querySelector("[value='']").checked = true; choose(); });
    const list = h("div", { class: "stack", role: "radiogroup", "aria-label": "番剧文件夹" }, folders.map((name) => option(name, name)), option("", "新建文件夹", fresh));
    picker.replaceChildren(h("p", { class: "note good" }, `连上了，光鸭云盘在 ${mount}`),
      h("div", { class: "tight" }, h("strong", {}, "番剧放在哪个文件夹？"), h("p", { class: "soft small" }, "里面会分成“在看”“想看”“看过”几个文件夹。")), list);
    choose();
  }

  const connect = async () => {
    const { mounts } = await api("test/alist", { alist: patch() });
    const usable = mounts.filter((row) => row.guangya && !row.disabled);
    if (!usable.length) throw new Error("光鸭存储在 AList 里被停用了，先启用它");
    if (!usable.some((row) => row.path === mount)) mount = usable[0].path;
    await pickFolder();
    if (usable.length > 1) picker.prepend(field("光鸭存储", h("select", { onchange: async (event) => { mount = event.target.value; await pickFolder(); } },
      usable.map((row) => h("option", { value: row.path, selected: row.path === mount }, row.path)))));
  };
  if (chosen) picker.append(h("p", { class: "soft wrap" }, "番剧文件夹：", chosen));
  return { box: h("div", { class: "stack" }, field("AList 地址", address, "程序所在的机器要能打开它"),
    field("AList 管理员令牌", token, "在 AList 后台的“设置 → 其他”里复制"), guided ? null : h("div", {}, button("重新选文件夹", connect)), picker),
    get: () => ({ ...patch(), ...(chosen ? { root: chosen, guangya_mount_path: mount } : {}) }), connect, ready: () => Boolean(chosen) };
}

function bangumiForm(settings, guided) {
  const token = secret(settings.bangumi.access_token);
  const result = h("div");
  let username = settings.bangumi.username;
  if (username) result.append(h("p", { class: "soft" }, "当前账号：", username));
  const verify = async () => {
    const me = await api("test/bangumi", { bangumi: { access_token: token.value } });
    username = me.username;
    result.replaceChildren(h("p", { class: "note good" }, `验证通过，${me.nickname}`));
  };
  return { box: h("div", { class: "stack" }, field("Bangumi 令牌", token),
    h("p", { class: "small" }, h("a", { href: "https://next.bgm.tv/demo/access-token", target: "_blank", rel: "noreferrer" }, "打开 Bangumi 令牌页"), "，登录后点“新建令牌”，复制过来。"),
    guided ? null : h("div", {}, button("验证", verify)), result), verify, get: () => ({ access_token: token.value, username }) };
}

function passwordForm(done) {
  const first = h("input", { type: "password", autocomplete: "new-password", minlength: "8" });
  const again = h("input", { type: "password", autocomplete: "new-password" });
  return h("div", { class: "stack" }, field("新密码", first, "至少 8 位"), field("再输一次", again), h("div", {}, button("保存密码", async () => {
    if (first.value !== again.value) throw new Error("两次输入的密码不一样");
    await api("password", { password: first.value });
    toast("密码已保存");
    first.value = again.value = "";
    if (done) await done();
  }, done ? "primary" : "")));
}

// --- settings -----------------------------------------------------------
async function settingsPage() {
  const values = await api("settings");
  const mode = modeChoice(values.app.mode);
  const types = typeChips(values.download_collection_types);
  const spans = [[0, "不定时"], [30, "30 分钟"], [60, "1 小时"], [180, "3 小时"], [360, "6 小时"], [720, "12 小时"], [1440, "24 小时"]];
  if (!spans.some(([value]) => value === values.app.interval_minutes)) spans.push([values.app.interval_minutes, `${values.app.interval_minutes} 分钟`]);
  const interval = h("select", {}, spans.map(([value, label]) => h("option", { value: String(value), selected: value === values.app.interval_minutes }, label)));
  const limit = number(values.max_new_cloud_tasks_per_run, 1, 1000);
  const organize = toggle(values.app.organize, "整理文件", ORGANIZE_HINT);
  const duplicates = toggle(values.reconcile.organize_unassigned, "收起重复和认不出的内容", "移到“未标记”里的“待核对”文件夹。只有内容校验完全一致的才算重复，不会删除文件。");

  const lines = (rows) => h("textarea", { spellcheck: "false", value: rows.join("\n") });
  const groups = lines(values.filters.preferred_subgroups);
  const need = lines(values.filters.require_keywords_any);
  const avoid = lines(values.filters.exclude_keywords);
  const sizes = values.filters.prefer_resolutions;
  const resolution = h("select", {}, ["2160p", "1080p", "720p"].map((value) => h("option", { selected: sizes[0] === value }, value)));
  const mikan = text(values.mikan.base_url, { inputmode: "url" });
  const fallback = toggle(values.subtitle_fallback, "没有简体时用别的字幕", "已播完的番，各站都没有合适的简体资源时，依次用简体外挂、繁体、繁体外挂。外挂字幕会和视频一起下载。");
  const more = toggle(values.search_more_sites, "Mikan 条目里没有的，再搜其他资源站", "搜动漫花园、ACG.RIP 和整个 Mikan。片名和季度都对得上才会自动下载。");

  const bangumi = bangumiForm(values);
  const alist = alistForm(values);

  const jellyfin = toggle(values.app.jellyfin, "在 Jellyfin 里播放", "给每一集生成播放文件，云盘里的番直接出现在 Jellyfin。");
  const jf = { url: text(values.jellyfin.base_url, { placeholder: "http://localhost:8096", inputmode: "url" }), token: secret(values.jellyfin.token), media: text(values.media_root, { placeholder: "/media/anime" }),
    open: text(values.alist.public_url, { placeholder: "https://alist.example.com", inputmode: "url" }), user: text(values.alist.username), password: secret(values.alist.password) };
  const jellyfinFields = h("div", { class: "stack" }, field("Jellyfin 地址", jf.url), field("Jellyfin API 密钥", jf.token, "在 Jellyfin 控制台的“API 密钥”里新建"),
    h("div", {}, button("测试连接", async () => {
      const info = await api("test/jellyfin", { jellyfin: { base_url: jf.url.value, token: jf.token.value } });
      toast(`连上了：${info.name} ${info.version || ""}`);
    })),
    field("媒体库目录", jf.media, "程序写入播放文件的完整路径，Jellyfin 的媒体库也要指向它"), field("播放地址", jf.open, "看番的设备能打开的 AList 地址"),
    field("AList 播放账号", jf.user, "建议在 AList 里单独建一个只读账号，它会写进播放文件"), field("AList 播放密码", jf.password));
  const showJellyfin = () => { jellyfinFields.hidden = !jellyfin.input.checked; };
  jellyfin.input.addEventListener("change", showJellyfin);
  showJellyfin();

  const rows = (area) => area.value.split("\n").map((row) => row.trim()).filter(Boolean);
  const save = async () => {
    const patch = {
      app: { mode: mode.get(), interval_minutes: Number(interval.value), organize: organize.input.checked, jellyfin: jellyfin.input.checked },
      reconcile: { organize_unassigned: duplicates.input.checked, collapse_verified_duplicate_directories: duplicates.input.checked },
      search_more_sites: more.input.checked, subtitle_fallback: fallback.input.checked, download_collection_types: types.get(), max_new_cloud_tasks_per_run: Number(limit.value),
      filters: { preferred_subgroups: rows(groups), require_keywords_any: rows(need), exclude_keywords: rows(avoid),
        prefer_resolutions: [resolution.value, ...sizes.filter((value) => value !== resolution.value)] },
      mikan: { base_url: mikan.value }, bangumi: bangumi.get(), alist: alist.get(),
    };
    if (jellyfin.input.checked) {
      patch.jellyfin = { base_url: jf.url.value, token: jf.token.value };
      patch.media_root = jf.media.value;
      Object.assign(patch.alist, { public_url: jf.open.value, username: jf.user.value, password: jf.password.value });
    }
    await api("settings", patch);
    toast("已保存，下次运行生效");
    await navigate();
  };

  const bar = h("div", { class: "savebar", hidden: true }, h("span", { class: "grow" }, "有改动还没保存"), button("放弃", navigate, "plain"), button("保存", save, "primary"));
  const card = (title, ...children) => h("section", { class: "card" }, h("h2", {}, title), h("div", { class: "stack" }, children));
  const form = h("div", { class: "stack", oninput: () => { bar.hidden = false; }, onchange: () => { bar.hidden = false; } },
    card("运行", mode.box, field("多久运行一次", interval), types.box, field("每次最多下载多少个", limit, "超出的留到下一次"), organize.box, duplicates.box),
    card("资源偏好", more.box, fallback.box, field("优先画质", resolution), field("优先字幕组", groups, "每行一个，越靠前越优先"),
      h("div", { class: "two" }, field("标题至少包含一个", need, "每行一个，留空表示不限"), field("标题不能包含", avoid, "每行一个")), field("Mikan 地址", mikan, "打不开时可以换成镜像")),
    card("Bangumi", bangumi.box), card("AList 和光鸭云盘", alist.box), card("Jellyfin", jellyfin.box, jellyfinFields), bar);
  return [heading("设置"), h("div", { class: "stack" }, form,
    card("访问密码", h("p", { class: "soft" }, session.has_password ? "修改后，其他设备要重新登录。" : "现在没有密码，只有这台电脑能打开。要用手机访问，先设密码，再用 --host 0.0.0.0 启动。"),
      passwordForm(boot), session.has_password ? h("div", {}, button("退出登录", async () => { await api("logout", {}); await boot(); }, "plain")) : null))];
}

// --- first use ----------------------------------------------------------
async function guide() {
  const values = await api("settings");
  const bangumi = bangumiForm(values, true);
  const alist = alistForm(values, true);
  const mode = modeChoice(values.app.mode);
  const types = typeChips(values.download_collection_types);
  const organize = toggle(values.app.organize, "整理文件", ORGANIZE_HINT);
  const steps = [];
  if (!session.has_password && !session.local) {
    steps.push(["设置访问密码", "这台设备是通过网络访问的，先设一个密码。", passwordForm(async () => { session.has_password = true; draw(1); }), async () => { throw new Error("先保存密码"); }]);
  }
  steps.push(["连接 Bangumi", "程序会读取你的收藏，知道你在追哪些番。", bangumi.box, bangumi.verify],
    ["连接光鸭云盘", "通过 AList 访问光鸭云盘。还没有的话，先安装 AList 并添加光鸭存储。", alist.box, async () => {
      if (alist.ready()) return true;
      await alist.connect();      // shows the folders; the next click goes on
      return false;
    }],
    ["怎么下载", "这些以后都能在设置里改。", h("div", { class: "stack" }, types.box, mode.box, organize.box), async () => {
      await api("setup", { bangumi: bangumi.get(), alist: alist.get(), app: { mode: mode.get(), organize: organize.input.checked }, download_collection_types: types.get() });
      await api("run", { kind: "preview" });
      location.hash = "#/";
      await boot();
    }]);

  function draw(index) {
    const [title, help, body, next] = steps[index];
    const last = index === steps.length - 1;
    root.replaceChildren(h("div", { class: "guide" }, h("div", { class: "brand" }, h("img", { src: "/icon.svg", alt: "" }), "bmguangya"),
      h("div", { class: "dots", role: "img", "aria-label": `第 ${index + 1} 步，共 ${steps.length} 步` }, steps.map((_, at) => h("i", { class: at <= index ? "on" : "" }))),
      h("div", { class: "stack" }, h("div", { class: "tight" }, h("h1", {}, title), h("p", { class: "soft" }, help)), body),
      h("div", { class: "foot" }, index ? h("button", { type: "button", class: "btn plain", onclick: () => draw(index - 1) }, "上一步") : h("span"),
        button(last ? "完成并预览一次" : "下一步", async () => { if ((await next()) !== false && !last) draw(index + 1); }, "primary"))));
    scrollTo(0, 0);
  }
  draw(0);
}

function loginPage() {
  const code = !session.has_password;
  const input = h("input", code ? { type: "text", inputmode: "numeric", autocomplete: "one-time-code" } : { type: "password", autocomplete: "current-password" });
  const go = button("进入", async () => { await api("login", { password: input.value }); await boot(); }, "primary");
  input.addEventListener("keydown", (event) => event.key === "Enter" && go.click());
  root.replaceChildren(h("div", { class: "guide" }, h("div", { class: "brand" }, h("img", { src: "/icon.svg", alt: "" }), "bmguangya"),
    h("div", { class: "stack" }, h("h1", {}, code ? "输入安装码" : "登录"),
      field(code ? "安装码" : "密码", input, code ? "启动 bmguangya 的窗口里显示的 8 位数字；用 Docker 时在 docker compose logs 里" : null), h("div", {}, go))));
  input.focus();
}

let started = false;
async function boot() {
  clearTimeout(timer);
  view++;
  document.querySelectorAll("dialog[open]").forEach((node) => node.close());
  try {
    session = await api("session");
    started = session.allowed && session.configured;
    if (!session.allowed) loginPage();
    else if (!session.configured) await guide();
    else {
      frame();
      await navigate();
      if (location.hash.replace(/^#\//, "")) api("todo").then(({ items }) => setBadge(items.length)).catch(() => {});
    }
  } catch (error) {
    if (!(error instanceof SignedOut)) root.replaceChildren(h("div", { class: "guide" }, h("div", { class: "card empty stack" }, h("p", {}, error.message), h("div", {}, button("重试", boot)))));
  }
}

addEventListener("hashchange", () => started && navigate());
boot();
