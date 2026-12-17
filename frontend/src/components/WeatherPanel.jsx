import {
  Wind, CloudRain, Snowflake, Radar, AlertTriangle,
  CloudSun, Info, CheckCircle,
} from "lucide-react";
import {
  COVERAGE_COLORS, RISK_COLORS,
  coverageInfo, coverageLabel,
  formatUtcTime, formatDaysAhead,
  riskClass,
  summarizeRouteAtHour,
  hourlyEntry,
  riskAtHour,
  RISK_ORDER,
} from "../utils/risk";

/* ── Weather overview cards ───────────────────────────────────── */
function OverviewCard({ icon, label, value, description, valueStyle }) {
  return (
    <div className="wx2-card">
      <span className="wx2-card-icon">{icon}</span>
      <div>
        <span className="wx2-card-label">{label}</span>
        <strong className="wx2-card-value" style={valueStyle}>{value}</strong>
        <span className="wx2-card-desc">{description}</span>
      </div>
    </div>
  );
}

/* ── Forecast timeline (the interactive 0-48 h selector) ─────── */
const TIME_STOPS = [
  { h: 0,  label: "Now"    },
  { h: 6,  label: "+6h"   },
  { h: 12, label: "+12h"  },
  { h: 18, label: "+18h"  },
  { h: 24, label: "+24h"  },
  { h: 36, label: "+36h"  },
  { h: 48, label: "+48h"  },
];

function ForecastTimeline({ forecastHour, onForecastHourChange, route }) {
  const checkpoints = route?.checkpoints || [];

  /* Which stop is closest to current selection? */
  const activeStop = TIME_STOPS.reduce((best, s) =>
    Math.abs(s.h - forecastHour) < Math.abs(best.h - forecastHour) ? s : best
  );

  /* How many checkpoints have data at this hour? */
  const knownAtHour = checkpoints.filter((cp) => !!hourlyEntry(cp, forecastHour)).length;
  const totalCps = checkpoints.length;

  /* ETA jump target */
  const etaHour = (() => {
    const first = checkpoints.find((cp) => cp.weather?.status === "ok");
    return first?.weather?.forecast_hour_offset ?? null;
  })();

  return (
    <div className="wx2-timeline">
      <div className="wx2-timeline-head">
        <strong>Interactive forecast timeline</strong>
        <span className="wx2-timeline-sub">
          Select a time to update weather risk on the map and in the checkpoint list below.
        </span>
      </div>

      {/* Quick-pick stops */}
      <div className="wx2-stops">
        {TIME_STOPS.map((stop) => {
          const isActive = stop.h === activeStop.h && Math.abs(stop.h - forecastHour) <= 2;
          return (
            <button
              key={stop.h}
              type="button"
              className={`wx2-stop-btn ${isActive ? "active" : ""}`}
              onClick={() => onForecastHourChange(stop.h)}
            >
              {stop.label}
            </button>
          );
        })}
        {etaHour != null && forecastHour !== etaHour && (
          <button
            type="button"
            className="wx2-stop-btn eta"
            onClick={() => onForecastHourChange(etaHour)}
            title="Jump to the estimated departure arrival hour"
          >
            ETA (+{etaHour}h)
          </button>
        )}
      </div>

      {/* Continuous slider */}
      <div className="wx2-slider-row">
        <span className="wx2-slider-end">Now</span>
        <div className="wx2-slider-wrap">
          <input
            type="range" min="0" max="48" value={forecastHour}
            className="wx2-range"
            onChange={(e) => onForecastHourChange(Number(e.target.value))}
            aria-label="Forecast hour offset"
          />
          <div
            className="wx2-slider-thumb-label"
            style={{ left: `${(forecastHour / 48) * 100}%` }}
          >
            {forecastHour === 0 ? "Now" : `+${forecastHour}h`}
          </div>
        </div>
        <span className="wx2-slider-end">+48h</span>
      </div>

      <p className="wx2-selected-label">
        Viewing forecast at:{" "}
        <strong>{forecastHour === 0 ? "Current hour" : `${forecastHour} hours from now`}</strong>
        {" "}&mdash;{" "}
        {knownAtHour > 0
          ? <><CheckCircle size={12} className="wx2-ok-icon" /> {knownAtHour} of {totalCps} checkpoints have data at this time</>
          : <><AlertTriangle size={12} className="wx2-warn-icon" /> No checkpoint data at this forecast hour</>}
      </p>
    </div>
  );
}

/* ── Risk corridor bar ────────────────────────────────────────── */
function RiskCorridor({ route, forecastHour }) {
  const checkpoints = route?.checkpoints || [];
  const segments = checkpoints.slice(1).map((cp, i) => ({
    level: riskAtHour(cp, forecastHour),
    miles: cp.segment_miles || 0,
    key: i,
  }));

  const totalMiles = segments.reduce((s, seg) => s + seg.miles, 0);

  return (
    <div className="wx2-corridor-wrap">
      <div className="wx2-corridor-head">
        <strong>Route risk corridor</strong>
        <span>at +{forecastHour}h forecast &mdash; each segment = one checkpoint interval</span>
      </div>

      <div className="wx2-corridor" role="img" aria-label={`Risk corridor at +${forecastHour}h`}>
        {segments.map((seg) => (
          <div
            key={seg.key}
            className="wx2-seg"
            title={`${seg.level} · ~${seg.miles} mi`}
            style={{
              flex: Math.max(seg.miles, 0.5),
              background: RISK_COLORS[seg.level] || RISK_COLORS.Unknown,
            }}
          />
        ))}
        {segments.length === 0 && (
          <div className="wx2-seg" style={{ flex: 1, background: RISK_COLORS.Unknown }} />
        )}
      </div>

      <div className="wx2-corridor-legend">
        {[...RISK_ORDER, "Unknown"].map((lvl) => (
          <span key={lvl}>
            <i style={{ background: RISK_COLORS[lvl] }} />
            {lvl}
          </span>
        ))}
      </div>

      <p className="wx2-corridor-note">
        {Math.round(totalMiles)} mi sampled &mdash; grey segments have no forecast at this time and are never treated as Low risk.
      </p>
    </div>
  );
}

/* ── Checkpoint list (updates with forecastHour) ──────────────── */
function CheckpointList({ route, forecastHour, selectedCpNum, onSelectCp }) {
  const checkpoints = route?.checkpoints || [];

  return (
    <div className="wx2-cp-wrap">
      <div className="wx2-cp-head">
        <strong>Checkpoint weather details</strong>
        <span>Showing arrival-time forecast · click a row to highlight on map</span>
      </div>

      <div className="wx2-cp-table" role="table" aria-label="Checkpoint weather">
        <div className="wx2-cp-thead" role="row">
          <span>Location</span>
          <span>Distance</span>
          <span>Est. arrival (UTC)</span>
          <span>Wind</span>
          <span>Rain</span>
          <span>Snow</span>
          <span>Risk</span>
          <span>Forecast</span>
        </div>

        {checkpoints.map((cp) => {
          const wx = cp.weather || {};
          const level = cp.overall_risk || "Unknown";
          const isSelected = selectedCpNum === cp.checkpoint_number;

          /* At-hour entry for the forecast slider column */
          const hourLevel = riskAtHour(cp, forecastHour);
          const hourTitle = `Arrival risk: ${level} · Risk at +${forecastHour}h: ${hourLevel}`;

          return (
            <div
              key={cp.checkpoint_number}
              role="row"
              className={`wx2-cp-row ${!cp.forecast_available ? "wx2-row-unknown" : ""} ${isSelected ? "wx2-row-selected" : ""}`}
              title={hourTitle}
              onClick={() => onSelectCp(isSelected ? null : cp.checkpoint_number)}
              tabIndex={0}
              onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onSelectCp(isSelected ? null : cp.checkpoint_number)}
            >
              <span className="wx2-cp-name">
                <i className="wx2-cp-dot" style={{ background: RISK_COLORS[level] }} />
                {cp.label || `#${cp.checkpoint_number}`}
              </span>
              <span>
                {cp.distance_from_start_miles} mi
                <small className="wx2-cp-km">{(cp.distance_from_start_miles * 1.609).toFixed(1)} km</small>
              </span>
              <span className="wx2-cp-time">{formatUtcTime(cp.estimated_arrival)}</span>

              {cp.forecast_available ? (
                <>
                  <span>{wx.wind_speed_mph} mph</span>
                  <span>{wx.rain_inches} in/hr</span>
                  <span>{wx.snowfall_inches} in/hr</span>
                </>
              ) : (
                <>
                  <span className="wx2-na">—</span>
                  <span className="wx2-na">—</span>
                  <span className="wx2-na">—</span>
                </>
              )}

              <span className={`risk-badge sm ${riskClass(level)}`}>{level}</span>

              <span>
                {cp.forecast_available
                  ? <CheckCircle size={13} className="wx2-ok-icon" title="Forecast available" />
                  : <AlertTriangle size={13} className="wx2-warn-icon" title={cp.weather_reason || "Outside forecast window"} />}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/* ── Main WeatherPanel export ─────────────────────────────────── */
export default function WeatherPanel({ route, forecastHour, onForecastHourChange, departureIso, selectedCpNum, onSelectCp }) {
  const summary    = route ? summarizeRouteAtHour(route, forecastHour) : null;
  const coverage   = coverageInfo(route);

  if (!route) {
    return (
      <div className="wx2-empty">
        <CloudSun size={34} />
        <strong>Weather data will appear here</strong>
        <p>Analyze a route first. Weather conditions are evaluated at checkpoints along your route.</p>
      </div>
    );
  }

  return (
    <div className="wx2-wrap">

      {/* ── A. Weather overview ────────────────────────── */}
      <section className="wx2-section">
        <div className="wx2-section-head">
          <h2>Weather overview</h2>
          <span className="wx2-route-chip">Route {route.route_id}</span>
        </div>

        <div className="wx2-cards">
          <OverviewCard
            icon={<Wind size={18} />}
            label="Max wind speed"
            value={`${summary.maxWind ?? "—"} mph`}
            description="Peak wind speed observed at any checkpoint along the route"
          />
          <OverviewCard
            icon={<CloudRain size={18} />}
            label="Max rainfall"
            value={`${summary.maxPrecip ?? "—"} in/hr`}
            description="Highest hourly rainfall at any checkpoint"
          />
          <OverviewCard
            icon={<Snowflake size={18} />}
            label="Max snowfall"
            value={`${summary.maxSnow ?? "—"} in/hr`}
            description="Snow accumulation rate; higher values increase stopping distance"
          />
          <OverviewCard
            icon={<CloudSun size={18} />}
            label="Dominant risk"
            value={summary.dominantRisk}
            description="Worst risk level across all evaluated checkpoints"
            valueStyle={{ color: RISK_COLORS[summary.dominantRisk] }}
          />
          <OverviewCard
            icon={<Radar size={18} />}
            label="Forecast coverage"
            value={`${coverage.pct}%`}
            description={`${coverage.known} of ${coverage.total} checkpoints have available weather data`}
            valueStyle={{ color: COVERAGE_COLORS[coverage.confidence] }}
          />
        </div>

        {/* Coverage bar */}
        <div className="wx2-cov-bar">
          <div className="wx2-cov-track">
            <div
              className="wx2-cov-fill"
              style={{ width: `${coverage.pct}%`, background: COVERAGE_COLORS[coverage.confidence] }}
            />
          </div>
          <span className={`wx2-cov-label wx2-cov-${coverage.confidence}`}>
            {coverageLabel(coverage.confidence)}
          </span>
        </div>

        {coverage.unknown > 0 && (
          <div className="wx2-notice warn">
            <AlertTriangle size={14} />
            <span>
              <strong>{coverage.unknown} checkpoint{coverage.unknown > 1 ? "s" : ""}</strong> have no
              available forecast data — shown as Unknown and never treated as Low risk.
            </span>
          </div>
        )}

        {route.forecast_window && (
          <div className="wx2-notice info">
            <Info size={14} />
            <span>
              Forecast window: <strong>{formatUtcTime(route.forecast_window.start_utc)}</strong> to{" "}
              <strong>{formatUtcTime(route.forecast_window.end_utc)}</strong>
              {" "}({route.forecast_window.days ?? 7}-day window).
              {departureIso && (
                <> Your departure is {formatUtcTime(departureIso)}{" "}
                ({formatDaysAhead(departureIso)}) — independent of when the forecast was issued.</>
              )}
            </span>
          </div>
        )}
      </section>

      {/* ── B. Interactive forecast timeline ──────────── */}
      <section className="wx2-section">
        <ForecastTimeline
          forecastHour={forecastHour}
          onForecastHourChange={onForecastHourChange}
          route={route}
        />
      </section>

      {/* ── C. Route risk corridor ────────────────────── */}
      <section className="wx2-section">
        <RiskCorridor route={route} forecastHour={forecastHour} />
      </section>

      {/* ── D. Checkpoint timeline table ──────────────── */}
      <section className="wx2-section">
        <CheckpointList
          route={route}
          forecastHour={forecastHour}
          selectedCpNum={selectedCpNum}
          onSelectCp={onSelectCp}
        />
      </section>

    </div>
  );
}
