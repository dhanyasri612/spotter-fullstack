import { useState } from "react";
import {
  ShieldCheck, ShieldAlert, ShieldOff,
  AlertTriangle, Info, ChevronDown, ChevronUp,
  Radar, Gauge, Route as RouteIcon, Truck, Clock3, CheckCircle,
} from "lucide-react";
import {
  COVERAGE_COLORS, RISK_COLORS,
  compareWithAlternatives, coverageInfo, coverageLabel,
  exposureBuckets, formatDuration, formatUtcTime,
  riskClass, riskDistribution,
} from "../utils/risk";

/* ── Overall assessment status ───────────────────────────────── */
function assessmentStatus(coverage) {
  if (coverage.confidence === "high")         return "reliable";
  if (coverage.confidence === "provisional")  return "limited";
  return "unable";
}

const ASSESS_CONTENT = {
  reliable: {
    icon: <ShieldCheck size={28} />,
    label: "Reliable assessment",
    colorClass: "assess-reliable",
    explain: "Weather data is available for the majority of checkpoints. The risk analysis below reflects actual forecast conditions along the route.",
  },
  limited: {
    icon: <ShieldAlert size={28} />,
    label: "Limited assessment",
    colorClass: "assess-limited",
    explain: "Weather data is available for some, but not all, checkpoints. The analysis covers only the sections with available forecasts. Unknown sections are not treated as safe.",
  },
  unable: {
    icon: <ShieldOff size={28} />,
    label: "Unable to assess",
    colorClass: "assess-unable",
    explain: "Insufficient weather data is available for this route. A complete weather safety assessment cannot be established. This typically happens when the departure date is beyond the forecast window, or the forecast provider is temporarily unavailable.",
  },
};

function OverallAssessment({ coverage, route }) {
  const status = assessmentStatus(coverage);
  const content = ASSESS_CONTENT[status];
  return (
    <div className={`sa2-assess ${content.colorClass}`}>
      <span className="sa2-assess-icon">{content.icon}</span>
      <div>
        <strong className="sa2-assess-label">{content.label}</strong>
        <p className="sa2-assess-explain">{content.explain}</p>
        <div className="sa2-assess-stats">
          <span>
            <strong>{coverage.pct}%</strong> forecast coverage
            ({coverage.known} of {coverage.total} checkpoints)
          </span>
          {route?.forecast_window && (
            <span>
              Forecast window: {formatUtcTime(route.forecast_window.start_utc)} →{" "}
              {formatUtcTime(route.forecast_window.end_utc)}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}

/* ── Horizontal bar helper ────────────────────────────────────── */
function HBar({ value, max, color }) {
  const pct = max > 0 ? Math.min((value / max) * 100, 100) : 0;
  return (
    <div className="sa-bar-track">
      <div className="sa-bar-fill" style={{ width: `${pct}%`, background: color }} />
    </div>
  );
}

/* ── Expandable data limitations ─────────────────────────────── */
function DataLimitations({ limitations }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="sa-limits">
      <button type="button" className="sa-limits-toggle" onClick={() => setOpen((o) => !o)}>
        <Info size={14} /> <span>Data limitations &amp; methodology</span>
        {open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
      </button>
      {open && (
        <ul className="sa-limits-list">
          {limitations.map((l) => <li key={l}>{l}</li>)}
        </ul>
      )}
    </div>
  );
}

/* ── Main component ───────────────────────────────────────────── */
export default function SafetyPanel({ analysis, route }) {
  if (!analysis || !route) {
    return (
      <div className="sa-empty">
        <ShieldCheck size={36} className="sa-empty-icon" />
        <strong>Safety analytics awaiting trip data</strong>
        <p>Analyze a trip to view risk distribution, weather coverage, and exposure estimates.</p>
      </div>
    );
  }

  const warnings   = analysis.warnings || [];
  const coverage   = coverageInfo(route);
  const dist       = riskDistribution(route);
  const exposures  = exposureBuckets(route);
  const comparison = compareWithAlternatives(analysis.routes, route);

  const maxCount = Math.max(...dist.map((d) => d.count), 1);
  const maxMiles = Math.max(...exposures.map((e) => e.miles), 1);

  const loadWarnings = Array.from(new Set(
    (route.checkpoints || []).map((cp) => cp.risk?.load_warning).filter(Boolean)
  ));

  return (
    <div className="sa-wrap">

      {/* ── A. Overall assessment ─────────────────────── */}
      <OverallAssessment coverage={coverage} route={route} />

      {/* Critical banners */}
      {route.has_no_travel && (
        <div className="sa-banner critical">
          <AlertTriangle size={16} />
          <div>
            <strong>No Travel conditions detected on route {route.route_id}.</strong>{" "}
            This is the least unsafe available option — not a safe one. Delaying departure is strongly recommended.
          </div>
        </div>
      )}

      <div className="sa-grid">

        {/* ── B. Risk distribution ─────────────────────── */}
        <div className="sa-card">
          <h3 className="sa-card-title"><Gauge size={15} />Risk distribution</h3>
          <p className="sa-desc">
            Number of weather checkpoints in each risk category.
            <strong> Unknown means no forecast data was available — not Low risk.</strong>
          </p>
          <div className="sa-stacked-bar">
            {dist.filter((d) => d.count > 0).map((d) => (
              <div key={d.level} className="sa-stack-seg" title={`${d.level}: ${d.count}`}
                style={{ flex: d.count, background: RISK_COLORS[d.level] }} />
            ))}
          </div>
          <div className="sa-dist-rows">
            {dist.map((d) => {
              const pct = coverage.total > 0 ? Math.round((d.count / coverage.total) * 100) : 0;
              return (
                <div key={d.level} className="sa-dist-row">
                  <span className={`risk-badge sm ${riskClass(d.level)}`}>{d.level}</span>
                  <HBar value={d.count} max={maxCount} color={RISK_COLORS[d.level]} />
                  <strong>{d.count}</strong>
                  <span className="sa-dist-pct">{pct}%</span>
                </div>
              );
            })}
          </div>
        </div>

        {/* ── C. Weather coverage ───────────────────────── */}
        <div className="sa-card">
          <h3 className="sa-card-title"><Radar size={15} />Weather coverage</h3>
          <p className="sa-desc">
            Higher coverage means a more reliable risk assessment. Low coverage usually means the
            departure date is beyond the available forecast window.
          </p>
          <div className="sa-cov-nums">
            <div>
              <strong style={{ color: COVERAGE_COLORS[coverage.confidence] }}>{coverage.pct}%</strong>
              <span>Coverage</span>
            </div>
            <div>
              <strong style={{ color: "#166534" }}>{coverage.known}</strong>
              <span>With forecast</span>
            </div>
            <div>
              <strong style={{ color: RISK_COLORS.Unknown }}>{coverage.unknown}</strong>
              <span>No forecast</span>
            </div>
            <div>
              <strong>{coverage.total}</strong>
              <span>Total checkpoints</span>
            </div>
          </div>
          <div className="sa-cov-track">
            <div className="sa-cov-fill" style={{ width: `${coverage.pct}%`, background: COVERAGE_COLORS[coverage.confidence] }} />
          </div>
          <span className={`sa-conf-tag ${coverage.confidence}`}>{coverageLabel(coverage.confidence)}</span>
          {route.forecast_window && (
            <p className="sa-note">
              Forecast available from {formatUtcTime(route.forecast_window.start_utc)} to{" "}
              {formatUtcTime(route.forecast_window.end_utc)}.
              Arrivals beyond this window appear as Unknown.
            </p>
          )}
        </div>

        {/* ── D. Estimated route exposure ───────────────── */}
        <div className="sa-card">
          <h3 className="sa-card-title"><RouteIcon size={15} />Estimated route exposure</h3>
          <p className="sa-desc">
            Miles of the route estimated to be in each risk category, based on checkpoint sampling.
            These are estimates — not continuous mile-by-mile measurements.
          </p>
          <div className="sa-exp-rows">
            {exposures.map((b) => (
              <div key={b.label} className="sa-exp-row">
                <span className={`risk-badge sm ${riskClass(b.level)}`}>{b.label}</span>
                <HBar value={b.miles} max={maxMiles} color={RISK_COLORS[b.level]} />
                <strong>{b.miles} mi</strong>
              </div>
            ))}
          </div>
          <p className="sa-note">
            Checkpoints every {route.effective_interval_miles} miles over {route.distance_miles} mi total.
            Unknown miles are excluded from every risk category.
            Total sampled: {route.exposure_total_miles} mi
            {route.exposure_reconciles ? "" : " ⚠ tolerance exceeded"}.
          </p>
        </div>

        {/* ── E. Load advisories ───────────────────────── */}
        <div className="sa-card">
          <h3 className="sa-card-title"><Truck size={15} />Load advisories</h3>
          <p className="sa-desc">
            Wind conditions can create additional risk for heavily loaded trucks.
            Your configured load: <strong>{analysis.request.load_weight_lb} lb</strong>.
          </p>
          {loadWarnings.length > 0 ? (
            <ul className="sa-warn-list">
              {loadWarnings.map((w) => (
                <li key={w}><AlertTriangle size={13} /><span>{w}</span></li>
              ))}
            </ul>
          ) : (
            <p className="sa-clear">
              <CheckCircle size={14} /> No additional load-related restrictions detected for this load weight.
            </p>
          )}
        </div>
      </div>

      {/* ── F. Route recommendation ──────────────────── */}
      <div className="sa-rec">
        <div className="sa-rec-head">
          <h3><ShieldCheck size={16} /> Route recommendation</h3>
          <span className={`sa-conf-tag ${coverage.confidence}`}>{coverageLabel(coverage.confidence)}</span>
        </div>
        {coverage.confidence === "insufficient" && (
          <div className="sa-rec-provisional">
            <AlertTriangle size={14} />
            Do not rely on this recommendation for safety decisions — weather coverage is insufficient.
          </div>
        )}
        <p className="sa-rec-text">{analysis.recommendation_explanation}</p>
        {comparison && (
          <div className="sa-rec-compare">
            <div className="sa-cmp-row">
              <Clock3 size={13} />
              <span>
                Travel time: <strong>{formatDuration(route.duration_minutes)}</strong>{" "}
                {comparison.durationDelta > 0
                  ? `(${comparison.durationDelta} min longer than the fastest alternative)`
                  : comparison.durationDelta < 0
                    ? `(${Math.abs(comparison.durationDelta)} min faster than alternatives)`
                    : "(fastest available route)"}
              </span>
            </div>
            <div className="sa-cmp-row">
              <Radar size={13} />
              <span>
                Weather coverage: <strong>{coverage.pct}%</strong>{" "}
                {comparison.coverageGap > 0
                  ? `(${comparison.coverageGap} pts below best-covered alternative)`
                  : "(highest coverage among alternatives)"}
              </span>
            </div>
          </div>
        )}
      </div>

      {/* Routing warnings */}
      {warnings.length > 0 && (
        <div className="sa-card sa-warnings">
          <h3 className="sa-card-title"><AlertTriangle size={15} />Routing warnings</h3>
          <ul className="sa-warn-list">
            {warnings.map((w) => <li key={w}><Info size={13} /><span>{w}</span></li>)}
          </ul>
        </div>
      )}

      <DataLimitations limitations={analysis.data_limitations} />
    </div>
  );
}
