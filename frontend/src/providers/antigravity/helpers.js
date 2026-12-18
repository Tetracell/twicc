import { BaseProviderHelpers } from '../baseHelpers'
import { PROVIDER, SYNTHETIC_ITEM } from '../../constants'
import { userRequestText } from './canonical'

/**
 * Antigravity (``agy``) provider helpers. Sessions are read-only for now: the
 * backend does not drive ``agy`` yet, so nothing can be sent, interrupted or
 * configured, and there is no usage, status page, command or auth surface.
 */
export class AntigravityHelpers extends BaseProviderHelpers {
    static provider = PROVIDER.ANTIGRAVITY
    static label = 'Antigravity'
    static icon = 'google'
    static iconColor = 'var(--wa-color-blue-60)'

    canSendMessage() {
        return false
    }

    canStopSubagent() {
        return false
    }

    buildOptimisticUserMessageContent(text) {
        // Never reached while ``canSendMessage()`` is false; kept shaped like a
        // real line so a future send path cannot render an unreadable bubble.
        return {
            type: 'USER_INPUT',
            content: `<USER_REQUEST>\n${text}\n</USER_REQUEST>`,
            syntheticKind: SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.kind,
        }
    }

    extractUserMessageText(parsed) {
        return userRequestText(parsed)
    }
}

export const antigravityHelpers = new AntigravityHelpers()
