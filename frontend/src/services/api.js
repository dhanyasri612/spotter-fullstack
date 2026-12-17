import axios from "axios";

// The backend base URL can be overridden for deployments without touching
// application code. No API keys are ever sent to or stored in the frontend.
const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000/api";

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    "Content-Type": "application/json",
  },
  timeout: 120000,
});

// Search for matching geographic locations.
export const searchLocation = async (query) => {
  const response = await api.get("/geocode/", {
    params: { q: query },
  });
  return response.data.results;
};

// Analyze routes using the Django backend.
export const analyzeRoutes = async (tripData) => {
  const response = await api.post("/analyze-routes/", tripData);
  return response.data;
};

// Probe backend availability for the system status indicator.
export const checkHealth = async () => {
  const response = await api.get("/health/");
  return response.data;
};

export default api;
