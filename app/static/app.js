(() => {
"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

// ---- yardımcılar (metin HER ZAMAN textContent ile yazılır: haber/sohbet metni güvenilmez veridir)
function el(tag, props, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") n.className = v; else if (k === "text") n.textContent = v; else n.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null) n.append(c.nodeType ? c : document.createTextNode(String(c)));
  return n;
}
const isNum = (x) => typeof x === "number" && isFinite(x);
const pct = (x, d = 1) => isNum(x) ? (x * 100).toFixed(d).replace(".", ",") + "%" : "–";
const num = (x, d = 2) => isNum(x) ? x.toLocaleString("tr-TR", { minimumFractionDigits: d, maximumFractionDigits: d }) : "–";
const badge = (text, kind) => el("span", { class: "badge " + kind, text });
const clear = (n) => { while (n.firstChild) n.removeChild(n.firstChild); return n; };
const dateOnly = (s) => (s || "").slice(0, 10);

async function api(path, opts) {
  const r = await fetch(path, opts);
  let data = null;
  try { data = await r.json(); } catch (e) { /* boş gövde */ }
  if (!r.ok) throw new Error(((data && data.hata) || ("İstek başarısız: " + r.status)) + (data && data.ayrinti ? " [" + data.ayrinti + "]" : ""));
  return data;
}
function stat(label, value, sub) {
  return el("div", { class: "stat" }, el("div", { class: "v", text: value }), el("div", { class: "l", text: label }),
    sub ? el("div", { class: "l", text: sub }) : null);
}
function table(cols, rows) {
  const t = el("table"), head = el("tr");
  cols.forEach((c) => head.append(el("th", { class: c.num ? "num" : "", text: c.label })));
  t.append(el("thead", {}, head));
  const body = el("tbody");
  rows.forEach((r) => {
    const tr = el("tr");
    cols.forEach((c) => {
      const v = c.get(r);
      const td = el("td", { class: (c.num ? "num " : "") + (c.cls ? c.cls(r) || "" : "") });
      if (v != null && v.nodeType) td.append(v); else td.textContent = v == null ? "–" : String(v);
      tr.append(td);
    });
    body.append(tr);
  });
  t.append(body);
  return t;
}
function bar(p) { return el("span", { class: "bar" }, el("i", { style: "width:" + Math.round(Math.max(0, Math.min(1, p || 0)) * 100) + "%" })); }
function showError(node, e) { clear(node).append(el("div", { class: "note", text: "Hata: " + e.message })); }
function empty(node, text) { clear(node).append(el("p", { class: "muted", text })); }

// ---- Plotly
const dark = () => true;    // arayüz her zaman koyu temadadır
const C = () => dark()
  ? { fg: "#e6ebf2", grid: "#263040", a: "#6ea0ff", b: "#fbbf24", c: "#4ade80", d: "#f87171", e: "#93a0b2" }
  : { fg: "#1b2430", grid: "#e3e7ee", a: "#2563eb", b: "#b45309", c: "#15803d", d: "#b91c1c", e: "#6a7686" };
function layout(over) {
  const c = C(), base = {
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)", font: { color: c.fg, size: 12 },
    margin: { l: 50, r: 12, t: 8, b: 34 }, legend: { orientation: "h", y: -0.18 },
    xaxis: { gridcolor: c.grid, zeroline: false }, yaxis: { gridcolor: c.grid, zeroline: false } };
  for (const [k, v] of Object.entries(over || {})) base[k] = (v && typeof v === "object" && !Array.isArray(v) && base[k]) ? { ...base[k], ...v } : v;
  return base;
}
const CFG = { displayModeBar: false, responsive: true };
const plot = (id, traces, over) => Plotly.react(id, traces, layout(over), CFG);

// ---- sekmeler
const loaded = {};
const loaders = {};
function openTab(name) {
  $$(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  $$(".panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + name));
  if (!loaded[name]) { loaded[name] = true; loaders[name](); }
  setTimeout(() => window.dispatchEvent(new Event("resize")), 50);
}
$$(".tab").forEach((b) => b.addEventListener("click", () => openTab(b.dataset.tab)));
$("#refresh").addEventListener("click", () => {
  const active = $(".tab.active").dataset.tab;
  Object.keys(loaded).forEach((k) => delete loaded[k]);
  openTab(active);
});

// ---- PANEL (tek sayfa): canlı durum + bugünün sinyalleri + model sonuçları + canlı test
const STATE_CLS = { success: "good", failed: "bad", upstream_failed: "bad", running: "warn", queued: "muted", up_for_retry: "warn" };
let panelData = null, modelTarget = "up", lastRunKey = "";
function fmtTime(s) {
  if (!s) return "–";
  const d = new Date(s);
  return isNaN(d) ? "–" : d.toLocaleString("tr-TR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}
let prevSteps = {};
async function refreshLive() {
  const box = $("#live-box");
  try {
    const d = await api("/api/live-status");
    const af = d.airflow || {}, db = d.veritabani || {}, fr = db.tazelik || {};
    const run = (af.calismalar || [])[0];
    const running = !!(af.erisilebilir && run && ["running", "queued"].includes(run.durum));
    const failed = !!(af.erisilebilir && run && run.durum === "failed");
    clear(box); box.className = "live-box " + (running ? "is-running" : failed ? "is-bad" : af.erisilebilir || af.bulut ? "is-ok" : "");
    const head = el("div", { class: "live-head" });
    head.append(el("span", { class: "dot " + (running ? "run" : af.erisilebilir || af.bulut ? "on" : "") }),
      el("span", { class: "live-title", text: running ? "Pipeline ŞU AN ÇALIŞIYOR" : af.erisilebilir ? "Airflow bağlı — canlı izleme açık" : af.bulut ? "Bulut sürümü" : "Airflow kapalı" }));
    if (af.erisilebilir) {
      if (run) head.append(badge(run.durum_tr, STATE_CLS[run.durum] || "muted"), el("span", { class: "muted", text: "başladı: " + fmtTime(run.baslangic) }));
      if (af.sonraki_calisma) head.append(el("span", { class: "muted", text: "sıradaki: " + fmtTime(af.sonraki_calisma) }));
      if (af.duraklatildi) head.append(badge("DAG duraklatılmış", "warn"));
    } else head.append(el("span", { class: "muted", text: af.bulut ? "Veri akışı her sabah GitHub Actions ile otomatik çalışır. Aşağıda veritabanındaki son kayıtlar var." : "Canlı adım takibi için: docker compose up -d postgres airflow. Aşağıda veritabanındaki son kayıtlar var." }));
    box.append(head);
    const state = running ? "is-running" : failed ? "is-bad" : "";
    $("#live-toggle").className = "live-toggle " + state;
    $("#live-dot").className = "dot " + (running ? "run" : af.erisilebilir || af.bulut ? "on" : "");
    $("#live-text").textContent = running ? "Pipeline çalışıyor…" : failed ? "Pipeline: son çalışma hatalı" : af.erisilebilir ? "Pipeline: hazır" : af.bulut ? "Pipeline: veri " + dateOnly(fr.son_fiyat_gunu) : "Pipeline: Airflow kapalı";
    const tasks = (af.erisilebilir && (af.gorevler || []).length) ? af.gorevler.map((t) => ({ id: t.id, ad: t.ad, durum: t.durum, metin: t.durum_tr + (t.sure_sn != null ? " · " + num(t.sure_sn, 0) + " sn" : "") }))
      : (db.adimlar || []).filter((x) => !x.adim.startsWith("train")).map((x) => ({ id: x.adim, ad: x.adim, durum: x.durum,
          metin: (x.durum === "success" ? "Bitti" : x.durum === "failed" ? "Hata" : "Çalışıyor") + " · " + fmtTime(x.bitis || x.baslangic) }));
    const doneN = tasks.filter((t) => t.durum === "success").length;
    if (tasks.length) box.append(el("div", { class: "progress", title: doneN + "/" + tasks.length }, el("i", { style: "width:" + Math.round(100 * doneN / tasks.length) + "%" })));
    const chips = el("div", { class: "steps" });
    tasks.forEach((t) => {
      const cls = STATE_CLS[t.durum] || "muted", changed = prevSteps[t.id] !== undefined && prevSteps[t.id] !== t.durum;
      chips.append(el("div", { class: "step " + cls + (changed ? " flash" : "") }, el("b", { text: t.ad }), el("span", { text: t.metin })));
      prevSteps[t.id] = t.durum;
    });
    renderLog(db.gunluk);
    box.append(chips);
    box.append(el("p", { class: "muted small", text: "Son fiyat günü: " + dateOnly(fr.son_fiyat_gunu) + " · Son tahmin günü: " + dateOnly(fr.son_tahmin_gunu)
      + " · Sonucu bekleyen tahmin: " + (fr.bekleyen_tahmin ?? "–") + " · Son kontrol: " + new Date().toLocaleTimeString("tr-TR") + (af.bulut ? "" : " (3 sn'de bir güncellenir)") }));
    isCloud = !!af.bulut;
    const key = run ? run.id + ":" + run.durum : "";                  // çalışma bittiğinde tabloları otomatik yenile
    if (lastRunKey && key !== lastRunKey && run && run.durum === "success") loadPanel();
    lastRunKey = key;
    $("#conn").textContent = running ? "çalışıyor" : af.erisilebilir || af.bulut ? "canlı" : "çevrimdışı";
    $("#conn").className = "badge " + (running ? "warn" : af.erisilebilir || af.bulut ? "good" : "muted");
  } catch (e) { showError(box, e); $("#live-text").textContent = "Pipeline: durum okunamadı"; }
}
const MODEL_NAMES = { majority: "Hep çoğunluk (baseline)", naive: "Dünkü yön (baseline)", logreg_min: "Basit lojistik", logreg: "Lojistik regresyon", lgbm: "LightGBM", mlp: "Derin öğrenme (Keras)" };
function modelName(mv) { const i = mv.lastIndexOf("_");
  if (mv === "naive_vol") return "Basit kural: bugün hareketliyse yarın da · oynaklık (5 gün)";
  if (mv === "naive_h5") return "Basit kural: son 5 günün yönü · haftalık (5 gün)"; return (MODEL_NAMES[mv.slice(0, i)] || mv) + " · " + ({ v2: "v2 (yeni)", h5: "haftalık (5 gün)", vol: "oynaklık (5 gün)" }[mv.slice(i + 1)] || "v1 (eski)"); }
function modelCols() {
  return [
    { label: "Model", get: (r) => el("span", {}, r.model, r.ana ? badge("ana model", "good") : null) },
    { label: "Doğruluk", num: true, get: (r) => pct(r.dogruluk) },
    { label: modelTarget === "breakout" ? "Hep \"hayır\" der" : "Baseline", num: true, get: (r) => pct(r.baseline) },
    { label: "Dengeli doğruluk", num: true, get: (r) => pct(r.dengeli_dogruluk) },
    { label: "Doğru ↑ (TP)", num: true, get: (r) => r.tp }, { label: "Yanlış ↑ (FP)", num: true, get: (r) => r.fp },
    { label: "Kaçan ↑ (FN)", num: true, get: (r) => r.fn }, { label: "Doğru ↓ (TN)", num: true, get: (r) => r.tn },
  ];
}
function renderModels() {
  const rows = panelData.modeller.filter((m) => m.hedef === modelTarget);
  const box = clear($("#pn-models"));
  if (!rows.length) { empty(box, "Henüz model sonucu yok. Önce: python -m src.train_v2"); return; }
  const cols = modelCols();
  if (modelTarget === "breakout") { cols.splice(1, 3, { label: "Doğruluk", num: true, get: (r) => pct(r.dogruluk) },
    { label: "PR-AUC", num: true, get: (r) => num(r.pr_auc, 3) }, { label: "Taban oran", num: true, get: (r) => pct(r.taban) }); }
  box.append(table(cols, rows));
}
async function openAsset(t, name) {
  const dlg = $("#asset-dlg"), body = clear($("#asset-body"));
  $("#asset-title").textContent = name;
  body.append(el("p", { class: "muted", text: "Yükleniyor…" }));
  if (!dlg.open) dlg.showModal();
  try {
    const d = await api("/api/panel/asset/" + encodeURIComponent(t));
    clear(body).append(el("h3", { text: "Son günler" }), table([
      { label: "Tarih", get: (r) => dateOnly(r.tarih) }, { label: "Kapanış", num: true, get: (r) => num(r.kapanis) },
      { label: "Günlük getiri", num: true, get: (r) => pct(r.getiri), cls: (r) => (r.getiri > 0 ? "pos" : r.getiri < 0 ? "neg" : "") },
      { label: "RSI", num: true, get: (r) => num(r.rsi, 0) }], d.gunler));
    body.append(el("h3", { text: "Son haber başlıkları" }));
    if (!d.haberler.length) body.append(el("p", { class: "muted", text: "Haber başlığı yok." }));
    else {
      const ul = el("ul", { class: "news" });
      d.haberler.forEach((h) => ul.append(el("li", {}, h.link ? el("a", { href: h.link, target: "_blank", rel: "noopener noreferrer", text: h.title }) : h.title,
        el("div", { class: "muted small", text: (h.publisher || "") + " " + dateOnly(h.published_at) }))));
      body.append(ul);
    }
  } catch (e) { showError(body, e); }
}
async function loadPanel() {
  try {
    panelData = await api("/api/panel");
    const d = panelData;
    clear($("#pn-cards")).append(stat("Son veri günü", dateOnly(d.son_veri_gunu)), stat("Ana model", d.ana_model_ad),
      stat("Büyük hareket riski yüksek", String(d.sinyaller.filter((x) => x.buyuk_hareket === "Evet").length), "varlık"));
    const box = clear($("#pn-signals"));
    if (!d.sinyaller.length) empty(box, "Henüz canlı sinyal yok. Önce: python -m src.predict");
    else box.append(table([
      { label: "Varlık", get: (r) => el("button", { class: "link", type: "button", "data-t": r.ticker, "data-n": r.ad, text: r.ad }) },
      { label: "Fiyat", num: true, get: (r) => num(r.fiyat) },
      { label: "Dünkü değişim", num: true, get: (r) => pct(r.gunluk_getiri), cls: (r) => (r.gunluk_getiri > 0 ? "pos" : r.gunluk_getiri < 0 ? "neg" : "") },
      { label: "Yarın beklenti", get: (r) => r.yon === "Yukarı" ? badge("↑ Yukarı", "good") : badge("↓ Aşağı", "bad") },
      { label: "Yukarı olasılığı", num: true, get: (r) => pct(r.yukari_olasilik, 0) },
      { label: "Sert hareket riski", get: (r) => r.buyuk_hareket === "Evet" ? badge("Yüksek", "warn") : badge("Normal", "muted") },
      { label: "Güvenilirlik", get: (r) => badge(r.guvenilirlik, r.guvenilirlik === "Orta" ? "good" : "muted") },
    ], d.sinyaller));
    $$("button.link", box).forEach((b) => b.addEventListener("click", () => openAsset(b.dataset.t, b.dataset.n)));
    renderModels(); initConfusion(); initLiveTest();
  } catch (e) { showError($("#pn-signals"), e); }
}
const CF_DAILY = ["majority_v1", "naive_v1", "logreg_min_v1", "logreg_v1", "lgbm_v1", "logreg_v2", "lgbm_v2", "mlp_v2"], CF_WEEK = ["logreg_h5", "lgbm_h5", "mlp_h5", "naive_h5"], CF_VOL = ["logreg_vol", "lgbm_vol", "mlp_vol", "naive_vol"];
const cfModels = () => ({ week: CF_WEEK, vol: CF_VOL }[$("#cf-target").value] || CF_DAILY);
let cfInit = false;
let cfSeq = 0;
async function loadConfusion() {
  const out = $("#cf-out"), my = ++cfSeq;
  try {
    const tg = $("#cf-target").value, q = new URLSearchParams({ ticker: $("#cf-ticker").value, model: $("#cf-model").value, hedef: ["week", "vol"].includes(tg) ? "up" : tg });
    const d = await api("/api/panel/confusion?" + q);
    if (my !== cfSeq) return;                       // daha yeni bir seçim yapıldıysa eski cevabı at
    clear(out);
    const pos = { breakout: ["Normal gün", "Büyük hareket"], vol: ["Sakin", "Yüksek oynaklık"] }[$("#cf-target").value] || ["Düşer", "Yükselir"];
    out.append(matrix(d, pos),
      el("p", { class: "muted small", text: d.varlik + " · " + d.model + " · " + d.n + " tahmin · doğruluk " + pct((d.tn + d.tp) / d.n) }));
  } catch (e) { if (my === cfSeq) empty(out, "Bu seçim için sonuç yok (model o varlık için eğitilmemiş olabilir)."); }
}
async function initConfusion() {
  if (cfInit) return; cfInit = true;
  await ensureAssets();
  const t = $("#cf-ticker"), m = $("#cf-model");
  t.append(el("option", { value: "ALL", text: "Tüm varlıklar (toplam)" }));
  assetList.forEach((a) => t.append(el("option", { value: a.ticker, text: a.ad })));
  const fillModels = () => { clear(m); cfModels().forEach((v) => m.append(el("option", { value: v, text: modelName(v) })));
    m.value = { week: "lgbm_h5", vol: "lgbm_vol" }[$("#cf-target").value] || (panelData ? panelData.ana_model : "logreg_v1"); };
  fillModels();
  $("#cf-target").addEventListener("change", () => { fillModels(); loadConfusion(); });
  ["#cf-ticker", "#cf-model"].forEach((id) => $(id).addEventListener("change", loadConfusion));
  loadConfusion();
}
function matrix(d, pos) {
  const cell = (v, ok) => el("div", { class: ok ? "ok" : "no" }, el("div", { text: String(v) }), el("div", { class: "small muted", text: pct(v / d.n) }));
  return el("div", { class: "cm" },
    el("div", { class: "h", text: "" }), el("div", { class: "h", text: "Tahmin: " + pos[0] }), el("div", { class: "h", text: "Tahmin: " + pos[1] }),
    el("div", { class: "h", text: "Gerçek: " + pos[0] }), cell(d.tn, true), cell(d.fp, false),
    el("div", { class: "h", text: "Gerçek: " + pos[1] }), cell(d.fn, false), cell(d.tp, true));
}
const POS = { up: ["Düşer", "Yükselir"], week: ["Düşer", "Yükselir"], vol: ["Sakin", "Yüksek oynaklık"], breakout: ["Normal gün", "Büyük hareket"] };
let ltInit = false, ltSeq = 0, ltData = null;
const store = { get: (k) => { try { return localStorage.getItem(k) || ""; } catch (e) { return ""; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* yoksay */ } } };
async function loadLiveTest() {
  const out = $("#lt-out"), my = ++ltSeq, tg = $("#lt-target").value;
  try {
    const q = new URLSearchParams({ ticker: $("#lt-ticker").value, model: $("#lt-model").value, hedef: tg === "breakout" ? "breakout" : "up", since: $("#lt-since").value });
    const d = await api("/api/panel/live-test?" + q);
    if (my !== ltSeq) return;
    ltData = d; clear(out);
    if (!d.n) {
      out.append(el("p", { class: "muted", text: "Bu seçim için henüz sonuçlanmış tahmin yok" + (d.bekleyen ? " (" + d.bekleyen + " tahmin sonucunu bekliyor)." : ".")
        + (tg === "week" || tg === "vol" ? " 5 günlük tahminler 5 işlem günü sonra sonuçlanır." : "") }));
    } else {
      const pos = POS[tg], yes = (v) => pos[v === 1 ? 1 : 0];
      const correct = d.tp + d.tn;
      const cards = el("div", { class: "cards" }, stat("Doğru tahmin", correct + " / " + d.n), stat("Doğruluk", pct(correct / d.n)),
        stat("Hep en sık cevabı deseydik", pct(d.cogunluk)));
      out.append(el("div", { class: "lt-grid" }, cards, matrix(d, pos),
        el("div", { class: "scroll" }, table([
          { label: "Gün", get: (r) => dateOnly(r.gun) }, { label: "Doğru / Toplam", num: true, get: (r) => r.dogru + " / " + r.adet },
          { label: "Doğruluk", num: true, get: (r) => pct(r.dogru / r.adet) }], d.gunler))));
      out.append(el("p", { class: "muted small", text: d.varlik + " · " + modelName($("#lt-model").value) + (d.bekleyen ? " · " + d.bekleyen + " tahmin sonucunu bekliyor" : "") }));
      const det = el("details", { class: "sub-fold" }, el("summary", { text: "Tek tek tahminleri göster" }), el("div", { class: "scroll" }, table([
        { label: "Gün", get: (r) => dateOnly(r.gun) }, { label: "Varlık", get: (r) => r.ad },
        { label: "Tahmin", get: (r) => yes(r.tahmin) }, { label: "Gerçek", get: (r) => yes(r.gercek) },
        { label: "Sonuç", get: (r) => r.tahmin === r.gercek ? badge("Tuttu", "good") : badge("Tutmadı", "bad") }], d.satirlar)));
      out.append(det);
    }
    if (d.karsilastirma.length) out.append(el("details", { class: "sub-fold" }, el("summary", { text: "Bu seçimde tüm modelleri karşılaştır" }), table([
      { label: "Model", get: (r) => modelName(r.model_version) }, { label: "Doğru / Toplam", num: true, get: (r) => r.dogru + " / " + r.adet },
      { label: "Doğruluk", num: true, get: (r) => pct(r.dogru / r.adet) }], d.karsilastirma)));
  } catch (e) { if (my === ltSeq) { ltData = null; showError(out, e); } }
}
async function initLiveTest() {
  if (ltInit) { loadLiveTest(); return; }
  ltInit = true;
  await ensureAssets();
  const t = $("#lt-ticker"), m = $("#lt-model"), tg = $("#lt-target"), since = $("#lt-since");
  t.append(el("option", { value: "ALL", text: "Tüm varlıklar" }));
  assetList.forEach((a) => t.append(el("option", { value: a.ticker, text: a.ad })));
  const fill = () => { clear(m); ({ week: CF_WEEK, vol: CF_VOL }[tg.value] || CF_DAILY).forEach((v) => m.append(el("option", { value: v, text: modelName(v) })));
    m.value = { week: "lgbm_h5", vol: "lgbm_vol" }[tg.value] || (panelData ? panelData.ana_model : "logreg_v1"); };
  fill();
  since.value = store.get("lt-since");
  tg.addEventListener("change", () => { fill(); loadLiveTest(); });
  [t, m].forEach((x) => x.addEventListener("change", loadLiveTest));
  since.addEventListener("change", () => { store.set("lt-since", since.value); loadLiveTest(); });
  loadLiveTest();
}

// ---- CSV indirme (Türkçe Excel: ; ayırıcı, ondalık virgül, UTF-8 BOM)
const csvCell = (v) => {
  if (v == null) return "";
  if (typeof v === "number") return String(Math.round(v * 1e6) / 1e6).replace(".", ",");
  let s = String(v);
  if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;                  // Excel'in formül sanmasını engelle
  return /[;"\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
};
function downloadCsv(name, cols, rows) {
  if (!rows || !rows.length) { alert("İndirilecek veri yok."); return; }
  const text = "\ufeff" + [cols.map((c) => csvCell(c[0])).join(";"), ...rows.map((r) => cols.map((c) => csvCell(c[1](r))).join(";"))].join("\r\n");
  const a = el("a", { href: URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" })), download: "finpulse_" + name + "_" + new Date().toLocaleDateString("sv-SE") + ".csv" });
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
let quoteRows = [], anomRows = [];
const CSV = {
  quotes: () => downloadCsv("canli_piyasa", [["Varlık", (r) => r.ad], ["Fiyat", (r) => r.fiyat], ["Son 1 saat (oran)", (r) => r.saat_degisim],
    ["Son kapanışa göre (oran)", (r) => r.kapanis_degisim], ["Son işlem", (r) => r.zaman], ["Durum", (r) => r.durum]], quoteRows),
  signals: () => downloadCsv("tahminler", [["Varlık", (r) => r.ad], ["Veri günü", (r) => dateOnly(r.veri_gunu)], ["Fiyat", (r) => r.fiyat], ["Beklenti", (r) => r.yon],
    ["Yukarı olasılığı", (r) => r.yukari_olasilik], ["Sert hareket riski", (r) => r.buyuk_hareket === "Evet" ? "Yüksek" : "Normal"], ["Güvenilirlik", (r) => r.guvenilirlik]], panelData ? panelData.sinyaller : []),
  test: () => downloadCsv("canli_test", [["Gün", (r) => dateOnly(r.gun)], ["Varlık", (r) => r.ad], ["Model", () => $("#lt-model").value], ["Hedef", () => $("#lt-target").value],
    ["Tahmin (1=evet)", (r) => r.tahmin], ["Gerçek (1=evet)", (r) => r.gercek], ["Tuttu", (r) => r.tahmin === r.gercek ? "evet" : "hayır"]], ltData ? ltData.satirlar : []),
  anomalies: () => downloadCsv("anomaliler", [["Gün", (r) => dateOnly(r.gun)], ["Varlık", (r) => r.ad], ["Tür", (r) => r.tur_tr], ["Şiddet", (r) => r.siddet], ["Açıklama", (r) => r.aciklama]], anomRows),
};
$$("button.csv").forEach((b) => b.addEventListener("click", () => CSV[b.dataset.csv]()));

// ---- pipeline eklentisi aç/kapat
function toggleLive(open) { $("#live-pop").hidden = !open; $("#live-toggle").setAttribute("aria-expanded", String(open)); }
$("#live-toggle").addEventListener("click", () => toggleLive($("#live-pop").hidden));
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") toggleLive(false); });

async function loadQuotes() {
  const box = $("#pn-quotes");
  try {
    const d = await api("/api/quotes");
    clear(box).append(table([
      { label: "Varlık", get: (r) => r.ad },
      { label: "Anlık fiyat", num: true, get: (r) => num(r.fiyat) },
      { label: "Son 1 saat", num: true, get: (r) => pct(r.saat_degisim, 2), cls: (r) => (r.saat_degisim > 0 ? "pos" : r.saat_degisim < 0 ? "neg" : "") },
      { label: "Son kapanışa göre", num: true, get: (r) => pct(r.kapanis_degisim, 2), cls: (r) => (r.kapanis_degisim > 0 ? "pos" : r.kapanis_degisim < 0 ? "neg" : "") },
      { label: "Son işlem", get: (r) => fmtTime(r.zaman) },
      { label: "Durum", get: (r) => badge(r.durum, r.durum === "Canlı" ? "good" : "muted") },
    ], d.satirlar));
    quoteRows = d.satirlar;
    $("#qt-time").textContent = "· güncellendi " + new Date().toLocaleTimeString("tr-TR") + (d.uyari ? " · " + d.uyari : "");
  } catch (e) { showError(box, e); }
}
function renderLog(rows) {
  const box = clear($("#pn-log"));
  if (!rows || !rows.length) { empty(box, "Henüz işlem kaydı yok."); return; }
  box.append(table([
    { label: "Başlangıç", get: (r) => fmtTime(r.baslangic) }, { label: "Bitiş", get: (r) => fmtTime(r.bitis) },
    { label: "Adım", get: (r) => r.adim }, { label: "Varlık", get: (r) => r.ticker || "–" },
    { label: "Durum", get: (r) => badge(r.durum === "success" ? "Bitti" : r.durum === "failed" ? "Hata" : "Çalışıyor", r.durum === "success" ? "good" : r.durum === "failed" ? "bad" : "warn") },
    { label: "Yazılan satır", num: true, get: (r) => r.satir ?? "–" }, { label: "Not", get: (r) => r.mesaj || "" },
  ], rows));
}
async function loadAnomalies() {
  const box = $("#pn-anom");
  try {
    const rows = await api("/api/anomalies");
    anomRows = rows;
    if (!rows.length) { empty(clear(box), "Kayıtlı anomali yok (ya da henüz taranmadı: python -m src.anomalies --days 730)."); return; }
    clear(box).append(table([
      { label: "Gün", get: (r) => dateOnly(r.gun) }, { label: "Varlık", get: (r) => r.ad },
      { label: "Tür", get: (r) => badge(r.tur_tr, r.tur === "return_shock" ? "bad" : r.tur === "volume_spike" ? "warn" : "muted") },
      { label: "Şiddet", num: true, get: (r) => num(r.siddet, 1) }, { label: "Açıklama", get: (r) => r.aciklama },
    ], rows));
  } catch (e) { showError(box, e); }
}
let liveTimer = null, quoteTimer = null, isCloud = false, liveTick = 0;
loaders.panel = () => {
  loadPanel(); refreshLive(); loadQuotes(); loadAnomalies();
  if (!quoteTimer) quoteTimer = setInterval(() => { if (!document.hidden && $("#tab-panel").classList.contains("active")) loadQuotes(); }, 30000);
  if (!liveTimer) liveTimer = setInterval(() => { if (++liveTick % (isCloud ? 20 : 1) === 0 && !document.hidden && $("#tab-panel").classList.contains("active")) refreshLive(); }, 3000);
};
$$("#md-seg button").forEach((b) => b.addEventListener("click", () => {
  $$("#md-seg button").forEach((x) => x.classList.toggle("active", x === b)); modelTarget = b.dataset.t; if (panelData) renderModels();
}));
$("#asset-close").addEventListener("click", () => $("#asset-dlg").close());

let assetList = [];
async function ensureAssets() { if (!assetList.length) assetList = await api("/api/assets"); }

// ---- Portföy Laboratuvarı
const TL = (x) => isNum(x) ? (x < 0 ? "−" : x > 0 ? "+" : "") + Math.abs(x).toLocaleString("tr-TR", { maximumFractionDigits: 0 }) + " ₺" : "–";
const money = (x) => isNum(x) ? x.toLocaleString("tr-TR", { maximumFractionDigits: 0 }) + " ₺" : "–";
let pfInit = false, pfData = null, pfHorizon = "1 gün", pfTimer = null, pfSeq = 0;
function pfSelection() {
  return $$(".pf-row").filter((r) => $("input[type=checkbox]", r).checked).map((r) => ({ ticker: r.dataset.ticker, tutar: Number($("input[type=number]", r).value) }));
}
function pfChanged() {
  clearTimeout(pfTimer);
  const sel = pfSelection(), total = sel.reduce((a, b) => a + (isNum(b.tutar) ? b.tutar : 0), 0);
  $("#pf-total").textContent = sel.length ? sel.length + " varlık · toplam " + money(total) : "";
  if (!sel.length) { pfData = null; $("#pf-results").hidden = true; clear($("#pf-cards")); clear($("#pf-text")); $("#pf-msg").textContent = "Soldan en az bir varlık seç."; return; }
  if (sel.some((x) => !(x.tutar > 0))) { $("#pf-msg").textContent = "Seçtiğin her varlık için 0'dan büyük bir tutar yaz."; return; }
  $("#pf-msg").textContent = "Hesaplanıyor…";
  pfTimer = setTimeout(() => pfRun(sel), 450);
}
async function pfRun(sel) {
  const seq = ++pfSeq;
  try {
    const d = await api("/api/portfolio", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ varliklar: sel }) });
    if (seq !== pfSeq) return;                        // daha yeni bir istek var
    pfData = d; $("#pf-msg").textContent = ""; $("#pf-results").hidden = false; pfRender();
  } catch (e) { if (seq === pfSeq) { pfData = null; $("#pf-results").hidden = true; $("#pf-msg").textContent = "Hata: " + e.message; } }
}
function pfRender() {
  if (!pfData) return;
  const h = pfData.ufuklar[pfHorizon], c = C();
  if (!h) { $("#pf-msg").textContent = "Bu süre için yeterli geçmiş yok."; return; }
  const cards = clear($("#pf-cards"));
  const card = (label, v, cls, sub) => { const n = stat(label, TL(v), sub); n.classList.add(cls); return n; };
  cards.append(card("Kötü senaryo", h.kotu_senaryo_tl, "sc-bad", "%" + num(h.kotu_senaryo * 100, 1)),
               card("Tipik", h.tipik_tl, h.tipik_tl >= 0 ? "sc-good" : "sc-bad", "%" + num(h.tipik * 100, 1)),
               card("İyi senaryo", h.iyi_senaryo_tl, "sc-good", "%" + num(h.iyi_senaryo * 100, 1)));
  const worst = TL(h.en_kotu_tl), best = TL(h.en_iyi_tl);
  clear($("#pf-text")).append(el("p", {}, "Geçmişte bu portföyü " + pfHorizon + " tutsaydın: artıda biten dönem oranı %" + Math.round((1 - h.zarar_orani) * 100) +
    ", ekside biten %" + Math.round(h.zarar_orani * 100) + ". En kötü dönemde " + worst + ", en iyi dönemde " + best +
    " olurdu. “Kötü/iyi senaryo” en kötü/en iyi %10'luk dilimin sınırıdır; bunun ötesine geçmek de mümkündür."),
    el("p", { class: "muted small", text: "Veri: " + pfData.veri_araligi[0] + " – " + pfData.veri_araligi[1] + " · " + h.ornek_sayisi + " örtüşen dönem" }));
  const d = h.dagilim;
  plot("pf-hist", [{ type: "histogram", x: d, nbinsx: 30, marker: { color: d.map(() => c.a) }, hovertemplate: "%{x:.0f} ₺: %{y} dönem<extra></extra>" }],
    { xaxis: { title: { text: "Kâr / zarar (₺)" }, zeroline: true }, yaxis: { title: { text: "dönem sayısı" } }, bargap: 0.03,
      shapes: [[h.kotu_senaryo_tl, c.d], [h.tipik_tl, c.e], [h.iyi_senaryo_tl, c.c]].map(([x, col]) => ({ type: "line", x0: x, x1: x, y0: 0, y1: 1, yref: "paper", line: { color: col, dash: "dot", width: 2 } })) });
  const g = pfData.gecmis_deger;
  plot("pf-line", [{ type: "scatter", mode: "lines", x: g.tarih, y: g.deger, line: { color: c.a, width: 2 }, hovertemplate: "%{x}: %{y:,.0f} ₺<extra></extra>" }],
    { yaxis: { title: { text: "portföy değeri (₺)" } },
      shapes: [{ type: "line", x0: g.tarih[0], x1: g.tarih[g.tarih.length - 1], y0: pfData.toplam_tutar, y1: pfData.toplam_tutar, line: { color: c.e, dash: "dot" } }] });
  const rows = Object.keys(pfData.varliklar).map((t) => ({ t, v: pfData.varliklar[t][pfHorizon] }));
  clear($("#pf-table")).append(table([
    { label: "Varlık", get: (r) => pfData.adlar[r.t] },
    { label: "Yatırım", num: true, get: (r) => money(pfData.tutarlar[r.t]) },
    { label: "Kötü", num: true, get: (r) => TL(r.v.kotu_tl), cls: () => "neg" },
    { label: "Tipik", num: true, get: (r) => TL(r.v.tipik_tl), cls: (r) => (r.v.tipik_tl >= 0 ? "pos" : "neg") },
    { label: "İyi", num: true, get: (r) => TL(r.v.iyi_tl), cls: () => "pos" },
    { label: "Artıda biten dönem", num: true, get: (r) => pct(r.v.yukselen_donem_orani, 0) },
  ], rows));
}
loaders.portfolio = async () => {
  if (pfInit) return;
  pfInit = true;
  try {
    await ensureAssets();
    const box = clear($("#pf-assets"));
    assetList.forEach((a) => {
      const cb = el("input", { type: "checkbox", "aria-label": a.ad + " seç" }), amt = el("input", { type: "number", min: "1", step: "100", value: "1000", "aria-label": a.ad + " tutar" });
      amt.disabled = true;
      cb.addEventListener("change", () => { amt.disabled = !cb.checked; pfChanged(); });
      amt.addEventListener("input", pfChanged);
      box.append(el("label", { class: "pf-row", "data-ticker": a.ticker }, cb, el("span", { text: a.ad }), amt));
    });
  } catch (e) { showError($("#pf-assets"), e); return; }
  $("#pf-reset").addEventListener("click", () => { $$(".pf-row").forEach((r) => { $("input[type=checkbox]", r).checked = false; $("input[type=number]", r).disabled = true; }); pfChanged(); });
  $("#pf-example").addEventListener("click", () => {
    const pick = { "GC=F": 5000, "USDTRY=X": 3000, "XU100.IS": 4000, "BTC-USD": 1000 };
    $$(".pf-row").forEach((r) => { const on = r.dataset.ticker in pick, cb = $("input[type=checkbox]", r), amt = $("input[type=number]", r);
      cb.checked = on; amt.disabled = !on; if (on) amt.value = pick[r.dataset.ticker]; });
    pfChanged();
  });
  $("#pf-seg").addEventListener("click", (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    pfHorizon = b.dataset.h; $$("#pf-seg button").forEach((x) => x.classList.toggle("active", x === b)); pfRender();
  });
};

// ---- Rehber (yeni başlayanlar için sözlük)
$("#guide-open").addEventListener("click", () => $("#guide").showModal());
$("#guide-close").addEventListener("click", () => $("#guide").close());
$("#guide").addEventListener("click", (ev) => { if (ev.target === ev.currentTarget) ev.currentTarget.close(); });

// ---- Sohbet
const history = [];
let chatInit = false;
const CHIPS = ["Bu hafta dolarda yükseliş bekleniyor mu?", "Altın için 1 aylık görünüm nasıl?", "Yarın en riskli varlık hangisi?", "Tesla hakkında ne biliyorsun?", "Will gold rise tomorrow?"];
function addMsg(kind, text, tools) {
  const m = el("div", { class: "msg " + kind }, kind === "bot" ? el("img", { class: "logo sm", src: "/static/logo.svg", alt: "" }) : null, text);
  if (tools && tools.length) m.append(el("span", { class: "tools", text: "Kullanılan veri: " + [...new Set(tools)].join(", ") }));
  $("#chat-log").append(m); $("#chat-log").scrollTop = $("#chat-log").scrollHeight;
  return m;
}
async function sendChat(text) {
  text = text.trim(); if (!text) return;
  $("#chat-input").value = ""; addMsg("user", text);
  const wait = addMsg("bot", "…"), btn = $("#chat-send"); btn.disabled = true;
  try {
    const d = await api("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, history: history.slice(-20) }) });
    wait.remove(); addMsg("bot", d.cevap, d.kullanilan_araclar);
    history.push({ role: "user", content: text }, { role: "assistant", content: d.cevap });
  } catch (e) { wait.remove(); addMsg("bot", "Hata: " + e.message); }
  btn.disabled = false; $("#chat-input").focus();
}
loaders.chat = async () => {
  if (chatInit) return;
  chatInit = true;
  const chips = clear($("#chat-chips"));
  CHIPS.forEach((q) => chips.append(el("button", { class: "chip", type: "button", text: q })));
  chips.addEventListener("click", (ev) => { if (ev.target.classList.contains("chip")) sendChat(ev.target.textContent); });
  try {
    const s = await api("/api/chat/status");
    $("#chat-status").textContent = s.aktif ? "Sohbet hazır (Türkçe ve İngilizce). Model: " + s.model
      : "Sohbet kapalı: .env dosyasına GROQ_API_KEY ekleyip sunucuyu yeniden başlat.";
    if (!s.aktif) { $("#chat-send").disabled = true; $("#chat-input").disabled = true; }
  } catch (e) { $("#chat-status").textContent = e.message; }
  addMsg("bot", "Merhaba! Takip ettiğimiz varlıklar için yarın, 1 hafta ve 1 ay görünümünü sorabilirsin. Tesla, Nvidia gibi başka varlıkları da sorabilirsin; haber başlıklarıyla birlikte anlık bakarım.");
};
$("#chat-form").addEventListener("submit", (ev) => { ev.preventDefault(); sendChat($("#chat-input").value); });

// ---- başlangıç
api("/api/health").then((h) => { const b = $("#conn"); b.textContent = h.readonly ? "bağlı (salt okunur)" : "bağlı"; b.className = "badge good"; })
  .catch((e) => { const b = $("#conn"); b.textContent = "veritabanı yok"; b.className = "badge bad"; b.title = e.message; });
openTab("panel");
})();
