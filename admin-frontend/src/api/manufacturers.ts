import { http } from '@/boot/api';

/** The brands already in the catalogue, one spelling each, for the product form's list. */
export async function listManufacturers(): Promise<string[]> {
  return http.get<string[]>('/admin/products/manufacturers');
}
