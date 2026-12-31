// frontend/src/providers/antigravity/ws.js
//
// Antigravity's WebSocket surface: the answer to a tool approval and the usage refresh. The backend
// sends no message of its own; the handler keeps the registry uniform.

import { sendWsMessage } from '../../composables/useWebSocket'

/**
 * Answer a pending ``agy`` tool approval.
 * @param {{ decision: 'allow' | 'deny' }} responseData
 * @returns {boolean} True if the message was sent.
 */
export function respondToPendingRequest(sessionId, requestId, responseData) {
    return sendWsMessage({
        type: 'antigravity:pending_request_response',
        session_id: sessionId,
        request_id: requestId,
        ...responseData,
    })
}

/** Ask the backend for fresh usage quotas; the answer is a ``usage_updated`` with reason ``manual``. */
export function sendCheckUsage() {
    return sendWsMessage({ type: 'antigravity:check_usage' })
}

export const antigravityWsHandler = {
    handle(action, msg) {
        console.warn(`[antigravity:ws] no handler for action "${action}"`, msg)
    },
}
