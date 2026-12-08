import { describe, expect, it } from 'vitest';
import { priceNoticeLines } from './cartPriceNotice';

const format = (amount: number) => `${amount} XPF`;
const fallback = (id: string) => `Produit ${id}`;

describe('the lines of the price notice', () => {
  it('names each line in the page language, else as the server does', () => {
    const lines = priceNoticeLines(
      [
        { product_id: 'p1', previous_unit_price: 12300, current_unit_price: 11900 },
        {
          product_id: 'p2',
          product_name: 'Disk',
          previous_unit_price: 5000,
          current_unit_price: 5500,
        },
        { product_id: 'p3', previous_unit_price: 10, current_unit_price: 20 },
      ],
      (id) => (id === 'p1' ? 'Disque 8 To' : null),
      format,
      fallback,
    );

    expect(lines).toEqual([
      { productId: 'p1', name: 'Disque 8 To', from: '12300 XPF', to: '11900 XPF', down: true },
      { productId: 'p2', name: 'Disk', from: '5000 XPF', to: '5500 XPF', down: false },
      { productId: 'p3', name: 'Produit p3', from: '10 XPF', to: '20 XPF', down: false },
    ]);
  });

  it('leaves out a move the display currency cannot show', () => {
    const euros = (amount: number) => `${(amount / 119.33).toFixed(2)} €`;
    const lines = priceNoticeLines(
      [
        { product_id: 'p1', previous_unit_price: 12300, current_unit_price: 12301 },
        { product_id: 'p2', previous_unit_price: 12300, current_unit_price: 11900 },
      ],
      () => 'Disque',
      euros,
      fallback,
    );

    expect(lines.map((line) => line.productId)).toEqual(['p2']);
  });
});
