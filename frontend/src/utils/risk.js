// Shared risk, coverage and formatting helpers for the RouteSafe dashboard.

export const RISK_ORDER = ["Low", "Moderate", "High", "Severe", "No Travel"];

export const RISK_COLORS = {
  Low: "#1FA97A",
  Moderate: "#E4B23B",
  High: "#ED8A3A",
  Severe: "#DF555B",
  "No Travel": "#7C1320",
  Unknown: "#9AA3B2",
};

export const ROUTE_COLORS = ["#386BFF", "#20B8A5", "#8B5CF6"];

export const COVERAGE_COLORS = {
  high: "#1FA97A",
  provisional: "#E4B23B",
  insufficient: "#DF555B",
};

export function riskClass(risk) {
  return (risk || "Unknown").toLowerCase().replace(/\s+/g, "-");
}

// Risk level of a checkpoint at a given forecast hour offset (0-48).
export function hourlyEntry(checkpoint, hour) {
  const entry = (checkpoint.hourly || []).find(
    (item) => item.hour_offset === hour
  );
  if (!entry || entry.status !== "ok") return null;
  return entry;
}

export function riskAtHour(checkpoint, hour) {
  const entry = hourlyEntry(checkpoint, hour);
  if (!entry || !entry.risk) return "Unknown";
  return entry.risk.overall_risk || "Unknown";
}

export function arrivalRisk(checkpoint) {
  return checkpoint.risk?.overall_risk || checkpoint.overall_risk || "Unknown";
}

export function formatDuration(minutes) {
  if (minutes == null) return "—";
  const total = Math.round(minutes);
  const hours = Math.floor(total / 60);
  const mins = total % 60;
  return hours > 0 ? `${hours} h ${mins} min` : `${mins} min`;
}

export function formatUtcTime(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "—";
  // e.g. "Dec 19, 03:00 UTC"
  return date.toLocaleString("en-US", {
    month: "short", day: "numeric",
    hour: "2-digit", minute: "2-digit",
    timeZone: "UTC", hour12: false,
  }) + " UTC";
}

export function formatDaysAhead(iso) {
  if (!iso) return "";
  const diff = (new Date(iso) - Date.now()) / 86400000;
  if (diff < 0) return "";
  if (diff < 1) return "< 1 day ahead";
  return `~${Math.round(diff)} day${Math.round(diff) > 1 ? "s" : ""} ahead`;
}

// Weather coverage derived from backend fields (with defensive fallbacks).
export function coverageInfo(route) {
  const total = route?.checkpoint_count ?? (route?.checkpoints?.length || 0);
  const known = route?.known_checkpoints ?? 0;
  const unknown = route?.unknown_checkpoints ?? Math.max(total - known, 0);
  const pct =
    route?.weather_coverage_pct ?? (total ? Math.round((known / total) * 1000) / 10 : 0);
  const confidence =
    route?.risk_confidence ??
    (pct >= 80 ? "high" : pct >= 40 ? "provisional" : "insufficient");

  return { total, known, unknown, pct, confidence };
}

export function coverageLabel(confidence) {
  if (confidence === "high") return "High confidence";
  if (confidence === "provisional") return "Provisional";
  return "Insufficient data";
}

// Risk distribution counts (Unknown tracked separately from Low).
export function riskDistribution(route) {
  const counts = route?.risk_counts || {};
  return [...RISK_ORDER, "Unknown"].map((level) => ({
    level,
    count: counts[level] ?? 0,
  }));
}

// Mutually exclusive exposure buckets, Unknown reported separately.
export function exposureBuckets(route) {
  return [
    { label: "No Travel", miles: route?.no_travel_miles ?? 0, level: "No Travel" },
    { label: "Severe", miles: route?.severe_miles ?? 0, level: "Severe" },
    { label: "High", miles: route?.high_miles ?? 0, level: "High" },
    { label: "Moderate", miles: route?.moderate_miles ?? 0, level: "Moderate" },
    { label: "Low", miles: route?.low_miles ?? 0, level: "Low" },
    { label: "Unknown", miles: route?.unknown_miles ?? 0, level: "Unknown" },
  ];
}

// Aggregate weather across a route's checkpoints at a forecast hour.
// Only valid hourly samples contribute; unknowns are counted, never zeroed.
export function summarizeRouteAtHour(route, hour) {
  const checkpoints = route?.checkpoints || [];
  let maxWind = null;
  let maxPrecip = null;
  let maxRain = null;
  let maxSnow = null;
  const counts = {};
  let available = 0;

  checkpoints.forEach((checkpoint) => {
    const entry = hourlyEntry(checkpoint, hour);
    if (!entry) return;
    available += 1;
    maxWind = Math.max(maxWind ?? 0, entry.wind_speed_mph ?? 0);
    maxRain = Math.max(maxRain ?? 0, entry.rain_inches ?? 0);
    maxSnow = Math.max(maxSnow ?? 0, entry.snowfall_inches ?? 0);
    maxPrecip = Math.max(
      maxPrecip ?? 0,
      entry.precipitation_inches ?? (entry.rain_inches ?? 0)
    );
    const level = entry.risk?.overall_risk || "Unknown";
    counts[level] = (counts[level] || 0) + 1;
  });

  let dominantRisk = "Unknown";
  [...RISK_ORDER].reverse().forEach((level) => {
    if (counts[level] && dominantRisk === "Unknown") dominantRisk = level;
  });

  return {
    available,
    total: checkpoints.length,
    maxWind,
    maxRain,
    maxSnow,
    maxPrecip,
    dominantRisk,
    counts,
  };
}

// Comparison of the selected route against the other alternatives.
export function compareWithAlternatives(routes, route) {
  const others = (routes || []).filter(
    (item) => item.route_id !== route?.route_id
  );
  const fastest = Math.min(
    ...(routes || []).map((item) => item.duration_minutes ?? Infinity)
  );
  const bestCoverage = Math.max(
    ...(routes || []).map(
      (item) => item.weather_coverage_pct ?? coverageInfo(item).pct
    )
  );
  const durationDelta =
    route?.duration_minutes != null && Number.isFinite(fastest)
      ? Math.round(route.duration_minutes - fastest)
      : null;
  const coverageGap = Math.max(
    0,
    Math.round((bestCoverage - (route?.weather_coverage_pct ?? 0)) * 10) / 10
  );

  return { others, durationDelta, coverageGap, fastest };
}
