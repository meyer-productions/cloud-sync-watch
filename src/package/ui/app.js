"use strict";

const $ = (sel) => document.querySelector(sel);
const STATES = {
  ok: ["ok", "In Ordnung"], error: ["bad", "Störung"], pending: ["wait", "Wartet auf Upload"],
  setup: ["wait", "Freigabe fehlt"], new: ["wait", "Noch nicht geprüft"], off: ["off", "Inaktiv"],
};
let data = null;

/* Element bauen; Text wird nie als HTML interpretiert */
function el(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c != null && c !== ""));
  return node;
}

function button(label, onclick, className = "") {
  return el("button", { type: "button", onclick, className }, label);
}

function synoToken() {
  try {
    const p = window.parent;
    const t = (p._S && p._S("SynoToken")) || p.SYNO?.SDS?.Session?.SynoToken || "";
    return decodeURIComponent(t);
  } catch {
    return "";
  }
}

async function api(action, body = {}) {
  let res;
  try {
    res = await fetch("api.cgi", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-SYNO-TOKEN": synoToken() },
      body: JSON.stringify({ action, data: body }),
    });
  } catch {
    throw new Error("Das NAS ist nicht erreichbar.");
  }
  const json = await res.json().catch(() => null);
  if (!json) throw new Error(`Unerwartete Antwort des NAS (HTTP ${res.status}).`);
  if (!json.ok) throw new Error(json.error);
  return json.data;
}

let noticeTimer;
function notice(text, bad = false) {
  const n = $("#notice");
  n.textContent = text;
  n.className = bad ? "bad" : "";
  n.hidden = false;
  clearTimeout(noticeTimer);
  if (!bad) noticeTimer = setTimeout(() => { n.hidden = true; }, 6000);
}

/* Aktion mit gesperrtem Knopf und Fehleranzeige */
async function busy(btn, fn, onError = (m) => notice(m, true)) {
  if (btn) btn.disabled = true;
  try {
    await fn();
  } catch (e) {
    onError(e.message);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function time(ts) {
  return ts ? new Date(ts * 1000).toLocaleString("de-CH", { dateStyle: "short", timeStyle: "short" }) : "noch nie";
}

function confirmDelete(text) {
  const d = $("#confirm-dialog");
  $("#confirm-text").textContent = text;
  d.showModal();
  return new Promise((resolve) => {
    let answer = false;
    $("#confirm-yes").onclick = () => { answer = true; d.close(); };
    $("#confirm-no").onclick = () => d.close();
    d.onclose = () => resolve(answer);
  });
}

/* --- Anzeige --- */

async function refresh() {
  data = await api("get");
  renderBanners();
  renderChecks();
  renderTenants();
}

function banner(text, bad, action) {
  return el("div", { className: "card banner" + (bad ? " bad" : "") }, el("span", {}, text), action);
}

function renderBanners() {
  const out = [];
  const connect = () => button("Mit Microsoft verbinden", startWizard, "primary");
  if (!data.service) out.push(banner("Der Dienst läuft nicht. Bitte das Paket im Paket-Zentrum starten.", true));
  if (data.mail_error) out.push(banner(data.mail_error, true));
  const open = data.checks.filter((c) => !c.granted && c.status !== "off");
  if (open.length) out.push(banner(`Freigabe fehlt: ${open.map((c) => c.name).join(", ")}`, false, connect()));
  const soon = data.tenants.filter((t) => t.expires * 1000 < Date.now() + 30 * 864e5);
  if (soon.length) {
    out.push(banner(`Zugang läuft ab: ${soon.map((t) => `${t.name} (${time(t.expires)})`).join(", ")}`, false,
      button("Jetzt erneuern", startWizard, "primary")));
  }
  $("#banners").replaceChildren(...out);
}

function renderChecks() {
  const cards = data.checks.map((c) => {
    const [cls, label] = STATES[c.status];
    const check = button("Jetzt prüfen", () => busy(check, async () => {
      await api("check", { id: c.id });
      await refresh();
    }));
    return el("div", { className: "card" },
      el("div", { className: "row" },
        el("strong", {}, c.name), el("span", { className: "state " + cls }, label),
        el("div", { className: "actions" }, c.status === "off" ? null : check,
          button("Bearbeiten", () => editCheck(c)),
          button("Löschen", async () => {
            if (!await confirmDelete(`Überwachung «${c.name}» löschen? Die Prüfdatei wird entfernt.`)) return;
            await busy(null, async () => { await api("delete_check", { id: c.id }); await refresh(); });
          }, "danger"))),
      c.message && c.status !== "off" ? el("div", { className: c.status === "error" ? "bad" : "" }, c.message) : null,
      el("div", { className: "meta" }, `${c.kind} · ${c.local}/${c.file}`),
      el("div", { className: "meta" }, `Letzter Upload: ${time(c.cloud_ts)} · Geprüft: ${time(c.checked)}`));
  });
  if (!cards.length) {
    cards.push(el("div", { className: "card empty" },
      el("p", {}, "Noch keine Überwachung erfasst."),
      el("p", { className: "muted" }, "Zuerst die Ordner hinzufügen, danach einmal mit Microsoft verbinden.")));
  }
  $("#checks").replaceChildren(...cards);
}

function renderTenants() {
  const cards = data.tenants.map((t) => el("div", { className: "card" },
    el("div", { className: "row" }, el("strong", {}, t.name),
      el("div", { className: "actions" }, button("Erneuern", startWizard),
        button("Löschen", async () => {
          if (!await confirmDelete(`Zugang «${t.name}» auf dem NAS löschen? Die App «NAS Cloud Sync Watch» ` +
            "in Entra ID bleibt bestehen und muss dort von Hand gelöscht werden.")) return;
          await busy(null, async () => { await api("delete_tenant", { id: t.id }); await refresh(); });
        }, "danger"))),
    el("div", {}, `Secret gültig bis ${time(t.expires)}`),
    el("div", { className: "meta" }, `Client-ID ${t.client_id}`),
    el("div", { className: "meta" }, `Leserecht auf: ${t.sites.join(", ") || "noch keine Site"}`)));
  if (!cards.length) cards.push(el("div", { className: "card empty muted" }, "Noch nicht verbunden."));
  $("#tenants").replaceChildren(...cards);
}

/* --- Überwachung bearbeiten --- */

const form = $("#check-form");
let editing = null;

function editCheck(c) {
  editing = c;
  form.reset();
  form.querySelector(".error").textContent = "";
  for (const key of ["name", "local", "url"]) form.elements[key].value = c ? c[key] : "";
  form.elements.hidden.checked = c ? c.hidden : true;
  form.elements.enabled.checked = c ? c.enabled : true;
  $("#check-dialog").showModal();
}

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const f = form.elements;
  busy(e.submitter, async () => {
    const { id } = await api("save_check", {
      id: editing?.id, name: f.name.value, local: f.local.value, url: f.url.value,
      hidden: f.hidden.checked, enabled: f.enabled.checked,
    });
    $("#check-dialog").close();
    if (f.enabled.checked) await api("check", { id });
    await refresh();
  }, (m) => {
    if ($("#check-dialog").open) form.querySelector(".error").textContent = m;
    else notice(m, true);
  });
});

let dirTimer;
form.elements.local.addEventListener("input", (e) => {
  clearTimeout(dirTimer);
  dirTimer = setTimeout(async () => {
    try {
      const { dirs } = await api("dirs", { prefix: e.target.value });
      $("#dirs").replaceChildren(...dirs.map((d) => el("option", { value: d })));
    } catch { /* nur Eingabehilfe */ }
  }, 200);
});

/* --- Assistent --- */

let wizardTimer = null;
let wizardShown = "";

function startWizard() {
  wizardShown = "";
  $("#wizard").replaceChildren(
    el("p", {}, "Du meldest dich einmal als Administrator bei Microsoft an. Das NAS erledigt danach:"),
    el("ul", {},
      el("li", {}, "App «NAS Cloud Sync Watch» anlegen oder erneuern"),
      el("li", {}, "Leserecht nur auf die überwachten Sites erteilen"),
      el("li", {}, "eine temporäre Setup-App anlegen und am Schluss wieder löschen")),
    el("p", { className: "muted" }, "Nötig ist ein globaler Administrator. Die Anmeldung läuft über " +
      "«Microsoft Graph Command Line Tools», deine Anmeldung wird nicht gespeichert."),
    el("p", { className: "error" }),
    el("div", { className: "actions" }, button("Abbrechen", closeWizard), button("Weiter", (e) =>
      busy(e.target, async () => {
        await api("wizard_start");
        pollWizard();
      }, (m) => { $("#wizard .error").textContent = m; }), "primary")));
  if (!$("#wizard-dialog").open) $("#wizard-dialog").showModal();
}

function closeWizard() {
  $("#wizard-dialog").close();
}

$("#wizard-dialog").addEventListener("close", async () => {
  clearTimeout(wizardTimer);
  wizardTimer = null;
  await api("wizard_cancel").catch(() => { /* läuft im Hintergrund fertig */ });
  await busy(null, refresh);
});

async function pollWizard() {
  clearTimeout(wizardTimer);
  try {
    const w = await api("wizard_status");
    if (!$("#wizard-dialog").open) return;
    const key = JSON.stringify(w);
    if (key !== wizardShown) renderWizard(w);   // Eingaben nicht unnötig überschreiben
    wizardShown = key;
    if (!["requested", "login", "working"].includes(w.state)) return;
  } catch { /* nächster Versuch */ }
  wizardTimer = setTimeout(pollWizard, 1500);
}

function external(href, label) {
  return el("a", { href, target: "_blank", rel: "noopener" }, label);
}

function renderWizard(w) {
  const parts = [];
  if (w.state === "requested") parts.push(el("p", {}, "Anmeldung wird vorbereitet …"));
  if (w.state === "login") {
    if (w.user_code) {
      parts.push(el("p", {}, "1. Diese Seite öffnen: ", external(w.verify_url, w.verify_url)),
        el("p", {}, "2. Diesen Code eingeben und als Administrator anmelden:"),
        el("code", { className: "code" }, w.user_code),
        el("p", { className: "muted" }, "Danach geht es hier automatisch weiter."));
    }
    if (w.message) parts.push(el("p", { className: "bad" }, w.message));
    const input = el("input", { placeholder: "http://localhost/?code=…", autocomplete: "off" });
    const error = el("p", { className: "error" });
    parts.push(el("details", { open: !w.user_code },
      el("summary", {}, "Code gesperrt? Anmeldung per Link"),
      el("ol", {},
        el("li", {}, external(w.login_url, "Bei Microsoft anmelden")),
        el("li", {}, "Danach erscheint eine Fehlerseite («localhost» nicht erreichbar). Das ist richtig so."),
        el("li", {}, "Die ganze Adresse dieser Seite kopieren und hier einfügen:")),
      input, error,
      el("div", { className: "actions" }, button("Übernehmen", (e) => busy(e.target,
        () => api("wizard_code", { address: input.value }), (m) => { error.textContent = m; })))));
  }
  if (w.steps?.length) {
    parts.push(el("ol", { className: "steps" },
      ...w.steps.map((s) => el("li", { className: s.startsWith("FEHLER") ? "bad" : "" }, s))));
  }
  if (w.state === "working") parts.push(el("p", { className: "muted" }, "Bitte warten, das kann einige Minuten dauern …"));
  if (w.state === "done") parts.push(el("p", { className: "ok" }, w.message));
  if (w.state === "failed") parts.push(el("p", { className: "bad" }, w.message));
  if (w.state === "cancelled") parts.push(el("p", {}, "Abgebrochen."));
  const actions = [button(w.state === "login" ? "Abbrechen" : "Schliessen", closeWizard)];
  if (w.state === "failed") actions.push(button("Nochmals", startWizard, "primary"));
  parts.push(el("div", { className: "actions" }, ...actions));
  $("#wizard").replaceChildren(...parts);
}

/* --- Einstellungen --- */

const settings = $("#settings");

function fillSettings() {
  const f = settings.elements;
  const s = data.settings;
  f.interval_h.value = s.interval_h;
  f.tolerance_h.value = s.tolerance_h;
  for (const key of ["host", "port", "security", "user", "sender", "to"]) f[key].value = s.mail[key];
  f.enabled.checked = s.mail.enabled;
  f.password.value = "";
  f.password.placeholder = s.mail.has_password ? "gespeichert" : "";
}

async function saveSettings() {
  const f = settings.elements;
  const mail = { enabled: f.enabled.checked };
  for (const key of ["host", "port", "security", "user", "password", "sender", "to"]) mail[key] = f[key].value;
  await api("save_settings", { interval_h: f.interval_h.value, tolerance_h: f.tolerance_h.value, mail });
  await refresh();
  fillSettings();
}

settings.addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => { await saveSettings(); notice("Gespeichert."); });
});
$("#test-mail").addEventListener("click", (e) => {
  if (!settings.reportValidity()) return;
  busy(e.target, async () => { await saveSettings(); notice((await api("test_mail")).message); });
});

/* --- Start --- */

function show(tab) {
  for (const b of document.querySelectorAll("nav button")) {
    b.setAttribute("aria-selected", String(b.dataset.tab === tab));
    $("#tab-" + b.dataset.tab).hidden = b.dataset.tab !== tab;
  }
  if (tab === "settings" && data) fillSettings();
}

for (const b of document.querySelectorAll("nav button")) b.addEventListener("click", () => show(b.dataset.tab));
for (const b of document.querySelectorAll("[data-wizard]")) b.addEventListener("click", startWizard);
$("#add").addEventListener("click", () => editCheck(null));
$("[data-close]").addEventListener("click", () => $("#check-dialog").close());
show("checks");
busy(null, refresh);
setInterval(() => { if (!document.hidden && !document.querySelector("dialog[open]")) refresh().catch(() => {}); }, 60000);
