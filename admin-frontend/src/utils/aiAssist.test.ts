import { describe, expect, it } from 'vitest';

import {
  adviseBody,
  aiButtonState,
  draftWithin,
  fieldAiTarget,
  fillBody,
  imageActions,
  imageLimit,
  imageWarnings,
  keptTexts,
  replaceOnce,
  insufficientKey,
  otherDraftWaiting,
  pollGeneration,
  proposedIn,
  takeRegenerate,
  toggleImage,
  warningsFor,
  type AssistDescriptor,
} from './aiAssist';

const product: AssistDescriptor = {
  entity_type: 'product',
  modes: ['fill'],
  advice_kinds: [],
  translatable: true,
  can_request: true,
  can_accept: true,
};
const blogForWriter: AssistDescriptor = {
  entity_type: 'blog_post',
  modes: ['advise'],
  advice_kinds: ['outline', 'summary', 'proofread', 'translate'],
  can_request: true,
};
const forbidden: AssistDescriptor = { ...product, modes: [], can_request: false };

describe('the AI button', () => {
  it('is hidden when the module is off or the type not offered', () => {
    expect(aiButtonState(product, { moduleOn: false, entityId: 'p1' })).toBe('hidden');
    expect(aiButtonState(null, { moduleOn: true, entityId: 'p1' })).toBe('hidden');
    expect(aiButtonState(forbidden, { moduleOn: true, entityId: 'p1' })).toBe('hidden');
    // A writer has the blog's advice, never a draft.
    expect(aiButtonState(blogForWriter, { moduleOn: true, entityId: 'b1' })).toBe('hidden');
    expect(aiButtonState(blogForWriter, { moduleOn: true, entityId: 'b1', mode: 'advise' })).toBe(
      'ready',
    );
    expect(aiButtonState(product, { moduleOn: true, entityId: 'p1', mode: 'advise' })).toBe(
      'hidden',
    );
  });

  it('is disabled until the entity is saved', () => {
    expect(aiButtonState(product, { moduleOn: true, entityId: null })).toBe('disabled');
    expect(aiButtonState(product, { moduleOn: true, entityId: 'p1' })).toBe('ready');
  });

  it('shows as before lot 6 while the descriptors are not loaded', () => {
    expect(aiButtonState(undefined, { moduleOn: true, entityId: 'p1' })).toBe('ready');
    expect(aiButtonState(undefined, { moduleOn: false, entityId: 'p1' })).toBe('hidden');
  });
});

describe('the requests', () => {
  it('asks for a fill with the generic payload', () => {
    expect(fillBody('brand', 'b1', { instructions: '', humanFacts: 'Garantie 2 ans' })).toEqual({
      entity_type: 'brand',
      entity_id: 'b1',
      mode: 'fill',
      instructions: null,
      human_facts: 'Garantie 2 ans',
      force: false,
    });
    expect(fillBody('product', 'p1', { fields: ['seo_title'], force: true })).toMatchObject({
      fields: ['seo_title'],
      force: true,
    });
  });

  it('asks for an advice with the texts, the brief and the context', () => {
    const body = adviseBody('blog_post', 'b1', {
      kind: 'outline',
      instructions: '  Un guide  ',
      context: { audience: ' ', kind: 'guide' },
      texts: { title: 'Choisir un NAS' },
    });
    expect(body).toEqual({
      entity_type: 'blog_post',
      entity_id: 'b1',
      mode: 'advise',
      advice_kind: 'outline',
      instructions: 'Un guide',
      context: { kind: 'guide' },
      texts: { title: 'Choisir un NAS' },
      lang: null,
      force: false,
    });
  });
});

describe('following a generation', () => {
  const noWait = { sleep: () => Promise.resolve() };

  it('reads until it is finished', async () => {
    const states = ['running', 'running', 'succeeded'];
    let reads = 0;
    const done = await pollGeneration(
      { id: 'g1', status: 'queued' },
      (id) => Promise.resolve({ id, status: states[reads++]! }),
      () => false,
      noWait,
    );
    expect(done?.status).toBe('succeeded');
    expect(reads).toBe(3);
  });

  it('stops when superseded and after the last read', async () => {
    const stale = await pollGeneration(
      { id: 'g1', status: 'queued' },
      (id) => Promise.resolve({ id, status: 'running' }),
      () => true,
      noWait,
    );
    expect(stale).toBeNull();
    let reads = 0;
    const late = await pollGeneration(
      { id: 'g1', status: 'queued' },
      (id) => {
        reads += 1;
        return Promise.resolve({ id, status: 'running' });
      },
      () => false,
      { ...noWait, max: 4 },
    );
    expect(late?.status).toBe('running');
    expect(reads).toBe(4);
  });
});

describe('the texts', () => {
  it('says « too little » in the words of the type, else the default', () => {
    const known = new Set(['ai.insufficient.brand', 'ai.insufficient.default']);
    const has = (key: string) => known.has(key);
    expect(insufficientKey('brand', has)).toBe('ai.insufficient.brand');
    expect(insufficientKey('product', has)).toBe('ai.insufficient.default');
    expect(insufficientKey('brand_highlight', has)).toBe('ai.insufficient.default');
  });

  it('lists the proposed fields in the type order and their warnings', () => {
    expect(
      proposedIn(['title', 'excerpt', 'body_html'], { body_html: '<p>x</p>', title: ' ', z: 'a' }),
    ).toEqual(['body_html']);
    const warnings = [
      { field: 'suggestion:1', code: 'price', blocking: true },
      { field: 'title', code: 'placeholder', blocking: false },
    ];
    expect(warningsFor(warnings, 1)).toHaveLength(1);
    expect(warningsFor(warnings, 'title')[0]!.code).toBe('placeholder');
  });
});

describe("a field's own AI button (RichTextEditor `ai`, AiField)", () => {
  const target = { entityType: 'content_page', entityId: 'p1', field: 'body_html' };

  it("shows on the text in the shop's language only", () => {
    expect(fieldAiTarget(target, 'fr')).toEqual(target);
    expect(fieldAiTarget({ ...target, lang: 'fr' }, 'fr')).toEqual({ ...target, lang: 'fr' });
    expect(fieldAiTarget({ ...target, lang: 'en' }, 'fr')).toBeNull();
  });

  it('shows nothing without a target (a legal page, no prop)', () => {
    expect(fieldAiTarget(null, 'fr')).toBeNull();
    expect(fieldAiTarget(undefined, 'fr')).toBeNull();
    expect(fieldAiTarget({ ...target, field: '' }, 'fr')).toBeNull();
  });

  it('keeps an unsaved entity (the button is then disabled, not hidden)', () => {
    expect(fieldAiTarget({ ...target, entityId: null }, 'fr')?.field).toBe('body_html');
    expect(
      aiButtonState(
        { entity_type: 'content_page', modes: ['fill', 'advise'], can_request: true },
        { moduleOn: true, entityId: null },
      ),
    ).toBe('disabled');
  });

  it('asks for that field only', () => {
    expect(fillBody('pack_item', 'i1', { fields: ['note'] })).toMatchObject({
      entity_type: 'pack_item',
      fields: ['note'],
    });
  });
});

describe('accepted texts and proofreading suggestions', () => {
  it('keeps the accepted texts only', () => {
    expect(keptTexts({ title: 'Livraison', body_html: null, features: ['a', 'b'] })).toEqual({
      title: 'Livraison',
      features: 'a\nb',
    });
  });

  it('replaces the first occurrence, or says the passage went', () => {
    expect(replaceOnce('<p>Nous livront.</p>', 'livront', 'livrons')).toBe('<p>Nous livrons.</p>');
    expect(replaceOnce('a a', 'a', 'b')).toBe('b a');
    expect(replaceOnce('texte', 'absent', 'x')).toBeNull();
    expect(replaceOnce('texte', '', 'x')).toBeNull();
  });
});

describe('the image help (lot 6, step 3)', () => {
  it('sends the images chosen, once each, and nothing when none is', () => {
    expect(fillBody('media_asset', 'm1', { imageIds: ['a', 'a'] })).toMatchObject({
      mode: 'fill',
      image_ids: ['a'],
    });
    expect(fillBody('media_asset', 'm1')).not.toHaveProperty('image_ids');
    expect(fillBody('media_asset', 'm1', { imageIds: [] })).not.toHaveProperty('image_ids');
    expect(
      adviseBody('product', 'p1', { kind: 'sheet_images', imageIds: ['a', 'b'] }),
    ).toMatchObject({ mode: 'advise', advice_kind: 'sheet_images', image_ids: ['a', 'b'] });
    expect(adviseBody('brand', 'b1', { kind: 'image_plan' })).not.toHaveProperty('image_ids');
  });

  it('offers the alternative text as a draft first, then the image advice', () => {
    expect(imageActions({ image_alt: true, image_kinds: ['image_check'] })).toEqual([
      'alt',
      'image_check',
    ]);
    // An editorial role: the alternative text as an advice (listed once).
    expect(imageActions({ image_alt: false, image_kinds: ['alt', 'image_check'] })).toEqual([
      'alt',
      'image_check',
    ]);
    expect(imageActions(null)).toEqual([]);
    expect(imageActions(undefined)).toEqual([]);
  });

  it('caps the images as the server does', () => {
    expect(imageLimit('alt')).toBe(1);
    expect(imageLimit('image_check')).toBe(1);
    expect(imageLimit('sheet_images')).toBe(6);
    expect(imageLimit('image_plan')).toBe(6);
  });

  it('toggles an image within the cap', () => {
    expect(toggleImage(['a'], 'b', 1)).toEqual(['b']);
    expect(toggleImage(['a', 'b'], 'a', 6)).toEqual(['b']);
    expect(toggleImage(['a', 'b'], 'c', 2)).toEqual(['b', 'c']);
    expect(toggleImage([], 'a', 6)).toEqual(['a']);
  });

  it('keeps the warnings about the images apart', () => {
    const warnings = [
      { field: '_images', code: 'images_external', blocking: false, detail: '2' },
      { field: 'image:abc', code: 'image_small', blocking: false, detail: '400×300' },
      { field: 'suggestion:0', code: 'price', blocking: true },
      { field: '_sheet', code: 'source_suspicious', blocking: false },
    ];
    expect(imageWarnings(warnings).map((w) => w.code)).toEqual(['images_external', 'image_small']);
  });
});

describe('drafts a field button may review', () => {
  const whole = { fields: { name: 'A', summary: 'B', description: '<p>C</p>' } };
  const nameOnly = { fields: { name: 'A' } };

  it('reviews only a draft of its own fields from a field button', () => {
    expect(draftWithin(nameOnly, ['name'])).toBe(true);
    // Accepted from the « name » button, summary and description would be
    // saved by the server and left stale in the form.
    expect(draftWithin(whole, ['name'])).toBe(false);
    expect(draftWithin({ fields: { summary: 'B' } }, ['name'])).toBe(false);
  });

  it('reviews every draft from the form button, and no draft at all', () => {
    expect(draftWithin(whole, null)).toBe(true);
    expect(draftWithin(whole, [])).toBe(true);
    expect(draftWithin(null, ['name'])).toBe(true);
  });

  it('sees a text draft waiting where an alternative text is asked for', () => {
    const alt = { fields: { alt: 'Serveur NAS' } };
    const text = { fields: { title: 'T', subtitle: 'S' } };
    expect(otherDraftWaiting([alt, alt], ['alt'])).toBe(false);
    expect(otherDraftWaiting([null, null], ['alt'])).toBe(false);
    expect(otherDraftWaiting([text, null], ['alt'])).toBe(true);
    expect(otherDraftWaiting([null, text], ['alt'])).toBe(true);
  });
});

describe('« Régénérer » from a review', () => {
  it('sends the instructions and facts the review holds, and the panel keeps them', () => {
    const inputs = { instructions: 'Plus court', humanFacts: '' };
    const asked = takeRegenerate(inputs, 'OS compatibles : Windows 11', 'Poids : 1,2 kg');
    expect(asked).toEqual({
      instructions: 'OS compatibles : Windows 11',
      humanFacts: 'Poids : 1,2 kg',
    });
    expect(inputs).toEqual(asked);
  });

  it('keeps the panel’s values for what the review does not give', () => {
    const inputs = { instructions: 'Plus court', humanFacts: 'Garantie 2 ans' };
    expect(takeRegenerate(inputs)).toEqual(inputs);
    // A review without a facts input (a translation) leaves the facts alone.
    expect(takeRegenerate(inputs, 'Ton chaleureux')).toEqual({
      instructions: 'Ton chaleureux',
      humanFacts: 'Garantie 2 ans',
    });
  });

  it('honours instructions cleared on purpose', () => {
    const inputs = { instructions: 'Plus court', humanFacts: 'Garantie 2 ans' };
    expect(takeRegenerate(inputs, '', '')).toEqual({ instructions: '', humanFacts: '' });
  });
});
