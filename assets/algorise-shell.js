/**
 * Algorise Shared Enterprise Navigation, Footer, Floating Aria Copilot & API Helpers.
 */
(function () {
  "use strict";

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtINR(val) {
    const n = Number(val || 0);
    return (n < 0 ? "-₹" : "₹") + Math.abs(n).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function resolveApiBase() {
    const loc = window.location;
    const forceCfg = Boolean(window.ALGORISE_CONFIG && window.ALGORISE_CONFIG.forceApiBase);
    if (!forceCfg && loc && (loc.hostname === "127.0.0.1" || loc.hostname === "localhost") && loc.protocol === "http:") {
      return `${loc.origin}/api/v1`;
    }
    const configured = (window.ALGORISE_CONFIG && window.ALGORISE_CONFIG.apiBase) ? String(window.ALGORISE_CONFIG.apiBase).trim() : "";
    let raw = configured.replace(/\/+$/, "");
    if (!raw && loc) {
      const host = String(loc.hostname || "").toLowerCase();
      if (host === "algorise-ai.com" || host === "www.algorise-ai.com" || host.endsWith(".github.io")) {
        raw = "https://algorise-ai-backend.onrender.com/api/v1";
      } else {
        raw = "/api/v1";
      }
    }
    if (!raw) raw = "/api/v1";
    return raw.endsWith("/api/v1") ? raw : `${raw}/api/v1`;
  }

  function formatApiError(data, status) {
    const detail = data && (data.detail !== undefined ? data.detail : data.message);
    if (Array.isArray(detail)) {
      return detail
        .map((item) => {
          if (!item || typeof item !== "object") return String(item || "");
          const locParts = Array.isArray(item.loc) ? item.loc.filter((p) => p !== "body") : [];
          const field = locParts.length ? `${locParts.join(".")}: ` : "";
          return `${field}${item.msg || JSON.stringify(item)}`;
        })
        .filter(Boolean)
        .join("; ") || `HTTP ${status}`;
    }
    if (detail && typeof detail === "object") {
      return detail.message || detail.error || JSON.stringify(detail);
    }
    return detail ? String(detail) : `HTTP ${status}`;
  }

  async function apiFetch(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), opts.timeoutMs || 35000) : null;
    if (ctrl && !opts.signal) opts.signal = ctrl.signal;
    try {
      const url = path.startsWith("http") ? path : `${resolveApiBase()}${path.startsWith("/") ? path : `/${path}`}`;
      const resp = await fetch(url, opts);
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const msg = formatApiError(data, resp.status);
        const err = new Error(msg);
        err.status = resp.status;
        err.payload = data;
        throw err;
      }
      return data;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  const NAV_ITEMS = [
    { href: "/", label: "Overview", match: ["/", "/index.html"] },
    { href: "/aria.html", label: "Aria AI", match: ["/aria.html", "/aria/"] },
    { href: "/marketer.html", label: "AI Marketer", match: ["/marketer.html", "/marketer/", "/dashboard.html"] },
    { href: "/algorise-accounting/", label: "BooksOS", match: ["/algorise-accounting/", "/algorise-accounting/index.html", "/algorise-accounting/ca-console.html"] },
    { href: "/hrms.html", label: "PeopleOS", match: ["/hrms.html", "/hrms/"] },
    { href: "/crm.html", label: "FieldCRM", match: ["/crm.html", "/crm/"] },
    { href: "/guardian.html", label: "Guardian", match: ["/guardian.html", "/guardian/", "/guardian_mobile.html"] },
  ];

  function renderHeader(targetId, opts) {
    const host = document.getElementById(targetId || "algoriseShellHeader");
    if (!host) return;
    const path = window.location.pathname || "/";
    const dark = Boolean(opts && opts.dark);
    const isCurrent = (item) => item.match.some((m) => path === m || (m !== "/" && path.startsWith(m)));

    const navLinks = NAV_ITEMS.map((item) => {
      const cur = isCurrent(item);
      const cls = dark
        ? (cur ? "bg-white text-slate-950" : "text-slate-300 hover:text-white hover:bg-white/10")
        : (cur ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900 hover:bg-slate-100");
      return `<li><a href="${item.href}" ${cur ? 'aria-current="page"' : ""} class="px-2.5 py-1.5 rounded-lg text-xs font-semibold transition-colors whitespace-nowrap ${cls}">${esc(item.label)}</a></li>`;
    }).join("");

    const mobileLinks = NAV_ITEMS.map((item) => {
      const cur = isCurrent(item);
      return `<li><a href="${item.href}" ${cur ? 'aria-current="page"' : ""} class="block px-3 py-2.5 rounded-lg text-sm font-semibold ${
        cur ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-100"
      }">${esc(item.label)}</a></li>`;
    }).join("");

    host.innerHTML = `
      <style>
        .algorise-hdr { position: sticky; top: 0; z-index: 45; ${
          dark
            ? "background: rgba(11,17,32,0.92); border-bottom: 1px solid rgba(148,163,184,0.16);"
            : "background: rgba(255,255,255,0.96); border-bottom: 1px solid #E2E8F0;"
        } backdrop-filter: blur(12px); }
        .algorise-mobile-menu[hidden] { display: none !important; }
      </style>
      <header class="algorise-hdr">
        <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-3">
          <div class="flex items-center gap-5 min-w-0">
            <a href="/" class="flex items-center gap-2.5 shrink-0" aria-label="Algorise AI Home">
              <span class="w-8 h-8 rounded-lg ${dark ? "bg-blue-600 text-white" : "bg-slate-900 text-white"} flex items-center justify-center font-mono text-xs font-bold tracking-tight">AG</span>
              <span class="font-bold ${dark ? "text-white" : "text-slate-900"} text-base tracking-tight">Algorise <span class="${dark ? "text-blue-400" : "text-blue-600"} font-semibold">AI</span></span>
            </a>
            <nav aria-label="Primary" class="hidden lg:block">
              <ul class="flex items-center gap-0.5 list-none m-0 p-0">${navLinks}</ul>
            </nav>
          </div>
          <div class="flex items-center gap-2 shrink-0">
            <a href="/aria.html" class="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold ${
              dark ? "text-emerald-300 bg-emerald-500/10 border border-emerald-500/30 hover:bg-emerald-500/20" : "text-emerald-700 bg-emerald-50 border border-emerald-200 hover:bg-emerald-100"
            } transition-colors">
              <span class="w-1.5 h-1.5 rounded-full bg-emerald-500"></span>
              <span>Aria Studio</span>
            </a>
            <a href="${path.startsWith("/hrms") ? "/algorise-payroll/index.html" : "/dashboard.html"}" class="inline-flex items-center px-3.5 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold shadow-sm transition-colors">Client Portal</a>
            <button type="button" id="algMobileNavBtn" aria-expanded="false" aria-controls="algMobileMenu" class="lg:hidden inline-flex items-center justify-center p-2 rounded-lg border ${
              dark ? "border-slate-700 text-slate-200 hover:bg-slate-800" : "border-slate-200 text-slate-700 hover:bg-slate-100"
            }" aria-label="Toggle navigation menu">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg>
            </button>
          </div>
        </div>
        <div id="algMobileMenu" hidden class="algorise-mobile-menu lg:hidden border-t border-slate-200 bg-white px-4 py-3">
          <ul class="space-y-1 list-none m-0 p-0">${mobileLinks}
            <li class="pt-2 border-t border-slate-100"><a href="/security.html" class="block px-3 py-2 rounded-lg text-sm font-medium text-slate-600 hover:bg-slate-100">Security &amp; Architecture</a></li>
            <li><a href="/api-docs.html" class="block px-3 py-2 rounded-lg text-sm font-medium text-slate-600 hover:bg-slate-100">Developer API Docs</a></li>
          </ul>
        </div>
      </header>`;

    const btn = document.getElementById("algMobileNavBtn");
    const menu = document.getElementById("algMobileMenu");
    if (btn && menu) {
      btn.addEventListener("click", () => {
        const isOpen = !menu.hidden;
        menu.hidden = isOpen;
        btn.setAttribute("aria-expanded", String(!isOpen));
      });
    }
  }

  function mountAriaCopilotWidget() {
    if (window.location.pathname.startsWith("/aria")) return;
    if (document.getElementById("ariaFloatingCopilot")) return;
    const wrap = document.createElement("div");
    wrap.id = "ariaFloatingCopilot";
    wrap.innerHTML = `
      <div style="position:fixed;bottom:20px;right:20px;z-index:55;font-family:Inter,system-ui,sans-serif;">
        <div id="ariaQuickDrawer" hidden style="width:min(360px,calc(100vw - 32px));margin-bottom:12px;background:#FFFFFF;border:1px solid #CBD5E1;border-radius:16px;box-shadow:0 20px 50px rgba(15,23,42,0.22);overflow:hidden;color:#0F172A;">
          <div style="background:#0F172A;color:#FFFFFF;padding:12px 16px;display:flex;align-items:center;justify-content:space-between;">
            <div>
              <div style="font-size:13px;font-weight:700;">Aria Executive AI Copilot</div>
              <div style="font-size:11px;color:#94A3B8;">Connected across HRMS, CRM, BooksOS &amp; Studio</div>
            </div>
            <button type="button" id="ariaWidgetCloseBtn" aria-label="Close Aria Copilot" style="background:transparent;border:1px solid rgba(255,255,255,0.2);color:#E2E8F0;border-radius:8px;padding:4px 8px;font-size:11px;cursor:pointer;">Close</button>
          </div>
          <div id="ariaWidgetMsgs" style="max-height:220px;overflow-y:auto;padding:12px;background:#F8FAFC;font-size:12px;display:flex;flex-direction:column;gap:8px;">
            <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:10px;padding:8px 10px;">
              Hello! Ask me for a <strong>morning business brief</strong>, add a task, or open my AI Influencer Studio.
            </div>
          </div>
          <form id="ariaWidgetForm" style="display:flex;gap:6px;padding:10px;border-top:1px solid #E2E8F0;background:#FFFFFF;">
            <input id="ariaWidgetInput" type="text" placeholder="Ask Aria (e.g. morning brief)..." style="flex:1;border:1px solid #CBD5E1;border-radius:8px;padding:7px 10px;font-size:12px;color:#0F172A;outline:none;" />
            <button type="submit" style="background:#2563EB;color:#FFFFFF;border:none;border-radius:8px;padding:7px 12px;font-size:12px;font-weight:600;cursor:pointer;">Send</button>
          </form>
          <div style="padding:8px 12px;background:#F1F5F9;border-top:1px solid #E2E8F0;text-align:right;font-size:11px;">
            <a href="/aria.html" style="color:#2563EB;font-weight:600;text-decoration:none;">Open Full Aria Studio &amp; Reel Creator &rarr;</a>
          </div>
        </div>
        <button type="button" id="ariaWidgetToggleBtn" aria-expanded="false" aria-controls="ariaQuickDrawer" style="display:inline-flex;align-items:center;gap:8px;padding:11px 16px;border-radius:9999px;background:#0F172A;color:#FFFFFF;border:1px solid #334155;box-shadow:0 12px 30px rgba(15,23,42,0.28);font-size:12.5px;font-weight:600;cursor:pointer;">
          <span style="width:8px;height:8px;border-radius:9999px;background:#10B981;"></span>
          <span>Ask Aria AI</span>
        </button>
      </div>`;
    document.body.appendChild(wrap);

    const drawer = document.getElementById("ariaQuickDrawer");
    const toggleBtn = document.getElementById("ariaWidgetToggleBtn");
    const closeBtn = document.getElementById("ariaWidgetCloseBtn");
    const form = document.getElementById("ariaWidgetForm");
    const input = document.getElementById("ariaWidgetInput");
    const msgs = document.getElementById("ariaWidgetMsgs");

    function setOpen(open) {
      drawer.hidden = !open;
      toggleBtn.setAttribute("aria-expanded", String(open));
      if (open) input.focus();
    }
    toggleBtn.addEventListener("click", () => setOpen(drawer.hidden));
    closeBtn.addEventListener("click", () => setOpen(false));

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const q = input.value.trim();
      if (!q) return;
      input.value = "";
      msgs.insertAdjacentHTML("beforeend", `<div style="align-self:flex-end;background:#2563EB;color:#FFFFFF;border-radius:10px;padding:7px 10px;max-width:85%;">${esc(q)}</div>`);
      try {
        const res = await apiFetch("/aria/assistant/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ workspace_id: "demo_aria_brand", message: q }),
        });
        msgs.insertAdjacentHTML("beforeend", `<div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:10px;padding:8px 10px;white-space:pre-line;">${esc(res.reply)}</div>`);
      } catch (err) {
        msgs.insertAdjacentHTML("beforeend", `<div style="background:#FEF2F2;border:1px solid #FECACA;border-radius:10px;padding:8px 10px;color:#991B1B;">${esc(err.message)}</div>`);
      }
      msgs.scrollTop = msgs.scrollHeight;
    });
  }

  function renderFooter(targetId) {
    const host = document.getElementById(targetId || "algoriseShellFooter");
    if (!host) return;
    host.innerHTML = `
      <footer class="border-t border-slate-200 bg-white text-slate-600 text-xs mt-16">
        <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-12 grid grid-cols-1 md:grid-cols-4 gap-8">
          <div class="space-y-2.5">
            <div class="flex items-center gap-2 font-bold text-slate-900 text-sm">
              <span class="w-6 h-6 rounded bg-slate-900 text-white inline-flex items-center justify-center font-mono text-[10px]">AG</span>
              <span>Algorise AI Solutions</span>
            </div>
            <p class="text-slate-500 leading-relaxed">Full-stack AI operations for commerce, finance, workforce biometrics, field execution, cybersecurity, and autonomous media creation.</p>
          </div>
          <div>
            <div class="font-semibold text-slate-900 mb-2.5 uppercase tracking-wider text-[11px]">Six Live Suites</div>
            <ul class="space-y-1.5 list-none m-0 p-0">
              <li><a href="/aria.html" class="hover:text-blue-600">Aria AI Assistant &amp; Influencer</a></li>
              <li><a href="/marketer.html" class="hover:text-blue-600">AI Marketer &amp; Meta LeadShield</a></li>
              <li><a href="/algorise-accounting/" class="hover:text-blue-600">Algorise BooksOS GST</a></li>
              <li><a href="/hrms.html" class="hover:text-blue-600">PeopleOS HRMS, CCTV &amp; Stock</a></li>
              <li><a href="/crm.html" class="hover:text-blue-600">FieldCRM Live GPS</a></li>
              <li><a href="/guardian.html" class="hover:text-blue-600">Guardian Angel Security</a></li>
            </ul>
          </div>
          <div>
            <div class="font-semibold text-slate-900 mb-2.5 uppercase tracking-wider text-[11px]">Consoles &amp; Portals</div>
            <ul class="space-y-1.5 list-none m-0 p-0">
              <li><a href="/dashboard.html" class="hover:text-blue-600">B2B Meta Commerce Portal</a></li>
              <li><a href="/algorise-accounting/ca-console.html" class="hover:text-blue-600">CA Practice Super-Console</a></li>
              <li><a href="/algorise-accounting/billing-admin.html" class="hover:text-blue-600">Commercial Billing Desk</a></li>
              <li><a href="/guardian_mobile.html" class="hover:text-blue-600">Guardian Mobile PWA</a></li>
            </ul>
          </div>
          <div>
            <div class="font-semibold text-slate-900 mb-2.5 uppercase tracking-wider text-[11px]">Platform &amp; Trust</div>
            <ul class="space-y-1.5 list-none m-0 p-0">
              <li><a href="/api-docs.html" class="hover:text-blue-600">REST API &amp; Webhooks</a></li>
              <li><a href="/security.html" class="hover:text-blue-600">Security Architecture</a></li>
              <li><a href="/compare/tally-alternative.html" class="hover:text-blue-600">BooksOS vs Tally</a></li>
              <li><a href="mailto:support@algorise-ai.com" class="hover:text-blue-600">support@algorise-ai.com</a></li>
            </ul>
          </div>
        </div>
        <div class="border-t border-slate-100 py-4 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto flex flex-col sm:flex-row justify-between items-center gap-2 text-slate-500">
          <span>© 2026 Algorise AI Solutions · Surat, India</span>
          <span>Live production FastAPI + PostgreSQL + Persistent Storage</span>
        </div>
      </footer>`;
    mountAriaCopilotWidget();
  }

  window.AlgoriseShell = {
    esc,
    fmtINR,
    resolveApiBase,
    apiFetch,
    renderHeader,
    renderFooter,
  };
})();
