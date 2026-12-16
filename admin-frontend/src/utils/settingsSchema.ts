/**
 * Form fields built from a Pydantic JSON schema (R5 / C4): a supplier's own
 * settings (`Supplier.settings`) are described by the integration itself,
 * the admin keeps no hard-coded list of keys.
 *
 * The schema's titles and descriptions are English fallbacks: the labels and
 * hints the admin shows come from its own i18n (`labels` / `hints`, by key).
 *
 * The form keeps each value as text; `fromFormValue` types it back before
 * sending (list, number, JSON). An empty value is left out: the environment
 * (or the default) applies.
 */

export type SchemaFieldKind = 'text' | 'choice' | 'list' | 'number' | 'json';

export interface SchemaField {
  key: string;
  label: string;
  hint: string;
  kind: SchemaFieldKind;
  choices?: string[];
}

interface JsonSchemaNode {
  type?: string;
  enum?: unknown[];
  anyOf?: JsonSchemaNode[];
  items?: JsonSchemaNode;
  $ref?: string;
  title?: string;
  description?: string;
}

interface JsonSchemaObject {
  properties?: Record<string, JsonSchemaNode>;
}

/** A field's text is not valid JSON: the caller says so in its language. */
export class InvalidJsonFieldError extends Error {
  readonly field: SchemaField;

  constructor(field: SchemaField) {
    super(`${field.key}: invalid JSON`);
    this.name = 'InvalidJsonFieldError';
    this.field = field;
  }
}

/** The non-null variants of a Pydantic `X | None`. */
function variants(node: JsonSchemaNode): JsonSchemaNode[] {
  const list = node.anyOf ?? [node];
  return list.filter((v) => v.type !== 'null');
}

function kindOf(node: JsonSchemaNode): Pick<SchemaField, 'kind' | 'choices'> {
  const options = variants(node);
  const withEnum = options.find((v) => Array.isArray(v.enum));
  if (withEnum) return { kind: 'choice', choices: (withEnum.enum ?? []).map(String) };
  const array = options.find((v) => v.type === 'array');
  if (array) {
    const item = array.items ?? {};
    return item.type === 'string' ? { kind: 'list' } : { kind: 'json' };
  }
  if (options.some((v) => v.type === 'number' || v.type === 'integer')) return { kind: 'number' };
  if (options.some((v) => v.type === 'object' || v.$ref)) return { kind: 'json' };
  return { kind: 'text' };
}

/**
 * The schema's fields; `labels` and `hints` (by key) win over its English
 * `title` and `description`.
 */
export function fieldsFromSchema(
  schema: unknown,
  labels: Record<string, string> = {},
  hints: Record<string, string> = {},
): SchemaField[] {
  const properties = (schema as JsonSchemaObject | null)?.properties ?? {};
  return Object.entries(properties).map(([key, node]) => ({
    key,
    label: labels[key] ?? node.title ?? key,
    hint: hints[key] ?? node.description ?? '',
    ...kindOf(node),
  }));
}

/** Stored value → form text. */
export function toFormValue(field: SchemaField | undefined, value: unknown): string {
  if (value === null || value === undefined) return '';
  if (field?.kind === 'list' && Array.isArray(value)) return value.map(String).join(', ');
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return JSON.stringify(value, null, 2);
}

/**
 * Form text → value sent; `undefined`: field left out.
 * Throws an `InvalidJsonFieldError` on unreadable JSON.
 */
export function fromFormValue(field: SchemaField | undefined, text: string): unknown {
  const raw = text.trim();
  if (!raw) return undefined;
  switch (field?.kind) {
    case 'list':
      // "[]": an explicit empty list (everything is allowed).
      if (raw === '[]') return [];
      return raw
        .split(/[,\n]/)
        .map((part) => part.trim())
        .filter(Boolean);
    case 'json':
      try {
        return JSON.parse(raw) as unknown;
      } catch {
        throw new InvalidJsonFieldError(field);
      }
    default:
      return raw;
  }
}
