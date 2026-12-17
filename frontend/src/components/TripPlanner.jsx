/**
 * Route Planner — left-panel trip form + stacked route cards.
 * Matches the approved design: 280 px left panel, form at top,
 * route cards below with color-coded left borders.
 */
import {
  MapPin, CalendarDays, Weight, ChevronDown,
  Search, Loader2, AlertCircle, ShieldCheck,
  Clock, Route as RouteIcon, Radar, Zap, Milestone,
  Info, AlertTriangle,
} from "lucide-react";
import LocationInput from "./LocationInput";
import {
  ROUTE_COLORS, formatDuration, riskClass,
  coverageInfo, coverageLabel,
} from "../utils/risk";

const INTERVALS = [
  { value: "10", hint: "Every 10 mi — detailed" },
  { value: "25", hint: "Every 25 mi — balanced" },
  { value: "50", hint: "Every 50 mi — faster"   },
];

const CHECKPOINT_TIP =
  "A checkpoint is a point along your route where weather is evaluated. " +
  "More checkpoints = more detail but slower analysis.";

/* ── Route label badge ───────────────────────────────────────── */
function RouteLabel({ route, recommendedId, routes }) {
  const isFastest =
    routes.length > 1 &&
    routes.every(
      (r) => r.route_id === route.route_id || route.duration_minutes <= r.duration_minutes
    );
  if (route.route_id === recommendedId) {
    return <span className="rp-badge rp-badge-rec"><ShieldCheck size={11} /> Recommended</span>;
  }
  if (isFastest) {
    return <span className="rp-badge rp-badge-fast"><Zap size={11} /> Fastest</span>;
  }
  return <span className="rp-badge rp-badge-alt"><Milestone size={11} /> Alternative</span>;
}

/* ── Single route card ───────────────────────────────────────── */
function RouteCard({ route, index, recommended, selected, onSelect, allRoutes }) {
  const color = ROUTE_COLORS[index % ROUTE_COLORS.length];
  const cov = coverageInfo(route);

  return (
    <button
      type="button"
      className={`rp-route-card ${recommended ? "rp-rec" : ""} ${selected ? "rp-sel" : ""}`}
      style={{ "--rcard-color": color }}
      onClick={() => onSelect(route.route_id)}
      aria-pressed={selected}
    >
      {/* Top row */}
      <div className="rp-card-top">
        <span className="rp-card-dot" style={{ background: color }} />
        <strong className="rp-card-name">Route {route.route_id}</strong>
        <RouteLabel route={route} recommendedId={recommended ? route.route_id : -1} routes={allRoutes} />
      </div>

      {/* Stats row */}
      <div className="rp-card-stats">
        <span><Clock size={12} /> {formatDuration(route.duration_minutes)}</span>
        <span><RouteIcon size={12} /> {route.distance_miles} mi</span>
        <span><Radar size={12} /> {cov.pct}% wx</span>
      </div>

      {/* Risk badge + exposure summary */}
      <div className="rp-card-risk">
        <span className={`risk-badge sm ${riskClass(route.overall_risk)}`}>
          {route.overall_risk || "Unknown"}
        </span>
        {(route.severe_miles > 0 || route.no_travel_miles > 0) && (
          <span className="rp-card-warn">
            <AlertTriangle size={11} />
            {route.no_travel_miles > 0
              ? `No Travel: ${route.no_travel_miles} mi`
              : `Severe: ${route.severe_miles} mi`}
          </span>
        )}
        {route.severe_miles === 0 && route.no_travel_miles === 0 && (
          <span className="rp-card-ok"><ShieldCheck size={11} /> No severe exposure</span>
        )}
      </div>
    </button>
  );
}

/* ── Recommendation explanation ─────────────────────────────── */
function RecommendationBox({ analysis, recommendedRoute }) {
  if (!analysis || !recommendedRoute) return null;
  const cov = coverageInfo(recommendedRoute);
  return (
    <div className="rp-rec-box">
      <div className="rp-rec-box-title">
        <ShieldCheck size={14} /> Route recommendation
        <span className={`sa-conf-tag ${cov.confidence}`} style={{ marginLeft: "auto" }}>
          {coverageLabel(cov.confidence)}
        </span>
      </div>
      <p className="rp-rec-box-text">{analysis.recommendation_explanation}</p>
    </div>
  );
}

/* ── Main export ─────────────────────────────────────────────── */
export default function TripPlanner({
  origin, destination, originPlace, destinationPlace,
  departure, loadWeight, interval,
  onOriginChange, onDestinationChange, onOriginSelect, onDestinationSelect,
  onDepartureChange, onLoadWeightChange, onIntervalChange,
  onSubmit, loading, error,
  analysis, selectedRouteId, onSelectRoute,
}) {
  const routes = analysis?.routes || [];
  const recommendedRoute =
    routes.find((r) => r.route_id === analysis?.recommended_route_id) || routes[0];

  return (
    <aside className="rp-panel">
      {/* ── Header ── */}
      <div className="rp-panel-head">
        <h1>Plan a Route</h1>
        <p>Weather-aware truck routing</p>
      </div>

      {/* ── Form ── */}
      <form className="rp-form" onSubmit={onSubmit} noValidate>
        <div className="rp-loc-group">
          <div className="rp-loc-row">
            <span className="rp-loc-icon rp-loc-origin">
              <MapPin size={14} />
            </span>
            <LocationInput
              label="Origin"
              value={origin}
              onChange={onOriginChange}
              selected={originPlace}
              onSelect={onOriginSelect}
              placeholder="Starting location…"
              compact
            />
          </div>
          <div className="rp-loc-divider" />
          <div className="rp-loc-row">
            <span className="rp-loc-icon rp-loc-dest">
              <MapPin size={14} />
            </span>
            <LocationInput
              label="Destination"
              value={destination}
              onChange={onDestinationChange}
              selected={destinationPlace}
              onSelect={onDestinationSelect}
              placeholder="Destination…"
              compact
            />
          </div>
        </div>

        <label className="rp-field">
          <span><CalendarDays size={13} /> Departure</span>
          <input
            type="datetime-local"
            value={departure}
            onChange={(e) => onDepartureChange(e.target.value)}
            required
          />
        </label>

        <label className="rp-field">
          <span><Weight size={13} /> Load weight (lb)</span>
          <input
            type="number"
            min="0"
            max="200000"
            value={loadWeight}
            onChange={(e) => onLoadWeightChange(e.target.value)}
            placeholder="e.g. 25000"
            required
          />
        </label>

        <label className="rp-field">
          <span>
            Checkpoint interval{" "}
            <span className="rp-tooltip-wrap" title={CHECKPOINT_TIP}>
              <Info size={12} style={{ color: "#9CA3AF", cursor: "help" }} />
            </span>
          </span>
          <div className="rp-select-wrap">
            <select
              value={interval}
              onChange={(e) => onIntervalChange(e.target.value)}
            >
              {INTERVALS.map((o) => (
                <option key={o.value} value={o.value}>{o.hint}</option>
              ))}
            </select>
            <ChevronDown size={13} />
          </div>
        </label>

        <button type="submit" className="rp-submit" disabled={loading}>
          {loading ? <Loader2 size={15} className="spin" /> : <Search size={15} />}
          {loading ? "Analyzing…" : "Find Routes"}
        </button>

        {error && (
          <div className="rp-error">
            <AlertCircle size={14} />
            <span>{error}</span>
          </div>
        )}
      </form>

      {/* ── Route alternatives ── */}
      {routes.length > 0 && (
        <div className="rp-routes">
          <div className="rp-routes-head">
            <span>Route options ({routes.length})</span>
            <span>Ranked by safety</span>
          </div>
          <div className="rp-routes-list">
            {routes.map((route, i) => (
              <RouteCard
                key={route.route_id}
                route={route}
                index={i}
                recommended={route.route_id === analysis?.recommended_route_id}
                selected={route.route_id === selectedRouteId}
                onSelect={onSelectRoute}
                allRoutes={routes}
              />
            ))}
          </div>
          <RecommendationBox analysis={analysis} recommendedRoute={recommendedRoute} />
        </div>
      )}

      {!routes.length && !loading && (
        <div className="rp-empty">
          <RouteIcon size={22} />
          <p>Enter your trip details above and click Find Routes.</p>
        </div>
      )}
    </aside>
  );
}
