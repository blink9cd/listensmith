// ESLint flat config. `.mjs` so it is parsed as ESM whatever package.json says.
// The presets resolve from THIS project's node_modules; npm's global prefix is
// never on that walk.
import js from "@eslint/js";
import globals from "globals";

// The project's additions to the recommended preset, for both blocks below.
const RULES = {
  eqeqeq: "error",
  "prefer-const": "error",
  "no-var": "error",
};

export default [
  js.configs.recommended,
  {
    // The page's files load as <script type="module"> from the relay, so
    // `import` and `export` are the point; left at "script" every one would
    // be a parse error.
    files: ["**/*.js"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: globals.browser,
    },
    rules: RULES,
  },
  {
    // Every `.mjs` here runs under Node: the suites, their helpers, and this
    // file, so the block keys on the extension rather than on file names.
    files: ["**/*.mjs"],
    languageOptions: {
      ecmaVersion: 2022,
      sourceType: "module",
      globals: globals.node,
    },
    rules: RULES,
  },
];
