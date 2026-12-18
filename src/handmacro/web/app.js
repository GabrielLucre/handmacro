// HandMacro control panel. Talks to the daemon at /api/* with the per-run token from the URL.

const token = new URLSearchParams(location.search).get("t") ?? "";
const $ = (sel) => document.querySelector(sel);

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat().filter((c) => c != null));
  return el;
}

async function api(path, body) {
  const res = await fetch(`${path}?t=${encodeURIComponent(token)}`, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-Token": token }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error ?? res.statusText);
  return data;
}

let toastTimer;
function toast(text) {
  const el = $("#toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 1800);
}

function debounce(fn, ms) {
  let timer;
  return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), ms); };
}

const get = (obj, path) => path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
const fmt = (v, step) => (step >= 1 ? Math.round(v) : Number(v).toFixed(step >= 0.1 ? 1 : 2)).toString().replace(".", ",");

// ---------------------------------------------------------------------------------------------
// State

let state = null;
let live = null; // last telemetry frame

async function loadState() {
  state = await api("/api/state");
  renderHeader(state);
  renderBindings();
  renderAddForm();
  renderSettings();
}
const reloadState = debounce(() => loadState().catch((e) => toast(e.message)), 250);

// ---------------------------------------------------------------------------------------------
// Header: modes + test mode

for (const btn of document.querySelectorAll(".mode")) {
  btn.addEventListener("click", () => api("/api/mode", { mode: btn.dataset.mode }).catch((e) => toast(e.message)));
}
$("#test-mode").addEventListener("change", (e) => api("/api/test", { on: e.target.checked }));

function renderHeader(s) {
  for (const btn of document.querySelectorAll(".mode")) {
    btn.setAttribute("aria-pressed", String(s.modes.includes(btn.dataset.mode)));
  }
  $("#test-mode").checked = s.dry_run;
}

// ---------------------------------------------------------------------------------------------
// Tabs (selection follows focus, arrow keys move between tabs)

const tabs = [...document.querySelectorAll('[role="tab"]')];
function selectTab(tab, focus = false) {
  for (const t of tabs) {
    const selected = t === tab;
    t.setAttribute("aria-selected", String(selected));
    t.tabIndex = selected ? 0 : -1;
    document.querySelector(`[aria-labelledby="${t.id}"]`).hidden = !selected;
  }
  if (focus) tab.focus();
  try { localStorage.setItem("handmacro-tab", tab.id); } catch {}
}
for (const tab of tabs) {
  tab.addEventListener("click", () => selectTab(tab));
  tab.addEventListener("keydown", (e) => {
    const i = tabs.indexOf(tab);
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    selectTab(tabs[(next + tabs.length) % tabs.length], true);
  });
}
try {
  const saved = document.getElementById(localStorage.getItem("handmacro-tab"));
  if (saved) selectTab(saved);
} catch {}

// ---------------------------------------------------------------------------------------------
// Bindings editor

const CUSTOM = "__custom__";

function actionSelect(current, onChange) {
  const presets = state.catalog.presets;
  const known = presets.some((p) => p.action === current);
  const select = h("select", { "aria-label": "Ação" },
    !known && current ? h("option", { value: current }, `comando: ${current}`) : null,
    presets.map((p) => h("option", { value: p.action }, p.label)),
    h("option", { value: CUSTOM }, "Personalizado…"),
  );
  select.value = current || presets[0].action;
  const custom = h("input", { placeholder: "hypr: dispatcher args  ·  sh: comando", hidden: true, autocomplete: "off" });
  select.addEventListener("change", () => {
    if (select.value === CUSTOM) {
      custom.hidden = false;
      custom.value = current?.startsWith("hypr:") || current?.startsWith("sh:") ? current : "";
      custom.focus();
    } else {
      custom.hidden = true;
      onChange?.(select.value);
    }
  });
  custom.addEventListener("change", () => custom.value.trim() && onChange?.(custom.value.trim()));
  return { select, custom, value: () => (select.value === CUSTOM ? custom.value.trim() : select.value) };
}

async function saveBinding(body, message) {
  try {
    await api("/api/binding", body);
    toast(message);
    reloadState();
  } catch (e) {
    toast(e.message);
  }
}

function renderBindings() {
  const list = $("#bindings");
  list.replaceChildren(...state.bindings.map((b) => {
    const picker = actionSelect(b.action, (action) => saveBinding({ event: b.event, action }, "Ação alterada"));
    let status;
    if (!b.enabled) status = h("span", { class: "status" }, h("span", { class: "dot" }), "desligado");
    else if (b.changed) status = h("span", { class: "status changed" }, h("span", { class: "dot" }), "alterado");
    else if (b.origin === "user") status = h("span", { class: "status user" }, h("span", { class: "dot" }), "seu");
    else status = h("span", { class: "status" }, h("span", { class: "dot" }), "padrão");

    const holdOpts = b.event.endsWith("_hold") && b.enabled ? h("div", { class: "hold-opts" },
      h("label", {}, "segurar ",
        h("input", { type: "number", min: "0.2", max: "5", step: "0.1", value: b.hold_time,
          onchange: (e) => saveBinding({ event: b.event, action: b.action, hold_time: Number(e.target.value) }, "Tempo salvo") }),
        " s"),
      h("label", {}, h("input", { type: "checkbox", checked: b.repeat,
        onchange: (e) => saveBinding({ event: b.event, action: b.action, repeat: e.target.checked }, "Salvo") }),
        " repetir enquanto segura"),
    ) : null;

    const buttons = [];
    if (b.enabled) {
      buttons.push(b.origin === "default"
        ? h("button", { type: "button", class: "secondary small", onclick: () => saveBinding({ event: b.event, action: "" }, "Gesto desligado") }, "Desligar")
        : h("button", { type: "button", class: "secondary small", onclick: () => saveBinding({ event: b.event, action: null }, "Gesto removido") }, "Remover"));
    } else {
      buttons.push(h("button", { type: "button", class: "secondary small", onclick: () => saveBinding({ event: b.event, action: null }, "Gesto ligado") }, "Ligar"));
    }
    if (b.changed && b.enabled) {
      buttons.push(h("button", { type: "button", class: "secondary small", onclick: () => saveBinding({ event: b.event, action: null }, "Padrão restaurado") }, "Restaurar"));
    }

    return h("li", { class: `binding${b.enabled ? "" : " off"}` },
      h("div", { class: "gesture-name" }, b.label, h("small", {}, b.event)),
      h("div", { class: "action-cell" }, b.enabled ? [picker.select, picker.custom] : h("span", { class: "muted" }, "—"), holdOpts),
      h("div", {}, status, h("div", { class: "row-buttons" }, buttons)),
    );
  }));
}

let addPicker;
function renderAddForm() {
  const pose = $("#add-pose");
  const move = $("#add-move");
  const keepPose = pose.value;
  const keepMove = move.value;
  pose.replaceChildren(
    h("optgroup", { label: "Pose da mão" }, state.catalog.poses.map((p) => h("option", { value: p.id }, p.label))),
    h("optgroup", { label: "Gestos especiais" }, state.catalog.special.map((s) => h("option", { value: `special:${s.id}` }, s.label))),
  );
  move.replaceChildren(...state.catalog.moves.map((m) => h("option", { value: m.id }, m.label)));
  if (keepPose) pose.value = keepPose;
  if (keepMove) move.value = keepMove;

  addPicker = actionSelect("", null);
  const select = $("#add-action");
  const keepAction = select.value;
  select.replaceChildren(...addPicker.select.children);
  select.value = keepAction || state.catalog.presets[0].action;
  $("#add-custom-wrap").hidden = select.value !== CUSTOM;
  select.onchange = () => {
    $("#add-custom-wrap").hidden = select.value !== CUSTOM;
    updateAddHint();
  };
  pose.onchange = move.onchange = updateAddHint;
  updateAddHint();
}

function addEvent() {
  const pose = $("#add-pose").value;
  if (pose.startsWith("special:")) return pose.slice(8);
  return `${pose}_${$("#add-move").value}`;
}

function updateAddHint() {
  const special = $("#add-pose").value.startsWith("special:");
  $("#add-move").disabled = special;
  const event = addEvent();
  const existing = state.bindings.find((b) => b.event === event && b.enabled);
  const notes = [];
  if (existing) notes.push(`Já existe (${existing.action_label}); vai substituir.`);
  if (["point", "gun", "peace"].some((p) => event.startsWith(`${p}_`))) notes.push("No modo dedo essa pose move o cursor ou rola a página.");
  if (event === "open_palm_hold") notes.push("A mão aberta também inicia o gesto das duas mãos (pausar).");
  if (event.startsWith("pinch_")) notes.push("A coxinha também é usada para mover janelas com a outra mão.");
  $("#add-hint").textContent = notes.join(" ");
}

$("#add-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const select = $("#add-action");
  const action = select.value === CUSTOM ? $("#add-custom").value.trim() : select.value;
  if (!action) return toast("Escreva o comando");
  saveBinding({ event: addEvent(), action }, "Gesto adicionado");
});

// ---------------------------------------------------------------------------------------------
// Settings (applied live: saved to config.toml and reloaded by the daemon)

const SETTINGS = {
  "#settings-gestures": [
    ["gestures.swipe_distance", "Distância do swipe", "Quanto a mão precisa andar, em palmas", 0.4, 3, 0.05, "palmas"],
    ["gestures.swipe_window", "Tempo do swipe", "Tempo máximo para completar o movimento", 0.3, 1.2, 0.05, "s"],
    ["gestures.cooldown", "Intervalo entre gestos", "Espera mínima entre dois gestos da mesma mão", 0.1, 1.5, 0.05, "s"],
    ["gestures.return_block", "Bloqueio do retorno", "Ignora o swipe contrário logo depois (voltar a mão)", 0, 2, 0.1, "s"],
    ["gestures.hold_time", "Tempo de segurar", "Padrão para gestos de segurar parado", 0.3, 2.5, 0.1, "s"],
    ["gestures.repeat_interval", "Intervalo de repetição", "Para gestos que repetem enquanto segura", 0.15, 1, 0.05, "s"],
    ["gestures.min_confidence", "Confiança mínima", "Maior = menos mãos falsas, mas pode perder a mão de longe", 0.3, 0.9, 0.05, ""],
    ["gestures.two_palms", "Duas mãos pausam os gestos", "Mostrar as duas mãos abertas pausa/retoma"],
    ["gestures.two_palms_hold", "Tempo das duas mãos", "Quanto tempo segurar as duas mãos", 0.2, 1.5, 0.1, "s"],
    ["gestures.notify", "Desenho do gesto na tela", "Cartão animado quando um gesto dispara"],
    ["gestures.standby_on_start", "Esperar as duas mãos ao iniciar", "Câmera fica ligada desde o login"],
  ],
  "#settings-finger": [
    ["finger.gain", "Velocidade", "Pixels por palma movida", 150, 1500, 10, "px"],
    ["finger.min_cutoff", "Estabilidade", "Menor = cursor mais firme (e com mais atraso)", 0.2, 4, 0.1, ""],
    ["finger.beta", "Resposta rápida", "Maior = menos atraso em movimentos rápidos", 0, 8, 0.1, ""],
    ["finger.deadzone_px", "Zona morta", "Ignora tremidas menores que isso", 0, 10, 1, "px"],
    ["finger.thumb_click", "Clique pelo polegar", "Mexer o polegar enquanto aponta = clique"],
    ["finger.scroll_speed", "Velocidade da rolagem", "Dois dedos para cima/baixo", 1, 20, 0.5, ""],
    ["finger.natural_scroll", "Rolagem natural", "Inverte a direção da rolagem"],
  ],
  "#settings-nose": [
    ["pointer.gain_x", "Velocidade horizontal", "Pixels por grau de giro da cabeça", 15, 120, 1, "px/°"],
    ["pointer.gain_y", "Velocidade vertical", "Pixels por grau de inclinação", 15, 120, 1, "px/°"],
    ["pointer.invert_x", "Inverter horizontal", ""],
    ["pointer.invert_y", "Inverter vertical", ""],
    ["pointer.min_cutoff", "Estabilidade", "Menor = cursor mais firme (e com mais atraso)", 0.1, 3, 0.05, ""],
    ["pointer.beta", "Resposta rápida", "Maior = menos atraso em movimentos rápidos", 0, 1, 0.01, ""],
    ["pointer.deadzone_px", "Zona morta", "Ignora tremidas menores que isso", 0, 10, 1, "px"],
    ["pointer.dwell.enabled", "Clique por permanência", "Ficar parado clica"],
    ["pointer.dwell.time", "Tempo parado para clicar", "", 0.4, 3, 0.1, "s"],
    ["pointer.dwell.radius", "Raio de \"parado\"", "", 5, 80, 1, "px"],
    ["pointer.dwell.rearm_distance", "Distância para clicar de novo", "", 20, 200, 5, "px"],
    ["pointer.expression.threshold", "Intensidade da expressão", "Abrir a boca etc.", 0.2, 0.9, 0.05, ""],
    ["pointer.expression.hold", "Tempo da expressão", "", 0.1, 1, 0.05, "s"],
  ],
};

const saveSetting = debounce(async (path, value) => {
  try {
    await api("/api/setting", { path, value });
    toast("Ajuste aplicado");
    reloadState();
  } catch (e) {
    toast(e.message);
  }
}, 350);

function renderSettings() {
  for (const [container, specs] of Object.entries(SETTINGS)) {
    $(container).replaceChildren(...specs.map(([path, label, help, min, max, step, unit]) => {
      const value = get(state.config, path);
      const overridden = get(state.user, path) !== undefined;
      const reset = overridden ? h("button", { type: "button", class: "reset", onclick: async () => {
        await api("/api/setting", { path, reset: true });
        toast("Voltou ao padrão");
        reloadState();
      } }, `padrão: ${get(state.defaults, path)}`) : null;
      const text = h("div", { class: "label" }, h("strong", {}, label), help ? h("span", {}, help) : null);

      if (typeof value === "boolean") {
        return h("div", { class: "setting bool" }, text,
          h("input", { type: "checkbox", role: "switch", checked: value, "aria-label": label,
            onchange: (e) => saveSetting(path, e.target.checked) }), reset);
      }
      const out = h("output", {}, `${fmt(value, step)}${unit ? " " + unit : ""}`);
      const range = h("input", { type: "range", min, max, step, value, "aria-label": label,
        "aria-valuetext": `${fmt(value, step)} ${unit}`,
        oninput: (e) => {
          const v = Number(e.target.value);
          out.textContent = `${fmt(v, step)}${unit ? " " + unit : ""}`;
          e.target.setAttribute("aria-valuetext", `${fmt(v, step)} ${unit}`);
          saveSetting(path, v);
        } });
      return h("div", { class: "setting", "data-path": path }, text, range, out, reset);
    }));
  }
}

// ---------------------------------------------------------------------------------------------
// Live view: camera + landmarks + readouts + events

const video = $("#video");
video.src = `/api/video?t=${encodeURIComponent(token)}`;
const canvas = $("#overlay");
const ctx = canvas.getContext("2d");
const BONES = [[0,1],[1,2],[2,3],[3,4],[0,5],[5,6],[6,7],[7,8],[5,9],[9,10],[10,11],[11,12],[9,13],[13,14],[14,15],[15,16],[13,17],[0,17],[17,18],[18,19],[19,20]];

function draw(t) {
  const dpr = devicePixelRatio || 1;
  const w = canvas.clientWidth, hgt = canvas.clientHeight;
  if (canvas.width !== Math.round(w * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(hgt * dpr); }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, hgt);
  if (!t) return;
  ctx.lineCap = "round";
  for (const hand of t.hands) {
    const p = hand.pts.map(([x, y]) => [x * w, y * hgt]);
    ctx.strokeStyle = "rgb(255 255 255 / 0.9)";
    ctx.lineWidth = 3;
    ctx.beginPath();
    for (const [a, b] of BONES) { ctx.moveTo(...p[a]); ctx.lineTo(...p[b]); }
    ctx.stroke();
    ctx.fillStyle = "#fff";
    for (const [x, y] of p) { ctx.beginPath(); ctx.arc(x, y, 3.5, 0, 7); ctx.fill(); }
    // pose label above the wrist
    ctx.font = "600 14px system-ui";
    const label = hand.pose_label;
    const [lx, ly] = p[0];
    const tw = ctx.measureText(label).width;
    ctx.fillStyle = "rgb(0 0 0 / 0.65)";
    ctx.beginPath(); ctx.roundRect(lx - tw / 2 - 8, ly + 10, tw + 16, 24, 12); ctx.fill();
    ctx.fillStyle = "#fff";
    ctx.fillText(label, lx - tw / 2, ly + 27);
  }
  if (t.face) {
    const [x, y] = t.face.nose;
    ctx.fillStyle = "#fff";
    ctx.beginPath(); ctx.arc(x * w, y * hgt, 6, 0, 7); ctx.fill();
  }
}

function readout(name, value, meter) {
  return h("div", { class: "readout" }, h("span", { class: "name" }, name), meter ?? h("span"), h("span", { class: "value" }, value));
}

function swipeMeter(along, threshold) {
  const max = threshold * 1.6;
  const bar = h("span");
  bar.style.inlineSize = `${Math.min(100, (along / max) * 100)}%`;
  const mark = h("i");
  mark.style.insetInlineStart = `${(threshold / max) * 100}%`;
  return h("div", { class: "meter", title: "Distância do swipe (traço = limite para disparar)" }, bar, mark);
}

function renderReadouts(t) {
  const rows = [];
  if (!t.hands.length) rows.push(readout("Mãos", "nenhuma"));
  for (const hand of t.hands) {
    const side = hand.label.startsWith("Left") ? "Mão esquerda" : hand.label.startsWith("Right") ? "Mão direita" : "Mão";
    rows.push(readout(side, hand.pose_label, hand.armed ? swipeMeter(hand.along, t.swipe_distance) : null));
  }
  if (t.face) rows.push(readout("Cabeça", `${fmt(t.face.yaw, 0.1)}° · ${fmt(t.face.pitch, 0.1)}°`));
  if (t.paused) rows.push(readout("Gestos", "pausados (duas mãos)"));
  $("#readouts").replaceChildren(...rows);
}

const eventList = $("#events");
function addEvents(events) {
  if (!events.length) return;
  if (eventList.querySelector(".muted")) eventList.replaceChildren();
  for (const ev of events) {
    const time = new Date(ev.t * 1000).toLocaleTimeString("pt-BR");
    eventList.prepend(h("li", {}, h("time", {}, time), h("span", {}, `${ev.label} → ${ev.action_label}`),
      ev.test ? h("span", { class: "tag" }, "teste") : null));
  }
  while (eventList.children.length > 8) eventList.lastElementChild.remove();
}

function connect() {
  const source = new EventSource(`/api/stream?t=${encodeURIComponent(token)}`);
  source.onmessage = (msg) => {
    live = JSON.parse(msg.data);
    if (!live.hands) return; // camera still opening
    $("#camera-off").hidden = true;
    $("#fps").textContent = `${fmt(live.fps, 0.1)} fps`;
    renderHeader(live);
    draw(live);
    renderReadouts(live);
    addEvents(live.events);
    calibration?.sample(live);
  };
  source.onerror = () => { $("#camera-off").hidden = false; };
}

// ---------------------------------------------------------------------------------------------
// Guided calibrations (sampled from the live telemetry; test mode on while they run)

let calibration = null;

async function withTestMode(fn) {
  const was = state.dry_run;
  if (!was) await api("/api/test", { on: true });
  try { await fn(); } finally { if (!was) await api("/api/test", { on: false }); }
}

function median(xs) {
  const s = [...xs].sort((a, b) => a - b);
  return s.length ? s[Math.floor(s.length / 2)] : 0;
}
function percentile(xs, p) {
  const s = [...xs].sort((a, b) => a - b);
  return s.length ? s[Math.min(s.length - 1, Math.floor(p * s.length))] : 0;
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function calibCard(container, title, text, start) {
  const box = $(container);
  box.replaceChildren(h("h3", {}, title), h("p", {}, text),
    h("div", { class: "buttons" }, h("button", { type: "button", class: "primary", onclick: start }, "Calibrar")));
}

function showResult(container, title, lines, apply, redo) {
  $(container).replaceChildren(h("h3", {}, title),
    h("dl", { class: "result" }, lines.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    h("div", { class: "buttons" },
      apply ? h("button", { type: "button", class: "primary", onclick: apply }, "Aplicar") : null,
      h("button", { type: "button", class: "secondary", onclick: redo }, "Refazer")));
}

// Swipe: measure how far your natural swipes travel, set the threshold a bit below.
function swipeCalibration() {
  const box = "#calib-swipe";
  const history = new Map(); // hand label -> [{t, x, palm}]
  const peaks = [];
  let current = 0, lastPeak = 0;
  return withTestMode(async () => {
    calibration = {
      sample(t) {
        const now = performance.now() / 1000;
        for (const hand of t.hands) {
          const list = history.get(hand.label) ?? [];
          list.push({ t: now, x: hand.center[0], palm: hand.palm });
          while (list.length && now - list[0].t > 0.6) list.shift();
          history.set(hand.label, list);
          const palm = median(list.map((s) => s.palm)) || 1;
          const xs = list.map((s) => s.x);
          const amp = Math.max(Math.max(...xs) - hand.center[0], hand.center[0] - Math.min(...xs)) / palm;
          if (amp > 0.4) current = Math.max(current, amp);
          else if (current > 0.6 && now - lastPeak > 0.4) { peaks.push(current); current = 0; lastPeak = now; }
          else current = 0;
        }
      },
    };
    for (let s = 12; s > 0 && peaks.length < 6; s--) {
      $(box).replaceChildren(h("h3", {}, "Calibrando swipe"),
        h("p", {}, "Faça swipes com dois dedos, do jeito e na posição em que você vai usar (reclinado)."),
        h("p", { class: "big" }, `${peaks.length} de 6 swipes · ${s}s`));
      await sleep(1000);
    }
    calibration = null;
  }).then(() => {
    if (peaks.length < 3) {
      return showResult(box, "Poucos swipes detectados", [["Detectados", String(peaks.length)]], null, swipeCalibration);
    }
    const strong = peaks.sort((a, b) => b - a).slice(0, Math.ceil(peaks.length / 2));
    const suggested = Math.round(Math.max(0.5, median(strong) * 0.6) * 20) / 20;
    showResult(box, "Swipe medido", [
      ["Seus swipes", peaks.map((p) => fmt(p, 0.1)).join(" · ") + " palmas"],
      ["Atual", `${fmt(state.config.gestures.swipe_distance, 0.01)} palmas`],
      ["Sugerido", `${fmt(suggested, 0.01)} palmas (60% do seu swipe)`],
    ], async () => {
      await api("/api/setting", { path: "gestures.swipe_distance", value: suggested });
      toast("Distância do swipe aplicada");
      reloadState();
      calibCard(box, "Calibrar swipe", "Mede seus swipes e ajusta a distância para disparar.", swipeCalibration);
    }, swipeCalibration);
  });
}

// Finger: the comfortable left-right range of your fingertip becomes the full screen width.
function fingerCalibration() {
  const box = "#calib-finger";
  const xs = [];
  return withTestMode(async () => {
    calibration = {
      sample(t) {
        const hand = t.hands.find((hh) => hh.pose === "point" || hh.pose === "gun");
        if (hand) xs.push(hand.pts[8][0] / hand.palm);
      },
    };
    for (let s = 6; s > 0; s--) {
      $(box).replaceChildren(h("h3", {}, "Calibrando dedo"),
        h("p", {}, "Aponte com o indicador e mova o dedo de um lado ao outro, no espaço que for confortável."),
        h("p", { class: "big" }, `${s}s`));
      await sleep(1000);
    }
    calibration = null;
  }).then(() => {
    const range = percentile(xs, 0.95) - percentile(xs, 0.05);
    if (xs.length < 20 || range < 0.2) {
      return showResult(box, "Não deu para medir", [["Amostras com o dedo apontando", String(xs.length)]], null, fingerCalibration);
    }
    const width = live.bounds[2] - live.bounds[0];
    const gain = Math.round(width / range / 10) * 10;
    showResult(box, "Dedo medido", [
      ["Seu movimento", `${fmt(range, 0.1)} palmas de um lado ao outro`],
      ["Atual", `${state.config.finger.gain} px por palma`],
      ["Sugerido", `${gain} px por palma (seu movimento cobre a tela)`],
    ], async () => {
      await api("/api/setting", { path: "finger.gain", value: Math.min(1500, Math.max(150, gain)) });
      toast("Velocidade do dedo aplicada");
      reloadState();
      calibCard(box, "Calibrar dedo", "Mede o quanto você move o dedo e ajusta para cobrir a tela.", fingerCalibration);
    }, fingerCalibration);
  });
}

// Nose: point the nose at each screen edge; the angles between them become the screen size.
function noseCalibration() {
  const box = "#calib-nose";
  const steps = [["left", "ESQUERDA"], ["right", "DIREITA"], ["top", "CIMA"], ["bottom", "BAIXO"]];
  const result = {};
  return withTestMode(async () => {
    for (const [key, word] of steps) {
      const samples = [];
      calibration = { sample(t) { if (t.face) samples.push({ t: performance.now(), yaw: t.face.yaw, pitch: t.face.pitch }); } };
      for (let s = 3; s > 0; s--) {
        $(box).replaceChildren(h("h3", {}, "Calibrando nariz"),
          h("p", {}, `Aponte o nariz para a borda de ${word} da tela e segure.`),
          h("p", { class: "big" }, `${word} · ${s}`));
        await sleep(1000);
      }
      const recent = samples.filter((x) => performance.now() - x.t < 1200);
      result[key] = { yaw: median(recent.map((x) => x.yaw)), pitch: median(recent.map((x) => x.pitch)), n: recent.length };
    }
    calibration = null;
  }).then(() => {
    if (steps.some(([k]) => !result[k] || result[k].n < 5)) {
      return showResult(box, "Rosto não detectado em algum passo", [], null, noseCalibration);
    }
    const [x0, y0, x1, y1] = live.bounds;
    const yawSpan = result.right.yaw - result.left.yaw;
    const pitchSpan = result.top.pitch - result.bottom.pitch;
    if (Math.abs(yawSpan) < 3 || Math.abs(pitchSpan) < 2) {
      return showResult(box, "Movimento muito pequeno", [["Giro", `${fmt(yawSpan, 0.1)}°`], ["Inclinação", `${fmt(pitchSpan, 0.1)}°`]], null, noseCalibration);
    }
    const gainX = Math.round((x1 - x0) / Math.abs(yawSpan));
    const gainY = Math.round((y1 - y0) / Math.abs(pitchSpan));
    showResult(box, "Nariz medido", [
      ["Giro esquerda → direita", `${fmt(Math.abs(yawSpan), 0.1)}°`],
      ["Inclinação cima → baixo", `${fmt(Math.abs(pitchSpan), 0.1)}°`],
      ["Velocidade horizontal", `${gainX} px/° (atual ${state.config.pointer.gain_x})`],
      ["Velocidade vertical", `${gainY} px/° (atual ${state.config.pointer.gain_y})`],
    ], async () => {
      await api("/api/setting", { path: "pointer.gain_x", value: Math.min(120, Math.max(15, gainX)) });
      await api("/api/setting", { path: "pointer.gain_y", value: Math.min(120, Math.max(15, gainY)) });
      await api("/api/setting", { path: "pointer.invert_x", value: yawSpan < 0 });
      await api("/api/setting", { path: "pointer.invert_y", value: pitchSpan < 0 });
      toast("Calibração do nariz aplicada");
      reloadState();
      calibCard(box, "Calibrar nariz", "Aponte o nariz para as quatro bordas da tela; o cursor passa a cobrir exatamente esse giro.", noseCalibration);
    }, noseCalibration);
  });
}

calibCard("#calib-swipe", "Calibrar swipe", "Mede seus swipes e ajusta a distância para disparar.", swipeCalibration);
calibCard("#calib-finger", "Calibrar dedo", "Mede o quanto você move o dedo e ajusta para cobrir a tela.", fingerCalibration);
calibCard("#calib-nose", "Calibrar nariz", "Aponte o nariz para as quatro bordas da tela; o cursor passa a cobrir exatamente esse giro.", noseCalibration);

// ---------------------------------------------------------------------------------------------

loadState().then(connect).catch((e) => {
  document.body.replaceChildren(h("p", { style: "padding: 24px" },
    `Não consegui falar com o HandMacro (${e.message}). Abra o painel pelo atalho SUPER ALT O.`));
});
