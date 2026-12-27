// Frontend lint (docs/engineering-quality/FRONTEND_LINTING_GUIDE.md). Run: npm run lint
//
// Errors fail CI. The warnings below are existing, reviewed patterns kept visible; `npm run lint` passes
// --max-warnings with today's count, so new warnings fail CI too (lower the number as they are fixed).
import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import tseslint from "typescript-eslint";

// React Compiler checks added in eslint-plugin-react-hooks 7. The project does not use the React Compiler; what they
// report today was reviewed (the latest-callback ref pattern, settings written back to the site object after a save,
// loading state set in effects) and is not a defect, so they warn instead of failing.
const COMPILER_RULES = ["static-components", "use-memo", "void-use-memo", "preserve-manual-memoization",
  "incompatible-library", "immutability", "globals", "refs", "set-state-in-effect", "error-boundaries", "purity",
  "set-state-in-render", "unsupported-syntax", "config", "gating"];

export default tseslint.config(
  { ignores: ["dist", "coverage", "node_modules"] },
  {
    files: ["**/*.{ts,tsx}"],
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    languageOptions: { ecmaVersion: 2021, globals: globals.browser },
    plugins: { "react-hooks": reactHooks, "react-refresh": reactRefresh },
    rules: {
      ...reactHooks.configs.recommended.rules,
      ...Object.fromEntries(COMPILER_RULES.map((r) => [`react-hooks/${r}`, "warn"])),
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
      // 127 existing `any`s (57 of them `catch (e: any)`); remediation plan in the guide
      "@typescript-eslint/no-explicit-any": "warn",
      // `_`-prefixed parameters are deliberately unused, as tsc's noUnusedParameters already allows
      "@typescript-eslint/no-unused-vars": ["error", { argsIgnorePattern: "^_", varsIgnorePattern: "^_" }],
    },
  },
);
