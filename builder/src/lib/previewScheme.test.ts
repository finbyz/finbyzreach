import assert from 'node:assert/strict'
import test from 'node:test'

import { applyPreviewScheme, hasDarkModeRules } from './previewScheme.ts'

const compiled = '<!DOCTYPE html><html lang="en"><head><style>.etb-content a{color:#2563eb}@media only screen and (max-width:600px){.x{display:none}}@media (prefers-color-scheme:dark){.etb-page{background-color:#111!important}.etb-content a:not(.etb-btn){color:#9cf!important}}[data-ogsc] .etb-page{background-color:#111!important}</style></head><body><table class="etb-page"></table></body></html>'

test('light preview removes only the dark media block', () => {
  const html = applyPreviewScheme(compiled, 'light')
  assert.ok(!html.includes('prefers-color-scheme'))
  assert.ok(html.includes('@media only screen and (max-width:600px){.x{display:none}}'))
  assert.ok(html.includes('.etb-content a{color:#2563eb}'))
  assert.ok(!html.includes('data-ogsc=""'))
  assert.ok(html.includes('color-scheme:light'))
  assert.ok(html.includes('</style>'))
})

test('dark preview turns on the compiled dark rules', () => {
  const html = applyPreviewScheme(compiled, 'dark')
  assert.ok(html.startsWith('<!DOCTYPE html><html data-ogsc=""'))
  assert.ok(html.includes('prefers-color-scheme:dark'))
  assert.ok(html.includes('color-scheme:dark'))
})

test('emails without dark rules are detected', () => {
  assert.equal(hasDarkModeRules(compiled), true)
  assert.equal(hasDarkModeRules('<html><body><p>Hi</p></body></html>'), false)
})

test('fragments are wrapped so the scheme can be set', () => {
  assert.ok(applyPreviewScheme('<p>Hi</p>', 'dark').includes('<html data-ogsc=""'))
})
