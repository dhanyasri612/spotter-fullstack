import {
  ShieldCheck, Zap, Milestone,
  Gauge, Radar,
  AlertTriangle, Info,
} from "lucide-react";
import { ROUTE_COLORS, formatDuration, riskClass, coverageInfo, coverageLabel } from "../utils/risk";

function RouteLabel({ route, recommendedId, routes }) {
  const isFastest = routes.every((r) => r.route_id === route.route_id || route.duration_minutes <= r.duration_minutes);
  if (route.route_id === recommendedId) {
    return (
      <span className="rc-label recommended" title="Safest overall option based on weather risk analysis.">
        <ShieldCheck size={12} /> Recommended
      </span>
    );
  }
  if (isFastest) {
    return (
      <span className="rc-label fastest" title="Lowest estimated travel time.">
        <Zap size={12} /> Fastest
      </span>
    );
  }
  return (
    <span className="rc-label alternative" title="An additional available route.">
      <Milestone size={12} /> Alternative
    </span>
  );
}

function ExposureBar({ label, miles, color, totalMiles }) {
  const pct = totalMiles > 0 ? Math.min((miles / totalMiles) * 100, 100) : 0;
  if (miles === 0) return null;
  return (
    <div className="exp-row">
      <span className="exp-label">{label}</span>
      <div className="exp-track">
        <div className="exp-fill" style={{ width: `${pct}%`, background: color }} />
      </div>
      <span className="exp-val">{miles} mi</span>
    </div>
  );
}

function RouteCard({ route, index, recommended, selected, onSelect, allRoutes }) {
  const color = ROUTE_COLORS[index % ROUTE_COLORS.length];
  const coverage = coverageInfo(route);
  const totalMiles = route.distance_miles || 1;

  return (
    <article
      className={`rc-card ${recommended ? "rc-recommended" : ""} ${selected ? "rc-selected" : ""}`}
      style={{ "--route-color": color }}
      tabIndex={0}
      role="button"
      aria-pressed={selected}
      onClick={() => onSelect(route.route_id)}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onSelect(route.route_id)}
    >
      {/* Header */}
      <div className="rc-head">
        <span className="rc-color-swatch" style={{ background: color }} />
        <strong className="rc-name">Route {route.route_id}</strong>
        <RouteLabel route={route} recommendedId={recommended ? route.route_id : -1} routes={allRoutes} />
        <span className={`risk-badge ${riskClass(route.overall_risk)}`}>
          {route.overall_risk || "Unknown"}
        </span>
      </div>

      {/* Key metrics */}
      <div className="rc-metrics">
        <div className="rc-metric">
          <span className="rc-metric-val">{route.distance_miles}</span>
          <span className="rc-metric-unit">mi ({route.distance_km} km)</span>
        </div>
        <div className="rc-metric-sep" />
        <div className="rc-metric">
          <span className="rc-metric-val">{formatDuration(route.duration_minutes)}</span>
          <span className="rc-metric-unit">est. travel</span>
        </div>
        <div className="rc-metric-sep" />
        <div className="rc-metric">
          <span className="rc-metric-val">{route.checkpoint_count}</span>
          <span className="rc-metric-unit">checkpoints</span>
        </div>
      </div>

      {/* Coverage */}
      <div className="rc-coverage">
        <Radar size={12} />
        <span>
          Weather forecast coverage:{" "}
          <strong style={{ color: coverage.pct < 40 ? "#B45309" : coverage.pct < 80 ? "#92400E" : "#166534" }}>
            {coverage.pct}%
          </strong>{" "}
          <span className="rc-cov-label">({coverageLabel(coverage.confidence)})</span>
        </span>
      </div>

      {/* Exposure estimates */}
      <div className="rc-exposure">
        <p className="rc-exp-title">Estimated risk exposure</p>
        <ExposureBar label="No Travel" miles={route.no_travel_miles} color="#7C1320" totalMiles={totalMiles} />
        <ExposureBar label="Severe"    miles={route.severe_miles}    color="#DF555B" totalMiles={totalMiles} />
        <ExposureBar label="High"      miles={route.high_miles}      color="#ED8A3A" totalMiles={totalMiles} />
        <ExposureBar label="Moderate"  miles={route.moderate_miles}  color="#E4B23B" totalMiles={totalMiles} />
        <ExposureBar label="Low"       miles={route.low_miles}       color="#1FA97A" totalMiles={totalMiles} />
        {route.unknown_miles > 0 && (
          <ExposureBar label="Unknown" miles={route.unknown_miles}   color="#9AA3B2" totalMiles={totalMiles} />
        )}
        {route.no_travel_miles === 0 && route.severe_miles === 0 && route.high_miles === 0 && route.moderate_miles === 0 && route.unknown_miles === 0 && (
          <p className="rc-exp-clear"><ShieldCheck size={12} /> All sampled checkpoints are Low risk.</p>
        )}
      </div>

      {/* Footer stats */}
      <div className="rc-footer">
        <span><Gauge size={12} /> Avg risk score: {route.average_risk_score ?? "—"}</span>
        <span>Rank #{route.rank}</span>
        {route.has_no_travel && (
          <span className="rc-nt-warn"><AlertTriangle size={11} /> No Travel detected</span>
        )}
      </div>
    </article>
  );
}

export default function RouteComparison({ analysis, selectedRouteId, onSelectRoute }) {
  const routes = analysis?.routes || [];

  if (!analysis) {
    return (
      <div className="rc-empty">
        <Info size={28} className="rc-empty-icon" />
        <strong>No routes yet</strong>
        <p>Enter your trip details and click "Analyze routes" to see alternatives here.</p>
      </div>
    );
  }

  return (
    <section className="rc-section">
      <div className="rc-section-head">
        <h2>Route alternatives</h2>
        <p>
          Routes are ranked by safety first — lowest severe and no-travel exposure, 
          then unknown mileage, average risk score, and travel time. Click a card to view it on the map.
        </p>
      </div>
      <div className="rc-grid">
        {routes.map((route, i) => (
          <RouteCard
            key={route.route_id}
            route={route}
            index={i}
            recommended={route.route_id === analysis.recommended_route_id}
            selected={route.route_id === selectedRouteId}
            onSelect={onSelectRoute}
            allRoutes={routes}
          />
        ))}
      </div>
    </section>
  );
}
