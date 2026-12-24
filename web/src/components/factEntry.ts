import type { FactValue } from "../api/engine";

// JavaScript changes a number with more digits, and then a calculation would be wrong.
const MAX_DIGITS = 15;

/** Give the number of a text, or null. Devanagari digits are also digits. */
export function readNumber(text: string): number | null {
  const plain = text.replace(/[०-९]/g, (digit) => String(digit.charCodeAt(0) - 0x966));
  if (!/^-?\d+(\.\d+)?$/.test(plain)) return null;
  return plain.replace(/\D/g, "").replace(/^0+/, "").length > MAX_DIGITS ? null : Number(plain);
}

export function entryOf(value: FactValue): string {
  if (typeof value === "boolean") return value ? "yes" : "no";
  return String(value);
}
