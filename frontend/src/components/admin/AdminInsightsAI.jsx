/**
 * AdminInsightsAI — Phase 1
 *
 * AI-powered insights panel for the admin dashboard's Insights tab.
 *
 * Fetches from: GET /api/admin/insights/ai-summary
 * Renders: AI Business Brief, Smart Action Cards, KPI tiles, Festival Intelligence
 *
 * Usage (in your admin dashboard file, e.g. AdminDashboard.jsx):
 *
 *   import AdminInsightsAI from "../components/admin/AdminInsightsAI";
 *   ...
 *   {activeTab === "insights" && <AdminInsightsAI />}
 *
 * Colors inherit Paridhaan brand tokens (cream/maroon/gold) via inline CSS.
 */

import React, { useEffect, useState, useCallback } from "react";
import axios from "axios";
import { API } from "@/App";

// -----------------------------------------------------------------------------
// Scoped styles
// -----------------------------------------------------------------------------
const styles = `
.ai-ins {
  --cream: #F8F1E7;
  --cream-2: #FFFBF5;
  --cream-3: #EFE4D0;
  --maroon: #6B1E27;
  --maroon-dark: #4A1319;
  --maroon-soft: rgba(107,30,39,0.08);
  --gold: #C9A961;
  --gold-bright: #D4A017;
  --text: #2C1810;
  --text-muted: #8B7355;
  --border: #E5D8C0;
  --success: #4A7C3A;
  --warning: #C77800;
  --danger: #B33838;
  --info: #2C6E8E;
  --shadow: 0 1px 2px rgba(60,30,10,0.04), 0 4px 16px rgba(60,30,10,0.06);
  --shadow-lg: 0 8px 24px rgba(60,30,10,0.08), 0 16px 48px rgba(60,30,10,0.06);
  color: var(--text);
  font-family: 'Inter', system-ui, -apple-system, sans-serif;
}
.ai-ins-grid { display: grid; grid-template-columns: 1fr; gap: 1.25rem; padding: 1rem 0; }
@media (min-width: 1024px) { .ai-ins-grid { grid-template-columns: 2fr 1fr; } }
.ai-ins-main, .ai-ins-side { display: flex; flex-direction: column; gap: 1.25rem; }

/* --- Brief card --- */
.ai-ins-brief {
  position: relative; overflow: hidden;
  background: linear-gradient(135deg, var(--cream-2), var(--cream-3));
  border: 1px solid var(--border); border-radius: 1.25rem;
  padding: 1.5rem; box-shadow: var(--shadow-lg);
}
.ai-ins-brief::before {
  content: ''; position: absolute; top: -50px; right: -50px;
  width: 200px; height: 200px;
  background: radial-gradient(circle, var(--gold) 0%, transparent 70%);
  opacity: .15; border-radius: 50%; pointer-events: none;
}
.ai-ins-brief-head { display: flex; align-items: center; gap: .75rem; margin-bottom: 1rem; flex-wrap: wrap; }
.ai-ins-brief-icon {
  width: 42px; height: 42px; border-radius: 12px;
  background: linear-gradient(135deg, var(--maroon), var(--gold-bright));
  display: flex; align-items: center; justify-content: center;
  color: #fff; box-shadow: 0 6px 16px rgba(107,30,39,0.25);
  font-size: 1.2rem; flex-shrink: 0;
}
.ai-ins-brief-title { font-weight: 600; font-size: 1.4rem; color: var(--maroon); line-height: 1.1; font-family: 'Cormorant Garamond', Georgia, serif; }
.ai-ins-brief-sub { font-size: .78rem; color: var(--text-muted); margin-top: .15rem; }
.ai-ins-panchang {
  display: inline-flex; align-items: center; gap: .4rem;
  padding: .3rem .7rem; border-radius: 999px;
  background: var(--cream); border: 1px solid var(--border);
  font-size: .72rem; color: var(--text-muted);
}
.ai-ins-panchang b { color: var(--maroon); font-weight: 600; }
.ai-ins-brief-body { font-size: 1rem; line-height: 1.7; color: var(--text); }
.ai-ins-brief-body p { margin: 0 0 .85rem; }
.ai-ins-brief-body strong { color: var(--maroon); font-weight: 600; }
.ai-ins-brief-meta {
  display: flex; align-items: center; justify-content: space-between;
  gap: .75rem; margin-top: 1.1rem; padding-top: .9rem;
  border-top: 1px dashed var(--border); flex-wrap: wrap;
}

/* --- Buttons --- */
.ai-ins-btn {
  padding: .5rem 1rem; border-radius: .6rem; font-weight: 500; font-size: .875rem;
  cursor: pointer; transition: all .2s; display: inline-flex; align-items: center;
  gap: .375rem; border: 1px solid transparent; white-space: nowrap;
}
.ai-ins-btn-primary { background: var(--maroon); color: var(--cream-2); border: 0; }
.ai-ins-btn-primary:hover { transform: translateY(-1px); box-shadow: 0 6px 16px rgba(107,30,39,0.3); }
.ai-ins-btn-ghost { background: transparent; color: var(--text); border-color: var(--border); }
.ai-ins-btn-ghost:hover { background: var(--cream-3); }

/* --- KPI tiles --- */
.ai-ins-kpi-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: .9rem; }
@media (min-width: 640px) { .ai-ins-kpi-grid { grid-template-columns: repeat(4, 1fr); } }
.ai-ins-kpi {
  padding: 1.1rem 1.2rem 1.4rem;
  background: var(--cream-2); border: 1px solid var(--border);
  border-radius: 1rem; box-shadow: var(--shadow);
  position: relative; overflow: hidden;
  display: flex; flex-direction: column;
}
.ai-ins-kpi-top { display: flex; align-items: center; justify-content: space-between; margin-bottom: .85rem; }
.ai-ins-kpi-label { font-size: .68rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: .08em; font-weight: 600; white-space: nowrap; }
.ai-ins-kpi-ic { width: 28px; height: 28px; border-radius: 8px; background: var(--maroon-soft); color: var(--maroon); display: flex; align-items: center; justify-content: center; }
.ai-ins-kpi-val { font-size: 1.85rem; font-weight: 700; line-height: 1; letter-spacing: -.02em; font-variant-numeric: tabular-nums; }
.ai-ins-kpi-trend { font-size: .72rem; font-weight: 600; display: inline-flex; align-items: center; gap: .25rem; margin-top: .6rem; padding: .2rem .55rem; border-radius: 999px; align-self: flex-start; }
.ai-ins-kpi-trend.up { color: var(--success); background: rgba(74,124,58,0.12); }
.ai-ins-kpi-trend.down { color: var(--danger); background: rgba(179,56,56,0.12); }
.ai-ins-kpi-trend.flat { color: var(--text-muted); background: var(--cream-3); }

/* --- Smart actions --- */
.ai-ins-section {
  background: var(--cream-2); border: 1px solid var(--border);
  border-radius: 1rem; box-shadow: var(--shadow);
}
.ai-ins-section-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 1.1rem 1.2rem .3rem;
}
.ai-ins-section-title {
  font-size: .95rem; font-weight: 600; color: var(--text);
  display: flex; align-items: center; gap: .45rem;
}
.ai-ins-action-list { padding: .75rem 1.2rem 1.2rem; display: flex; flex-direction: column; gap: .7rem; }
.ai-ins-action {
  display: flex; align-items: flex-start; gap: .85rem; padding: .9rem 1rem;
  border-radius: .8rem; border: 1px solid var(--border);
  background: var(--cream); transition: all .25s;
  border-left-width: 3px;
}
.ai-ins-action:hover { transform: translateX(3px); box-shadow: var(--shadow); }
.ai-ins-action.urgent { border-left-color: var(--danger); }
.ai-ins-action.info { border-left-color: var(--info); }
.ai-ins-action.success { border-left-color: var(--warning); }
.ai-ins-action-ic { width: 36px; height: 36px; border-radius: 10px; display: flex; align-items: center; justify-content: center; flex-shrink: 0; font-size: 1rem; }
.ai-ins-action.urgent .ai-ins-action-ic { background: rgba(179,56,56,.12); color: var(--danger); }
.ai-ins-action.info .ai-ins-action-ic { background: rgba(44,110,142,.12); color: var(--info); }
.ai-ins-action.success .ai-ins-action-ic { background: rgba(199,120,0,.12); color: var(--warning); }
.ai-ins-action-body { flex: 1; min-width: 0; }
.ai-ins-action-title { font-weight: 600; font-size: .92rem; line-height: 1.3; }
.ai-ins-action-desc { font-size: .8rem; color: var(--text-muted); margin-top: .2rem; line-height: 1.5; }
.ai-ins-action-foot { display: flex; align-items: center; gap: .4rem; margin-top: .55rem; flex-wrap: wrap; }
.ai-ins-action-meta { font-size: .72rem; color: var(--text-muted); margin-left: .25rem; }

/* --- Festival sidebar --- */
.ai-ins-fest-list { padding: .4rem .7rem 1rem; }
.ai-ins-fest-item {
  display: flex; align-items: flex-start; gap: .8rem; padding: .7rem .8rem;
  border-radius: .7rem; cursor: pointer; transition: all .2s; margin-bottom: .2rem;
  border: 1px solid transparent;
}
.ai-ins-fest-item:hover { background: var(--cream); border-color: var(--border); }
.ai-ins-fest-item.urgent { background: linear-gradient(135deg, var(--maroon-soft), rgba(201,169,97,0.08)); border-color: var(--gold); }
.ai-ins-fest-icon { width: 42px; height: 42px; border-radius: 10px; background: var(--cream); border: 1px solid var(--border); display: flex; align-items: center; justify-content: center; font-size: 1.25rem; flex-shrink: 0; }
.ai-ins-fest-body { flex: 1; min-width: 0; }
.ai-ins-fest-name { font-weight: 600; font-size: .9rem; line-height: 1.2; }
.ai-ins-fest-sub { font-size: .72rem; color: var(--text-muted); margin-top: .1rem; }
.ai-ins-fest-tag { font-size: .7rem; color: var(--maroon); margin-top: .3rem; font-weight: 600; }
.ai-ins-fest-days {
  font-size: .72rem; font-weight: 700; color: var(--maroon);
  background: var(--maroon-soft); padding: .15rem .5rem;
  border-radius: 999px; flex-shrink: 0; margin-left: auto; white-space: nowrap;
}

/* --- Loading skeleton --- */
.ai-ins-skel {
  background: linear-gradient(90deg, var(--cream-3) 25%, var(--cream-2) 50%, var(--cream-3) 75%);
  background-size: 200% 100%; animation: ai-ins-shim 1.4s infinite;
  border-radius: 8px;
}
@keyframes ai-ins-shim { 0% { background-position: 200% 0; } 100% { background-position: -200% 0; } }

/* --- Error --- */
.ai-ins-err {
  padding: 2rem; text-align: center; background: var(--cream-2);
  border: 1px solid var(--border); border-radius: 1rem;
}
.ai-ins-err h3 { color: var(--danger); margin: 0 0 .5rem; }
.ai-ins-err p { color: var(--text-muted); margin: 0 0 1rem; }
`;

// -----------------------------------------------------------------------------
// Component
// -----------------------------------------------------------------------------
export default function AdminInsightsAI({ onNavigate }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async (force = false) => {
    if (force) setRefreshing(true);
    else setLoading(true);
    setError(null);
    try {
      const url = `${API}/admin/insights/ai-summary${force ? "?force=true" : ""}`;
      const res = await axios.get(url, { withCredentials: true });
      setData(res.data);
    } catch (e) {
      setError(e?.response?.data?.detail || e.message || "Failed to load insights");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => { load(false); }, [load]);

  return (
    <div className="ai-ins">
      <style dangerouslySetInnerHTML={{ __html: styles }} />

      {loading && <LoadingSkeleton />}
      {error && !loading && (
        <div className="ai-ins-err">
          <h3>Could not load insights</h3>
          <p>{error}</p>
          <button className="ai-ins-btn ai-ins-btn-primary" onClick={() => load(false)}>
            Retry
          </button>
        </div>
      )}
      {!loading && !error && data && (
        <div className="ai-ins-grid">
          <div className="ai-ins-main">
            <BriefCard data={data} onRefresh={() => load(true)} refreshing={refreshing} />
            <ActionsCard actions={data.actions} onNavigate={onNavigate} />
            <KpiTiles kpis={data.kpis} />
            <TopProducts products={data.top_products} />
          </div>
          <aside className="ai-ins-side">
            <FestivalSidebar festivals={data.upcoming_festivals} />
          </aside>
        </div>
      )}
    </div>
  );
}

// -----------------------------------------------------------------------------
// Sub-components
// -----------------------------------------------------------------------------
function BriefCard({ data, onRefresh, refreshing }) {
  const today = data.today || {};
  const tithi = (data.panchang && data.panchang.tithi && data.panchang.tithi.name) || null;
  const nak = (data.panchang && data.panchang.nakshatra && data.panchang.nakshatra.name) || null;
  const generatedAt = new Date(data.generated_at);
  const minsAgo = Math.max(0, Math.floor((Date.now() - generatedAt.getTime()) / 60000));

  return (
    <div className="ai-ins-brief">
      <div className="ai-ins-brief-head">
        <div className="ai-ins-brief-icon">✨</div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="ai-ins-brief-title">Aaj ka Brief <span style={{ color: "var(--text-muted)", fontSize: "1rem" }}>· आज का सारांश</span></div>
          <div className="ai-ins-brief-sub">
            AI-generated · {data.cache_hit ? `Cached ${minsAgo} min ago` : `Updated ${minsAgo} min ago`}
          </div>
        </div>
        <span className="ai-ins-panchang">
          ☀️ {tithi ? <b>{tithi}</b> : <b>{today.weekday_hi || ""}</b>}
          {nak ? <> · {nak}</> : null}
        </span>
      </div>

      <div className="ai-ins-brief-body" dangerouslySetInnerHTML={{ __html: data.brief_html }} />

      <div className="ai-ins-brief-meta">
        <span style={{ fontSize: ".75rem", color: "var(--text-muted)" }}>
          🕒 Auto-refresh every 1 hour · Powered by Gemini
        </span>
        <div style={{ display: "flex", gap: ".5rem" }}>
          <button className="ai-ins-btn ai-ins-btn-ghost" onClick={onRefresh} disabled={refreshing}>
            {refreshing ? "Refreshing…" : "↻ Refresh"}
          </button>
        </div>
      </div>
    </div>
  );
}

function ActionsCard({ actions, onNavigate }) {
  if (!actions || actions.length === 0) {
    return (
      <div className="ai-ins-section">
        <div className="ai-ins-section-head">
          <div className="ai-ins-section-title">⚡ Smart Actions</div>
        </div>
        <div style={{ padding: "0 1.2rem 1.2rem", color: "var(--text-muted)", fontSize: ".9rem" }}>
          🎉 Sab clear hai — koi urgent action nahi. Keep up the good work!
        </div>
      </div>
    );
  }
  return (
    <div className="ai-ins-section">
      <div className="ai-ins-section-head">
        <div className="ai-ins-section-title">⚡ Smart Actions <span style={{ color: "var(--text-muted)", fontWeight: 400, fontSize: ".8rem" }}>({actions.length})</span></div>
      </div>
      <div className="ai-ins-action-list">
        {actions.map((a, i) => (
          <div key={i} className={`ai-ins-action ${a.type || "info"}`}>
            <div className="ai-ins-action-ic">{iconFor(a.icon)}</div>
            <div className="ai-ins-action-body">
              <div className="ai-ins-action-title">{a.title}</div>
              <div className="ai-ins-action-desc">{a.description}</div>
              <div className="ai-ins-action-foot">
                <button className="ai-ins-btn ai-ins-btn-primary" onClick={() => handleAction(a.primary_action, onNavigate)}>
                  {a.primary_label}
                </button>
                {a.secondary_label && (
                  <button className="ai-ins-btn ai-ins-btn-ghost" onClick={() => handleAction(a.secondary_action, onNavigate)}>
                    {a.secondary_label}
                  </button>
                )}
                {a.meta && <span className="ai-ins-action-meta">· {a.meta}</span>}
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function KpiTiles({ kpis }) {
  if (!kpis || kpis.length === 0) return null;
  return (
    <div className="ai-ins-kpi-grid">
      {kpis.map((k, i) => (
        <div key={i} className="ai-ins-kpi">
          <div className="ai-ins-kpi-top">
            <div className="ai-ins-kpi-label">{k.label}</div>
            <div className="ai-ins-kpi-ic">📊</div>
          </div>
          <div className="ai-ins-kpi-val">{k.value}</div>
          <div className={`ai-ins-kpi-trend ${k.trend}`}>
            {k.trend === "up" ? "↗" : k.trend === "down" ? "↘" : "—"}
            {k.delta_pct !== null && k.delta_pct !== undefined
              ? `${k.delta_pct > 0 ? "+" : ""}${k.delta_pct.toFixed(0)}% WoW`
              : "Stable"}
          </div>
        </div>
      ))}
    </div>
  );
}

function TopProducts({ products }) {
  if (!products || products.length === 0) return null;
  const max = Math.max(...products.map(p => p.revenue));
  return (
    <div className="ai-ins-section" style={{ padding: "1.1rem 1.2rem 1.2rem" }}>
      <div className="ai-ins-section-title" style={{ marginBottom: ".8rem" }}>🏆 Top Products (7d)</div>
      {products.map((p, i) => (
        <div key={i} style={{ display: "flex", alignItems: "center", gap: ".6rem", marginBottom: ".55rem", fontSize: ".85rem" }}>
          <span style={{ width: "45%", fontWeight: 500 }}>{p.name}</span>
          <div style={{ flex: 1, height: 8, background: "var(--cream-3)", borderRadius: 999, overflow: "hidden" }}>
            <div style={{ height: "100%", width: `${(p.revenue / max) * 100}%`, background: "linear-gradient(90deg, var(--maroon), var(--gold-bright))", borderRadius: 999 }} />
          </div>
          <span style={{ width: 70, textAlign: "right", color: "var(--text-muted)", fontWeight: 600, fontSize: ".78rem" }}>
            ₹{p.revenue.toLocaleString("en-IN", { maximumFractionDigits: 0 })}
          </span>
        </div>
      ))}
    </div>
  );
}

function FestivalSidebar({ festivals }) {
  return (
    <div className="ai-ins-section" style={{ paddingTop: "1.1rem" }}>
      <div className="ai-ins-section-head" style={{ padding: "0 1.2rem" }}>
        <div className="ai-ins-section-title">🕉️ Festival Intelligence</div>
        <span style={{ fontSize: ".72rem", color: "var(--text-muted)" }}>Next 90d</span>
      </div>
      <div className="ai-ins-fest-list">
        {festivals && festivals.length > 0 ? (
          festivals.map((f, i) => (
            <div key={i} className={`ai-ins-fest-item ${f.days_away <= 7 ? "urgent" : ""}`}>
              <div className="ai-ins-fest-icon">{f.icon}</div>
              <div className="ai-ins-fest-body">
                <div className="ai-ins-fest-name">{f.name}</div>
                <div className="ai-ins-fest-sub">{f.name_hi} · {f.date_display}</div>
                <div className="ai-ins-fest-tag">
                  ✨ {f.suggested_products.join(", ")}
                  {f.demand_multiplier ? ` · ${f.demand_multiplier}` : ""}
                </div>
              </div>
              <span className="ai-ins-fest-days">
                {f.days_away === 0 ? "Today" : f.days_away === 1 ? "Tomorrow" : `${f.days_away} days`}
              </span>
            </div>
          ))
        ) : (
          <div style={{ padding: "1rem", color: "var(--text-muted)", fontSize: ".85rem", textAlign: "center" }}>
            No major festivals in the next 90 days.
          </div>
        )}
      </div>
    </div>
  );
}

function LoadingSkeleton() {
  return (
    <div className="ai-ins-grid">
      <div className="ai-ins-main">
        <div className="ai-ins-skel" style={{ height: 240 }} />
        <div className="ai-ins-skel" style={{ height: 300 }} />
        <div className="ai-ins-kpi-grid">
          {[1, 2, 3, 4].map(i => <div key={i} className="ai-ins-skel" style={{ height: 120 }} />)}
        </div>
      </div>
      <aside className="ai-ins-side">
        <div className="ai-ins-skel" style={{ height: 400 }} />
      </aside>
    </div>
  );
}

// -----------------------------------------------------------------------------
// Helpers
// -----------------------------------------------------------------------------
function iconFor(name) {
  const map = {
    "shopping-cart": "🛒",
    "package": "📦",
    "megaphone": "📣",
    "image": "🖼️",
    "alert-triangle": "⚠️",
  };
  return map[name] || "✨";
}

/**
 * Handle action-card button clicks.
 *
 * Navigation actions switch the admin dashboard tab (and optionally scroll
 * to a specific section after the tab re-renders). Everything else still
 * logs + alerts until Phase 2+ wires real endpoints.
 */
function handleAction(actionId, onNavigate) {
  console.log("[AdminInsightsAI] action:", actionId);

  // --- Navigation actions ---
  if (actionId === "view_low_stock") {
    if (typeof onNavigate === "function") {
      onNavigate("analytics");
      // Scroll to the low-stock alert banner once the tab has rendered
      setTimeout(() => {
        const el = document.getElementById("low-stock-alert");
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 150);
    }
    return;
  }

  if (actionId === "view_abandoned_carts") {
    if (typeof onNavigate === "function") {
      onNavigate("abandoned");
    }
    return;
  }

  // --- Not-yet-wired actions ---
  // TODO: dispatch to /api/admin/insights/action endpoint in a later phase
  alert(`Action "${actionId}" will be wired in a later phase`);
}
