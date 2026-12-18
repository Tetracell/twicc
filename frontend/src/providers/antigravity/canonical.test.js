// Run with:  node --test src/providers/antigravity/canonical.test.js   (from the frontend dir)

import test from 'node:test'
import assert from 'node:assert/strict'

import { plannerText, plannerThinking, plannerToolCalls, userRequestText } from './canonical.js'

const WRAPPED = (request) => `<USER_REQUEST>\n${request}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe current local time is: now.\n</ADDITIONAL_METADATA>\n<USER_SETTINGS_CHANGE>\nchanged\n</USER_SETTINGS_CHANGE>`

test('the request is the text the user typed, without the wrapper blocks', () => {
    assert.equal(userRequestText({ type: 'USER_INPUT', content: WRAPPED('Make files') }), 'Make files')
})

test('a request that itself contains a tag is kept whole', () => {
    const request = 'explain <ADDITIONAL_METADATA> and </USER_REQUEST> please'
    assert.equal(userRequestText({ type: 'USER_INPUT', content: WRAPPED(request) }), request)
})

test('a content without the wrapper is the request itself', () => {
    assert.equal(userRequestText({ type: 'USER_INPUT', content: '  plain words ' }), 'plain words')
})

test('other lines have no request, text or thinking', () => {
    assert.equal(userRequestText({ type: 'PLANNER_RESPONSE', content: 'x' }), null)
    assert.equal(plannerText({ type: 'USER_INPUT', content: 'x' }), null)
    assert.equal(plannerThinking({ type: 'GENERIC', thinking: 'x' }), null)
})

test('blank text and thinking are absent', () => {
    assert.equal(plannerText({ type: 'PLANNER_RESPONSE', content: '  \n' }), null)
    assert.equal(plannerThinking({ type: 'PLANNER_RESPONSE', thinking: '' }), null)
    assert.equal(plannerText({ type: 'PLANNER_RESPONSE', content: 'Done.' }), 'Done.')
})

test('calls get the backend ids and decoded arguments', () => {
    const calls = plannerToolCalls({
        type: 'PLANNER_RESPONSE',
        step_index: 4,
        tool_calls: [
            { name: 'read_file', args: { Path: '"/work/a.txt"' } },
            { name: 'run_command', args: { CommandLine: '"seq 1 4000"', WaitMsBeforeAsync: '5000', Safe: 'true', Raw: 'not json' } },
        ],
    })
    assert.deepEqual(calls.map((call) => call.id), ['s4c0', 's4c1'])
    assert.deepEqual(calls[0].input, { Path: '/work/a.txt' })
    assert.deepEqual(calls[1].input, { CommandLine: 'seq 1 4000', WaitMsBeforeAsync: 5000, Safe: true, Raw: 'not json' })
    assert.equal(calls[1].name, 'run_command')
})

test('a planner line without calls has none', () => {
    assert.deepEqual(plannerToolCalls({ type: 'PLANNER_RESPONSE', step_index: 1 }), [])
    assert.deepEqual(plannerToolCalls({ type: 'USER_INPUT', tool_calls: [{ name: 'x' }] }), [])
})
