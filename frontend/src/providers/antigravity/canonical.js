// frontend/src/providers/antigravity/canonical.js
//
// Readers for the Antigravity (``agy``) transcript lines the backend stores
// verbatim: ``{ step_index, type, content?, thinking?, tool_calls?, ... }``.
// Mirrors ``twicc.providers.antigravity.transcript`` (keep the two in step).

const REQUEST_TAG = 'USER_REQUEST'
const METADATA_TAG = 'ADDITIONAL_METADATA'
const SETTINGS_TAG = 'USER_SETTINGS_CHANGE'

export const TYPE_USER_INPUT = 'USER_INPUT'
export const TYPE_PLANNER_RESPONSE = 'PLANNER_RESPONSE'
export const TYPE_GENERIC = 'GENERIC'

function takeTrailingBlock(text, tag) {
    const closing = `</${tag}>`
    if (!text.endsWith(closing)) return text
    const start = text.lastIndexOf(`<${tag}>`)
    return start === -1 ? text : text.slice(0, start).trimEnd()
}

/**
 * The text the user typed. ``agy`` wraps it in ``<USER_REQUEST>`` and appends
 * metadata blocks, which are taken from the END so a request that itself
 * contains one of these tags stays intact.
 */
export function userRequestText(data) {
    if (data?.type !== TYPE_USER_INPUT || typeof data.content !== 'string') return null
    let rest = data.content.trimEnd()
    rest = takeTrailingBlock(rest, SETTINGS_TAG)
    rest = takeTrailingBlock(rest, METADATA_TAG)
    const open = `<${REQUEST_TAG}>`
    const close = `</${REQUEST_TAG}>`
    if (rest.startsWith(open) && rest.endsWith(close)) {
        rest = rest.slice(open.length, rest.length - close.length)
    }
    return rest.replace(/^\n+|\n+$/g, '').trim() || null
}

export function plannerText(data) {
    if (data?.type !== TYPE_PLANNER_RESPONSE || typeof data.content !== 'string') return null
    return data.content.trim() ? data.content : null
}

export function plannerThinking(data) {
    if (data?.type !== TYPE_PLANNER_RESPONSE || typeof data.thinking !== 'string') return null
    return data.thinking.trim() ? data.thinking : null
}

/** ``agy`` stores each argument as a JSON-encoded string (``'"seq 1 4000"'``, ``'true'``). */
function decodeArg(value) {
    if (typeof value !== 'string') return value
    try {
        return JSON.parse(value)
    } catch {
        return value
    }
}

/**
 * The calls of a planner line, with the same ids as the backend
 * (``s<step>c<index>``): ``[{ id, name, input }]``.
 */
export function plannerToolCalls(data) {
    if (data?.type !== TYPE_PLANNER_RESPONSE || !Array.isArray(data.tool_calls)) return []
    return data.tool_calls.map((call, index) => ({
        id: `s${data.step_index}c${index}`,
        name: typeof call?.name === 'string' ? call.name : '',
        input: Object.fromEntries(
            Object.entries(call?.args && typeof call.args === 'object' ? call.args : {})
                .map(([key, value]) => [key, decodeArg(value)]),
        ),
    }))
}
