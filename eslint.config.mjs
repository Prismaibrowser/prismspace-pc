import { defineConfig, globalIgnores } from 'eslint/config';
import nextVitals from 'eslint-config-next/core-web-vitals';

const eslintConfig = defineConfig([
  ...nextVitals,
  {
    rules: {
      '@next/next/no-img-element': 'warn',
      // Project targets React 18 without React Compiler; disable v7 compiler-only rules
      // that were not part of eslint-config-next@14.
      'react-hooks/set-state-in-effect': 'off',
      'react-hooks/immutability': 'off',
      'react-hooks/purity': 'off',
      'react-hooks/preserve-manual-memoization': 'off',
      'react-hooks/refs': 'off',
    },
  },
  globalIgnores([
    '.next/**',
    'out/**',
    'build/**',
    'next-env.d.ts',
    'public/sqlite/**',
    'diagrams/**',
    'model/**',
    'backend/**',
    '.desktop-build/**',
    '.desktop-python/**',
    '.typed-decision-venv/**',
    '.typed-decision-checkpoints/**',
    'desktop/**',
    'src-tauri/**',
  ]),
]);

export default eslintConfig;
