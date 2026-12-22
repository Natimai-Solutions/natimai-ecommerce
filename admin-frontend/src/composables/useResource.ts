import { computed, onMounted, reactive, ref, shallowRef, type ComputedRef, type Ref } from 'vue';
import { useI18n } from 'vue-i18n';

import { extractApiError } from '@/api/errors';
import { useConfirm } from '@/composables/useConfirm';
import { useDialogGuard, useFormSnapshot } from '@/composables/useUnsavedGuard';

/**
 * A load that brings more than the rows (the categories a form offers, the
 * figures above the table): `commit` stores the rest, and runs only when this
 * load is still the latest one, as the rows are.
 */
export interface LoadedRows<T> {
  rows: T[];
  commit?: () => void;
}

/** Fallback messages (i18n keys), shown when the API error has no catalogue text. */
export interface ResourceMessages {
  /** Default `common.load_failed`. */
  loadFailed?: string;
  /** Default `common.save_failed`. */
  saveFailed?: string;
  /** Default `common.delete_failed`. */
  deleteFailed?: string;
  /** Success notice once a save went through; none by default. */
  saved?: string;
}

export interface ResourceOptions<T, F extends object> {
  /** Fetches the rows (a plain array, or `LoadedRows` for a composite load). */
  list: () => Promise<T[] | LoadedRows<T>>;
  /** The form of a new record. */
  emptyForm: () => F;
  /** The form of an existing record. */
  toForm: (row: T) => F;
  /**
   * Checks the form before `save`: the reason it cannot be saved (a text,
   * shown in the dialog), null when it can. For what a field rule cannot
   * tell (one of two fields, dates in order…).
   */
  validate?: (form: F, row: T | null) => string | null;
  /** Stores the form: `row` is null for a new record. */
  save?: (form: F, row: T | null) => Promise<unknown>;
  /** Deletes a record, once confirmed. */
  remove?: (row: T) => Promise<unknown>;
  /** The record's name in the standard delete confirmation. */
  label?: (row: T) => string;
  /** A confirmation of its own instead of « Delete “name”? » (a soft delete…). */
  confirmRemove?: (row: T) => Promise<boolean>;
  /** Runs once the form is filled, before it is opened (reset a language tab…). */
  onOpen?: (row: T | null) => void;
  messages?: ResourceMessages;
  /** Load when the page mounts (default true). */
  immediate?: boolean;
}

/** What the logic needs from the app: injected, so it runs without a component. */
export interface ResourceDeps {
  t: (key: string) => string;
  /** The API error in the interface language, null when it has none. */
  errorText: (err: unknown) => string | null;
  /** Resolves true when the user confirmed deleting the record called `name`. */
  confirmDelete: (name: string) => Promise<boolean>;
}

export interface RunOptions {
  /** i18n key of the fallback error (default `common.op_failed`). */
  failed?: string;
  /** Text shown once the action succeeded. */
  notice?: string;
  /** Reload the rows afterwards (default true). */
  reload?: boolean;
}

export interface ResourceState<T, F extends object> {
  rows: Ref<T[]>;
  loading: Ref<boolean>;
  error: Ref<string | null>;
  notice: Ref<string | null>;
  /** Resolves true when its rows were kept (false: failed, or a later load won). */
  load: () => Promise<boolean>;
  dialog: Ref<boolean>;
  /** The record in the dialog, null for a new one. */
  editing: Ref<T | null>;
  isNew: ComputedRef<boolean>;
  form: F;
  saving: Ref<boolean>;
  dialogError: Ref<string | null>;
  /** The form as opened: `isDirty()` once the user changed it. */
  snapshot: { take: () => void; isDirty: () => boolean };
  openCreate: (preset?: Partial<F>) => void;
  openEdit: (row: T) => void;
  close: () => void;
  /**
   * Resolves true when the form was saved (the dialog closes, the rows
   * reload); false when `validate` refused it or the save failed.
   */
  submit: () => Promise<boolean>;
  /** The resource deletes records (`options.remove` given). */
  removable: boolean;
  /** Resolves true when the record was deleted (the rows reload). */
  remove: (row: T) => Promise<boolean>;
  /** A row action (retire, restore, toggle…): error or notice, then a reload. */
  run: (action: () => Promise<unknown>, options?: RunOptions) => Promise<boolean>;
}

export type Resource<T, F extends object> = ResourceState<T, F> & {
  /** The unsaved-changes guard of the dialog (`useDialogGuard`). */
  guard: ReturnType<typeof useDialogGuard>;
};

/**
 * The state and actions of a CRUD screen (a list, a create / edit dialog,
 * deletion), without the Vue component around it: `useResource` wires it to
 * the page, tests call it with fake dependencies.
 */
export function createResource<T, F extends object>(
  options: ResourceOptions<T, F>,
  deps: ResourceDeps,
): ResourceState<T, F> {
  const messages = options.messages ?? {};
  const fail = (err: unknown, key: string): string => deps.errorText(err) ?? deps.t(key);

  const rows = ref<T[]>([]) as Ref<T[]>;
  const loading = ref(false);
  const error = ref<string | null>(null);
  const notice = ref<string | null>(null);

  // « Latest call wins »: a load that returns after a later one started is
  // dropped, so a slow answer never overwrites a fresher one.
  let loads = 0;
  async function load(): Promise<boolean> {
    const call = ++loads;
    loading.value = true;
    error.value = null;
    try {
      const loaded = await options.list();
      if (call !== loads) return false;
      if (Array.isArray(loaded)) {
        rows.value = loaded;
      } else {
        rows.value = loaded.rows;
        loaded.commit?.();
      }
      return true;
    } catch (err) {
      if (call === loads) error.value = fail(err, messages.loadFailed ?? 'common.load_failed');
      return false;
    } finally {
      if (call === loads) loading.value = false;
    }
  }

  const dialog = ref(false);
  // The row itself, not a reactive copy: `save` and `remove` get what `list` gave.
  const editing = shallowRef<T | null>(null) as Ref<T | null>;
  const isNew = computed(() => editing.value === null);
  const form = reactive(options.emptyForm()) as F;
  const saving = ref(false);
  const dialogError = ref<string | null>(null);
  const snapshot = useFormSnapshot(() => form);

  /** Same object, new content: a key the new form lacks goes away. */
  function fill(values: F): void {
    const target = form as Record<string, unknown>;
    for (const key of Object.keys(target)) {
      if (!(key in values)) delete target[key];
    }
    Object.assign(target, values);
  }

  function open(row: T | null, values: F): void {
    editing.value = row;
    fill(values);
    dialogError.value = null;
    options.onOpen?.(row);
    snapshot.take();
    dialog.value = true;
  }

  function openCreate(preset: Partial<F> = {}): void {
    open(null, { ...options.emptyForm(), ...preset });
  }

  function openEdit(row: T): void {
    open(row, options.toForm(row));
  }

  function close(): void {
    dialog.value = false;
  }

  async function submit(): Promise<boolean> {
    if (!options.save) return false;
    dialogError.value = options.validate?.(form, editing.value) ?? null;
    if (dialogError.value) return false;
    saving.value = true;
    try {
      await options.save(form, editing.value);
      dialog.value = false;
      if (messages.saved) notice.value = deps.t(messages.saved);
      await load();
      return true;
    } catch (err) {
      dialogError.value = fail(err, messages.saveFailed ?? 'common.save_failed');
      return false;
    } finally {
      saving.value = false;
    }
  }

  async function remove(row: T): Promise<boolean> {
    if (!options.remove) return false;
    const confirmed = options.confirmRemove
      ? await options.confirmRemove(row)
      : await deps.confirmDelete(options.label?.(row) ?? '');
    if (!confirmed) return false;
    try {
      await options.remove(row);
    } catch (err) {
      error.value = fail(err, messages.deleteFailed ?? 'common.delete_failed');
      return false;
    }
    await load();
    return true;
  }

  async function run(action: () => Promise<unknown>, opts: RunOptions = {}): Promise<boolean> {
    error.value = null;
    try {
      await action();
    } catch (err) {
      error.value = fail(err, opts.failed ?? 'common.op_failed');
      return false;
    }
    if (opts.notice !== undefined) notice.value = opts.notice;
    if (opts.reload !== false) await load();
    return true;
  }

  return {
    rows,
    loading,
    error,
    notice,
    load,
    dialog,
    editing,
    isNew,
    form,
    saving,
    dialogError,
    snapshot,
    openCreate,
    openEdit,
    close,
    submit,
    removable: options.remove !== undefined,
    remove,
    run,
  };
}

/**
 * A CRUD screen's state for a page (`CrudPage` renders it): the API errors in
 * the interface language, the standard delete confirmation, the unsaved-
 * changes guard of the dialog (R9 / T5), and the first load on mount.
 */
export function useResource<T, F extends object>(options: ResourceOptions<T, F>): Resource<T, F> {
  const { t } = useI18n();
  const { confirmDelete } = useConfirm();
  const state = createResource(options, {
    t: (key) => t(key),
    errorText: extractApiError,
    confirmDelete: (name) => confirmDelete(name),
  });
  const guard = useDialogGuard({
    isOpen: () => state.dialog.value,
    close: state.close,
    isDirty: state.snapshot.isDirty,
  });
  if (options.immediate !== false) onMounted(() => void state.load());
  return { ...state, guard };
}
