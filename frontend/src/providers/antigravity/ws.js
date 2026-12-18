// frontend/src/providers/antigravity/ws.js
//
// Antigravity sends no WebSocket messages of its own yet (read-only provider);
// the handler exists so the registry stays uniform and a future message is not
// reported as an unknown type.

export const antigravityWsHandler = {
    handle(action, msg) {
        console.warn(`[antigravity:ws] no handler for action "${action}"`, msg)
    },
}
