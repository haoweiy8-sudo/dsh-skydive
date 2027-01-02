// The board has its own copy of the rules. The numbers are the known ones that test_xiangqi.py checks for xiangqi.py.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const page = readFileSync(new URL('../xiangqi_board.html', import.meta.url), 'utf8')
const rules = page.slice(page.indexOf('  // Rules.'), page.indexOf('  function lines()'))
const { legal, after, checked } = new Function(`const isRed = p => p !== '.' && p === p.toUpperCase();${rules}; return { legal, after, checked }`)()
const parse = text => text.split('/').flatMap(row => [...row].flatMap(c => /\d/.test(c) ? Array(+c).fill('.') : [c]))
const count = (board, red, depth) => legal(board, red).reduce((sum, m) => sum + (depth > 1 ? count(after(board, m), !red, depth - 1) : 1), 0)

test('the number of moves from the start is right', () => {
  const start = parse('rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR')
  assert.equal(count(start, true, 1), 44)
  assert.equal(count(start, true, 2), 1920)
  assert.equal(count(start, true, 3), 79666)
})

test('a general in check without a way out has lost', () => {
  const lost = parse('3k5/3R5/3R5/9/9/9/9/9/9/4K4')
  assert.equal(checked(lost, false), true)
  assert.equal(legal(lost, false).length, 0)
})
