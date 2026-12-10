import assert from 'node:assert/strict'
import test from 'node:test'

import { JSDOM } from 'jsdom'
import createDOMPurify from 'dompurify'

import { sanitizeRichHtml } from './richHtml.ts'

const dom = new JSDOM('')
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const purify = (createDOMPurify as unknown as (root: any) => any)(dom.window)

function sanitize(value: unknown) {
  return sanitizeRichHtml(value, purify)
}

test('neutralizes an onload-bearing svg', () => {
  const out = sanitize('<svg onload="alert(1)"><circle /></svg>')
  assert.ok(!/svg/i.test(out), out)
  assert.ok(!/onload/i.test(out), out)
  assert.ok(!/alert/i.test(out), out)
})

test('neutralizes a script hidden inside mathml', () => {
  const out = sanitize('<math><mtext><script>alert(1)</script></mtext></math>')
  assert.ok(!/math/i.test(out), out)
  assert.ok(!/<script/i.test(out), out)
  assert.ok(!/alert\(1\)/.test(out), out)
})

test('strips a javascript: link href', () => {
  const out = sanitize('<a href="javascript:alert(1)">Click</a>')
  assert.ok(!/javascript:/i.test(out), out)
})

test('removes an iframe using srcdoc', () => {
  const out = sanitize('<iframe srcdoc="<script>alert(1)</script>"></iframe>')
  assert.ok(!/iframe/i.test(out), out)
  assert.ok(!/srcdoc/i.test(out), out)
})

test('strips onerror and onclick event-handler attributes', () => {
  const out = sanitize('<p onclick="alert(1)">Hi</p><img src="x" onerror="alert(2)" />')
  assert.ok(!/onclick/i.test(out), out)
  assert.ok(!/onerror/i.test(out), out)
})

test('keeps ordinary safe formatting markup intact', () => {
  const out = sanitize('<p>Hello <b>World</b> <a href="https://example.com">link</a></p>')
  assert.ok(out.includes('<b>World</b>'), out)
  assert.ok(out.includes('href="https://example.com"'), out)
})

test('defaults to a placeholder paragraph for empty/undefined input', () => {
  assert.equal(sanitize(undefined), '<p>Write your message here</p>')
})
