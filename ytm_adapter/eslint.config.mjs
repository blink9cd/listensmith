// ESLint flat config. `.mjs` so it is parsed as ESM whatever package.json says.
// The presets resolve from THIS project's node_modules; npm's global prefix is
// never on that walk.
import js from "@eslint/js";
import globals from "globals";

// The project's additions to the recommended preset, for all blocks below.
const RULES = {
  eqeqeq: "error",
  "prefer-const": "error",
  "no-var": "error",
};

const EXTENSION_GLOBALS = {
  ...globals.browser,
  ...globals.webextensions,
};

export default [
  js.configs.recommended,
  {
    // Extension modules (background service worker, popup, options, and pure
    // logic under extension/src/) load as ES modules.
    files: ["**/*.js"],
    ignores: ["extension/content.js"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: EXTENSION_GLOBALS,
    },
    rules: RULES,
  },
  {
    // MV3 content scripts injected via manifest.json run as classic scripts.
    files: ["extension/content.js"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "script",
      globals: EXTENSION_GLOBALS,
    },
    rules: RULES,
  },
  {
    // Every `.mjs` here runs under Node: the test suites and this config file.
    files: ["**/*.mjs"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: globals.node,
    },
    rules: RULES,
  },
];
