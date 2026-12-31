// Agent setting values of the Antigravity provider. Mirrors the backend
// ``providers/antigravity/constants.py`` — keep in sync.

export const EFFORT = { LOW: 'low', MEDIUM: 'medium', HIGH: 'high', X_HIGH: 'xhigh' }

export const PERMISSION_MODE = { DEFAULT: 'default', ACCEPT_EDITS: 'accept-edits', AUTO: 'auto', PLAN: 'plan' }

export const UNTRUSTED_PERMISSION_MODES = [PERMISSION_MODE.DEFAULT, PERMISSION_MODE.PLAN]

/** The context window of both ``agy`` models. */
export const CONTEXT_WINDOW = 1048576
