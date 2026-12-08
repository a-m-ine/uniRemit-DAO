"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const {request, message} = window.Tuni;
  const role = document.body.dataset.role;
  const pages = {
    overview: "Vue d’ensemble", transfer: role === "AUDITOR" ? "Audit des transferts" : "Transferts",
    signals: "Télémétrie & ML", ledger: "Registre blockchain", account: "Compte & accès",
  };
  const status = {
    PLANNING: ["Analyse en cours", "violet"], PROPOSED: ["À confirmer", "amber"],
    BLOCKED: ["Bloqué", "red"], AUTHORISED: ["Dépôt autorisé", "violet"],
    FUNDED: ["Sous séquestre", "green"], COMPLETED: ["Terminé", "green"],
    PENDING: ["À vérifier", "amber"], APPROVED: ["Paiement autorisé", "violet"],
    RELEASED: ["Payée", "green"], REJECTED: ["Refusée", "red"],
    CRITICAL: ["Critique", "red"], WATCH: ["À surveiller", "amber"],
  };
  const euro = new Intl.NumberFormat("fr-FR", {style: "currency", currency: "EUR"});
  const dinar = new Intl.NumberFormat("fr-TN", {maximumFractionDigits: 3, minimumFractionDigits: 3});
  const percent = new Intl.NumberFormat("fr-FR", {style: "percent", maximumFractionDigits: 2});
  const clock = new Intl.DateTimeFormat("fr-FR", {timeZone: "Africa/Tunis", hour: "2-digit", minute: "2-digit", hour12: false});
  const date = new Intl.DateTimeFormat("fr-FR", {timeZone: "Africa/Tunis", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false});
  let data = null;
  let selectedRegion = "Kasserine";
  let selectedPlan = sessionStorage.getItem("tuniremit-plan");
  let detailVersion = null;
  let routeCode = "fr-coop";
  let mapData = null;
  let page = "overview";
  let refreshTimer = null;
  let generation = 0;
  let intentKey = null;
  let selectedText = "";

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, mark => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[mark]);
  }
  const money = value => value == null ? "—" : euro.format(value / 100);
  const tnd = value => value == null ? "—" : `${dinar.format(value / 1000)} TND`;
  const spread = bps => bps == null ? "—" : percent.format(bps / 10_000);
  const time = value => value ? date.format(new Date(value)) : "—";
  const fragment = hash => hash ? `${hash.slice(0, 10)}…${hash.slice(-6)}` : "—";
  const ico = name => `<i class="ti ti-${name}" aria-hidden="true"></i>`;
  const empty = (label, description) => `<div class="empty"><span class="mini-icon">${ico("list-details")}</span><div><strong>${esc(label)}</strong><small>${esc(description)}</small></div></div>`;

  function chip(value) {
    const [label, color] = status[value] || [value, ""];
    return `<span class="chip ${color}">${esc(label)}</span>`;
  }

  function mobileMenu(open) {
    $("sidebar").classList.toggle("open", open);
    $("menu-button").setAttribute("aria-expanded", String(open));
  }

  function activate(next, push = true) {
    page = Object.hasOwn(pages, next) ? next : "overview";
    document.querySelectorAll("[data-panel]").forEach(panel => { panel.hidden = panel.id !== "page-" + page; });
    document.querySelectorAll("[data-page]").forEach(button => {
      const current = button.dataset.page === page;
      button.classList.toggle("active", current);
      if (current) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    });
    $("breadcrumb").textContent = pages[page];
    if (push) history.pushState(null, "", "#" + page);
    sessionStorage.setItem("tuniremit-page", page);
    mobileMenu(false);
    if (page === "account") refreshProfile();
    if (data) window.requestAnimationFrame(draw);
    if (push) window.scrollTo({top: 0});
  }

  function rowPlans(rows) {
    if (!rows.length) return empty("Aucun transfert pour cette vue", role === "INVESTOR"
      ? "Lancez une intention de transfert pour obtenir un devis." : "Les dossiers autorisés apparaîtront ici.");
    return `<table><thead><tr><th>Projet régional</th><th>Montant</th><th>Statut</th><th>Date</th><th><span class="sr-only">Action</span></th></tr></thead><tbody>
      ${rows.map(plan => `<tr><td><strong>${esc(plan.project?.name || plan.governorate || "Intention")}</strong><span class="subtext">${esc(plan.governorate || plan.id.slice(0, 8))}</span></td><td>${money(plan.amount_cents)}</td><td>${chip(plan.status)}</td><td>${time(plan.created_at)}</td><td><button class="btn subtle small" data-open-plan="${esc(plan.id)}">Ouvrir ${ico("arrow-right")}</button></td></tr>`).join("")}
      </tbody></table>`;
  }

  function showPlan(id, scroll = true) {
    selectedPlan = id;
    sessionStorage.setItem("tuniremit-plan", id);
    if (page !== "transfer") activate("transfer");
    renderPlans();
    if (scroll) $("plan-detail").scrollIntoView({block: "nearest", behavior: "smooth"});
  }

  function milestoneCard(plan, step) {
    const evidence = step.evidences[0];
    const released = evidence?.status === "RELEASED";
    const formerPaid = step.sequence === 1 || plan.receipts.some(r => r.kind === "RELEASE" && r.sequence === step.sequence - 1);
    let action = "";
    if (role === "INVESTOR" && formerPaid && (!evidence || evidence.status === "REJECTED")) {
      const inputId = `invoice-${step.sequence}`;
      const fixture = `FAC-${plan.project.code.toUpperCase()}-${String(step.sequence).padStart(2, "0")}`;
      action = `<form data-evidence="${step.sequence}"><label for="${inputId}">Référence du justificatif</label>
        <div class="button-line"><input id="${inputId}" name="invoice_reference" maxlength="40" pattern="[A-Za-z0-9][A-Za-z0-9._\\-]{2,39}" placeholder="FAC-…" required><button class="btn primary small" type="submit">Déposer</button></div>
        <button type="button" class="btn subtle small" data-fixture="${esc(fixture)}" data-target="${inputId}">Utiliser la référence de test</button></form>`;
    } else if (role === "AUDITOR" && (evidence?.status === "PENDING" || evidence?.status === "APPROVED")) {
      action = `<div class="button-line"><button class="btn primary small" data-review="${evidence.id}" data-approve="1">${evidence.status === "APPROVED" ? "Reprendre le paiement" : "Vérifier et libérer"}</button>
        ${evidence.status === "PENDING" ? `<button class="btn danger small" data-review="${evidence.id}" data-approve="0">Refuser</button>` : ""}</div>`;
    } else if (released) {
      const receipt = plan.receipts.find(r => r.kind === "RELEASE" && r.sequence === step.sequence);
      action = receipt ? `<button class="btn subtle small" data-verify="${receipt.id}">Vérifier le reçu ${ico("arrow-up-right")}</button>` : "";
    }
    return `<div class="milestone-card"><div class="milestone-head"><strong>${step.sequence}. ${esc(step.title)}</strong><strong>${tnd(step.amount_millimes)}</strong></div>
      ${evidence ? chip(evidence.status) + `<span class="subtext">${esc(evidence.invoice_reference)}</span>` :
        `<span class="chip">${formerPaid ? "En attente de justificatif" : "Verrouillé"}</span>`}
      ${evidence?.reason ? `<p class="msg warning">${esc(evidence.reason)}</p>` : ""}${action}</div>`;
  }

  function renderPlans() {
    const rows = data?.plans || [];
    const filter = $("plan-filter").value;
    $("recent-plans").innerHTML = rowPlans(rows.slice(0, 4));
    $("all-plans").innerHTML = rowPlans(filter ? rows.filter(plan => plan.status === filter) : rows);
    const plan = rows.find(item => item.id === selectedPlan);
    const detail = $("plan-detail");
    detail.hidden = !plan;
    if (!plan) { detailVersion = null; return; }
    const signature = JSON.stringify(plan);
    if (signature === detailVersion) return;
    detailVersion = signature;
    const quote = plan.quote || {};
    const summary = plan.status === "BLOCKED" ? `<p class="msg error">${esc(plan.block_reason)}</p>` :
      (quote.route ? `<dl class="kv-grid">
      <div><dt>Net au projet</dt><dd>${tnd(quote.net_millimes)}</dd></div>
      <div><dt>Frais effectifs</dt><dd>${money(quote.effective_fee_cents)}</dd></div>
      <div><dt>Route proposée</dt><dd>${esc(quote.route_name)}</dd></div>
      <div><dt>Spread coté</dt><dd>${spread(quote.spread_bps)}</dd></div></dl>` : "");
    const canFund = ["PROPOSED", "AUTHORISED"].includes(plan.status) && role === "INVESTOR";
    detail.innerHTML = `<div class="detail-header"><div><h2>${esc(plan.project?.name || "Intention")}</h2><p class="subtext">Dossier ${esc(plan.id.slice(0, 8))} · ${esc(plan.governorate || "Région à préciser")}</p></div>${chip(plan.status)}</div>
      <div class="detail-grid"><section><h3>Devis et jalons</h3><p class="muted">${esc(plan.original_intent)}</p>${summary}
      ${canFund ? `<p class="subtext">Devis valable jusqu’à ${time(quote.valid_until)}</p><button type="button" class="btn primary" data-fund="${esc(plan.id)}">${ico("lock")} ${plan.status === "AUTHORISED" ? "Reprendre le dépôt" : "Confirmer le dépôt de test"}</button>` : ""}
      ${plan.milestones.map(step => milestoneCard(plan, step)).join("")}
      <p id="plan-message" class="msg" role="status" hidden></p></section>
      <section><h3>Trace de l’agent</h3><ol class="trace">
      ${plan.trace.map(item => `<li class="${esc(item.level)}">${ico(item.level === "ok" ? "circle-check" : "alert-triangle")}<div><strong>${esc(item.step)}</strong><p>${esc(item.summary)}</p></div></li>`).join("")}</ol></section></div>`;
  }

  function renderRoutes() {
    document.querySelectorAll("[data-route-select]").forEach(select => {
      if (select.dataset.ready !== "1") {
        select.innerHTML = data.routes.map(route => `<option value="${esc(route.code)}">${esc(route.name)}</option>`).join("");
        select.dataset.ready = "1";
      }
      select.value = routeCode;
    });
  }

  function renderRegions() {
    const grouped = new Map();
    for (const project of data.projects) {
      if (!grouped.has(project.governorate)) grouped.set(project.governorate, []);
      grouped.get(project.governorate).push(project);
    }
    $("regions").innerHTML = [...grouped.entries()].map(([name, projects]) => `<button type="button" class="region-button ${name === selectedRegion ? "active" : ""}" data-region="${esc(name)}" aria-pressed="${name === selectedRegion}"><span>${esc(name)}</span><b>${projects.length}</b></button>`).join("");
    const selected = grouped.get(selectedRegion) || [];
    $("region-selected").textContent = selected.length ? `${selectedRegion} · ${selected.length} projet${selected.length > 1 ? "s" : ""}` : "Sélectionnez un gouvernorat";
    return grouped.size;
  }

  function renderMetrics() {
    const model = data.metrics;
    const cards = [
      ["Précision", percent.format(model.precision), "Prédictions positives correctes", "chart-dots-3", ""],
      ["Rappel", percent.format(model.recall), "Anomalies retrouvées", "activity", ""],
      ["Score F1", model.f1.toFixed(3).replace(".", ","), "Équilibre précision–rappel", "check", "violet"],
      ["Erreur 24 h", `${model.forecast_mae_bps.toFixed(2).replace(".", ",")} pb`, "MAE de prévision", "clock", "warm"],
    ];
    $("ml-stats").innerHTML = cards.map(([label, value, note, icon, theme]) =>
      `<div class="stat"><span class="stat-icon ${theme}">${ico(icon)}</span><span class="stat-label">${label}</span><strong>${value}</strong><span class="stat-note">${note}</span></div>`).join("");
    $("model-details").innerHTML = `<dl class="kv-grid">
      <div><dt>Modèle</dt><dd>${esc(model.model)}</dd></div><div><dt>Seuil du score</dt><dd>${model.threshold}</dd></div>
      <div><dt>Entraînement / calibration</dt><dd>${model.train_size} / ${model.calibration_size}</dd></div><div><dt>Test indépendant</dt><dd>${model.test_size} lectures</dd></div>
      <div><dt>Vrais positifs / faux positifs</dt><dd>${model.tp} / ${model.fp}</dd></div><div><dt>Faux négatifs / vrais négatifs</dt><dd>${model.fn} / ${model.tn}</dd></div>
      </dl><p class="muted">Le tirage fournisseur non vérifié déclenche aussi une règle critique indépendante du score.</p>`;
    $("forecast-label").textContent = `Prévision à 24 h · ${spread(data.latest?.forecast_bps)}`;
  }

  function renderAlerts() {
    $("alerts").innerHTML = data.alerts.length ? data.alerts.slice(0, 10).map(alert =>
      `<div class="item-row"><div><strong>${esc(alert.reading.route)} · ${spread(alert.reading.spread_bps)}</strong><small>${esc(alert.reasons.join(" · "))}</small><small>${time(alert.created_at)}${alert.acknowledged_at ? " · Acquittée" : ""}</small></div><div>${chip(alert.severity)}
      ${["ADMIN", "SERVICE"].includes(role) && !alert.acknowledged_at ? `<button class="btn subtle small" data-ack="${alert.id}">Acquitter</button>` : ""}</div></div>`).join("")
      : empty("Aucune alerte", "Les anomalies traitées apparaissent ici.");
  }

  function renderLedger() {
    $("ledger-list").innerHTML = data.receipts.length
      ? `<table><thead><tr><th>Opération</th><th>Transaction</th><th>Bloc</th><th>Montant</th><th><span class="sr-only">Vérifier</span></th></tr></thead><tbody>${data.receipts.map(receipt =>
        `<tr><td><strong>${receipt.kind === "FUND" ? "Dépôt" : "Jalon " + receipt.sequence}</strong><span class="subtext">${time(receipt.timestamp)}</span></td><td><code title="${esc(receipt.tx_hash)}">${esc(fragment(receipt.tx_hash))}</code></td><td>#${receipt.block_number}</td><td>${tnd(receipt.amount_millimes)}</td><td><button class="btn subtle small" data-verify="${receipt.id}">Vérifier ${ico("arrow-up-right")}</button></td></tr>`).join("")}</tbody></table>`
      : empty("Aucun reçu disponible", "Un reçu est ajouté après chaque dépôt ou libération vérifiée.");
    $("notification-panel").hidden = !data.notifications.length;
    $("notifications").innerHTML = data.notifications.map(item =>
      `<div class="item-row"><strong>${esc(item.message)}</strong><small>${time(item.at)}</small></div>`).join("");
  }

  function canvas(id) {
    const element = $(id);
    if (!element?.clientWidth) return null;
    const w = element.clientWidth, h = element.clientHeight, scale = Math.min(devicePixelRatio, 2);
    element.width = Math.round(w * scale); element.height = Math.round(h * scale);
    const ctx = element.getContext("2d");
    ctx.scale(scale, scale);
    return {ctx, w, h};
  }

  function plot(id) {
    const view = canvas(id);
    if (!view) return;
    const {ctx, w, h} = view;
    const readings = data.readings;
    if (!readings.length) {
      ctx.fillStyle = "#536960"; ctx.font = "12px Manrope, sans-serif"; ctx.textAlign = "center";
      ctx.fillText("Aucune lecture disponible", w / 2, h / 2);
      return;
    }
    const left = 41, right = w - 15, top = 12, bottom = h - 26;
    const maximum = Math.max(100, Math.ceil(Math.max(...readings.map(row => row.spread_bps)) / 50) * 50);
    const timestamps = readings.map(row => Date.parse(row.observed_at));
    const startTime = timestamps[0], endTime = timestamps.at(-1);
    const x = time => left + (right - left) * (time - startTime) / Math.max(1, endTime - startTime);
    const y = value => bottom - (bottom - top) * value / maximum;
    ctx.font = "10px Manrope, sans-serif"; ctx.textAlign = "right";
    for (let step = 0; step <= 4; step++) {
      const value = maximum * step / 4, lineY = y(value);
      ctx.strokeStyle = "#e6efe7"; ctx.beginPath(); ctx.moveTo(left, lineY); ctx.lineTo(right, lineY); ctx.stroke();
      ctx.fillStyle = "#536960"; ctx.fillText(spread(value), left - 6, lineY + 3);
    }
    ctx.textAlign = "center";
    const marks = w < 450 ? 3 : 5;
    for (let tick = 0; tick < marks; tick++) {
      const stamp = startTime + (endTime - startTime) * tick / (marks - 1);
      if (stamp !== startTime || tick === 0) ctx.fillText(clock.format(stamp), Math.min(Math.max(x(stamp), 24), w - 23), h - 7);
    }
    const line = () => {
      ctx.beginPath();
      readings.forEach((row, i) => (i ? ctx.lineTo(x(timestamps[i]), y(row.spread_bps)) : ctx.moveTo(x(timestamps[i]), y(row.spread_bps))));
    };
    const gradient = ctx.createLinearGradient(0, top, 0, bottom);
    gradient.addColorStop(0, "#5bc59466"); gradient.addColorStop(1, "#d7eddf44");
    line(); ctx.lineTo(x(endTime), bottom); ctx.lineTo(left, bottom); ctx.closePath(); ctx.fillStyle = gradient; ctx.fill();
    line(); ctx.strokeStyle = "#12795a"; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.stroke();
    readings.forEach((row, i) => {
      if (row.severity !== "OK" || i === readings.length - 1) {
        ctx.beginPath(); ctx.arc(x(timestamps[i]), y(row.spread_bps), 3.4, 0, 2 * Math.PI);
        ctx.fillStyle = row.severity === "CRITICAL" ? "#a3362a" : row.severity === "WATCH" ? "#b66933" : "#12795a";
        ctx.fill();
      }
    });
  }

  function map() {
    const view = canvas("region-map");
    if (!view || !mapData) return;
    const {ctx, w, h} = view;
    const projectionScale = Math.min((w - 27) / 3.95, (h - 17) / 7.45);
    const toX = lon => w / 2 + (lon - 9.82) * projectionScale;
    const toY = lat => h / 2 - (lat - 33.7) * projectionScale * 1.08;
    ctx.lineJoin = "round";
    const known = new Set(data.projects.map(project => project.governorate));
    for (const feature of mapData.features) {
      const name = feature.properties.name === "El Kef" ? "Le Kef" : feature.properties.name;
      const polygons = feature.geometry.type === "MultiPolygon" ? feature.geometry.coordinates : [feature.geometry.coordinates];
      ctx.beginPath();
      for (const polygon of polygons) {
        for (const ring of polygon) {
          ring.forEach(([lon, lat], i) => i ? ctx.lineTo(toX(lon), toY(lat)) : ctx.moveTo(toX(lon), toY(lat)));
          ctx.closePath();
        }
      }
      ctx.fillStyle = name === selectedRegion ? "#1b7558" : known.has(name) ? "#95d5b1" : "#e3ede5";
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1;
      ctx.fill("evenodd"); ctx.stroke();
    }
  }

  function draw() {
    if (!data) return;
    if (page === "overview") { plot("overview-chart"); map(); }
    if (page === "signals") plot("signals-chart");
  }

  function render() {
    renderRoutes();
    $("stat-spread").textContent = spread(data.latest?.spread_bps);
    $("stat-route").textContent = data.routes.find(r => r.code === routeCode)?.name || "Dernière lecture gRPC";
    $("stat-projects").textContent = data.project_count;
    $("stat-regions").textContent = `${renderRegions()} gouvernorats`;
    $("stat-critical").textContent = data.critical_count;
    $("stat-receipts").textContent = data.receipt_count;
    $("nav-review-count").hidden = data.review_count === 0;
    $("nav-review-count").textContent = data.review_count;
    renderPlans(); renderMetrics(); renderAlerts(); renderLedger(); draw();
  }

  async function refresh() {
    const query = ++generation;
    try {
      const snapshot = await request("/api/v1/dashboard/?route=" + encodeURIComponent(routeCode));
      if (query !== generation) return;
      data = snapshot;
      render();
      message("global-message", "");
      return true;
    } catch (error) {
      if (query === generation) message("global-message", error.message, "error");
      return false;
    }
  }

  async function refreshProfile() {
    try {
      const info = await request("/api/auth/profile/");
      $("identity-state").textContent = info.identity_verified ? "Identité de simulation vérifiée." : "Identité de simulation à vérifier.";
    } catch (error) { message("identity-message", error.message, "error"); }
  }

  async function post(button, url, payload) {
    if (button) button.disabled = true;
    try { return await request(url, payload); }
    finally { if (button) button.disabled = false; }
  }

  async function verify(id, modal) {
    const content = $("dialog-content");
    content.textContent = "Lecture du reçu sur Anvil…";
    modal.showModal();
    try {
      const receipt = await request(`/api/v1/receipts/${id}/verify/`);
      content.innerHTML = `<p class="msg ${receipt.verified_on_chain ? "" : "error"}">${receipt.verified_on_chain ? "Événement confirmé sur Anvil" : "Événement incohérent"}</p>
      <code class="hash">${esc(receipt.tx_hash)}</code><dl class="kv-grid"><div><dt>Bloc</dt><dd>#${receipt.block_number}</dd></div><div><dt>Montant de test</dt><dd>${tnd(receipt.amount_millimes)}</dd></div>
      <div><dt>Chaîne</dt><dd>${receipt.chain_id}</dd></div><div><dt>Engagement</dt><dd>${receipt.verified_private_opening == null ? "Dépôt" : receipt.verified_private_opening ? "Ouverture cohérente" : "Ouverture incohérente"}</dd></div></dl>
      ${receipt.commitment ? `<code class="hash">${esc(receipt.commitment)}</code>` : ""}`;
    } catch (error) { content.textContent = error.message; }
  }

  document.addEventListener("click", async event => {
    const button = event.target.closest("button");
    if (!button) return;
    const info = button.dataset;
    if (info.page || info.jump) { activate(info.page || info.jump); return; }
    if (info.fill) { $("intent-text").value = info.fill; $("intent-text").focus(); return; }
    if (info.region) { selectedRegion = info.region; renderRegions(); map(); return; }
    if (info.openPlan) { showPlan(info.openPlan); return; }
    if (info.fixture) { $(info.target).value = info.fixture; $(info.target).focus(); return; }
    if (info.verify) { verify(info.verify, $("receipt-dialog")); return; }
    if (button.id === "menu-button") { mobileMenu(!$("sidebar").classList.contains("open")); return; }
    if (info.fund || info.review) {
      try {
        const url = info.fund ? `/api/v1/remittances/${info.fund}/confirm/` : `/api/v1/evidence/${info.review}/review/`;
        const result = await post(button, url, info.review ? {approve: info.approve === "1"} : {});
        await refresh();
        message("plan-message", info.fund ? "Dépôt confirmé sur Anvil." :
          result.status === "REJECTED" ? result.reason : "Tranche libérée sur Anvil.",
          result.status === "REJECTED" ? "warning" : "");
      } catch (error) {
        await refresh();
        message("plan-message", error.message, "error");
      }
    }
    if (info.ack) {
      try { await post(button, `/api/v1/anomalies/${info.ack}/acknowledge/`, {}); await refresh(); }
      catch (error) { message("global-message", error.message, "error"); }
    }
    if (button.id === "sms-start") {
      try {
        const sms = await post(button, "/api/auth/sms/start/", {});
        $("sms-form").hidden = false;
        message("sms-message", `Code du laboratoire : ${sms.demo_sms} (5 minutes).`);
        $("sms-code").focus();
      } catch (error) { message("sms-message", error.message, "error"); }
    }
  });

  document.addEventListener("submit", async event => {
    const form = event.target;
    const button = event.submitter || form.querySelector("[type=submit]");
    if (form.id === "intent-form") {
      event.preventDefault();
      const draft = $("intent-text").value.trim();
      if (!intentKey || selectedText !== draft) { intentKey = crypto.randomUUID(); selectedText = draft; }
      message("intent-message", "L’agent compare les routes et consulte le catalogue…");
      try {
        const plan = await post(button, "/api/v1/darja-intent/", {text: draft, request_key: intentKey});
        intentKey = null;
        await refresh();
        showPlan(plan.id);
        message("intent-message", plan.status === "BLOCKED" ? "L’analyse a bloqué ce dossier." : "Devis généré.",
          plan.status === "BLOCKED" ? "warning" : "");
      } catch (error) { message("intent-message", error.message, "error"); }
    }
    if (form.dataset.evidence) {
      event.preventDefault();
      const reference = new FormData(form).get("invoice_reference");
      try {
        await post(button, `/api/v1/remittances/${selectedPlan}/evidence/`, {
          sequence: Number(form.dataset.evidence), invoice_reference: reference,
        });
        await refresh();
        message("plan-message", "Justificatif transmis à l’audit régional.");
      } catch (error) { message("plan-message", error.message, "error"); }
    }
    if (form.id === "simulation-form") {
      event.preventDefault();
      try {
        const result = await post(button, "/api/v1/simulator/", {scenario: $("scenario").value, route: $("sim-route").value});
        await refresh();
        message("simulation-message", `${result.accepted} lectures gRPC · ${result.anomalies} alertes détectées.`);
      } catch (error) { message("simulation-message", error.message, "error"); }
    }
    if (form.id === "sms-form") {
      event.preventDefault();
      try {
        await post(button, "/api/auth/sms/verify/", {code: $("sms-code").value});
        form.hidden = true; $("sms-code").value = "";
        message("sms-message", "Identité de simulation vérifiée.");
        refreshProfile();
      } catch (error) { message("sms-message", error.message, "error"); }
    }
  });

  document.querySelectorAll("[data-route-select]").forEach(select => select.addEventListener("change", () => {
    routeCode = select.value; refresh();
  }));
  $("plan-filter").addEventListener("change", renderPlans);
  window.addEventListener("popstate", () => activate(location.hash.slice(1), false));
  window.addEventListener("resize", draw);
  window.addEventListener("keydown", event => { if (event.key === "Escape") mobileMenu(false); });
  activate(location.hash.slice(1) || sessionStorage.getItem("tuniremit-page"), false);
  fetch(document.body.dataset.map).then(res => {
    if (!res.ok) throw new Error("Carte indisponible");
    return res.json();
  }).then(geometry => { mapData = geometry; if (data) map(); }).catch(error => {
    $("region-selected").textContent = error.message;
  });
  refresh();
  const events = new EventSource("/events/");
  function live(online) {
    $("live-status").classList.toggle("waiting", !online);
    $("live-label").textContent = online ? "Flux en direct" : "Reconnexion au flux";
  }
  events.addEventListener("online", () => live(true));
  events.addEventListener("telemetry", () => {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(refresh, 100);
  });
  events.onerror = () => live(false);
  setInterval(() => { if (!document.hidden) refresh(); }, 20_000);
})();
