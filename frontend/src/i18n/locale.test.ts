import { describe, expect, it } from 'vitest';
import {
  carriedLocale,
  fromAcceptLanguage,
  localeFromQuery,
  localeFromSearch,
  localizedPath,
  normalizeLocale,
  offeredLocales,
  pageLocale,
  resolveLocale,
} from './locale';

describe('locale resolution', () => {
  it('normalizes tags', () => {
    expect(normalizeLocale('en-GB')).toBe('en');
    expect(normalizeLocale(' FR ')).toBe('fr');
    expect(normalizeLocale('de')).toBeNull();
  });

  it('reads Accept-Language by preference', () => {
    expect(fromAcceptLanguage('de-DE,de;q=0.9,en;q=0.8,fr;q=0.7')).toBe('en');
    expect(fromAcceptLanguage('fr-PF,fr;q=0.9')).toBe('fr');
    expect(fromAcceptLanguage('es;q=1, fr;q=0')).toBeNull();
  });

  it('prefers the explicit choice, then the browser, then the shop', () => {
    expect(resolveLocale({ cookie: 'en', acceptLanguage: 'fr' })).toBe('en');
    expect(resolveLocale({ cookie: 'xx', acceptLanguage: 'en-US' })).toBe('en');
    expect(resolveLocale({ acceptLanguage: 'de', fallback: 'en' })).toBe('en');
    expect(resolveLocale({})).toBe('fr');
  });

  it('lets the page address (?lang=) win over the cookie and the browser', () => {
    expect(resolveLocale({ param: 'en', cookie: 'fr', acceptLanguage: 'fr' })).toBe('en');
    expect(resolveLocale({ param: 'fr', cookie: 'en', acceptLanguage: 'en' })).toBe('fr');
    // An unknown language is ignored: the usual order applies.
    expect(resolveLocale({ param: 'de', cookie: 'en' })).toBe('en');
    expect(resolveLocale({ param: null, acceptLanguage: 'en' })).toBe('en');
  });

  it('reads ?lang= from a query or a URL', () => {
    expect(localeFromQuery('EN')).toBe('en');
    expect(localeFromQuery(['en', 'fr'])).toBe('en');
    expect(localeFromQuery(undefined)).toBeNull();
    expect(localeFromSearch('/catalogue?cat=x&lang=en')).toBe('en');
    expect(localeFromSearch('?lang=fr#top')).toBe('fr');
    expect(localeFromSearch('/produit/1/pc')).toBeNull();
    expect(localeFromSearch('?lang=xx')).toBeNull();
  });
});

describe('a page address per language', () => {
  it('keeps French plain and adds ?lang=en for English, other parameters kept', () => {
    expect(localizedPath('/catalogue', 'fr')).toBe('/catalogue');
    expect(localizedPath('/catalogue', 'en')).toBe('/catalogue?lang=en');
    expect(localizedPath('/catalogue?cat=abc', 'en')).toBe('/catalogue?cat=abc&lang=en');
    expect(localizedPath('/catalogue?cat=abc&lang=en', 'fr')).toBe('/catalogue?cat=abc');
    expect(localizedPath('/catalogue?lang=fr', 'en')).toBe('/catalogue?lang=en');
    expect(localizedPath('/conseils/x#plan', 'en')).toBe('/conseils/x?lang=en');
  });
});

describe('the language a page address names', () => {
  it('is its ?lang= when the shop offers it, else the default', () => {
    expect(pageLocale('en')).toBe('en');
    expect(pageLocale(['en', 'fr'], ['fr', 'en'])).toBe('en');
    expect(pageLocale(undefined, ['fr', 'en'])).toBe('fr');
    expect(pageLocale('de', ['fr', 'en'])).toBe('fr');
    // A French-only shop: ?lang=en names no page of its own.
    expect(pageLocale('en', ['fr'])).toBe('fr');
  });

  it('offers the shop languages among the supported ones, all when unnamed', () => {
    expect(offeredLocales(['fr-PF', 'de'])).toEqual(['fr']);
    expect(offeredLocales(null)).toEqual(['fr', 'en']);
  });
});

describe('carrying ?lang= onto the next page', () => {
  it('keeps the language of the page left while it is still shown', () => {
    expect(carriedLocale('en', {}, 'en')).toBe('en');
    expect(carriedLocale('en', { cat: 'abc' }, 'en')).toBe('en');
  });

  it('leaves a target that names its language, a plain page, or a switch alone', () => {
    expect(carriedLocale('en', { lang: 'fr' }, 'en')).toBeNull();
    expect(carriedLocale(undefined, {}, 'en')).toBeNull();
    // The switcher changed the language before dropping the parameter.
    expect(carriedLocale('en', {}, 'fr')).toBeNull();
  });
});
