import { currentLocale } from '@/i18n/global';

import en from './en.json';
import fr from './fr.json';

/**
 * Names and help texts of the settings, their categories and the modules.
 *
 * The API names them in English; the back office translates them here, by
 * key (`backend/app/tests/test_settings_catalog_texts.py` keeps both sides
 * together: a setting added to the backend without its two entries fails
 * there). Plain dictionaries rather than vue-i18n messages: these texts hold
 * `{`, `|` and `@`, which the message syntax would interpret.
 */
interface Text {
  label: string;
  description?: string;
}

interface Catalogue {
  categories: Record<string, { label: string; hint: string }>;
  settings: Record<string, Text>;
  modules: Record<string, Text>;
  module_groups: Record<string, string>;
  units: Record<string, string>;
}

const CATALOGUES: Record<string, Catalogue> = { en, fr };

function catalogue(): Catalogue {
  return CATALOGUES[currentLocale()] ?? fr;
}

interface SettingTexts {
  key: string;
  /** Catalogue entry when it is not `key` (wording that depends on the territory). */
  text_key?: string | null;
  label: string;
  description: string;
  unit?: string | null;
}

/**
 * A setting with its name, help text and unit in the interface language; the
 * API's English texts stay for a setting the catalogue does not know yet.
 */
export function localiseSetting<T extends SettingTexts>(setting: T): T {
  const { settings, units } = catalogue();
  const text = settings[setting.text_key || setting.key];
  return {
    ...setting,
    label: text?.label ?? setting.label,
    description: text ? (text.description ?? '') : setting.description,
    unit: setting.unit ? (units[setting.unit] ?? setting.unit) : setting.unit,
  };
}

/** A category of settings with its name and hint in the interface language. */
export function localiseCategory<T extends { key: string; label: string; hint: string }>(
  category: T,
): T {
  const text = catalogue().categories[category.key];
  return text ? { ...category, label: text.label, hint: text.hint } : category;
}

/** A module with its name and description in the interface language. */
export function localiseModule<T extends { key: string; label: string; description: string }>(
  module: T,
): T {
  const text = catalogue().modules[module.key];
  return text
    ? { ...module, label: text.label, description: text.description ?? '' }
    : module;
}

/** Name of a group of modules (`sales`, `supply`…) in the interface language. */
export function moduleGroupLabel(group: string): string {
  return catalogue().module_groups[group] ?? group;
}
