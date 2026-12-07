import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const apiTarget = "http://127.0.0.1:8001";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/auth": apiTarget,
      "/orders": apiTarget,
      "/products": apiTarget,
      "/customers": apiTarget,
      "/reports": apiTarget,
      "/approvals": apiTarget,
      "/audit-log": apiTarget,
      "/chat": apiTarget,
    },
  },
});
