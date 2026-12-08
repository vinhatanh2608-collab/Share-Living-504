import tseslint from "typescript-eslint";

export default [
  { ignores: ["dist/**", "src-tauri/**", "node-compile-cache/**"] },
  {
    files: ["**/*.{js,mjs,cjs,ts,tsx}"],
    languageOptions: { parser: tseslint.parser },
    rules: {
      "no-debugger": "error",
      "no-dupe-keys": "error",
      "no-unreachable": "error",
      "no-unsafe-finally": "error",
    },
  },
];
