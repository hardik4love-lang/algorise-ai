/**
 * Algorise Shared Enterprise Navigation, Footer & API Helpers.
 * Provides consistent light-mode slate executive chrome across all suites.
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
    if (loc && (loc.hostname === "127.0.0.1" || loc.hostname === "localhost") && loc.protocol === "http:") {
      return `${loc.origin}/api/v1`;
    }
    const raw = ((window.ALGORISE_CONFIG && window.ALGORISE_CONFIG.apiBase) || "/api/v1").replace(/\/+$/, "");
    return raw.endsWith("/api/v1") ? raw : `${raw}/api/v1`;
  }

  async function apiFetch(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), opts.timeoutMs || 15000) : null;
    if (ctrl && !opts.signal) opts.signal = ctrl.signal;
    try {
      const url = path.startsWith("http") ? path : `${resolveApiBase()}${path.startsWith("/") ? path : `/${path}`}`;
      const resp = await fetch(url, opts);
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const msg = data.detail || data.message || `HTTP ${resp.status}`;
        const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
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
    { href: "/marketer.html", label: "AI Marketer", match: ["/marketer.html", "/marketer/", "/dashboard.html", "/shruhi.html"] },
    { href: "/guardian.html", label: "Guardian Angel", match: ["/guardian.html", "/guardian/", "/guardian_mobile.html"] },
    { href: "/algorise-accounting/", label: "BooksOS GST", match: ["/algorise-accounting/", "/algorise-accounting/index.html", "/algorise-accounting/ca-console.html"] },
    { href: "/hrms.html", label: "PeopleOS HRMS", match: ["/hrms.html", "/hrms/"] },
    { href: "/crm.html", label: "FieldCRM GPS", match: ["/crm.html", "/crm/"] },
  ];

  function renderHeader(targetId) {
    const host = document.getElementById(targetId || "algoriseShellHeader");
    if (!host) return;
    const path = window.location.pathname || "/";
    const isCurrent = (item) => item.match.some((m) => path === m || (m !== "/" && path.startsWith(m)));

    const navLinks = NAV_ITEMS.map((item) => {
      const cur = isCurrent(item);
      return `<li><a href="${item.href}" ${cur ? 'aria-current="page"' : ""} class="px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors whitespace-nowrap ${
        cur ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900 hover:bg-slate-100"
      }">${esc(item.label)}</a></li>`;
    }).join("");

    const mobileLinks = NAV_ITEMS.map((item) => {
      const cur = isCurrent(item);
      return `<li><a href="${item.href}" ${cur ? 'aria-current="page"' : ""} class="block px-3 py-2.5 rounded-lg text-sm font-semibold ${
        cur ? "bg-slate-900 text-white" : "text-slate-700 hover:bg-slate-100"
      }">${esc(item.label)}</a></li>`;
    }).join("");

    host.innerHTML = `
      <style>
        .algorise-hdr { position: sticky; top: 0; z-index: 45; background: rgba(255,255,255,0.95); backdrop-filter: blur(10px); border-bottom: 1px solid #E2E8F0; }
        .algorise-mobile-menu[hidden] { display: none !important; }
      </style>
      <header class="algorise-hdr">
        <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-4">
          <div class="flex items-center gap-6 min-w-0">
            <a href="/" class="flex items-center gap-2.5 shrink-0" aria-label="Algorise AI Home">
              <span class="w-8 h-8 rounded-lg bg-slate-900 text-white flex items-center justify-center font-mono text-xs font-bold tracking-tight">AG</span>
              <span class="font-bold text-slate-900 text-base tracking-tight">Algorise <span class="text-blue-600 font-semibold">AI</span></span>
            </a>
            <nav aria-label="Primary" class="hidden lg:block">
              <ul class="flex items-center gap-1 list-none m-0 p-0">${navLinks}</ul>
            </nav>
          </div>
          <div class="flex items-center gap-2.5 shrink-0">
            <a href="/security.html" class="hidden sm:inline-flex items-center px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors">Trust &amp; API</a>
            <a href="/dashboard.html" class="inline-flex items-center px-3.5 py-2 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold shadow-sm transition-colors">Client Portal</a>
            <button type="button" id="algMobileNavBtn" aria-expanded="false" aria-controls="algMobileMenu" class="lg:hidden inline-flex items-center justify-center p-2 rounded-lg border border-slate-200 text-slate-700 hover:bg-slate-100" aria-label="Toggle navigation menu">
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

  function renderFooter(targetId) {
    const host = document.getElementById(targetId || "algoriseShellFooter");
    if (!host) return;
    host.innerHTML = `
      <footer class="border-t border-slate-200 bg-white text-slate-600 text-xs mt-16">
        <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-10 grid grid-cols-1 md:grid-cols-4 gap-8">
          <div class="space-y-2.5">
            <div class="flex items-center gap-2 font-bold text-slate-900 text-sm">
              <span class="w-6 h-6 rounded bg-slate-900 text-white inline-flex items-center justify-center font-mono text-[10px]">AG</span>
              <span>Algorise AI Solutions</span>
            </div>
            <p class="text-slate-500 leading-relaxed">Production business automation infrastructure across Meta LeadShield, Consumer Security, GST Accounting, Biometric HRMS, and GPS FieldCRM.</p>
          </div>
          <div>
            <div class="font-semibold text-slate-900 mb-2.5 uppercase tracking-wider text-[11px]">Products</div>
            <ul class="space-y-1.5 list-none m-0 p-0">
              <li><a href="/marketer.html" class="hover:text-blue-600">AI Marketer (Shruhi / Meta)</a></li>
              <li><a href="/guardian.html" class="hover:text-blue-600">Guardian Angel Shield</a></li>
              <li><a href="/algorise-accounting/" class="hover:text-blue-600">Algorise BooksOS GST</a></li>
              <li><a href="/hrms.html" class="hover:text-blue-600">PeopleOS HRMS &amp; Stock</a></li>
              <li><a href="/crm.html" class="hover:text-blue-600">FieldCRM Live GPS</a></li>
            </ul>
          </div>
          <div>
            <div class="font-semibold text-slate-900 mb-2.5 uppercase tracking-wider text-[11px]">Portals &amp; Consoles</div>
            <ul class="space-y-1.5 list-none m-0 p-0">
              <li><a href="/dashboard.html" class="hover:text-blue-600">Meta Client Portal</a></li>
              <li><a href="/algorise-accounting/ca-console.html" class="hover:text-blue-600">CA Practice Super-Console</a></li>
              <li><a href="/algorise-accounting/billing-admin.html" class="hover:text-blue-600">Commercial Billing Desk</a></li>
              <li><a href="/guardian_mobile.html" class="hover:text-blue-600">Guardian Mobile PWA</a></li>
            </ul>
          </div>
          <div>
            <div class="font-semibold text-slate-900 mb-2.5 uppercase tracking-wider text-[11px]">Documentation</div>
            <ul class="space-y-1.5 list-none m-0 p-0">
              <li><a href="/api-docs.html" class="hover:text-blue-600">REST API &amp; Webhooks</a></li>
              <li><a href="/security.html" class="hover:text-blue-600">Security &amp; Data Posture</a></li>
              <li><a href="/compare/tally-alternative.html" class="hover:text-blue-600">BooksOS vs Tally</a></li>
              <li><a href="mailto:support@algorise-ai.com" class="hover:text-blue-600">support@algorise-ai.com</a></li>
            </ul>
          </div>
        </div>
        <div class="border-t border-slate-100 py-4 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto flex flex-col sm:flex-row justify-between items-center gap-2 text-slate-500">
          <span>© 2026 Algorise AI Solutions · Surat, India</span>
          <span>All endpoints backed by persisted transactional storage</span>
        </div>
      </footer>`;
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
