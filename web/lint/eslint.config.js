// Lint config for web/src. Run it from the web folder: see the "lint" script.
// TypeScript 6 and the linter come from web/lint/node_modules.
// The types of the application come from web/node_modules through web/tsconfig.json.
import { fileURLToPath } from "node:url";
import { defineConfig } from "eslint/config";
import jsxA11y from "eslint-plugin-jsx-a11y";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

const webDir = fileURLToPath(new URL("..", import.meta.url));

export default defineConfig(
  { files: ["src/**/*.{ts,tsx}"] },
  tseslint.configs.recommendedTypeChecked,
  jsxA11y.flatConfigs.strict,
  reactHooks.configs.flat.recommended,
  {
    languageOptions: {
      parserOptions: {
        project: "./tsconfig.json",
        tsconfigRootDir: webDir,
      },
    },
    rules: {
      "@typescript-eslint/no-floating-promises": "error",
      "@typescript-eslint/no-misused-promises": "error",
      // The project marks an unused argument with a leading underscore.
      "@typescript-eslint/no-unused-vars": [
        "error",
        { argsIgnorePattern: "^_", caughtErrorsIgnorePattern: "^_" },
      ],
    },
  },
  {
    // A test double for fetch or for an API must return a promise.
    // An async function without await is the shortest way to do this.
    files: ["src/**/*.test.{ts,tsx}", "src/**/test-utils.tsx"],
    rules: { "@typescript-eslint/require-await": "off" },
  },
);
