import path from "node:path";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

/* Component tests for the design-system primitives (revamp R1). Dev-only; nothing here ships. */
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  test: {
    environment: "jsdom", include: ["src/**/*.test.tsx"], css: false,
    // coverage: report only, no threshold (Phase 1 baseline; docs/implementation/COVERAGE_BASELINE.md)
    coverage: { provider: "v8", include: ["src/**/*.{ts,tsx}"], exclude: ["src/**/__tests__/**", "src/**/*.d.ts"],
      reporter: ["text-summary", "json-summary"], reportsDirectory: "coverage" },
  },
});
