export type Cell = string | number | boolean;
export type CellStyle = { bold?:boolean; color?:string; fill?:string };
export type Sheet = {
  id: string; name: string; cells: Record<string, Cell>;
  cell_types?: Record<string, 'text' | 'error'>;
  cell_styles?: Record<string,CellStyle>;
};
export type Workbook = { sheets: Sheet[] };

export function isCell(value: unknown): value is Cell {
  return typeof value === 'string' || typeof value === 'boolean'
    || (typeof value === 'number' && Number.isFinite(value));
}

export function cellCoordinates(key: string) {
  if (!/^(0|[1-9]\d*),(0|[1-9]\d*)$/.test(key)) return null;
  const [row, col] = key.split(',').map(Number);
  return Number.isSafeInteger(row) && Number.isSafeInteger(col) ? { row, col } : null;
}

export function columnName(index: number) {
  let name = '';
  for (let n = index + 1; n > 0; n = Math.floor((n - 1) / 26)) {
    name = String.fromCharCode(65 + (n - 1) % 26) + name;
  }
  return name;
}

export function readSheets(content: unknown): Sheet[] {
  if (!content || typeof content !== 'object' || !('sheets' in content) || !Array.isArray(content.sheets)) return [];
  return content.sheets.filter((sheet): sheet is Sheet => (
    sheet && typeof sheet.id === 'string' && typeof sheet.name === 'string'
    && !!sheet.cells && typeof sheet.cells === 'object' && !Array.isArray(sheet.cells)
  ));
}
