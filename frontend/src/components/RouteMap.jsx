import { useEffect, useRef, useMemo } from "react";
import {
  MapContainer, TileLayer, Polyline, CircleMarker,
  Tooltip, Popup, useMap,
} from "react-leaflet";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { Map as MapIcon } from "lucide-react";
import { ROUTE_COLORS, RISK_COLORS, arrivalRisk, formatUtcTime, riskAtHour } from "../utils/risk";

/* ── Fix 1: Invalidate map size aggressively ──────────────────────
   The root cause of the grey tile problem is Leaflet calculating its
   container dimensions before the CSS flex layout has settled.
   We invalidate:
   - immediately on mount (timeout 0)
   - after a short paint delay (150 ms)
   - on every ResizeObserver notification
   - whenever the `trigger` prop changes (tab switch, new analysis)
*/
function MapResizer({ trigger }) {
  const map = useMap();

  useEffect(() => {
    const el = map.getContainer();
    const go = () => { map.invalidateSize({ animate: false, pan: false }); };

    // Fire immediately so the first render is correct
    go();
    const t1 = setTimeout(go, 0);
    const t2 = setTimeout(go, 150);
    const t3 = setTimeout(go, 500); // catch slow CSS transitions

    const obs = new ResizeObserver(go);
    obs.observe(el);

    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
      clearTimeout(t3);
      obs.disconnect();
    };
  }, [map, trigger]); // re-run when tab becomes visible

  return null;
}

function FitBounds({ positions }) {
  const map = useMap();
  const prev = useRef("");

  useEffect(() => {
    if (!positions.length) return;
    // Only re-fit when the route actually changes
    const key = positions.map((p) => p.join(",")).join("|");
    if (key === prev.current) return;
    prev.current = key;
    try {
      const bounds = L.latLngBounds(positions);
      if (bounds.isValid()) {
        map.fitBounds(bounds, { padding: [44, 44], animate: false });
      }
    } catch {
      // ignore invalid bounds
    }
  }, [map, positions]);

  return null;
}

/* ── Checkpoint popup ───────────────────────────────────────────── */
function CPPopup({ cp, forecastHour }) {
  const wx = cp.weather || {};
  const level = arrivalRisk(cp);
  const hourLevel = riskAtHour(cp, forecastHour);

  return (
    <div className="cp-pop">
      <div className="cp-pop-title">
        <strong>{cp.label || `Checkpoint ${cp.checkpoint_number}`}</strong>
        <span className={`cp-pop-badge risk-badge sm ${level.toLowerCase().replace(/\s+/g, "-")}`}>{level}</span>
      </div>
      <div className="cp-pop-row"><span className="cp-pop-k">Distance</span><span>{cp.distance_from_start_miles} mi</span></div>
      <div className="cp-pop-row"><span className="cp-pop-k">Arrival (UTC)</span><span>{formatUtcTime(cp.estimated_arrival)}</span></div>
      {wx.status === "ok" ? (
        <>
          <div className="cp-pop-row"><span className="cp-pop-k">Wind</span><span>{wx.wind_speed_mph} mph</span></div>
          <div className="cp-pop-row"><span className="cp-pop-k">Rain</span><span>{wx.rain_inches} in/hr</span></div>
          <div className="cp-pop-row"><span className="cp-pop-k">Snow</span><span>{wx.snowfall_inches} in/hr</span></div>
          <div className="cp-pop-row"><span className="cp-pop-k">Forecast at</span><span>{formatUtcTime(wx.forecast_time)}</span></div>
        </>
      ) : (
        <div className="cp-pop-warn">
          No forecast — {cp.weather_reason || "arrival outside forecast window"}
        </div>
      )}
      {forecastHour > 0 && (
        <div className="cp-pop-row cp-pop-hour">
          <span className="cp-pop-k">At +{forecastHour}h</span>
          <span className={`cp-pop-badge risk-badge sm ${hourLevel.toLowerCase().replace(/\s+/g, "-")}`}>{hourLevel}</span>
        </div>
      )}
    </div>
  );
}

/* ── Map legend ─────────────────────────────────────────────────── */
function Legend({ routes }) {
  return (
    <div className="map-legend">
      <span className="map-legend-title">Risk</span>
      {["Low","Moderate","High","Severe","No Travel","Unknown"].map((lvl) => (
        <span key={lvl}><i style={{ background: RISK_COLORS[lvl] }} />{lvl}</span>
      ))}
      {routes.length > 0 && (
        <>
          <span className="map-legend-sep" />
          {routes.map((r, i) => (
            <span key={r.route_id}>
              <i className="legend-line" style={{ background: ROUTE_COLORS[i % ROUTE_COLORS.length] }} />
              Route {r.route_id}
            </span>
          ))}
        </>
      )}
    </div>
  );
}

/* ── Main component ─────────────────────────────────────────────── */
export default function RouteMap({
  analysis,
  routes,
  selectedRouteId,
  onSelectRoute,
  forecastHour,
  variant = "planner",
  selectedCpNum,
  onSelectCp,
}) {
  const sel = useMemo(
    () => routes.find((r) => r.route_id === selectedRouteId) || routes[0],
    [routes, selectedRouteId]
  );

  const lines = useMemo(
    () =>
      routes.map((r) => ({
        route: r,
        positions: (r.geometry?.coordinates || []).map(([lng, lat]) => [lat, lng]),
      })),
    [routes]
  );

  const fitPos = useMemo(
    () => (sel?.geometry?.coordinates || []).map(([lng, lat]) => [lat, lng]),
    [sel]
  );

  // Risk corridor along the selected route — updates when forecastHour changes
  const riskSegs = useMemo(() => {
    if (!sel) return [];
    const cps = sel.checkpoints || [];
    return cps.slice(1).map((cp, i) => ({
      positions: [
        [cps[i].latitude, cps[i].longitude],
        [cp.latitude, cp.longitude],
      ],
      level: riskAtHour(cp, forecastHour),
      miles: cp.segment_miles,
      cpNum: cp.checkpoint_number,
    }));
  }, [sel, forecastHour]);

  // Trigger string — changes whenever something that should re-fit the map changes
  const trigger = `${variant}-${analysis?.recommended_route_id ?? "none"}-${selectedRouteId ?? "none"}`;

  if (!analysis || !sel) {
    return (
      <div className={`map-shell empty v-${variant}`}>
        <div className="map-empty">
          <div className="map-empty-icon"><MapIcon size={28} /></div>
          <strong>Map will appear here</strong>
          <span>Analyze a trip to view route alternatives, checkpoints, and weather risk.</span>
        </div>
      </div>
    );
  }

  return (
    <div className={`map-shell v-${variant}`}>
      <MapContainer
        center={[39.5, -98.35]}
        zoom={4}
        scrollWheelZoom
        className="map-canvas"
        // key forces a fresh mount when the variant changes, preventing
        // any stale size calculation from a hidden container
        key={variant}
      >
        <TileLayer
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          maxZoom={19}
        />

        <MapResizer trigger={trigger} />
        <FitBounds positions={fitPos} />

        {/* All route lines (non-selected routes shown dimmed) */}
        {lines.map(({ route, positions }) => {
          const idx = routes.indexOf(route);
          const isSel = route.route_id === sel.route_id;
          return (
            <Polyline
              key={`rl-${route.route_id}`}
              positions={positions}
              pathOptions={{
                color: ROUTE_COLORS[idx % ROUTE_COLORS.length],
                weight: isSel ? 5 : 2.5,
                opacity: isSel ? 0.9 : 0.35,
                dashArray: isSel ? undefined : "8 6",
              }}
              eventHandlers={{ click: () => onSelectRoute(route.route_id) }}
            >
              <Tooltip sticky>
                Route {route.route_id} · {route.distance_miles} mi — click to select
              </Tooltip>
            </Polyline>
          );
        })}

        {/* Risk corridor overlay on selected route */}
        {riskSegs.map((seg, i) => (
          <Polyline
            key={`rs-${i}`}
            positions={seg.positions}
            pathOptions={{
              color: RISK_COLORS[seg.level] || RISK_COLORS.Unknown,
              weight: 8,
              opacity: 0.78,
              lineCap: "round",
              lineJoin: "round",
            }}
          >
            <Tooltip sticky>
              {seg.level} risk · ~{seg.miles} mi
              {forecastHour > 0 ? ` (at +${forecastHour}h)` : " (at arrival)"}
            </Tooltip>
          </Polyline>
        ))}

        {/* Checkpoint markers */}
        {(sel.checkpoints || []).map((cp) => {
          const isSel = selectedCpNum === cp.checkpoint_number;
          const level = arrivalRisk(cp);
          const isOriginDest = !!cp.label;

          return (
            <CircleMarker
              key={`cp-${cp.checkpoint_number}`}
              center={[cp.latitude, cp.longitude]}
              radius={isSel ? 12 : isOriginDest ? 10 : 7}
              pathOptions={{
                color: isSel ? "#1D4ED8" : "#ffffff",
                weight: isSel ? 3 : 2,
                fillColor: RISK_COLORS[level] || RISK_COLORS.Unknown,
                fillOpacity: 1,
              }}
              eventHandlers={{
                click: () => onSelectCp && onSelectCp(isSel ? null : cp.checkpoint_number),
              }}
            >
              <Popup minWidth={240} maxWidth={300}>
                <CPPopup cp={cp} forecastHour={forecastHour} />
              </Popup>
              <Tooltip>
                {cp.label || `Checkpoint ${cp.checkpoint_number}`} · {level}
              </Tooltip>
            </CircleMarker>
          );
        })}

        {/* Origin marker */}
        <CircleMarker
          center={[analysis.request.origin[1], analysis.request.origin[0]]}
          radius={12}
          pathOptions={{
            color: "#ffffff",
            weight: 3,
            fillColor: "#059669",
            fillOpacity: 1,
          }}
        >
          <Tooltip permanent direction="top" offset={[0, -12]}>Origin</Tooltip>
        </CircleMarker>

        {/* Destination marker */}
        <CircleMarker
          center={[
            analysis.request.destination[1],
            analysis.request.destination[0],
          ]}
          radius={12}
          pathOptions={{
            color: "#ffffff",
            weight: 3,
            fillColor: "#7C1320",
            fillOpacity: 1,
          }}
        >
          <Tooltip permanent direction="top" offset={[0, -12]}>Destination</Tooltip>
        </CircleMarker>
      </MapContainer>

      <Legend routes={routes} />
    </div>
  );
}
