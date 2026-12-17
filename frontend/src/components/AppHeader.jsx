import { Truck, Activity, Loader2, Wifi, WifiOff } from "lucide-react";

const NAV = [
  { id: "planner", label: "Route Planner" },
  { id: "weather", label: "Weather Intelligence" },
  { id: "safety",  label: "Safety Analytics"  },
];

export default function AppHeader({ activeView, onViewChange, online, analysisStatus }) {
  return (
    <header className="app-header">
      {/* Brand */}
      <a
        className="hdr-brand"
        role="button"
        tabIndex={0}
        onClick={() => onViewChange("planner")}
        onKeyDown={(e) => e.key === "Enter" && onViewChange("planner")}
      >
        <span className="hdr-logo"><Truck size={17} /></span>
        <span className="hdr-brand-name">RouteSafe</span>
      </a>

      {/* Primary nav */}
      <nav className="hdr-nav" aria-label="Main navigation">
        {NAV.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            className={`hdr-nav-item ${activeView === id ? "active" : ""}`}
            onClick={() => onViewChange(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      {/* Status indicators */}
      <div className="hdr-right">
        <span className={`hdr-pill ${online === false ? "offline" : online ? "online" : "pending"}`}>
          {online === false ? <WifiOff size={12} /> : <Wifi size={12} />}
          <span>{online === null ? "Connecting" : online ? "Connected" : "Offline"}</span>
        </span>

        {analysisStatus.tone !== "idle" && (
          <span className={`hdr-pill analysis-${analysisStatus.tone}`}>
            {analysisStatus.tone === "loading"
              ? <Loader2 size={12} className="spin" />
              : <Activity size={12} />}
            <span>{analysisStatus.label}</span>
          </span>
        )}
      </div>
    </header>
  );
}
