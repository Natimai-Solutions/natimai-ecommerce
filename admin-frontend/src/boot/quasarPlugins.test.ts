/**
 * Guard: every Quasar plugin the code calls is loaded in `quasar.config.ts`.
 * Without its plugin, `$q.notify(…)` / `$q.dialog(…)` throws or does nothing,
 * and the confirmations of the AI help were lost that way (12/2026).
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC = join(__dirname, '..');
const CONFIG = readFileSync(join(SRC, '../quasar.config.ts'), 'utf8');

/** `$q.<method>` (or `useQuasar().<method>`) → the plugin it needs. */
const PLUGINS: Record<string, string> = {
  notify: 'Notify',
  dialog: 'Dialog',
  loading: 'Loading',
  localStorage: 'LocalStorage',
  sessionStorage: 'SessionStorage',
  cookies: 'Cookies',
  bottomSheet: 'BottomSheet',
  loadingBar: 'LoadingBar',
};

function walk(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) walk(full, out);
    else if (/\.(vue|ts)$/.test(entry) && !entry.endsWith('.test.ts')) out.push(full);
  }
  return out;
}

const loaded = new Set(
  [...(/plugins:\s*\[([^\]]*)\]/.exec(CONFIG)?.[1] ?? '').matchAll(/'(\w+)'/g)].map((m) => m[1]),
);

describe('Quasar plugins', () => {
  it('loads every plugin the code calls', () => {
    const missing: string[] = [];
    for (const file of walk(SRC)) {
      const text = readFileSync(file, 'utf8');
      for (const [method, plugin] of Object.entries(PLUGINS)) {
        if (new RegExp(`\\$q\\.${method}\\b|useQuasar\\(\\)\\.${method}\\b`).test(text)) {
          if (!loaded.has(plugin)) missing.push(`${relative(SRC, file)}: ${plugin}`);
        }
      }
    }
    expect(missing).toEqual([]);
  });
});
