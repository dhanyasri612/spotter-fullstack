import { Navigation, CloudSun, ShieldCheck } from "lucide-react";

const ITEMS = [
  { id: "planner", label: "Planner",  Icon: Navigation  },
  { id: "weather", label: "Weather",  Icon: CloudSun    },
  { id: "safety",  label: "Safety",   Icon: ShieldCheck },
];

export default function MobileNav({ activeView, onViewChange }) {
  return (
    <nav className="mobile-nav" aria-label="Mobile navigation">
      {ITEMS.map(({ id, label, Icon }) => (
        <button
          key={id}
          type="button"
          className={`mnav-item ${activeView === id ? "active" : ""}`}
          onClick={() => onViewChange(id)}
        >
          <Icon size={21} />
          <span>{label}</span>
        </button>
      ))}
    </nav>
  );
}
