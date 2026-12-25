/**
 * Algorise BooksOS Founder Billing Admin — Verify UPI UTR & Activate Annual GSTIN Licenses.
 */
(function () {
  "use strict";

  const SESSION_ADMIN_KEY = "algorise_books_admin_key_tmp";
  let lastOrdersList = [];

  function resolveApiBase() {
    const loc = window.location;
    if (loc && (loc.hostname === "127.0.0.1" || loc.hostname === "localhost" || (loc.protocol === "http:" && loc.port === "8000"))) {
      return `${loc.origin}/api/v1`;
    }
    const raw = ((window.ALGORISE_CONFIG && window.ALGORISE_CONFIG.apiBase) || "/api/v1").replace(/\/+$/, "");
    return raw.endsWith("/api/v1") ? raw : `${raw}/api/v1`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtINR(val) {
    return "₹" + Number(val || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function showBanner(msg, isError) {
    const el = document.getElementById("adminBanner");
    el.classList.remove("hidden");
    el.className = isError ? "notice notice-danger" : "notice notice-success";
    el.textContent = msg;
  }

  window.loadBillingOrders = async function (event) {
    if (event) event.preventDefault();
    const secret = document.getElementById("adminSecretInput").value.trim();
    if (!secret) return;
    sessionStorage.setItem(SESSION_ADMIN_KEY, secret);
    const statusFilter = document.getElementById("statusFilterSelect").value;
    const apiBase = resolveApiBase();
    const url = `${apiBase}/accounting/admin/billing/orders${statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : ""}`;
    try {
      const resp = await fetch(url, { headers: { "X-Admin-Key": secret } });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Authentication failed");
      document.getElementById("kpiOrdCount").textContent = String(data.orders.length);
      document.getElementById("kpiArrInr").textContent = fmtINR(data.summary.activated_arr_inr);
      document.getElementById("kpiCaComm").textContent = fmtINR(data.summary.ca_commission_payable_inr);
      document.getElementById("kpiNetRev").textContent = fmtINR(data.summary.net_founder_revenue_inr);
      lastOrdersList = data.orders || [];
      window.filterBillingOrders();
      showBanner(`Loaded ${data.orders.length} order(s).`, false);
    } catch (err) {
      showBanner(String(err.message || err), true);
    }
  };

  window.filterBillingOrders = function () {
    const tbody = document.getElementById("adminOrdersBody");
    const q = (document.getElementById("adminSearchInput")?.value || "").trim().toLowerCase();
    const list = q
      ? lastOrdersList.filter((o) => `${o.order_id} ${o.business_name} ${o.gstin || ""} ${o.email || ""} ${o.utr_reference || ""} ${o.ca_partner_id || ""}`.toLowerCase().includes(q))
      : lastOrdersList;
    if (!list.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="text-center" style="padding:20px;color:var(--text-muted);">No orders matching filter.</td></tr>';
      return;
    }
    tbody.innerHTML = list
      .map((o) => {
        const badgeCls = o.status === "ACTIVATED"
          ? "badge-success"
          : o.status === "UTR_SUBMITTED"
          ? "badge-warning"
          : "badge-neutral";
        const validTill = (o.license_valid_until || o.activated_at || "").slice(0, 10);
        const actionBtn = o.status === "ACTIVATED"
          ? `<span style="color:var(--success);font-weight:700;">Active till ${escapeHtml(validTill)}</span>`
          : `<button type="button" data-activate-id="${escapeHtml(o.order_id)}" class="activate-btn btn btn-success btn-sm">✓ Activate License</button>`;
        return `<tr>
          <td class="num"><div style="font-weight:700;">${escapeHtml(o.order_id)}</div><div style="font-size:10.5px;color:var(--text-muted);">${escapeHtml((o.created_at || "").slice(0, 16).replace("T", " "))}</div></td>
          <td><div style="font-weight:700;">${escapeHtml(o.business_name)}</div><div class="num" style="font-size:10.5px;color:var(--text-muted);">${escapeHtml(o.gstin || "Unregistered")} · ${escapeHtml(o.email)}</div></td>
          <td><div style="font-weight:700;color:var(--brand);">${escapeHtml(o.plan_tier)}</div><div class="num">${fmtINR(o.amount_inr)}</div></td>
          <td class="num"><div style="color:var(--warning);font-weight:700;">${escapeHtml(o.utr_reference || "—")}</div><div style="font-size:10.5px;color:var(--text-muted);">${escapeHtml(o.payer_upi || o.payment_method)}</div></td>
          <td>${o.ca_partner_id ? `${escapeHtml(o.ca_partner_id)} (${fmtINR(o.ca_commission_inr)})` : "Direct"}</td>
          <td><span class="badge ${badgeCls}">${escapeHtml(o.status)}</span></td>
          <td class="text-right">${actionBtn}</td>
        </tr>`;
      })
      .join("");
    tbody.querySelectorAll(".activate-btn").forEach((btn) => {
      btn.addEventListener("click", () => activateOrder(btn.getAttribute("data-activate-id")));
    });
  };

  window.clearAdminSession = function () {
    sessionStorage.removeItem(SESSION_ADMIN_KEY);
    document.getElementById("adminSecretInput").value = "";
    lastOrdersList = [];
    document.getElementById("adminOrdersBody").innerHTML = "";
    showBanner("Admin key cleared from session storage.", false);
  };

  async function activateOrder(orderId) {
    const secret = document.getElementById("adminSecretInput").value.trim();
    if (!secret || !orderId) return;
    try {
      const resp = await fetch(`${resolveApiBase()}/accounting/admin/billing/orders/${encodeURIComponent(orderId)}/activate`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Key": secret },
        body: JSON.stringify({ actor: "founder_admin_desk" }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || "Activation failed");
      showBanner(`Activated ${orderId} — Paid License live until ${data.valid_until.slice(0, 10)}!`, false);
      window.loadBillingOrders();
    } catch (err) {
      showBanner(String(err.message || err), true);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const saved = sessionStorage.getItem(SESSION_ADMIN_KEY);
    if (saved) {
      document.getElementById("adminSecretInput").value = saved;
      window.loadBillingOrders();
    }
  });
})();
