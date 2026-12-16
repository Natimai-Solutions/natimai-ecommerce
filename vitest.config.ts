import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const path = (relative: string) => fileURLToPath(new URL(relative, import.meta.url));

const ui = { "@app/ui": path("./shared/ui/src") };

// Unit tests of the shared engine (@app/utils: currency / format / date
// helpers, @app/ui guards) and the pure TS of both apps; the coverage badge
// counts @app/utils only. One project per app: each resolves `@/…` to its own
// `src`, so an admin module importing `@/composables/…` is the admin's, not
// the storefront's.
export default defineConfig({
  test: {
    projects: [
      {
        resolve: { alias: ui },
        test: { name: "shared", include: ["shared/**/src/**/*.test.ts"] },
      },
      {
        // The storefront stores import their neighbours by `@/…`; their tests
        // replace (vi.mock) the modules that reach the network.
        resolve: { alias: { ...ui, "@": path("./frontend/src") } },
        test: { name: "frontend", include: ["frontend/src/**/*.test.ts"] },
      },
      {
        resolve: { alias: { ...ui, "@": path("./admin-frontend/src") } },
        test: { name: "admin", include: ["admin-frontend/src/**/*.test.ts"] },
      },
    ],
    coverage: {
      provider: "v8",
      reporter: ["text", "json-summary", "json"],
      reportsDirectory: "./coverage",
      include: ["shared/utils/src/**/*.ts"],
      exclude: ["**/*.test.ts", "**/index.ts", "shared/utils/src/i18n/**"],
    },
  },
});
