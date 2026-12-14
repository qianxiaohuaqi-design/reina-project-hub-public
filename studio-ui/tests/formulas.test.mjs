import assert from 'node:assert/strict';
import { test } from 'node:test';
import { calculateSheet } from '../src/editors/formulas.ts';

test('calculates arithmetic, references and aggregates while retaining the original formulas', () => {
  const cells = {
    '0,0': 4, '1,0': 6, '2,0': '备注', '3,0': false,
    '0,1': '=$A$1+($A2-2)*3/2', '1,1': '=sum(A1:A5, B1)',
    '2,1': '=AVERAGE(A1:A5)', '3,1': '=MIN(A1:A5)',
    '4,1': '=MAX(A1:A5)', '5,1': '=COUNT(A1:A5)',
    '6,1': '=-A1+1e-2', '7,1': '=A5+2', '8,1': '=B2-B1-B3',
  };
  const results = calculateSheet({ cells });
  assert.deepEqual(Array.from({ length: 9 }, (_, row) => results.get(`${row},1`)), [10, 20, 5, 4, 6, 2, -3.99, 2, 5]);
  assert.equal(cells['1,1'], '=sum(A1:A5, B1)');
  assert.equal(calculateSheet({ cells: { ...cells, '1,0': 10 } }).get('1,1'), 30);
});

test('reports circular dependencies, broken references, unavailable functions and malformed expressions', () => {
  const cells = {
    '0,0': '=B1', '0,1': '=SUM(A1:A2)', '0,2': '=A1+3', '0,3': '=D1',
    '1,0': '=1/0', '1,1': '=FOO(3)', '1,2': '=A0', '1,3': '=2(3)', '1,4': '=SUM(1,)',
    '2,0': '=SUM(A2:B2)', '2,1': '=AVERAGE(A4:A5)', '2,2': '=SUM(1,2', '2,3': '=4+',
    '2,4': '="#DIV/0!"', '2,5': '=Other!A1', '2,6': '=1+"bad"', '2,7': '=COUNT(A0)',
  };
  const results = calculateSheet({ cells });
  assert.deepEqual(Object.keys(cells).map(key => {
    const result = results.get(key);
    return typeof result === 'object' ? result.code : result;
  }), [
    '#CYCLE!', '#CYCLE!', '#CYCLE!', '#CYCLE!', '#DIV/0!', '#NAME?', '#REF!', '#ERROR!', '#ERROR!',
    '#DIV/0!', '#DIV/0!', '#ERROR!', '#ERROR!', '#DIV/0!', '#REF!', '#VALUE!', '#REF!',
  ]);
  assert.equal(results.get('2,4'), '#DIV/0!');
});

test('bounds unusually large ranges without failing unrelated formulas', () => {
  const results = calculateSheet({ cells: { '0,0': '=SUM(B1:ALL9999)', '0,1': '=2+3' } });
  assert.equal(results.get('0,0').code, '#LIMIT!');
  assert.equal(results.get('0,1'), 5);
});

test('preserves imported text and spreadsheet errors during formula evaluation', () => {
  const results = calculateSheet({
    cells: { '0,0': '=B1', '0,1': '=A1', '0,2': '=COUNT(A1:B1)',
      '1,0': '#DIV/0!', '2,0': 4, '1,1': '=SUM(A2:A3)', '2,1': '=COUNT(A2:A3)' },
    cell_types: { '0,0': 'text', '1,0': 'error' },
  });
  assert.equal(results.get('0,1'), '=B1');
  assert.equal(results.get('0,2'), 0);
  assert.equal(results.get('1,1').code, '#DIV/0!');
  assert.equal(results.get('2,1'), 1);
});

test('handles direct numeric arguments, signed exponents and the last supported row', () => {
  const results = calculateSheet({ cells: {
    '0,0': '=SUM(TRUE,"2",3)', '0,1': '=COUNT(TRUE,"2","no")', '0,2': '=12e+2', '0,3': '=$ALL$10000',
    '9999,999': 8,
  } });
  assert.deepEqual([...results.values()], [6, 2, 1200, 8]);
});

test('sparse ranges and long reference chains are independent of insertion order', () => {
  const ranges = Array.from({ length: 13 }, (_, row) => [`${row},0`, '=SUM(B1:C9999)']);
  const chain = Array.from({ length: 130 }, (_, row) => [`${row},5`, `=F${row + 2}`]);
  const inputs = [...ranges, ...chain, ['0,2', 4], ['0,3', 6], ['0,4', '=D1+1'], ['130,5', 9]];
  const forward = calculateSheet({ cells: Object.fromEntries(inputs) });
  const reverse = calculateSheet({ cells: Object.fromEntries(inputs.toReversed()) });
  assert.deepEqual(forward, reverse);
  assert.equal(forward.get('12,0'), 4);
  assert.equal(forward.get('0,4'), 7);
});

test('bounded scalar and conditional functions preserve formula text',()=>{
  const results=calculateSheet({cells:{'0,0':-4,'0,1':'=ABS(A1)','1,1':'=ROUND(3.14159,2)','2,1':'=IF(TRUE,5,1/0)','3,1':'=AND(TRUE,NOT(FALSE))','4,1':'=OR(FALSE,TRUE)'}});
  assert.deepEqual([...results.values()],[4,3.14,5,true,true]);
});
