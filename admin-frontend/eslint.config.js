import js from '@eslint/js';
import globals from 'globals';
import pluginVue from 'eslint-plugin-vue';
import pluginQuasar from '@quasar/app-vite/eslint';
import { defineConfigWithVueTs, vueTsConfigs } from '@vue/eslint-config-typescript';
import prettierSkipFormatting from '@vue/eslint-config-prettier/skip-formatting';

/**
 * Dates and numbers shown to people go through the @app/utils formatters:
 * business dates are days of the shop (Pacific/Tahiti), not of UTC or of the
 * browser, and numbers follow the interface language, not the browser's.
 * Applied to scripts (`no-restricted-syntax`) and templates
 * (`vue/no-restricted-syntax`).
 */
const formattingBans = [
  {
    selector:
      "CallExpression[callee.property.name='slice'][callee.object.callee.property.name='toISOString']",
    message:
      'toISOString().slice() is the UTC day (the next day in Tahiti from 14:00): use todayLocal() or dayBounds() from @app/utils.',
  },
  {
    selector: "CallExpression[callee.property.name='toLocaleDateString']",
    message:
      "toLocaleDateString() shows the browser's day, not the shop's: use formatDate() or formatLongDate() from @app/utils.",
  },
  {
    selector: "CallExpression[callee.property.name='toLocaleTimeString']",
    message:
      "toLocaleTimeString() shows the browser's time, not the shop's: use formatDateTime() from @app/utils.",
  },
  {
    selector:
      "CallExpression[callee.property.name='toLocaleString'][callee.object.type='NewExpression'][callee.object.callee.name='Date']",
    message:
      "Date#toLocaleString() shows the browser's time, not the shop's: use formatDateTime() from @app/utils.",
  },
  {
    selector:
      "CallExpression[callee.property.name='toLocaleString']:matches([arguments.length=0], [arguments.0.type='Identifier'][arguments.0.name='undefined'])",
    message:
      'toLocaleString() without a locale follows the browser, not the interface: use formatNumber(), formatPercent() or formatMoney() from @app/utils.',
  },
];

export default defineConfigWithVueTs(
  {
    /**
     * Ignore the following files.
     * Please note that pluginQuasar.configs.recommended() already ignores
     * the "node_modules" folder for you (and all other Quasar project
     * relevant folders and files).
     *
     * ESLint requires "ignores" key to be the only one in this object
     */
    // ignores: []
  },

  pluginQuasar.configs.recommended(),
  js.configs.recommended,

  /**
   * https://eslint.vuejs.org
   *
   * pluginVue.configs.base
   *   -> Settings and rules to enable correct ESLint parsing.
   * pluginVue.configs[ 'flat/essential']
   *   -> base, plus rules to prevent errors or unintended behavior.
   * pluginVue.configs["flat/strongly-recommended"]
   *   -> Above, plus rules to considerably improve code readability and/or dev experience.
   * pluginVue.configs["flat/recommended"]
   *   -> Above, plus rules to enforce subjective community defaults to ensure consistency.
   */
  pluginVue.configs['flat/essential'],

  {
    files: ['**/*.ts', '**/*.vue'],
    rules: {
      '@typescript-eslint/consistent-type-imports': ['error', { prefer: 'type-imports' }],
    },
  },
  // https://github.com/vuejs/eslint-config-typescript
  vueTsConfigs.recommendedTypeChecked,

  {
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',

      globals: {
        ...globals.browser,
        ...globals.node, // SSR, Electron, config files
        process: 'readonly', // process.env.*
        ga: 'readonly', // Google Analytics
        cordova: 'readonly',
        Capacitor: 'readonly',
        chrome: 'readonly', // BEX related
        browser: 'readonly', // BEX related
      },
    },

    // add your custom rules here
    rules: {
      'prefer-promise-reject-errors': 'off',

      // allow debugger during development only
      'no-debugger': process.env.NODE_ENV === 'production' ? 'error' : 'off',

      'no-restricted-syntax': ['error', ...formattingBans],
      'vue/no-restricted-syntax': ['error', ...formattingBans],
    },
  },

  {
    files: ['src-pwa/custom-service-worker.ts'],
    languageOptions: {
      globals: {
        ...globals.serviceworker,
      },
    },
  },

  prettierSkipFormatting,
);
