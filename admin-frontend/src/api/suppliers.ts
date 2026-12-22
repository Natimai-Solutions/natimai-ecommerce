import { labels } from '@/i18n/global';
import { http } from '@/boot/api';
import type { ProductPublic } from '@/api/products';

/** Méthode d'approvisionnement d'un fournisseur (voir backend `SupplierKind`). */
export type SupplierKind = 'manual' | 'file' | 'api';

export const SUPPLIER_KIND_LABELS: Record<SupplierKind, string> = labels({
  manual: 'api.supplier_kind.manual',
  file: 'api.supplier_kind.file',
  api: 'api.supplier_kind.api',
});

export interface Supplier {
  id: string;
  /** Clé de rapprochement (Product.supplier_name) — immuable après création. */
  code: string;
  name: string;
  kind: SupplierKind;
  adapter_key: string | null;
  origin_place_id: string | null;
  is_domestic: boolean;
  sync_enabled: boolean;
  sync_interval_hours: number;
  /** Délai d'approvisionnement (jours), ajouté au délai affiché hors stock local. */
  lead_time_days?: number | null;
  default_categories: string[] | null;
  price_currency: string | null;
  column_mapping: Record<string, string> | null;
  /** Références suivies chez ce fournisseur (null / vide = tout le catalogue synchronisé). */
  sku_allowlist: string[] | null;
  /** Les nouveaux articles de ce fournisseur arrivent en brouillon (publiés par l'admin). */
  import_as_draft: boolean;
  /** Sort des articles dont la catégorie fournisseur n'a pas de règle. */
  unmapped_category_action: UnmappedCategoryAction;
  /** Commande fournisseur passée automatiquement à l'encaissement (intégration qui sait commander). */
  auto_purchase_order: boolean;
  /** Des identifiants (flux fichier) sont enregistrés, chiffrés — jamais renvoyés. */
  has_credentials?: boolean;
  /** Import fichier : quantité minimale d'une ligne (null = pas de seuil). */
  min_quantity: string | null;
  /** Import fichier : prix d'achat minimal, dans la devise du fichier (null = pas de seuil). */
  min_price: string | null;
  settings: Record<string, unknown> | null;
  contact_email: string | null;
  contact_phone: string | null;
  notes: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  /** kind=api : l'intégration existe et ses identifiants sont présents. */
  configured: boolean;
  /** Réponse de la désactivation : articles retirés (stock à zéro / masqués). */
  products_withdrawn?: number | null;
}

export interface SupplierCreate {
  code: string;
  name: string;
  kind: SupplierKind;
  adapter_key?: string | null;
  origin_place_id?: string | null;
  is_domestic?: boolean;
  sync_enabled?: boolean;
  sync_interval_hours?: number;
  lead_time_days?: number | null;
  default_categories?: string[] | null;
  price_currency?: string | null;
  column_mapping?: Record<string, string> | null;
  unmapped_category_action?: UnmappedCategoryAction;
  auto_purchase_order?: boolean;
  min_quantity?: number | null;
  min_price?: number | null;
  import_as_draft?: boolean;
  settings?: Record<string, unknown> | null;
  contact_email?: string | null;
  contact_phone?: string | null;
  notes?: string | null;
}

export type SupplierUpdate = Partial<Omit<SupplierCreate, 'code'>> & { is_active?: boolean };

export interface AdapterDescriptor {
  key: string;
  display_name: string;
  configured: boolean;
  settings_keys: string[];
  /** L'intégration sait passer une commande fournisseur. */
  supports_purchase_orders?: boolean;
  /** Schéma JSON de `Supplier.settings` pour cette intégration (R5 / C4). */
  settings_schema?: Record<string, unknown>;
}

export interface FileInspectResponse {
  filename: string;
  headers: string[];
  sample_rows: Record<string, string>[];
  total_rows: number;
  mapping_targets: string[];
  required_targets: string[];
  mapping_problems: string[];
}

export interface FileImportRowError {
  row_number: number;
  /** Code of the shared `apiErrors` catalogue (none on older imports). */
  code: string | null;
  /** English fallback text. */
  message: string;
  details: Record<string, unknown>;
}

export type ImportResolutionAction =
  | 'new'
  | 'updated'
  | 'adopted'
  | 'ambiguous'
  | 'skipped'
  | 'filtered'
  | 'below_threshold';
export type ImportMatchKey = 'mapping' | 'supplier_sku' | 'gtin' | 'manufacturer_part';

/** Comment une ligne lisible a été (ou serait) rapprochée du catalogue. */
export interface FileImportResolutionRow {
  supplier_sku: string;
  name: string;
  action: ImportResolutionAction;
  match_key: ImportMatchKey | null;
  product_id: string | null;
  product_name: string | null;
  /** Why the row resolves as it does (`suppliers.reason.<key>`), none when nothing to say. */
  reason: string | null;
  /** Its values: `candidates`, `min_quantity` / `min_price`. */
  reason_details: Record<string, string>;
  /** English fallback text of the reason. */
  message: string | null;
}

/** A product the import could not write: why, as an API error. */
export interface FileImportSyncError {
  sku: string;
  /** Code of the shared `apiErrors` catalogue (none for an unexpected failure). */
  code: string | null;
  /** English fallback text. */
  message: string;
  details: Record<string, unknown>;
}

export const MATCH_KEY_LABELS: Record<ImportMatchKey, string> = labels({
  mapping: 'api.match_key.mapping',
  supplier_sku: 'api.match_key.supplier_sku',
  gtin: 'api.match_key.gtin',
  manufacturer_part: 'api.match_key.manufacturer_part',
});

export const RESOLUTION_ACTION_LABELS: Record<ImportResolutionAction, string> = labels({
  new: 'api.resolution_action.new',
  updated: 'api.resolution_action.updated',
  adopted: 'api.resolution_action.adopted',
  ambiguous: 'api.resolution_action.ambiguous',
  skipped: 'api.resolution_action.skipped',
  filtered: 'api.resolution_action.filtered',
  below_threshold: 'api.resolution_action.below_threshold',
});

export interface FileImportResponse {
  supplier_name: string;
  filename: string;
  dry_run: boolean;
  total_rows: number;
  parsed_products: number;
  rejected_rows: number;
  row_errors: FileImportRowError[];
  statistics: Record<string, number>;
  sync_errors: FileImportSyncError[];
  sync_log_id: string | null;
  /** Les articles créés / adoptés ont été publiés tels que le fichier les décrit. */
  published_new: boolean;
  /** Fichier volumineux : stocké et confié au worker ; suivre `sync_log_id` via getImportStatus. */
  queued: boolean;
  job_id: string | null;
  message: string | null;
  sample: Record<string, unknown>[];
  /** Simulation : compteurs de la reconnaissance (new / updated / adopted / ambiguous / skipped, matched_by_*). */
  resolution: Record<string, number>;
  sample_resolutions: FileImportResolutionRow[];
  /** Simulation d'un gros fichier : seules les N premières lignes ont été rapprochées. */
  resolution_limited_to: number | null;
  /** Simulation : chaque couple (catégorie, sous-catégorie) du fichier et son sort. */
  category_pairs?: ObservedCategory[];
}

export type ImportStatus = 'pending' | 'running' | 'success' | 'partial' | 'failed';

/** Avancement et résultat d'un import (son journal de synchronisation). */
export interface FileImportStatus {
  sync_log_id: string;
  supplier_name: string;
  status: ImportStatus;
  filename: string | null;
  total_rows: number | null;
  parsed_products: number | null;
  rejected_rows: number | null;
  row_errors: FileImportRowError[];
  statistics: Record<string, number>;
  sync_errors: FileImportSyncError[];
  published_new: boolean;
  /** English text of a failed import's error: translate its code instead. */
  error_message: string | null;
  error_code: string | null;
  error_details: Record<string, unknown>;
  started_at: string | null;
  completed_at: string | null;
}

export interface SyncResponse {
  job_id: string;
  supplier_name: string;
  status: string;
  message: string;
  timestamp: string;
}

export type SupplierHealthStatus = 'healthy' | 'unhealthy' | 'misconfigured' | 'disabled';

export interface HealthResponse {
  supplier_name: string;
  status: SupplierHealthStatus;
  api_responsive: boolean;
  configuration_valid: boolean;
  last_sync: string | null;
  /** English text of the outcome. */
  message: string;
  /** Why the probe failed (shared `apiErrors` code, filled from `details`). */
  code: string | null;
  details: Record<string, unknown>;
}

/** Libellés des champs internes qu'un mapping de colonnes peut viser. */
export const MAPPING_TARGET_LABELS: Record<string, string> = labels({
  supplier_sku: 'api.mapping_target.supplier_sku',
  name: 'api.mapping_target.name',
  description: 'api.mapping_target.description',
  manufacturer: 'api.mapping_target.manufacturer',
  vendor_part_number: 'api.mapping_target.vendor_part_number',
  category: 'api.mapping_target.category',
  subcategory: 'api.mapping_target.subcategory',
  price: 'api.mapping_target.price',
  currency: 'api.mapping_target.currency',
  quantity: 'api.mapping_target.quantity',
  weight: 'api.mapping_target.weight',
  image_url: 'api.mapping_target.image_url',
  spec_url: 'api.mapping_target.spec_url',
  upc: 'api.mapping_target.upc',
  ean: 'api.mapping_target.ean',
});

export async function listSuppliers(): Promise<Supplier[]> {
  return http.list<Supplier>('/admin/suppliers');
}

export async function listAdapters(): Promise<AdapterDescriptor[]> {
  return http.get<AdapterDescriptor[]>('/admin/suppliers/adapters');
}

export async function createSupplier(payload: SupplierCreate): Promise<Supplier> {
  return http.post<Supplier>('/admin/suppliers', payload);
}

export async function updateSupplier(code: string, payload: SupplierUpdate): Promise<Supplier> {
  return http.patch<Supplier>(`/admin/suppliers/${code}`, payload);
}

/** Sort des articles d'un fournisseur désactivé. */
export type SupplierWithdrawal = 'keep' | 'zero_stock' | 'hide';

export async function deactivateSupplier(
  code: string,
  products: SupplierWithdrawal = 'keep',
): Promise<Supplier> {
  return http.delete<Supplier>(`/admin/suppliers/${code}`, {
    params: { products },
  });
}

/** Une référence de la liste blanche et l'article qu'elle désigne, s'il existe déjà. */
export interface AllowlistEntry {
  supplier_sku: string;
  product_id: string | null;
  product_name: string | null;
  is_active: boolean | null;
}

export interface AllowlistView {
  supplier_name: string;
  entries: AllowlistEntry[];
  /** Références déjà au catalogue. */
  known: number;
  /** Références que la prochaine synchronisation catalogue créera. */
  unknown: string[];
  /** Articles gérés par ce fournisseur hors liste (retirés de la vitrine). */
  outside: number;
  /** Articles retirés de la vitrine par le dernier enregistrement. */
  deactivated: number;
}

export async function getSkuAllowlist(code: string): Promise<AllowlistView> {
  return http.get<AllowlistView>(`/admin/suppliers/${code}/sku-allowlist`);
}

/** Remplace la liste (vide = tout le catalogue) ; les articles hors liste quittent la vitrine. */
export async function saveSkuAllowlist(code: string, skus: string[]): Promise<AllowlistView> {
  return http.put<AllowlistView>(`/admin/suppliers/${code}/sku-allowlist`, {
    skus,
  });
}

export async function inspectCatalogFile(code: string, file: File): Promise<FileInspectResponse> {
  const form = new FormData();
  form.append('file', file);
  return http.post<FileInspectResponse>(`/suppliers/${code}/import-file/inspect`, form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
}

export async function importCatalogFile(
  code: string,
  file: File,
  options: {
    mapping?: Record<string, string> | null;
    dryRun?: boolean;
    publishNew?: boolean;
    /** Seuils de cet import ; absents = ceux du fournisseur, 0 = aucun. */
    minQuantity?: number | null;
    minPrice?: number | null;
    /** Catégorie boutique des lignes que les règles ne placent pas. */
    defaultCategoryId?: string | null;
  },
): Promise<FileImportResponse> {
  const form = new FormData();
  form.append('file', file);
  if (options.mapping) form.append('mapping', JSON.stringify(options.mapping));
  form.append('publish_new', options.publishNew === false ? 'false' : 'true');
  if (options.minQuantity != null) form.append('min_quantity', String(options.minQuantity));
  if (options.minPrice != null) form.append('min_price', String(options.minPrice));
  if (options.defaultCategoryId) form.append('default_category_id', options.defaultCategoryId);
  return http.post<FileImportResponse>(`/suppliers/${code}/import-file`, form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    params: { dry_run: options.dryRun ? 'true' : 'false' },
  });
}

export async function getImportStatus(code: string, syncLogId: string): Promise<FileImportStatus> {
  return http.get<FileImportStatus>(`/suppliers/${code}/import-file/${syncLogId}`);
}

export async function triggerProductSync(code: string): Promise<SyncResponse> {
  return http.post<SyncResponse>(`/suppliers/${code}/sync/products`, {});
}

export async function triggerInventorySync(code: string): Promise<SyncResponse> {
  return http.post<SyncResponse>(`/suppliers/${code}/sync/inventory`, {});
}

export async function checkSupplierHealth(code: string): Promise<HealthResponse> {
  return http.get<HealthResponse>(`/suppliers/${code}/health`);
}

/** « Rattacher maintenant » : `adopted` = coût et stock repris ; `pending` = au prochain import. */
export interface SupplierAttachResponse {
  status: 'adopted' | 'pending';
  message: string;
  product: ProductPublic;
}

export async function attachProductToSupplier(
  productId: string,
  payload: { supplier_name?: string | null; supplier_sku?: string | null },
): Promise<SupplierAttachResponse> {
  return http.post<SupplierAttachResponse>(`/admin/products/${productId}/attach-supplier`, payload);
}

/** « Détacher » : l'article redevient manuel (verrous conservés, stock fournisseur à 0). */
export async function detachProductFromSupplier(productId: string): Promise<ProductPublic> {
  return http.post<ProductPublic>(`/admin/products/${productId}/detach-supplier`);
}

// --- Mappage des catégories fournisseur → boutique (R4 / S5) ---------------

export type CategoryMappingAction = 'import' | 'draft' | 'deactivate' | 'skip';
export type UnmappedCategoryAction = 'auto' | 'draft' | 'deactivate' | 'skip';

export const CATEGORY_ACTION_LABELS: Record<CategoryMappingAction, string> = labels({
  import: 'api.category_action.import',
  draft: 'api.category_action.draft',
  deactivate: 'api.category_action.deactivate',
  skip: 'api.category_action.skip',
});

export const UNMAPPED_ACTION_LABELS: Record<UnmappedCategoryAction, string> = labels({
  auto: 'api.unmapped_action.auto',
  draft: 'api.unmapped_action.draft',
  deactivate: 'api.unmapped_action.deactivate',
  skip: 'api.unmapped_action.skip',
});

/** Ce que l'import fera d'un couple (import | draft | deactivate | skip | filtered). */
export const CATEGORY_EFFECT_LABELS: Record<string, string> = labels({
  import: 'api.category_effect.import',
  draft: 'api.category_effect.draft',
  deactivate: 'api.category_effect.deactivate',
  skip: 'api.category_effect.skip',
  filtered: 'api.category_effect.filtered',
});

export interface CategoryMapping {
  id: string;
  source_category: string | null;
  source_subcategory: string | null;
  /** Catégorie boutique ; null = au nom de la source (créée au besoin). */
  category_id: string | null;
  category_name: string | null;
  action: CategoryMappingAction;
  updated_at: string;
}

export interface CategoryMappingWrite {
  source_category: string | null;
  source_subcategory: string | null;
  category_id: string | null;
  action: CategoryMappingAction;
}

export interface ObservedCategory {
  source_category: string | null;
  source_subcategory: string | null;
  count: number;
  mapping: CategoryMapping | null;
  resolved_category_name: string | null;
  effect: string;
}

export async function listCategoryMappings(code: string): Promise<CategoryMapping[]> {
  return http.get<CategoryMapping[]>(`/admin/suppliers/${code}/category-mappings`);
}

export async function saveCategoryMappings(
  code: string,
  rules: CategoryMappingWrite[],
): Promise<CategoryMapping[]> {
  return http.put<CategoryMapping[]>(`/admin/suppliers/${code}/category-mappings`, rules);
}

export async function deleteCategoryMapping(code: string, mappingId: string): Promise<void> {
  await http.delete(`/admin/suppliers/${code}/category-mappings/${mappingId}`);
}

export async function reapplyCategoryMappings(
  code: string,
): Promise<{ moved: number; deactivated: number }> {
  return http.post<{ moved: number; deactivated: number }>(
    `/admin/suppliers/${code}/category-mappings/reapply`,
  );
}

export async function listObservedCategories(code: string): Promise<ObservedCategory[]> {
  return http.get<ObservedCategory[]>(`/admin/suppliers/${code}/observed-categories`);
}

// --- Fichier en ligne (R4 / S3) ---------------------------------------------

export const FEED_ADAPTER_KEY = 'file_feed';

export async function saveSupplierCredentials(
  code: string,
  credentials: { username: string; password: string },
): Promise<Supplier> {
  return http.put<Supplier>(`/admin/suppliers/${code}/credentials`, credentials);
}

export async function deleteSupplierCredentials(code: string): Promise<Supplier> {
  return http.delete<Supplier>(`/admin/suppliers/${code}/credentials`);
}

/** Télécharge le flux du fournisseur et renvoie ses en-têtes (même forme qu'un fichier). */
export async function inspectSupplierFeed(code: string): Promise<FileInspectResponse> {
  return http.post<FileInspectResponse>(`/admin/suppliers/${code}/feed/inspect`);
}
