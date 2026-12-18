import { BaseProviderHelpers } from '../baseHelpers'
import { PROVIDER, SYNTHETIC_ITEM } from '../../constants'
import { userRequestText } from './canonical'

/**
 * Antigravity (``agy``) provider helpers. Messages can be sent and a turn interrupted; there is no
 * agent setting, attachment, usage, status page, command or auth surface yet.
 */
export class AntigravityHelpers extends BaseProviderHelpers {
    static provider = PROVIDER.ANTIGRAVITY
    static label = 'Antigravity'
    static icon = 'google'
    static iconColor = 'var(--wa-color-blue-60)'

    canSendMessage() {
        return true
    }

    canInterruptTurn() {
        return true
    }

    canStopSubagent() {
        return false
    }

    buildOptimisticUserMessageContent(text) {
        // Shaped like a real transcript line, so it renders like the one that replaces it.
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
