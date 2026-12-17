import { useEffect, useMemo, useState } from "react";
import { Loader2 } from "lucide-react";
import AppHeader     from "./components/AppHeader";
import MobileNav     from "./components/MobileNav";
import TripPlanner   from "./components/TripPlanner";
import WeatherPage   from "./components/WeatherPage";
import RouteMap      from "./components/RouteMap";
import SafetyPanel   from "./components/SafetyPanel";
import { analyzeRoutes, checkHealth } from "./services/api";
import "./App.css";

export default function App() {
  const [view, setView] = useState("planner");

  // Trip inputs
  const [origin, setOrigin]                     = useState("");
  const [destination, setDestination]           = useState("");
  const [originPlace, setOriginPlace]           = useState(null);
  const [destinationPlace, setDestinationPlace] = useState(null);
  const [departure, setDeparture]               = useState("");
  const [loadWeight, setLoadWeight]             = useState("25000");
  const [interval, setIntervalState]            = useState("25");

  // Analysis state
  const [forecastHour, setForecastHour]           = useState(0);
  const [loading, setLoading]                     = useState(false);
  const [error, setError]                         = useState("");
  const [analysis, setAnalysis]                   = useState(null);
  const [selectedRouteId, setSelectedRouteId]     = useState(null);
  const [selectedCpNum, setSelectedCpNum]         = useState(null);
  const [online, setOnline]                       = useState(null);

  const routes = useMemo(() => analysis?.routes || [], [analysis]);

  const recommendedRoute = useMemo(
    () => routes.find((r) => r.route_id === analysis?.recommended_route_id) || routes[0] || null,
    [routes, analysis]
  );

  const selectedRoute = useMemo(
    () => routes.find((r) => r.route_id === selectedRouteId) || recommendedRoute,
    [routes, selectedRouteId, recommendedRoute]
  );

  useEffect(() => {
  let alive = true;

  const checkBackend = async () => {
    try {
      await checkHealth();
      if (alive) setOnline(true);
    } catch (error) {
      if (alive) setOnline(false);
    }
  };

  // Check immediately when the app loads
  checkBackend();

  // Retry every 15 seconds
  const intervalId = setInterval(checkBackend, 15000);

  return () => {
    alive = false;
    clearInterval(intervalId);
  };
}, []);

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");

    if (!originPlace || !destinationPlace) {
      setError("Please select both origin and destination from the suggestions.");
      return;
    }
    if (!departure) { setError("Please select a departure date and time."); return; }

    const weight = Number(loadWeight);
    if (!Number.isFinite(weight) || weight < 0) { setError("Please enter a valid load weight."); return; }

    const depDate = new Date(departure);
    if (Number.isNaN(depDate.getTime())) { setError("Please enter a valid departure date and time."); return; }

    try {
      setLoading(true);
      setAnalysis(null);
      setSelectedCpNum(null);
      const response = await analyzeRoutes({
        origin:         [originPlace.longitude, originPlace.latitude],
        destination:    [destinationPlace.longitude, destinationPlace.latitude],
        departure_time: depDate.toISOString(),
        load_weight_lb: weight,
        interval_miles: Number(interval),
      });
      if (response.status !== "success") throw new Error(response.message || "Route analysis failed.");
      setAnalysis(response.data);
      setSelectedRouteId(response.data.recommended_route_id);
      setForecastHour(0);
    } catch (err) {
      const detail = err.response?.data?.message || err.response?.data?.errors || err.message || "Unable to analyze routes. Please try again.";
      setError(typeof detail === "string" ? detail : JSON.stringify(detail));
    } finally {
      setLoading(false);
    }
  }

  const analysisStatus = loading
    ? { label: "Analyzing…", tone: "loading" }
    : analysis
      ? { label: `${routes.length} route${routes.length === 1 ? "" : "s"} ready`, tone: "done" }
      : { label: "Idle", tone: "idle" };

  const mapProps = {
    analysis, routes,
    selectedRouteId: selectedRoute?.route_id,
    onSelectRoute: setSelectedRouteId,
    forecastHour,
    selectedCpNum,
    onSelectCp: setSelectedCpNum,
  };

  return (
    <div className="rs-app">
      <AppHeader
        activeView={view}
        onViewChange={setView}
        online={online}
        analysisStatus={analysisStatus}
      />

      <main className="rs-main">

        {/* ── ROUTE PLANNER ─────────────────────────────── */}
        {view === "planner" && (
          <div className="planner-layout">
            {/* Left panel: form + route cards */}
            <TripPlanner
              origin={origin} destination={destination}
              originPlace={originPlace} destinationPlace={destinationPlace}
              departure={departure} loadWeight={loadWeight} interval={interval}
              onOriginChange={setOrigin} onDestinationChange={setDestination}
              onOriginSelect={setOriginPlace} onDestinationSelect={setDestinationPlace}
              onDepartureChange={setDeparture} onLoadWeightChange={setLoadWeight}
              onIntervalChange={setIntervalState}
              onSubmit={handleSubmit} loading={loading} error={error}
              analysis={analysis}
              selectedRouteId={selectedRoute?.route_id}
              onSelectRoute={setSelectedRouteId}
            />

            {/* Right: full-height map */}
            <div className="planner-map-col">
              {loading && (
                <div className="analyzing-banner">
                  <Loader2 size={14} className="spin" />
                  <span>Analyzing routes, sampling weather checkpoints, and calculating risk…</span>
                </div>
              )}
              <RouteMap {...mapProps} variant="planner" />
            </div>
          </div>
        )}

        {/* ── WEATHER INTELLIGENCE ──────────────────────── */}
        {view === "weather" && (
          <WeatherPage
            analysis={analysis}
            routes={routes}
            selectedRouteId={selectedRoute?.route_id}
            onSelectRoute={setSelectedRouteId}
            forecastHour={forecastHour}
            onForecastHourChange={setForecastHour}
            selectedCpNum={selectedCpNum}
            onSelectCp={setSelectedCpNum}
          />
        )}

        {/* ── SAFETY ANALYTICS ─────────────────────────── */}
        {view === "safety" && (
          <div className="safety-layout">
            <SafetyPanel analysis={analysis} route={selectedRoute} />
          </div>
        )}

      </main>

      <footer className="rs-footer">
        <span>Spotter RouteSafe</span>
        <span>Weather-aware routing · Load-sensitive risk assessment</span>
      </footer>

      <MobileNav activeView={view} onViewChange={setView} />
    </div>
  );
}
