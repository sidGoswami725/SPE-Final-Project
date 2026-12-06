import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

// The frontend calls the backend on the same origin (/api, /health, /version), as nginx will in
// production. In development Vite forwards those paths to FastAPI.
// BACKEND_URL overrides the target (default: the local uvicorn server).
export default defineConfig(({ mode }) => {
  const target = loadEnv(mode, process.cwd(), "").BACKEND_URL || "http://127.0.0.1:8000";
  const proxy = Object.fromEntries(
    ["/api", "/health", "/version"].map((path) => [path, { target, changeOrigin: true }]),
  );
  return {
    plugins: [react()],
    server: { proxy },
    preview: { proxy },
  };
});
