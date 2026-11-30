import assert from 'node:assert/strict'
import test from 'node:test'

import { documentLabel, documentNoun } from './naming.ts'

test('an email is called Email, a master is called a template', () => {
  assert.equal(documentLabel('Email Template'), 'Email')
  assert.equal(documentNoun('Email Template'), 'email')
  assert.equal(documentLabel('Email Template Master'), 'Master template')
  assert.equal(documentNoun('Email Template Master'), 'template')
  assert.equal(documentLabel(undefined), 'Email')
})
