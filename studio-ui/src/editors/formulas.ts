import { buildTree } from 'excel-formula-ast';
import { tokenize, type Token } from 'excel-formula-tokenizer';
import type { Cell, Sheet } from './workbook';

const descriptions = {
  '#CYCLE!': '检测到循环引用', '#DIV/0!': '除数为零或没有可平均的数值',
  '#REF!': '无效引用或跨工作表引用暂不支持', '#NAME?': '不支持此函数或名称',
  '#VALUE!': '此位置需要数值', '#NUM!': '计算结果超出数值范围',
  '#ERROR!': '公式语法有误或使用了暂不支持的语法', '#LIMIT!': '公式超出计算上限',
  '#N/A': '数值不可用', '#NULL!': '无效的范围交集', '#GETTING_DATA': '源工作簿数据尚不可用',
} as const;

type ErrorCode = keyof typeof descriptions;
export type FormulaIssue = { code: ErrorCode; message: string };
export type FormulaResult = Cell | FormulaIssue;
type Value = Cell | null;
type Node = ReturnType<typeof buildTree>;
type RangeNode = Extract<Node, { type: 'cell-range' }>;

const aggregates = new Set(['SUM', 'AVERAGE', 'MIN', 'MAX', 'COUNT']);
const arithmetic = new Set(['+', '-', '*', '/', '=', '<>', '<', '>', '<=', '>=']);
const scalarFunctions = new Set(['ABS','ROUND','IF','AND','OR','NOT']);
const numericText = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i;
const calculated = new WeakMap<Sheet['cells'], { types: Sheet['cell_types']; results: ReadonlyMap<string, FormulaResult> }>();

class FormulaError extends Error {
  readonly issue: FormulaIssue;

  constructor(code: ErrorCode) {
    super(descriptions[code]);
    this.issue = { code, message: this.message };
  }
}

function fail(code: ErrorCode): never {
  throw new FormulaError(code);
}

function importedIssue(raw: Cell) {
  const code = String(raw);
  return Object.hasOwn(descriptions, code) ? new FormulaError(code as ErrorCode).issue
    : { code: '#ERROR!' as const, message: `源工作簿错误 ${code}` };
}

export function displayCell(value: FormulaResult | null): string {
  if (value === null) return '';
  if (typeof value === 'object') return value.code;
  if (typeof value === 'number') return String(Number(value.toPrecision(15)));
  return String(value);
}

// The tokenizer and AST builder accept a wider Excel grammar and can ignore
// trailing tokens. Validate the entire token stream before evaluating it.
function validateTokens(tokens: Token[]) {
  if (tokens.length > 512) fail('#LIMIT!');
  const groups: string[] = [];
  let needsValue = true;
  for (const { type, subtype, value } of tokens) {
    if (needsValue) {
      if (type === 'operand') {
        if (subtype === 'error') fail(Object.hasOwn(descriptions, value) ? value as ErrorCode : '#ERROR!');
        if (!['number', 'text', 'logical', 'range'].includes(subtype)) fail('#ERROR!');
        if (subtype === 'number' && !numericText.test(value)) fail('#ERROR!');
        needsValue = false;
      } else if ((type === 'function' || type === 'subexpression') && subtype === 'start') {
        if (type === 'function' && !aggregates.has(value) && !scalarFunctions.has(value)) fail('#NAME?');
        groups.push(type);
      } else if (!(type === 'operator-prefix' && value === '-')) fail('#ERROR!');
    } else if ((type === 'operator-infix' && arithmetic.has(value))
      || (type === 'argument' && value === ',' && groups.at(-1) === 'function')) {
      needsValue = true;
    } else if (subtype !== 'stop' || groups.pop() !== type || value) fail('#ERROR!');
  }
  if (needsValue || groups.length) fail('#ERROR!');
}

function parseFormula(raw: string): Node {
  if (raw.length > 2048) fail('#LIMIT!');
  const parts = raw.split(/("(?:[^"]|"")*")/);
  const formula = parts.map((part, index) => {
    if (index % 2) return part;
    if (part.includes('"')) fail('#ERROR!');
    // The tokenizer recognizes signed exponents only with a one-digit mantissa before the decimal point.
    return part.toUpperCase().replace(/\s/g, ' ').replace(
      /(?<![A-Z0-9_.$])(?:\d+(?:\.\d*)?|\.\d+)E[+-]?\d+(?![A-Z0-9_.$])/g,
      (literal) => {
        const value = finite(Number(literal));
        return value === 0 ? '0' : value.toExponential().toUpperCase();
      },
    );
  }).join('');
  const tokens = tokenize(formula);
  validateTokens(tokens);
  return buildTree(tokens);
}

function reference(address: string) {
  const match = /^\$?([A-Z]{1,3})\$?([1-9]\d{0,4})$/.exec(address);
  if (!match) fail('#REF!');
  let column = 0;
  for (const letter of match[1]) column = column * 26 + letter.charCodeAt(0) - 64;
  const row = Number(match[2]);
  if (column > 1000 || row > 10000) fail('#REF!');
  return { row: row - 1, col: column - 1 };
}

function asNumber(value: Value) {
  if (typeof value === 'number' || typeof value === 'boolean') return Number(value);
  return typeof value === 'string' && numericText.test(value.trim()) ? finite(Number(value)) : null;
}

function numeric(value: Value) {
  return value === null ? 0 : asNumber(value) ?? fail('#VALUE!');
}

function finite(value: number) {
  if (!Number.isFinite(value)) fail('#NUM!');
  return value;
}

export function calculateSheet({ cells, cell_types: types }: Pick<Sheet, 'cells' | 'cell_types'>): ReadonlyMap<string, FormulaResult> {
  const existing = calculated.get(cells);
  if (existing && existing.types === types) return existing.results;
  const results = new Map<string, FormulaResult>();
  const active = new Set<string>();
  const populated = Object.keys(cells).map(key => {
    const [row, col] = key.split(',').map(Number);
    return { key, row, col };
  }).sort((a, b) => a.row - b.row || a.col - b.col);
  let remainingRangeVisits = 250000;

  function readCell(key: string): Value {
    const raw = cells[key] ?? null;
    if (types?.[key] === 'error' && raw !== null) fail(importedIssue(raw).code);
    if (typeof raw !== 'string' || !raw.startsWith('=') || types?.[key] === 'text') return raw;
    const result = calculateCell(key, raw);
    if (typeof result === 'object') fail(result.code);
    return result;
  }

  function countableReference(read: () => Value, ignoreErrors: boolean) {
    try {
      return read();
    } catch (error) {
      if (ignoreErrors && error instanceof FormulaError
        && error.issue.code !== '#CYCLE!' && error.issue.code !== '#LIMIT!') return null;
      throw error;
    }
  }

  function readReference(address: string, ignoreErrors = false) {
    const { row, col } = reference(address);
    return countableReference(() => readCell(`${row},${col}`), ignoreErrors);
  }

  function* rangeValues(node: RangeNode, ignoreErrors: boolean) {
    if (node.left.type !== 'cell' || node.right.type !== 'cell') fail('#REF!');
    const first = reference(node.left.key);
    const last = reference(node.right.key);
    const top = Math.min(first.row, last.row);
    const bottom = Math.max(first.row, last.row);
    const left = Math.min(first.col, last.col);
    const right = Math.max(first.col, last.col);
    if ((bottom - top + 1) * (right - left + 1) > 20000) fail('#LIMIT!');
    for (const { key, row, col } of populated) {
      if (row > bottom) break;
      if (--remainingRangeVisits < 0) fail('#LIMIT!');
      if (row >= top && col >= left && col <= right) yield countableReference(() => readCell(key), ignoreErrors);
    }
  }

  function aggregate(name: string, args: Node[]) {
    let count = 0;
    let sum = 0;
    let min = Infinity;
    let max = -Infinity;
    for (const arg of args) {
      const direct = arg.type !== 'cell-range' && arg.type !== 'cell';
      const ignoreErrors = name === 'COUNT' && !direct;
      const values = arg.type === 'cell-range' ? rangeValues(arg, ignoreErrors)
        : [arg.type === 'cell' ? readReference(arg.key, ignoreErrors) : evaluate(arg)];
      for (const value of values) {
        const number = direct ? asNumber(value) : typeof value === 'number' ? value : null;
        if (number === null) {
          if (direct && name !== 'COUNT') fail('#VALUE!');
          continue;
        }
        count++;
        sum += number;
        min = Math.min(min, number);
        max = Math.max(max, number);
      }
    }
    switch (name) {
      case 'COUNT': return count;
      case 'MIN': return count ? min : 0;
      case 'MAX': return count ? max : 0;
      case 'AVERAGE': return count ? finite(sum / count) : fail('#DIV/0!');
      default: return finite(sum);
    }
  }

  function evaluate(node: Node): Value {
    switch (node.type) {
      case 'number': return finite(node.value);
      case 'text':
      case 'logical': return node.value;
      case 'cell': return readReference(node.key);
      case 'unary-expression': return finite(-numeric(evaluate(node.operand)));
      case 'binary-expression': {
        const lv=evaluate(node.left),rv=evaluate(node.right);
        const operator:string=node.operator;
        if(['=','<>','<','>','<=','>='].includes(operator)){
          const a=asNumber(lv),b=asNumber(rv);
          const cmp=a!==null&&b!==null?(a===b?0:a<b?-1:1):String(lv??'').localeCompare(String(rv??''),undefined,{sensitivity:'base'});
          return operator==='='?cmp===0:operator==='<>'?cmp!==0:operator==='<'?cmp<0:operator==='>'?cmp>0:operator==='<='?cmp<=0:cmp>=0;
        }
        const left=numeric(lv),right=numeric(rv);
        if (operator === '+') return finite(left + right);
        if (operator === '-') return finite(left - right);
        if (operator === '*') return finite(left * right);
        return right === 0 ? fail('#DIV/0!') : finite(left / right);
      }
      case 'function': {
        const args=node.arguments;
        if(aggregates.has(node.name))return aggregate(node.name,args);
        const truth=(v:Value)=>typeof v==='boolean'?v:numeric(v)!==0;
        if(node.name==='IF'){
          if(args.length!==3)fail('#VALUE!');
          return evaluate(truth(evaluate(args[0]))?args[1]:args[2]);
        }
        if(node.name==='ABS'){if(args.length!==1)fail('#VALUE!');return Math.abs(numeric(evaluate(args[0])))}
        if(node.name==='ROUND'){
          if(args.length!==2)fail('#VALUE!');
          const n=numeric(evaluate(args[0])),digits=Math.trunc(numeric(evaluate(args[1])));
          if(Math.abs(digits)>15)fail('#LIMIT!');
          const p=10**digits;return finite(Math.sign(n)*Math.round((Math.abs(n)+Number.EPSILON)*p)/p);
        }
        if(node.name==='NOT'){if(args.length!==1)fail('#VALUE!');return !truth(evaluate(args[0]))}
        if(node.name==='AND'||node.name==='OR'){if(!args.length)fail('#VALUE!');const values=args.map(arg=>truth(evaluate(arg)));return node.name==='AND'?values.every(Boolean):values.some(Boolean)}
        return fail('#NAME?');
      }
      case 'cell-range': return fail('#VALUE!');
    }
  }

  function calculateCell(key: string, raw: string): FormulaResult {
    const previous = results.get(key);
    if (previous !== undefined) return previous;
    if (active.has(key)) fail('#CYCLE!');
    if (active.size >= 128) fail('#LIMIT!');
    active.add(key);
    let result: FormulaResult;
    try {
      result = evaluate(parseFormula(raw)) ?? 0;
    } catch (error) {
      result = error instanceof FormulaError ? error.issue : { code: '#ERROR!', message: descriptions['#ERROR!'] };
    } finally {
      active.delete(key);
    }
    results.set(key, result);
    return result;
  }

  for (const { key } of populated) {
    const raw = cells[key];
    if (types?.[key] === 'error') results.set(key, importedIssue(raw));
    else if (types?.[key] !== 'text' && typeof raw === 'string' && raw.startsWith('=')) calculateCell(key, raw);
  }
  calculated.set(cells, { types, results });
  return results;
}
