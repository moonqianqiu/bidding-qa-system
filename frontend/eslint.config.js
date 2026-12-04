import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

// 只启用 React Hooks 的两条经典规则：rules-of-hooks（错误）+ exhaustive-deps（告警）。
// 不叠加 js/ts recommended，避免把历史风格问题一次性放大成不可合入的红门禁。
export default [
  { ignores: ["dist/**", "node_modules/**"] },
  {
    files: ["src/**/*.{ts,tsx}"],
    languageOptions: {
      parser: tseslint.parser,
      parserOptions: {
        ecmaVersion: "latest",
        sourceType: "module",
        ecmaFeatures: { jsx: true },
      },
    },
    plugins: { "react-hooks": reactHooks },
    rules: {
      "react-hooks/rules-of-hooks": "error",
      "react-hooks/exhaustive-deps": "warn",
    },
  },
];
