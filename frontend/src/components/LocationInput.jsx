/**
 * Location autocomplete.
 *
 * Correctness rules:
 * - Calling onSelect(null) on every keystroke prevents stale place selections
 *   when the user edits the text after choosing a suggestion.
 * - Suggestions are cleared on each keystroke to avoid showing stale results.
 * - Short queries (< 2 chars) and re-entries that match the current selection
 *   do not trigger new API calls.
 * - Country and region are always shown in the dropdown so ambiguous city
 *   names (e.g. Portland, OR vs Portland, ME vs Portland, IN) are distinguishable.
 */
import { useEffect, useState } from "react";
import { MapPin, Loader2, Check } from "lucide-react";
import { searchLocation } from "../services/api";

export default function LocationInput({
  label,
  value,
  onChange,
  selected,
  onSelect,
  placeholder,
}) {
  const [suggestions, setSuggestions] = useState([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    // Don't search when the value matches the currently selected place name
    if (value.trim().length < 2 || selected?.name === value) {
      return;
    }

    let alive = true;
    const t = setTimeout(async () => {
      try {
        setBusy(true);
        setErr("");
        const res = await searchLocation(value);
        if (alive) setSuggestions(res || []);
      } catch {
        if (alive) setErr("Search failed — check your connection.");
      } finally {
        if (alive) setBusy(false);
      }
    }, 450);

    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [value, selected]);

  function handleChange(e) {
    // Clear both suggestions and the stale selection on every keystroke
    setSuggestions([]);
    onChange(e.target.value);
    onSelect(null);
  }

  function handleSelect(place) {
    onChange(place.name);
    onSelect(place);
    setSuggestions([]);
    setErr("");
  }

  const locationMeta = selected
    ? [selected.admin1, selected.country].filter(Boolean).join(", ")
    : null;

  return (
    <div className="loc-wrap">
      <label className="loc-label-text">{label}</label>
      <div className={`loc-box ${selected ? "loc-confirmed" : ""}`}>
        <MapPin size={15} className="loc-pin" />
        <input
          className="loc-input"
          value={value}
          onChange={handleChange}
          placeholder={placeholder}
          autoComplete="off"
          aria-label={label}
          aria-autocomplete="list"
          aria-expanded={suggestions.length > 0}
        />
        {busy && !selected && <Loader2 size={14} className="spin loc-spin" />}
        {selected && !busy && (
          <span title={locationMeta || undefined}>
            <Check size={14} className="loc-ok" />
          </span>
        )}
      </div>

      {/* Show region/country for the confirmed selection */}
      {selected && locationMeta && (
        <span className="loc-confirmed-sub">{locationMeta}</span>
      )}

      {err && <p className="loc-err">{err}</p>}

      {suggestions.length > 0 && !selected && (
        <ul className="loc-dropdown" role="listbox" aria-label={`${label} suggestions`}>
          {suggestions.map((place, i) => {
            const meta = [place.admin1, place.country].filter(Boolean).join(", ");
            return (
              <li key={`${place.latitude}-${place.longitude}-${i}`} role="option">
                <button
                  type="button"
                  className="loc-option"
                  onClick={() => handleSelect(place)}
                >
                  <MapPin size={13} className="loc-option-pin" />
                  <span>
                    <strong>{place.name}</strong>
                    {meta && <small>{meta}</small>}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
