import { describe, expect, it, vi } from 'vitest';

import { createResource, type ResourceDeps, type ResourceOptions } from './useResource';

interface Row {
  id: string;
  name: string;
  tags?: string[];
}
interface Form {
  name: string;
  tags?: string[];
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (err: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function deps(overrides: Partial<ResourceDeps> = {}): ResourceDeps {
  return {
    t: (key) => `t:${key}`,
    errorText: () => null,
    confirmDelete: () => Promise.resolve(true),
    ...overrides,
  };
}

function setup(options: Partial<ResourceOptions<Row, Form>> = {}, extra?: Partial<ResourceDeps>) {
  const rows: Row[] = [{ id: 'a', name: 'Alpha' }];
  const list = vi.fn(() => Promise.resolve(rows));
  const resource = createResource<Row, Form>(
    {
      list,
      emptyForm: () => ({ name: '' }),
      toForm: (row) => ({ name: row.name }),
      ...options,
    },
    deps(extra),
  );
  return { resource, list, rows };
}

describe('createResource: load', () => {
  it('fills the rows and clears loading', async () => {
    const { resource, rows } = setup();
    const done = resource.load();
    expect(resource.loading.value).toBe(true);
    expect(await done).toBe(true);
    expect(resource.rows.value).toEqual(rows);
    expect(resource.loading.value).toBe(false);
    expect(resource.error.value).toBeNull();
  });

  it('keeps the latest call when an older one answers last', async () => {
    const slow = deferred<Row[]>();
    const fast = deferred<Row[]>();
    const list = vi.fn().mockReturnValueOnce(slow.promise).mockReturnValueOnce(fast.promise);
    const { resource } = setup({ list });

    const first = resource.load();
    const second = resource.load();
    fast.resolve([{ id: 'new', name: 'Fresh' }]);
    expect(await second).toBe(true);
    slow.resolve([{ id: 'old', name: 'Stale' }]);
    expect(await first).toBe(false);

    expect(resource.rows.value.map((r) => r.id)).toEqual(['new']);
    expect(resource.loading.value).toBe(false);
  });

  it('stays loading until the latest call is back', async () => {
    const slow = deferred<Row[]>();
    const fast = deferred<Row[]>();
    const list = vi.fn().mockReturnValueOnce(fast.promise).mockReturnValueOnce(slow.promise);
    const { resource } = setup({ list });

    const first = resource.load();
    const second = resource.load();
    fast.resolve([]);
    await first;
    expect(resource.loading.value).toBe(true);
    slow.resolve([]);
    await second;
    expect(resource.loading.value).toBe(false);
  });

  it('drops the error of an outdated call', async () => {
    const slow = deferred<Row[]>();
    const list = vi
      .fn()
      .mockReturnValueOnce(slow.promise)
      .mockReturnValueOnce(Promise.resolve([{ id: 'a', name: 'Alpha' }]));
    const { resource } = setup({ list });

    const first = resource.load();
    await resource.load();
    slow.reject(new Error('boom'));
    await first;
    expect(resource.error.value).toBeNull();
  });

  it('commits the rest of a composite load only for the latest call', async () => {
    const slow = deferred<{ rows: Row[]; commit: () => void }>();
    const commits: string[] = [];
    const list = vi
      .fn()
      .mockReturnValueOnce(slow.promise)
      .mockReturnValueOnce(Promise.resolve({ rows: [], commit: () => commits.push('second') }));
    const { resource } = setup({ list });

    const first = resource.load();
    await resource.load();
    slow.resolve({ rows: [{ id: 'old', name: 'Stale' }], commit: () => commits.push('first') });
    await first;
    expect(commits).toEqual(['second']);
    expect(resource.rows.value).toEqual([]);
  });

  it('shows the API error, else the fallback message', async () => {
    const failing = () => Promise.reject(new Error('down'));
    const withText = setup({ list: failing }, { errorText: () => 'Catalogue text' }).resource;
    expect(await withText.load()).toBe(false);
    expect(withText.error.value).toBe('Catalogue text');

    const fallback = setup({ list: failing }).resource;
    await fallback.load();
    expect(fallback.error.value).toBe('t:common.load_failed');

    const custom = setup({ list: failing, messages: { loadFailed: 'specs.load_failed' } }).resource;
    await custom.load();
    expect(custom.error.value).toBe('t:specs.load_failed');
  });
});

describe('createResource: dialog', () => {
  it('opens a new record from the empty form and a preset', () => {
    const { resource } = setup();
    resource.openCreate({ tags: ['x'] });
    expect(resource.dialog.value).toBe(true);
    expect(resource.isNew.value).toBe(true);
    expect(resource.editing.value).toBeNull();
    expect({ ...resource.form }).toEqual({ name: '', tags: ['x'] });
  });

  it('opens a record from its form, dropping keys of the previous one', () => {
    const { resource } = setup();
    resource.openCreate({ tags: ['x'] });
    const row = { id: 'a', name: 'Alpha' };
    resource.openEdit(row);
    expect(resource.isNew.value).toBe(false);
    expect(resource.editing.value).toBe(row);
    expect({ ...resource.form }).toEqual({ name: 'Alpha' });
  });

  it('keeps the same form object (bindings made at setup follow it)', () => {
    const { resource } = setup();
    const form = resource.form;
    resource.openEdit({ id: 'a', name: 'Alpha' });
    expect(resource.form).toBe(form);
    expect(form.name).toBe('Alpha');
  });

  it('is dirty once the opened form changes', () => {
    const { resource } = setup();
    resource.openEdit({ id: 'a', name: 'Alpha' });
    expect(resource.snapshot.isDirty()).toBe(false);
    resource.form.name = 'Beta';
    expect(resource.snapshot.isDirty()).toBe(true);
    resource.openEdit({ id: 'a', name: 'Alpha' });
    expect(resource.snapshot.isDirty()).toBe(false);
  });

  it('clears the previous dialog error and calls onOpen before the snapshot', () => {
    const onOpen = vi.fn((row: Row | null) => {
      if (row) resource.form.name = row.name.toUpperCase();
    });
    const { resource } = setup({ onOpen });
    resource.dialogError.value = 'old';
    resource.openEdit({ id: 'a', name: 'Alpha' });
    expect(onOpen).toHaveBeenCalledWith({ id: 'a', name: 'Alpha' });
    expect(resource.dialogError.value).toBeNull();
    expect(resource.snapshot.isDirty()).toBe(false);
  });
});

describe('createResource: submit', () => {
  it('creates with a null row, closes, shows the notice and reloads', async () => {
    const save = vi.fn(() => Promise.resolve());
    const { resource, list } = setup({ save, messages: { saved: 'carriers.saved' } });
    resource.openCreate();
    resource.form.name = 'Gamma';

    const done = resource.submit();
    expect(resource.saving.value).toBe(true);
    expect(await done).toBe(true);
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ name: 'Gamma' }), null);
    expect(resource.dialog.value).toBe(false);
    expect(resource.notice.value).toBe('t:carriers.saved');
    expect(list).toHaveBeenCalledTimes(1);
    expect(resource.saving.value).toBe(false);
  });

  it('updates the record being edited', async () => {
    const save = vi.fn(() => Promise.resolve());
    const { resource } = setup({ save });
    const row = { id: 'a', name: 'Alpha' };
    resource.openEdit(row);
    await resource.submit();
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ name: 'Alpha' }), row);
    expect(resource.notice.value).toBeNull();
  });

  it('keeps the dialog open with the error when the save fails', async () => {
    const save = vi.fn(() => Promise.reject(new Error('409')));
    const { resource, list } = setup({ save });
    resource.openCreate();
    expect(await resource.submit()).toBe(false);
    expect(resource.dialog.value).toBe(true);
    expect(resource.dialogError.value).toBe('t:common.save_failed');
    expect(resource.saving.value).toBe(false);
    expect(list).not.toHaveBeenCalled();
  });

  it('does nothing without a save', async () => {
    const { resource } = setup();
    resource.openCreate();
    expect(await resource.submit()).toBe(false);
    expect(resource.dialog.value).toBe(true);
  });

  it('shows the reason validate gives, without saving', async () => {
    const save = vi.fn(() => Promise.resolve());
    const validate = vi.fn((form: Form) => (form.name.trim() ? null : 'Name required'));
    const { resource, list } = setup({ save, validate });
    const row = { id: 'a', name: 'Alpha' };
    resource.openEdit(row);
    resource.form.name = ' ';

    expect(await resource.submit()).toBe(false);
    expect(validate).toHaveBeenCalledWith(expect.objectContaining({ name: ' ' }), row);
    expect(resource.dialogError.value).toBe('Name required');
    expect(resource.dialog.value).toBe(true);
    expect(resource.saving.value).toBe(false);
    expect(save).not.toHaveBeenCalled();
    expect(list).not.toHaveBeenCalled();

    resource.form.name = 'Beta';
    expect(await resource.submit()).toBe(true);
    expect(resource.dialogError.value).toBeNull();
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ name: 'Beta' }), row);
  });
});

describe('createResource: remove', () => {
  const row = { id: 'a', name: 'Alpha' };

  it('asks with the record label, deletes and reloads', async () => {
    const confirmDelete = vi.fn(() => Promise.resolve(true));
    const remove = vi.fn(() => Promise.resolve());
    const { resource, list } = setup({ remove, label: (r) => r.name }, { confirmDelete });
    expect(await resource.remove(row)).toBe(true);
    expect(confirmDelete).toHaveBeenCalledWith('Alpha');
    expect(remove).toHaveBeenCalledWith(row);
    expect(list).toHaveBeenCalledTimes(1);
  });

  it('does nothing when the user cancels', async () => {
    const remove = vi.fn(() => Promise.resolve());
    const { resource, list } = setup(
      { remove, label: (r) => r.name },
      { confirmDelete: () => Promise.resolve(false) },
    );
    expect(await resource.remove(row)).toBe(false);
    expect(remove).not.toHaveBeenCalled();
    expect(list).not.toHaveBeenCalled();
  });

  it('uses its own confirmation when given', async () => {
    const confirmDelete = vi.fn(() => Promise.resolve(true));
    const confirmRemove = vi.fn(() => Promise.resolve(true));
    const { resource } = setup(
      { remove: () => Promise.resolve(), confirmRemove },
      { confirmDelete },
    );
    await resource.remove(row);
    expect(confirmRemove).toHaveBeenCalledWith(row);
    expect(confirmDelete).not.toHaveBeenCalled();
  });

  it('shows the delete error without reloading', async () => {
    const { resource, list } = setup({
      remove: () => Promise.reject(new Error('409')),
      messages: { deleteFailed: 'specs.disable_failed' },
    });
    expect(await resource.remove(row)).toBe(false);
    expect(resource.error.value).toBe('t:specs.disable_failed');
    expect(list).not.toHaveBeenCalled();
  });

  it('does nothing without a remove', async () => {
    const confirmDelete = vi.fn(() => Promise.resolve(true));
    const { resource } = setup({}, { confirmDelete });
    expect(await resource.remove(row)).toBe(false);
    expect(confirmDelete).not.toHaveBeenCalled();
  });
});

describe('createResource: run', () => {
  it('clears the error, shows the notice and reloads', async () => {
    const { resource, list } = setup();
    resource.error.value = 'old';
    expect(await resource.run(() => Promise.resolve(), { notice: 'Retired' })).toBe(true);
    expect(resource.error.value).toBeNull();
    expect(resource.notice.value).toBe('Retired');
    expect(list).toHaveBeenCalledTimes(1);
  });

  it('can skip the reload', async () => {
    const { resource, list } = setup();
    await resource.run(() => Promise.resolve(), { reload: false });
    expect(list).not.toHaveBeenCalled();
  });

  it('shows the error (default common.op_failed) and keeps the notice', async () => {
    const { resource, list } = setup();
    resource.notice.value = 'kept';
    expect(await resource.run(() => Promise.reject(new Error('x')), { notice: 'never' })).toBe(
      false,
    );
    expect(resource.error.value).toBe('t:common.op_failed');
    expect(resource.notice.value).toBe('kept');
    expect(list).not.toHaveBeenCalled();

    await resource.run(() => Promise.reject(new Error('x')), { failed: 'common.update_failed' });
    expect(resource.error.value).toBe('t:common.update_failed');
  });
});
