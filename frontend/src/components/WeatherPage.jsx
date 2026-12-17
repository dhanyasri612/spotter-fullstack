/**
 * Weather Intelligence page — approved design:
 *   LEFT  65%: map with inline route selector + risk legend + forecast strip
 *   RIGHT 35%: overview cards, risk corridor, checkpoint table
 *
 * The forecast strip is pinned to the BOTTOM of the left column.
 * Everything in the right panel re-renders when forecastHour changes.
 */
import { useState, useMemo } from "react";
import {
  Wind, CloudRain, Snowflake, Radar,
  AlertTriangle, Info, CheckCircle,
  ChevronDown, Search,
} from "lucide-react";
import RouteMap from "./RouteMap";
import {
  COVERAGE_COLORS, RISK_COLORS, RISK_ORDER,
  coverageInfo, coverageLabel,
  formatUtcTime, formatDaysAhead,
  riskClass, riskAtHour, hourlyEntry, arrivalRisk,
  summarizeRouteAtHour,
} from "../utils/risk";

/* ── Time-stop buttons ───────────────────────────────────────── */
const STOPS = [
  { h: 0,  label: "Now"  },
  { h: 6,  label: "+6h"  },
  { h: 12, label: "+12h" },
  { h: 18, label: "+18h" },
  { h: 24, label: "+24h" },
  { h: 36, label: "+36h" },
  { h: 48, label: "+48h" },
];

function ForecastStrip({ forecastHour, onForecastHourChange, route }) {
  const checkpoints = useMemo(() => route?.checkpoints || [], [route]);
  const knownAtHour = checkpoints.filter((cp) => !!hourlyEntry(cp, forecastHour)).length;
  const etaHour = useMemo(() => {
    const first = checkpoints.find((cp) => cp.weather?.status === "ok");
    return first?.weather?.forecast_hour_offset ?? null;
  }, [checkpoints]);

  const pct = (forecastHour / 48) * 100;

  return (
    <div className="wx-strip">
      <div className="wx-strip-head">
        <strong>Forecast timeline</strong>
        <span className="wx-strip-time">
          🗓 {forecastHour === 0
            ? "Now (current hour)"
            : `+${forecastHour}h from now`}
        </span>
      </div>
      <div className="wx-stops">
        {STOPS.map((s) => (
          <button
            key={s.h}
            type="button"
            className={`wx-stop ${forecastHour === s.h ? "active" : ""}`}
            onClick={() => onForecastHourChange(s.h)}
          >
            {s.label}
          </button>
        ))}
        {etaHour != null && forecastHour !== etaHour && (
          <button
            type="button"
            className="wx-stop wx-stop-eta"
            onClick={() => onForecastHourChange(etaHour)}
            title="Jump to departure arrival hour"
          >
            ETA (+{etaHour}h)
          </button>
        )}
      </div>
      <div className="wx-slider-row">
        <span className="wx-slider-label">Now</span>
        <div className="wx-slider-wrap">
          <input
            type="range" min="0" max="48"
            value={forecastHour}
            className="wx-slider"
            onChange={(e) => onForecastHourChange(Number(e.target.value))}
            aria-label="Forecast hour"
          />
          <div className="wx-slider-pip" style={{ left: `${pct}%` }}>
            {forecastHour === 0 ? "Now" : `+${forecastHour}h`}
          </div>
        </div>
        <span className="wx-slider-label">+48h</span>
      </div>
      {route && (
        <div className="wx-strip-status">
          {knownAtHour > 0
            ? <><CheckCircle size={12} className="wx-ok-icon" /> {knownAtHour} of {checkpoints.length} checkpoints have data at this time</>
            : <><AlertTriangle size={12} className="wx-warn-icon" /> No checkpoint data at +{forecastHour}h</>}
        </div>
      )}
    </div>
  );
}

/* ── Inline route selector overlay ─────────────────────────────*/
function RouteSelector({ routes, selectedRouteId, onSelectRoute, recommendedId }) {
  const [open, setOpen] = useState(false);
  const sel = routes.find((r) => r.route_id === selectedRouteId) || routes[0];
  if (!sel) return null;

  return (
    <div className="wx-route-sel">
      <button
        type="button"
        className="wx-route-sel-btn"
        onClick={() => setOpen((v) => !v)}
      >
        <span
          className="wx-route-sel-dot"
          style={{ background: ["#2563EB","#20B8A5","#8B5CF6"][routes.indexOf(sel) % 3] }}
        />
        Route {sel.route_id}
        {sel.route_id === recommendedId && (
          <span className="wx-route-sel-rec">Recommended</span>
        )}
        <span className="wx-route-sel-meta">{sel.distance_miles} mi · {Math.round(sel.duration_minutes / 60)}h {Math.round(sel.duration_minutes % 60)}m</span>
        <ChevronDown size={14} />
      </button>
      {open && (
        <div className="wx-route-dropdown">
          {routes.map((r, i) => (
            <button
              key={r.route_id}
              type="button"
              className={`wx-route-opt ${r.route_id === selectedRouteId ? "active" : ""}`}
              onClick={() => { onSelectRoute(r.route_id); setOpen(false); }}
            >
              <span className="wx-route-sel-dot" style={{ background: ["#2563EB","#20B8A5","#8B5CF6"][i % 3] }} />
              Route {r.route_id}
              {r.route_id === recommendedId && <span className="wx-route-sel-rec">Recommended</span>}
              <span className="wx-route-opt-meta">{r.distance_miles} mi · {Math.round(r.duration_minutes / 60)}h {Math.round(r.duration_minutes % 60)}m</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/* ── Weather overview cards ─────────────────────────────────── */
function OverviewPanel({ route, forecastHour, departureIso }) {
  const summary = route ? summarizeRouteAtHour(route, forecastHour) : null;
  const cov = coverageInfo(route);

  if (!route) {
    return (
      <div className="wx-right-empty">
        <Radar size={28} />
        <strong>Weather overview</strong>
        <p>Analyze a route to see weather conditions.</p>
      </div>
    );
  }

  return (
    <div className="wx-overview">
      <div className="wx-ov-head">
        <strong>Weather overview</strong>
        <span className={`wx-conf-tag conf-${cov.confidence}`}>{coverageLabel(cov.confidence)}</span>
      </div>
      <div className="wx-ov-cards">
        <div className="wx-ov-card">
          <Wind size={16} className="wx-ov-icon" />
          <div>
            <div className="wx-ov-label">Max Wind Speed</div>
            <div className="wx-ov-val">{summary.maxWind ?? "—"} mph</div>
          </div>
        </div>
        <div className="wx-ov-card">
          <CloudRain size={16} className="wx-ov-icon" />
          <div>
            <div className="wx-ov-label">Max Rainfall</div>
            <div className="wx-ov-val">{summary.maxPrecip ?? "—"} in/hr</div>
          </div>
        </div>
        <div className="wx-ov-card">
          <Snowflake size={16} className="wx-ov-icon" />
          <div>
            <div className="wx-ov-label">Max Snowfall</div>
            <div className="wx-ov-val">{summary.maxSnow ?? "—"} in/hr</div>
          </div>
        </div>
        <div className="wx-ov-card">
          <AlertTriangle size={16} className="wx-ov-icon" style={{ color: RISK_COLORS[summary.dominantRisk] }} />
          <div>
            <div className="wx-ov-label">Dominant Risk</div>
            <div className="wx-ov-val" style={{ color: RISK_COLORS[summary.dominantRisk] }}>
              {summary.dominantRisk}
            </div>
          </div>
        </div>
      </div>

      {/* Coverage */}
      <div className="wx-cov-row">
        <Radar size={14} className="wx-ov-icon" />
        <span className="wx-cov-label-text">Forecast Coverage</span>
        <strong style={{ color: COVERAGE_COLORS[cov.confidence], marginLeft: "auto" }}>
          {cov.pct}%
        </strong>
      </div>
      <div className="wx-cov-track">
        <div className="wx-cov-fill" style={{ width: `${cov.pct}%`, background: COVERAGE_COLORS[cov.confidence] }} />
      </div>
      <div className="wx-cov-sub">{cov.known} of {cov.total} checkpoints with valid forecasts</div>

      {cov.unknown > 0 && (
        <div className="wx-notice warn">
          <AlertTriangle size={13} />
          <span><strong>{cov.unknown}</strong> checkpoint{cov.unknown > 1 ? "s" : ""} have no forecast — shown as Unknown, not Low.</span>
        </div>
      )}
      {route.forecast_window && (
        <div className="wx-notice info">
          <Info size={13} />
          <span>
            Forecast window: <strong>{formatUtcTime(route.forecast_window.start_utc)}</strong> → <strong>{formatUtcTime(route.forecast_window.end_utc)}</strong>
            {departureIso && <> · Departure {formatUtcTime(departureIso)} ({formatDaysAhead(departureIso)})</>}
          </span>
        </div>
      )}
    </div>
  );
}

/* ── Risk corridor ───────────────────────────────────────────── */
function RiskCorridor({ route, forecastHour }) {
  const checkpoints = route?.checkpoints || [];
  const segments = checkpoints.slice(1).map((cp, i) => ({
    level: riskAtHour(cp, forecastHour),
    miles: cp.segment_miles || 0,
    key: i,
  }));
  const total = segments.reduce((s, seg) => s + seg.miles, 0);

  const counts = {};
  segments.forEach((s) => { counts[s.level] = (counts[s.level] || 0) + s.miles; });

  if (!route) return null;

  return (
    <div className="wx-corridor-panel">
      <div className="wx-corridor-head">
        <strong>Route risk corridor</strong>
        <span className="wx-corridor-hint">
          <Info size={12} /> at +{forecastHour}h forecast
        </span>
      </div>
      <div className="wx-corridor">
        {segments.map((seg) => (
          <div
            key={seg.key}
            className="wx-seg"
            title={`${seg.level} · ${seg.miles} mi`}
            style={{ flex: Math.max(seg.miles, 0.5), background: RISK_COLORS[seg.level] || RISK_COLORS.Unknown }}
          />
        ))}
        {segments.length === 0 && (
          <div className="wx-seg" style={{ flex: 1, background: RISK_COLORS.Unknown }} />
        )}
      </div>
      <div className="wx-corridor-legend">
        {[...RISK_ORDER, "Unknown"].map((lvl) => {
          const mi = counts[lvl] || 0;
          const pct = total > 0 ? Math.round((mi / total) * 100) : 0;
          return (
            <span key={lvl} className="wx-cl-item">
              <i style={{ background: RISK_COLORS[lvl] }} />
              {lvl} {pct > 0 && <small>{pct}%</small>}
            </span>
          );
        })}
      </div>
    </div>
  );
}

/* ── Checkpoint table ────────────────────────────────────────── */
function CheckpointTable({ route, selectedCpNum, onSelectCp }) {
  const [search, setSearch] = useState("");
  const checkpoints = route?.checkpoints || [];

  const filtered = search.trim()
    ? checkpoints.filter((cp) => {
        const name = (cp.label || `Checkpoint ${cp.checkpoint_number}`).toLowerCase();
        return name.includes(search.toLowerCase());
      })
    : checkpoints;

  if (!route) return null;

  return (
    <div className="wx-cp-panel">
      <div className="wx-cp-head">
        <strong>Checkpoint weather details ({checkpoints.length})</strong>
        <div className="wx-cp-search">
          <Search size={12} />
          <input
            placeholder="Search checkpoint…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
      </div>
      <div className="wx-cp-table-wrap">
        <table className="wx-cp-table">
          <thead>
            <tr>
              <th>#</th>
              <th>Location</th>
              <th>Distance</th>
              <th>Est. Arrival (UTC)</th>
              <th>Wind</th>
              <th>Rain</th>
              <th>Snow</th>
              <th>Risk</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((cp) => {
              const wx = cp.weather || {};
              const level = arrivalRisk(cp);
              const isSel = selectedCpNum === cp.checkpoint_number;
              return (
                <tr
                  key={cp.checkpoint_number}
                  className={`${!cp.forecast_available ? "wx-row-unknown" : ""} ${isSel ? "wx-row-sel" : ""}`}
                  onClick={() => onSelectCp(isSel ? null : cp.checkpoint_number)}
                  tabIndex={0}
                  onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onSelectCp(isSel ? null : cp.checkpoint_number)}
                  title={cp.weather_reason || undefined}
                >
                  <td>{cp.checkpoint_number}</td>
                  <td>
                    <span className="wx-cp-dot" style={{ background: RISK_COLORS[level] }} />
                    {cp.label || `Checkpoint ${cp.checkpoint_number}`}
                    {!cp.forecast_available && (
                      <AlertTriangle size={11} className="wx-cp-warn-icon" title={cp.weather_reason} />
                    )}
                  </td>
                  <td>{cp.distance_from_start_miles} mi</td>
                  <td>{formatUtcTime(cp.estimated_arrival)}</td>
                  {cp.forecast_available ? (
                    <>
                      <td>{wx.wind_speed_mph} mph</td>
                      <td>{wx.rain_inches} in/hr</td>
                      <td>{wx.snowfall_inches} in/hr</td>
                    </>
                  ) : (
                    <>
                      <td className="wx-na">—</td>
                      <td className="wx-na">—</td>
                      <td className="wx-na">—</td>
                    </>
                  )}
                  <td>
                    <span className={`risk-badge sm ${riskClass(level)}`}>{level}</span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/* ── Main WeatherPage component ─────────────────────────────── */
export default function WeatherPage({
  analysis, routes, selectedRouteId, onSelectRoute,
  forecastHour, onForecastHourChange,
  selectedCpNum, onSelectCp,
}) {
  const selectedRoute =
    routes.find((r) => r.route_id === selectedRouteId) ||
    routes[0] ||
    null;

  const departureIso = analysis?.request?.departure_time;

  return (
    <div className="wx-page">
      {/* ── LEFT: map + inline route selector + forecast strip ── */}
      <div className="wx-left">
        {/* Route selector overlay — only shown when routes exist */}
        {routes.length > 0 && (
          <div className="wx-map-overlay-top">
            <RouteSelector
              routes={routes}
              selectedRouteId={selectedRouteId}
              onSelectRoute={onSelectRoute}
              recommendedId={analysis?.recommended_route_id}
            />
          </div>
        )}

        {/* Map — fills remaining height */}
        <div className="wx-map-wrap">
          <RouteMap
            analysis={analysis}
            routes={routes}
            selectedRouteId={selectedRouteId}
            onSelectRoute={onSelectRoute}
            forecastHour={forecastHour}
            variant="weather"
            selectedCpNum={selectedCpNum}
            onSelectCp={onSelectCp}
          />
        </div>

        {/* Forecast strip pinned to bottom */}
        <ForecastStrip
          forecastHour={forecastHour}
          onForecastHourChange={onForecastHourChange}
          route={selectedRoute}
        />
      </div>

      {/* ── RIGHT: overview + corridor + checkpoint table ── */}
      <div className="wx-right">
        <OverviewPanel
          route={selectedRoute}
          forecastHour={forecastHour}
          departureIso={departureIso}
        />
        <RiskCorridor route={selectedRoute} forecastHour={forecastHour} />
        <CheckpointTable
          route={selectedRoute}
          selectedCpNum={selectedCpNum}
          onSelectCp={onSelectCp}
        />
      </div>
    </div>
  );
}
