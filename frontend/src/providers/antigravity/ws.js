// frontend/src/providers/antigravity/ws.js
//
// Antigravity's WebSocket surface: one outbound message, the answer to a tool approval. The backend
// sends none of its own yet; the handler keeps the registry uniform.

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

export const antigravityWsHandler = {
    handle(action, msg) {
        console.warn(`[antigravity:ws] no handler for action "${action}"`, msg)
    },
}
