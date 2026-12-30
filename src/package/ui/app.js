"use strict";

const $ = (sel) => document.querySelector(sel);
const STATES = {
  ok: ["ok", "In Ordnung"], error: ["bad", "Störung"], pending: ["wait", "Wartet auf Upload"],
  setup: ["wait", "Freigabe fehlt"], new: ["wait", "Noch nicht geprüft"], off: ["off", "Inaktiv"],
};
const TASK = "Cloud Sync Watch: E-Mail";        // Name der Aufgabe im DSM-Aufgabenplaner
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

/* DSM-eigene Schnittstelle, läuft mit der Anmeldung des Administrators */
async function dsm(name, version, method, params = {}, seconds = 20) {
  const body = new URLSearchParams({ api: name, version, method });
  for (const [key, value] of Object.entries(params)) body.set(key, JSON.stringify(value));
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), seconds * 1000);
  let json;
  try {
    const res = await fetch("/webapi/entry.cgi", {
      method: "POST", headers: { "X-SYNO-TOKEN": synoToken() }, body, signal: abort.signal,
    });
    json = await res.json();
  } catch {
    throw new Error(abort.signal.aborted ? `DSM antwortet nicht innert ${seconds} Sekunden (${name} ${method}).`
      : `Keine gültige Antwort von DSM (${name} ${method}).`);
  } finally {
    clearTimeout(timer);
  }
  if (json.success) return json.data || {};
  const code = json.error?.code;
  const error = new Error(code === 105 ? "Dein DSM-Konto hat dafür keine Berechtigung."
    : [106, 107, 119].includes(code) ? "Die DSM-Anmeldung ist abgelaufen. Bitte DSM neu laden."
      : `DSM meldet Fehler ${code} (${name} ${method}).`);
  error.code = code;
  throw error;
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
  if (data.mail_stale) {
    out.push(banner("DSM holt die E-Mail-Meldungen nicht ab. Bitte die Einstellungen nochmals speichern " +
      "und im Aufgabenplaner die Aufgabe «" + TASK + "» prüfen.", true));
  }
  if (data.mail_task_old && !data.mail_stale) {
    out.push(banner("Die Aufgabe für die E-Mails stammt aus einer älteren Version. Bitte die Einstellungen einmal " +
      "speichern, damit sie sicherer neu angelegt wird.", false));
  }
  if (data.setup_left) {
    out.push(banner("Eine temporäre Setup-App mit hohen Rechten ist noch in Entra ID. Der Assistent löscht sie beim " +
      "nächsten Lauf.", true, button("Assistent starten", startWizard, "primary")));
  }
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

/* --- Ordner auswählen --- */

/* load(path) liefert [{name, path}], path "" ist die oberste Ebene. minDepth: ab welcher Tiefe wählbar */
function pickFolder({ title, top, load, empty, minDepth }) {
  const d = $("#folder-dialog");
  const error = d.querySelector(".error");
  const stack = [{ name: top, path: "" }];
  let run = 0;
  async function open() {
    const mine = ++run;
    const here = stack[stack.length - 1];
    $("#folder-path").textContent = stack.map((s) => s.name).join(" › ");
    $("#folder-choose").disabled = stack.length <= minDepth;
    $("#folder-list").replaceChildren(el("p", { className: "muted" }, "Wird geladen …"));
    error.textContent = "";
    let items = [];
    let failed = false;
    try {
      items = await load(here.path);
    } catch (e) {
      if (mine === run) error.textContent = e.message;
      failed = true;
    }
    if (mine !== run) return;                   // inzwischen weitergeklickt
    const rows = items.map((i) => button("📁 " + i.name, () => { stack.push(i); open(); }));
    if (stack.length > 1) rows.unshift(button("↑ Eine Ebene höher", () => { stack.pop(); open(); }));
    if (!items.length && !failed) {
      rows.push(el("p", { className: "muted" }, stack.length > 1 ? "Keine Unterordner." : empty));
    }
    $("#folder-list").replaceChildren(...rows);
  }
  $("#folder-title").textContent = title;
  d.showModal();
  open();
  return new Promise((resolve) => {
    let answer = null;
    $("#folder-choose").onclick = () => { answer = stack[stack.length - 1].path; d.close(); };
    d.onclose = () => { run++; resolve(answer); };
  });
}

const byName = (a, b) => a.name.localeCompare(b.name, "de");

async function shares() {
  const { shares: list = [] } = await dsm("SYNO.FileStation.List", 2, "list_share", { additional: ["real_path"] });
  return list.map((s) => ({ name: s.name, path: s.path, real: s.additional?.real_path })).filter((s) => s.real);
}

function pickLocal() {
  const real = new Map();                       // File-Station-Pfad → echter Pfad
  return pickFolder({
    title: "Lokalen Ordner auswählen", top: "NAS", minDepth: 1, empty: "Keine freigegebenen Ordner gefunden.",
    load: async (path) => {
      let list;
      if (path) {
        const res = await dsm("SYNO.FileStation.List", 2, "list",
          { folder_path: path, filetype: "dir", additional: ["real_path"] });
        list = (res.files || []).filter((f) => f.isdir && f.additional?.real_path)
          .map((f) => ({ name: f.name, path: f.path, real: f.additional.real_path }));
      } else {
        list = await shares();
      }
      for (const i of list) real.set(i.path, i.real);
      return list.sort(byName);
    },
  }).then((path) => path && real.get(path));
}

function pickCloud() {
  return pickFolder({
    title: "Cloud-Ordner auswählen", top: "Freigegebene Sites", minDepth: 2,
    empty: "Noch keine Site freigegeben. Die erste Überwachung einer Site aus Cloud Sync übernehmen oder ihre " +
      "Adresse von Hand eintragen, dann mit Microsoft verbinden. Danach lassen sich die Ordner hier auswählen.",
    load: async (url) => (await api("cloud_dirs", { url })).dirs.map((i) => ({ name: i.name, path: i.url })),
  });
}

/* --- Aufträge aus Cloud Sync --- */

const encodePath = (path) => path.split("/").filter(Boolean).map(encodeURIComponent).join("/");
const under = (path, base) => path === base || path.startsWith(base + "/");

function sharePointHost(resource) {
  try {
    const host = new URL(resource).hostname;
    return /\.sharepoint\.[a-z.]+$/i.test(host) ? host : "";
  } catch {
    return "";
  }
}

/* person: E-Mail-Adresse oder Anzeigename. Zum Namen sucht der Assistent das richtige OneDrive. */
function oneDriveUrl(host, person, remote) {
  person = person.trim();
  if (!host || !person || person.includes("/")) return "";
  const site = person.includes("@") ? person.toLowerCase().replace(/[^a-z0-9]/g, "_") : encodeURIComponent(person);
  return [`https://${host.replace(/^([^.]+?)(-my)?\./, "$1-my.")}/personal/${site}/Documents`, encodePath(remote || "")]
    .filter(Boolean).join("/");
}

/* Cloud Sync kennt nur Anzeigenamen, die Adresse ist deshalb ein Vorschlag */
function suggestUrl(type, prop, host, remote) {
  if (!host) return "";
  let base;
  if (type === "spo") {
    const parts = (prop.bucket_name || "").split("/").filter(Boolean);
    if (parts.length < 2) return "";
    const library = parts.pop();
    base = `sites/${encodeURIComponent(parts.join("").replace(/\s+/g, ""))}/${encodeURIComponent(library)}`;
  } else {
    return oneDriveUrl(host, prop.user_name || "", remote);
  }
  return [`https://${host}`, base, encodePath(remote || "")].filter(Boolean).join("/");
}

async function cloudSyncJobs(progress = () => {}) {
  let res;
  try {
    res = await dsm("SYNO.CloudSync", 1, "list_conn", { is_tray: false, group_by: "group_by_user" });
  } catch (e) {
    if ([102, 103, 104].includes(e.code)) throw new Error("Cloud Sync ist nicht installiert oder läuft nicht.");
    throw e;
  }
  const all = res.conn || [];
  const conns = all.filter((c) => ["od_v1_business", "spo"].includes(c.type));
  const warnings = [];
  const label = (c) => c.task_display_name || c.user_name || `Verbindung ${c.id}`;
  const attempt = (promise, text, fallback) => promise.catch((e) => {
    warnings.push(`${text}: ${e.message}`);
    return fallback;
  });
  progress(`${conns.length} Verbindung(en) gefunden, Aufträge werden gelesen …`);
  const [list, ...sessions] = await Promise.all([
    attempt(shares(), "Freigegebene Ordner", []),
    ...conns.map((c) => attempt(dsm("SYNO.CloudSync", 1, "list_sess", { connection_id: c.id }), label(c), {})),
  ]);
  const roots = new Map(list.map((s) => [s.path, s.real]));
  // get_property kann hängen, wenn die Cloud nicht erreichbar ist. Es dient nur dem Adressvorschlag.
  progress("Cloud-Adressen werden ermittelt …");
  const props = await Promise.all(conns.map((c) => (c.type !== "spo" && (c.user_name || "").includes("@") ? {}
    : attempt(dsm("SYNO.CloudSync", 1, "get_property", { connection_id: c.id }, 10),
      `${label(c)}, kein Adressvorschlag`, {}))));
  const jobs = [];
  // Ohne Angabe der Verbindung: Tenant aus dem bestehenden Zugang oder einer anderen Verbindung
  const hosts = new Set([...(data?.tenants || []).map((t) => t.name), ...conns.map((c) => sharePointHost(c.resource))]
    .filter((h) => h.includes(".sharepoint.")).map((h) => h.toLowerCase().replace(/^([^.]+?)-my\./, "$1.")));
  const fallback = hosts.size === 1 ? [...hosts][0] : "";
  conns.forEach((c, n) => {
    const host = sharePointHost(c.resource) || fallback;
    const prop = { ...props[n], user_name: props[n].user_name || c.user_name };
    const sess = sessions[n].sess || [];
    for (const s of sess) {
      const [, share, ...rest] = (s.local_sync_path || "").split("/");
      // «home» hängt vom Benutzer ab und wäre hier der falsche Ordner
      const root = share === "home" ? null : roots.get("/" + share);
      const who = c.type === "spo" ? (prop.bucket_name || "").split("/").filter(Boolean)[0] || c.task_display_name
        : prop.user_name;
      jobs.push({
        name: `${c.type === "spo" ? "SharePoint" : "OneDrive"} ${who || ""}`.trim() +
          (sess.length > 1 && rest.length ? ` – ${rest[rest.length - 1]}` : ""),
        shown: s.local_sync_path, local: root ? [root, ...rest].filter(Boolean).join("/") : "",
        url: suggestUrl(c.type, prop, host, s.remote_sync_path),
        person: c.type === "spo" ? null : prop.user_name || "", host, remote: s.remote_sync_path, download: s.sync_direction === "ONLY_DOWNLOAD",
      });
    }
  });
  return { jobs, warnings, skipped: all.length - conns.length, all: !!res.is_admin_mode };
}

let importRows = [];
let importRun = 0;

async function openImport() {
  const d = $("#import-dialog");
  const error = d.querySelector(".error");
  const mine = ++importRun;
  const progress = (text) => {
    if (mine === importRun) $("#import-list").replaceChildren(el("p", { className: "muted" }, text));
  };
  importRows = [];
  error.textContent = "";
  $("#import-save").disabled = true;
  progress("Verbindungen von Cloud Sync werden gelesen …");
  d.showModal();
  try {
    const found = await cloudSyncJobs(progress);
    if (mine === importRun) showImport(found);  // sonst inzwischen neu geöffnet
  } catch (e) {
    if (mine !== importRun) return;
    $("#import-list").replaceChildren();
    error.textContent = e.message;
  }
}

function showImport(found) {
  const parts = [el("p", { className: "muted" }, "Die Cloud-Adresse ist ein Vorschlag aus den Angaben von Cloud Sync. " +
    "Bitte prüfen: Sie muss auf denselben Ordner zeigen, den Cloud Sync befüllt. Namen statt genauer Adressen " +
    "löst der Assistent beim Verbinden mit Microsoft auf.")];
  if (!found.all) {
    parts.push(el("p", { className: "muted" }, "Cloud Sync zeigt möglicherweise nur deine eigenen Verbindungen. " +
      "Für alle Benutzer dort in den Einstellungen die Administratoransicht einschalten."));
  }
  for (const w of found.warnings) parts.push(el("p", { className: "bad" }, w));
  if (found.skipped) {
    parts.push(el("p", { className: "muted" }, `Nicht unterstützt und ausgelassen: ${found.skipped} Verbindung(en) zu anderen Diensten.`));
  }
  for (const j of found.jobs) {
    const known = j.local && data?.checks.some((c) => c.local === j.local);
    const why = known ? "Bereits erfasst" : j.download ? "Lädt nur herunter, nicht überwachbar" : "";
    const pick = el("input", { type: "checkbox", checked: !why && !!j.local && !!j.url, disabled: !!why });
    const row = { pick, name: el("input", { value: j.name, maxLength: 80 }), local: el("input", { value: j.local }),
      url: el("input", { value: j.url, placeholder: "Adresse aus dem Browser einfügen" }), error: el("p", { className: "error" }) };
    let person = null;
    if (j.person !== null && j.host) {
      person = el("input", { value: j.person, placeholder: "anna@firma.ch" });
      let name = j.name;
      person.addEventListener("input", () => {
        row.url.value = oneDriveUrl(j.host, person.value, j.remote);
        pick.checked = !!row.url.value && !!row.local.value;
        if (row.name.value === name) row.name.value = name = `OneDrive ${person.value.trim()}`.trim().slice(0, 80);
      });
    }
    row.node = el("div", { className: "job" },
      el("label", { className: "check" }, pick, `${j.name} · ${j.shown}`),
      why ? el("div", { className: "meta" }, why) : null,
      ...(why ? [] : [el("label", {}, "Bezeichnung", row.name), el("label", {}, "Lokaler Ordner", row.local),
        person && el("label", {}, "OneDrive von (E-Mail-Adresse der Microsoft-Anmeldung)", person),
        el("label", {}, "Cloud-Adresse", row.url), row.error]));
    if (!why) importRows.push(row);
    parts.push(row.node);
  }
  if (!found.jobs.length) parts.push(el("p", {}, "Keine Aufträge zu OneDrive for Business oder SharePoint gefunden."));
  $("#import-list").replaceChildren(...parts);
  $("#import-save").disabled = !importRows.length;
}

$("#import").addEventListener("click", openImport);
$("#import-save").addEventListener("click", (e) => {
  const d = $("#import-dialog");
  const error = d.querySelector(".error");
  busy(e.target, async () => {
    const chosen = importRows.filter((r) => r.pick.checked);
    if (!chosen.length) throw new Error("Bitte mindestens einen Auftrag auswählen.");
    error.textContent = "";
    let failed = 0;
    const ids = [];
    for (const r of chosen) {
      r.error.textContent = "";
      try {
        ids.push((await api("save_check", {
          name: r.name.value, local: r.local.value, url: r.url.value, hidden: true, enabled: true,
        })).id);
        importRows = importRows.filter((x) => x !== r);     // nicht doppelt anlegen
        r.node.remove();
      } catch (err) {
        failed++;
        r.error.textContent = err.message;
      }
    }
    for (const id of ids) await api("check", { id }).catch(() => { /* Status zeigt die Übersicht */ });
    await refresh();
    if (failed) throw new Error(`${ids.length} übernommen, ${failed} mit Fehler.`);
    d.close();
    notice(`${ids.length} Überwachung(en) übernommen.`);
  }, (m) => { error.textContent = m; });
});

/* --- Überwachung bearbeiten --- */

const form = $("#check-form");
let editing = null;
const URL_HINT = "Auswählbar sind Sites mit Freigabe. Sonst den Ordner in OneDrive oder SharePoint im Browser öffnen " +
  "und die Adresse aus der Adresszeile kopieren, keinen Freigabelink.";

$("#pick-local").addEventListener("click", async () => {
  const path = await pickLocal();
  if (!path) return;
  form.elements.local.value = path;
  if (form.elements.url.value) return;
  try {                                         // Cloud-Adresse aus dem passenden Auftrag ableiten
    const job = (await cloudSyncJobs()).jobs.filter((j) => j.local && j.url && under(path, j.local))
      .sort((a, b) => b.local.length - a.local.length)[0];
    if (!job || form.elements.local.value !== path || form.elements.url.value) return;
    form.elements.url.value = [job.url, encodePath(path.slice(job.local.length))].filter(Boolean).join("/");
    $("#url-hint").textContent = "Vorschlag aus dem Cloud-Sync-Auftrag, bitte prüfen.";
  } catch { /* nur Eingabehilfe */ }
});
$("#pick-cloud").addEventListener("click", async () => {
  const url = await pickCloud();
  if (!url) return;
  form.elements.url.value = url;
  $("#url-hint").textContent = URL_HINT;
});

function editCheck(c) {
  editing = c;
  form.reset();
  form.querySelector(".error").textContent = "";
  for (const key of ["name", "local", "url"]) form.elements[key].value = c ? c[key] : "";
  $("#url-hint").textContent = URL_HINT;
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
const MAIL_KEYS = ["mode", "host", "port", "security", "user", "sender", "to"];
const TEXT_KEYS = ["alarm_subject", "alarm", "ok_subject", "ok"];
/* Läuft unter dem Konto des Administrators, darum steht der ganze Code hier und nicht in einer Datei des
   Pakets. Holt die Meldungen beim Dienst ab, Gegenstück ist hand_over() in csw.py. Ohne einfache Anführungszeichen. */
const TASK_CODE = String.raw`
import os, pwd, socket, struct, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(20)
try:
    s.connect("\0CloudSyncWatch")
    uid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
    if uid != pwd.getpwnam("CloudSyncWatch").pw_uid:
        sys.exit(0)
except (OSError, KeyError):
    sys.exit(0)
text = s.makefile("rb").read(1000000)
if not text:
    sys.exit(0)
sys.stdout.buffer.write(text + b"\n")
sys.stdout.buffer.flush()
s.sendall(b"ok")
sys.exit(1)
`;

/* DSM verschickt die Ausgabe einer Aufgabe per Mail, wenn sie mit Fehlercode endet */
async function mailTasks() {
  const { tasks = [] } = await dsm("SYNO.Core.TaskScheduler", 3, "list",
    { sort_by: "name", sort_direction: "ASC", offset: 0, limit: 1000 });
  return tasks.filter((t) => t.name === TASK && t.type === "script")
    .map((t) => ({ id: t.id, real_owner: t.real_owner }));
}

async function syncMailTask(mail) {
  const old = await mailTasks();
  let id = null;
  if (mail.mode === "dsm") {
    ({ id } = await dsm("SYNO.Core.TaskScheduler", 4, "create", {
      name: TASK, real_owner: data.user, owner: data.user, enable: true, type: "script",
      schedule: { date_type: 0, week_day: "0,1,2,3,4,5,6", repeat_date: 1001, monthly_week: [],
        hour: 0, minute: 0, repeat_hour: 0, repeat_min: 15, last_work_hour: 23 },
      extra: { notify_enable: true, notify_mail: mail.to, notify_if_error: true,
        script: `/usr/bin/python3 -I -c '${TASK_CODE}'` },
    }));
  }
  if (old.length) await dsm("SYNO.Core.TaskScheduler", 2, "delete", { tasks: old });
  if (id !== null) await api("mail_task_done");
  return id;
}

function showMode() {
  const mode = settings.elements.mode.value;
  for (const n of settings.querySelectorAll("[data-mode]")) n.hidden = !n.dataset.mode.split(" ").includes(mode);
  $("#to-label").textContent = mode === "dsm" ? "Empfänger (eine Adresse)" : "Empfänger (mehrere mit Komma)";
}
settings.elements.mode.addEventListener("change", showMode);
$("#default-texts").addEventListener("click", () => {
  for (const key of TEXT_KEYS) settings.elements[key].value = data.default_texts[key];
});

function fillSettings() {
  const f = settings.elements;
  const s = data.settings;
  f.interval_h.value = s.interval_h;
  f.tolerance_h.value = s.tolerance_h;
  for (const key of MAIL_KEYS) f[key].value = s.mail[key];
  for (const key of TEXT_KEYS) f[key].value = s.texts[key];
  showMode();
  f.password.value = "";
  f.password.placeholder = s.mail.has_password ? "gespeichert" : "";
}

async function saveSettings() {
  const f = settings.elements;
  const mail = {};
  const texts = {};
  for (const key of [...MAIL_KEYS, "password"]) mail[key] = f[key].value.trim();
  mail.password = f.password.value;
  for (const key of TEXT_KEYS) texts[key] = f[key].value;
  const before = data.settings.mail;
  await api("save_settings", { interval_h: f.interval_h.value, tolerance_h: f.tolerance_h.value, mail, texts });
  let task = null;
  let problem = "";
  try {
    task = await syncMailTask(mail);        // räumt auch übrig gebliebene Aufgaben weg
  } catch (e) {
    if (mail.mode === "dsm" || before.mode === "dsm") problem = e.message;
  }
  await refresh();
  fillSettings();
  if (problem) throw new Error("Gespeichert, aber die Aufgabe im DSM-Aufgabenplaner liess sich nicht einrichten: " + problem);
  return task;
}

async function testMail() {
  const task = await saveSettings();
  const { message } = await api("test_mail");
  if (data.settings.mail.mode !== "dsm") return message;
  try {
    await dsm("SYNO.Core.TaskScheduler", 2, "run", { tasks: [{ id: task, real_owner: data.user }] });
    return message + " Die E-Mail sollte in Kürze eintreffen.";
  } catch {
    return message + " Die E-Mail kommt innert 15 Minuten.";
  }
}

settings.addEventListener("submit", (e) => {
  e.preventDefault();
  busy(e.submitter, async () => { await saveSettings(); notice("Gespeichert."); });
});
$("#test-mail").addEventListener("click", (e) => {
  if (!settings.reportValidity()) return;
  busy(e.target, async () => { notice(await testMail()); });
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
for (const b of document.querySelectorAll("[data-close]")) b.addEventListener("click", () => b.closest("dialog").close());
show("checks");
busy(null, refresh);
setInterval(() => { if (!document.hidden && !document.querySelector("dialog[open]")) refresh().catch(() => {}); }, 60000);
