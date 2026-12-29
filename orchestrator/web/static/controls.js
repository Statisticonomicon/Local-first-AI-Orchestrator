/* The management page's behaviour: small, dependency-free JavaScript on top of server-rendered HTML.
 * Drag switches, sliders with their number, settings that save as they change, confirmations by effect (a dialog; the
 * day's and month's spend for spend; the name typed for writes_env and destroy), commands run through the host runner
 * with a live job panel, the header job indicator on every screen, and the Status screen's lit buttons.
 * Lesson from a sibling project's page (14 September 2026): every click shows feedback at once. */
"use strict";
(function () {
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const CSRF = ($('meta[name="csrf"]') || {}).content || "";
  const ACTIVE = new Set(["queued", "running", "stopping"]);

  function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "text") el.textContent = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat()) if (c !== null && c !== undefined) el.append(c); // never append null: it renders "null"
    return el;
  }

  async function api(method, url, body) {
    const opts = { method, headers: { Accept: "application/json", "X-CSRF": CSRF } };
    if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    const r = await fetch(url, opts);
    let data = {};
    try { data = await r.json(); } catch (e) { data = { error: `the page answered ${r.status} without details` }; }
    if (!r.ok || data.error) throw new Error(data.error || `request failed (${r.status})`);
    return data;
  }

  function toast(msg, err = false) {
    const t = h("div", { class: "toast" + (err ? " err" : ""), text: msg, role: "status" });
    document.body.append(t);
    setTimeout(() => t.remove(), err ? 9000 : 4000);
  }

  // ---- drag switch -------------------------------------------------------------------------------------------------
  function enhanceSwitch(label) {
    const input = $("input", label);
    const state = label.parentElement.querySelector(".state");
    const show = () => { if (state) state.textContent = input.checked ? "on" : "off"; };
    let startX = null, dragged = false;
    label.addEventListener("pointerdown", (e) => { if (input.disabled) return; startX = e.clientX; dragged = false; label.setPointerCapture(e.pointerId); });
    label.addEventListener("pointermove", (e) => {
      if (startX === null) return;
      const dx = e.clientX - startX;
      if (Math.abs(dx) > 10) {
        dragged = true;
        const want = dx > 0;
        if (input.checked !== want) { input.checked = want; show(); input.dispatchEvent(new Event("change", { bubbles: true })); }
      }
    });
    label.addEventListener("pointerup", () => { startX = null; });
    label.addEventListener("click", (e) => { if (dragged) { e.preventDefault(); dragged = false; } });
    input.addEventListener("change", show);
    show();
  }

  // ---- slider with its number --------------------------------------------------------------------------------------
  function enhanceSlider(box) {
    const range = $('input[type="range"]', box), num = $('input[type="number"]', box);
    range.addEventListener("input", () => { num.value = range.value; });
    num.addEventListener("input", () => { if (num.value !== "") range.value = num.value; });
  }

  // ---- settings: save as they change ---------------------------------------------------------------------------------
  function enhanceSetting(form) {
    const key = form.dataset.key, kind = form.dataset.kind, status = $(".saved", form.closest(".field"));
    const reset = $("button.reset", form.closest(".field"));
    const changedBadge = $(".changed", form.closest(".field"));
    const say = (msg, err) => { if (status) { status.textContent = msg; status.className = "saved" + (err ? " err" : ""); } };
    function current() {
      // the form's first input is the hidden CSRF field: name the control's own input (found in the browser, 14 September 2026)
      if (kind === "switch") return $('input[type="checkbox"]', form).checked ? "true" : "false";
      if (kind === "radio") return ($("input:checked", form) || {}).value;
      if (kind === "slider") return $('input[type="number"]', form).value;
      return $("[name=value]", form).value;
    }
    // Saves run one after another, and a value already saved is not sent again. Found in the browser: clicking Reset
    // blurs a number box, whose change event re-saved the old value just after the reset had removed it.
    let lastSaved = current(), queue = Promise.resolve();
    function save() {
      queue = queue.then(async () => {
        const value = current();
        if (value === lastSaved) return;
        say("saving…");
        try {
          const r = await fetch(form.action, { method: "POST", headers: { Accept: "application/json", "X-CSRF": CSRF }, body: new URLSearchParams({ value: value ?? "" }) });
          const d = await r.json();
          if (!r.ok || !d.ok) throw new Error(d.error || "not saved");
          lastSaved = value;
          say(`saved ✓ ${d.message.includes("after") ? "(takes effect after a restart)" : ""}`);
          if (changedBadge) changedBadge.hidden = !d.changed;
          if (reset) reset.hidden = !d.changed;
        } catch (e) { say(e.message, true); }
      });
      return queue;
    }
    form.addEventListener("submit", (e) => { e.preventDefault(); save(); });
    if (kind === "text") $("[name=value]", form).addEventListener("change", save);
    else form.addEventListener("change", save);
    if (reset) reset.addEventListener("click", async () => {
      await save();  // a change still being saved lands first, so the reset is the last word
      say("resetting…");
      try {
        const r = await fetch(reset.dataset.url, { method: "POST", headers: { Accept: "application/json", "X-CSRF": CSRF } });
        const d = await r.json();
        if (!r.ok || !d.ok) throw new Error(d.error || "not reset");
        location.hash = key; location.reload();
      } catch (e) { say(e.message, true); }
    });
  }

  // ---- confirmation by effect -------------------------------------------------------------------------------------
  async function confirmRun({ title, legend, confirmation, typed, ask }) {
    if (confirmation === "none" && !ask) return { ok: true };
    let spendLine = null;
    if (confirmation === "spend") {
      try {
        const s = await api("GET", "/api/spend");
        spendLine = `Spent today ${s.today.toFixed(2)} of ${s.day_cap.toFixed(2)} ${s.currency}; this month ${s.month.toFixed(2)} of ${s.month_cap.toFixed(2)} ${s.currency}` +
          (s.simulated ? " (simulated list prices)." : ".") + " The caps still apply to this run.";
      } catch (e) { spendLine = `Spend figures unavailable (${e.message}). The caps still apply.`; }
    }
    return new Promise((resolve) => {
      const typedBox = typed ? h("input", { type: "text", autocomplete: "off", "aria-label": `type ${typed}` }) : null;
      const askBox = ask ? h("input", { type: "text", autocomplete: "off", "aria-label": ask.label }) : null;
      const go = h("button", { class: "btn primary", type: "submit", value: "run", text: confirmation === "spend" ? "Run (may spend)" : "Run" });
      const dlg = h("dialog", { class: "confirm" },
        h("form", { method: "dialog" },
          h("h3", { text: title }),
          legend ? h("p", { class: "legend", text: legend }) : null,
          spendLine ? h("p", { text: spendLine }) : null,
          askBox ? h("label", {}, h("span", { text: ask.label }), askBox) : null,
          typedBox ? h("label", {}, h("span", { text: `Type ${typed} to confirm:` }), typedBox) : null,
          h("div", { class: "row" }, h("button", { class: "btn", value: "cancel", type: "button", onclick: () => dlg.close("cancel"), text: "Cancel" }), go)));
      const check = () => { go.disabled = (typedBox && typedBox.value.trim() !== typed) || (askBox && !askBox.value.trim()); };
      if (typedBox) typedBox.addEventListener("input", check);
      if (askBox) askBox.addEventListener("input", check);
      check();
      dlg.addEventListener("close", () => {
        const ok = dlg.returnValue === "run" && !go.disabled;
        resolve({ ok, confirm: typedBox ? typedBox.value.trim() : null, answer: askBox ? askBox.value.trim() : null });
        dlg.remove();
      });
      go.addEventListener("click", () => { if (!go.disabled) dlg.close("run"); });
      document.body.append(dlg);
      dlg.showModal();
      (askBox || typedBox || go).focus();
    });
  }

  // ---- jobs: run, panel, header -----------------------------------------------------------------------------------
  async function run(commandId, values, opts = {}) {
    const res = await confirmRun({ title: opts.title || `Run ${commandId}?`, legend: opts.legend, confirmation: opts.confirmation || "none", typed: opts.typed, ask: opts.ask });
    if (!res.ok) return null;
    if (opts.ask) values = { ...values, [opts.ask.arg]: res.answer };
    try {
      const d = await api("POST", `/api/run/${encodeURIComponent(commandId)}`, { values, confirm: res.confirm });
      trackInHeader(d.job);
      return d.job;
    } catch (e) { toast(e.message, true); return null; }
  }

  function jobPanel(job, host, { onEnd } = {}) {
    const dot = h("span", { class: `lampdot ${job.state}` });
    const state = h("span", { text: job.state });
    const note = h("span", { class: "legend" });
    const stop = h("button", { class: "btn", type: "button", text: "Stop", hidden: !ACTIVE.has(job.state) });
    const log = h("pre", { class: "log", text: "" });
    const panel = h("div", { class: "jobpanel", "data-job": job.id },
      h("div", { class: "row" }, dot, h("code", { text: job.label }), state, h("a", { href: `/actions/${job.id}`, text: "open" }), stop), note, log);
    host.prepend(panel);
    let offset = 0, ended = false;
    stop.addEventListener("click", async () => {
      const ok = await confirmRun({ title: `Stop ${job.label}?`, legend: "Its processes are ended, on the host and in the container.", confirmation: "confirm" });
      if (!ok.ok) return;
      try { await api("POST", `/api/actions/${job.id}/stop`); note.textContent = "stopping…"; } catch (e) { toast(e.message, true); }
    });
    async function poll() {
      try {
        const l = await api("GET", `/api/actions/${job.id}/log?offset=${offset}`), j = l.job;
        if (l.text) { log.textContent += l.text; offset = l.next; log.scrollTop = log.scrollHeight; }
        dot.className = `lampdot ${j.state}`;
        state.textContent = j.state + (j.exit_code !== null && j.exit_code !== undefined ? ` (exit ${j.exit_code})` : "");
        stop.hidden = !ACTIVE.has(j.state);
        note.textContent = j.rejected ? `refused: ${j.rejected}` :
          j.runner_missing ? "waiting: the host runner has not picked this up. On the host run ./install.sh --timers (it installs lfo-host-runner.path), or check: systemctl --user status lfo-host-runner.path" : "";
        if (!ACTIVE.has(j.state)) {  // finished, refused, stopped or lost: tell the caller once and stop asking
          if (!ended) { ended = true; if (onEnd) onEnd(j); }
          return;
        }
      } catch (e) { note.textContent = e.message; }
      setTimeout(poll, 1000);
    }
    poll();
    return panel;
  }

  let headerTimer = null;
  function drawHeader(job) {
    const el = $("#top-job");
    if (!el || !job) return;
    el.hidden = false;
    el.href = `/actions/${job.id}`;
    el.replaceChildren(h("span", { class: `lampdot ${job.state}` }), h("span", { class: "txt", text: `${job.label} — ${job.runner_missing ? "waiting for the host runner" : job.state}` }));
    el.title = "the last action started from this page; click for its output";
  }
  async function pollHeader() {
    clearTimeout(headerTimer);
    let active = false;
    try {
      const d = await api("GET", "/api/actions?limit=1");
      if (d.latest) { drawHeader(d.latest); active = ACTIVE.has(d.latest.state); }
    } catch (e) { /* signed out or the page restarting: try again later */ }
    headerTimer = setTimeout(pollHeader, active ? 2000 : 20000);
  }
  function trackInHeader(job) { drawHeader(job); clearTimeout(headerTimer); headerTimer = setTimeout(pollHeader, 800); }

  // ---- commands screen ----------------------------------------------------------------------------------------------
  function argValues(form) {
    const values = {};
    for (const box of $$("[data-arg]", form)) {
      const name = box.dataset.arg, kind = box.dataset.kind;
      if (kind === "switch") { if ($("input", box).checked) values[name] = true; }
      else if (kind === "radio") { const c = $("input:checked", box); if (c && c.value !== "") values[name] = c.value; }
      else if (kind === "chips") { const v = $$("input:checked", box).map((i) => i.value); if (v.length) values[name] = v; }
      else if (kind === "slider") { const v = $('input[type="number"]', box).value; if (v !== "") values[name] = v; }
      else { const v = $("input, select", box).value; if (v !== "") values[name] = v; }
    }
    return values;
  }
  function enhanceCommand(form) {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const d = form.dataset, values = argValues(form);
      const typed = d.typedArg ? values[d.typedArg] : d.typedWord;
      if (d.typedArg && !typed) { toast(`choose the ${d.typedArg} first`, true); return; }
      const shown = ["lfo", d.path].concat(Object.entries(values).map(([k, v]) => v === true ? `--${k.replace(/_/g, "-")}` : Array.isArray(v) ? v.join(" ") : String(v))).join(" ");
      const button = $("button[type=submit]", form);
      button.disabled = true;
      const job = await run(d.command, values, { title: `Run ${shown}?`, legend: `${d.help}. Takes effect: ${d.takesEffect}.`, confirmation: d.confirmation, typed });
      button.disabled = false;
      if (job) jobPanel(job, $(".jobs", form));
    });
  }

  // ---- status screen: lit buttons -----------------------------------------------------------------------------------
  function enhanceLamp(btn) {
    btn.addEventListener("click", async () => {
      const d = btn.dataset;
      const values = d.values ? JSON.parse(d.values) : {};
      const ask = d.askArg ? { arg: d.askArg, label: d.askLabel } : null;
      btn.classList.add("busy");
      const job = await run(d.command, values, { title: d.title, legend: d.legend, confirmation: d.confirmation, typed: d.typed || null, ask });
      if (!job) { btn.classList.remove("busy"); return; }
      const label = $(".label", btn);
      if (label && d.busyText) label.textContent = d.busyText;
      jobPanel(job, $("#status-jobs") || document.body, { onEnd: () => setTimeout(() => location.reload(), 1200) });
    });
  }
  async function watchState() {
    const el = $("#lamps-state");
    if (!el) return;
    let last = el.dataset.hash;
    setInterval(async () => {
      if ($("dialog[open]") || $$(".jobpanel .lampdot.running, .jobpanel .lampdot.queued").length) return; // never redraw under a person
      try {
        const d = await api("GET", "/api/state");
        const hash = JSON.stringify(d.lamps);
        if (last === undefined) { last = hash; return; }
        if (hash !== last) location.reload();
      } catch (e) { /* try again next time */ }
    }, 15000);
  }

  // ---- action page ------------------------------------------------------------------------------------------------
  function enhanceAction(box) {
    jobPanel(JSON.parse(box.dataset.job), box);
  }

  document.addEventListener("DOMContentLoaded", () => {
    $$(".switch").forEach(enhanceSwitch);
    $$(".slider").forEach(enhanceSlider);
    $$("form.setting").forEach(enhanceSetting);
    $$("form.cmd-form").forEach(enhanceCommand);
    $$("button.lit[data-command]").forEach(enhanceLamp);
    $$("[data-action-panel]").forEach(enhanceAction);
    if ($("#top-job")) pollHeader();
    watchState();
    const focus = $(".cmd.focus");
    if (focus) focus.scrollIntoView({ block: "center" });
  });
  window.LFO = { run, jobPanel, api, toast };
})();
