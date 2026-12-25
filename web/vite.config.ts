import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the API runs next to this server. In production both come from one address.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": "http://localhost:8000", "/mcp": "http://localhost:8000" },
    fs: { allow: [".."] }, // the proof page shows the files in evals/results
  },
});
