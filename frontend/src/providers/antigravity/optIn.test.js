// Run with:  node --test src/providers/antigravity/optIn.test.js   (from the frontend dir)
//
// Antigravity is opt-in on the backend, so the picker must not list it unless the backend reported it.

import test from 'node:test'
import assert from 'node:assert/strict'

import { isListed, setBackendProviders } from '../optIn.js'

const OPT_IN = new Set(['antigravity'])
const listed = () => ['claude_code', 'codex', 'antigravity'].filter((provider) => isListed(provider, OPT_IN))

test('an opt-in provider is not listed before the backend reports anything', () => {
    assert.deepEqual(listed(), ['claude_code', 'codex'])
})

test('it is listed once the backend reports it, and only then', () => {
    setBackendProviders(['claude_code', 'codex', 'antigravity'])
    assert.deepEqual(listed(), ['claude_code', 'codex', 'antigravity'])
    setBackendProviders(['claude_code', 'codex'])
    assert.deepEqual(listed(), ['claude_code', 'codex'])
})

test('the regular providers are listed whatever the backend says', () => {
    setBackendProviders([])
    assert.deepEqual(listed(), ['claude_code', 'codex'])
})
