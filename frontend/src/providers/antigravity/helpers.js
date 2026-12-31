import { i18n } from '../../i18n/index.js'
import { BaseProviderHelpers } from '../baseHelpers'
import { PROVIDER, SYNTHETIC_ITEM } from '../../constants'
import { userRequestText } from './canonical'
import { CONTEXT_WINDOW, EFFORT, PERMISSION_MODE, UNTRUSTED_PERMISSION_MODES } from './constants'
import { useAntigravityStore } from './store'

// Agent-setting wire name → store getter/setter of its persisted default.
const DEFAULT_BINDINGS = {
    selected_model: { getter: 'defaultModel', setter: 'setDefaultModel' },
    effort: { getter: 'defaultEffort', setter: 'setDefaultEffort' },
    permission_mode: { getter: 'defaultPermissionMode', setter: 'setDefaultPermissionMode' },
    permission_mode_if_untrusted: { getter: 'defaultUntrustedPermissionMode', setter: 'setDefaultUntrustedPermissionMode' },
}

// Synced setting key → the agent setting it is the default of.
const SYNCED_KEYS = {
    antigravityDefaultModel: 'selected_model',
    antigravityDefaultEffort: 'effort',
    antigravityDefaultPermissionMode: 'permission_mode',
    antigravityDefaultUntrustedPermissionMode: 'permission_mode_if_untrusted',
}

// ``selected_model`` is absent: the models come from the registry.
const AGENT_SETTINGS_CHOICES = () => ({
    permission_mode: [
        {
            value: PERMISSION_MODE.PLAN,
            label: i18n.global.t('agentSettings.permission.plan'),
            description: i18n.global.t('agentSettings.antigravity.planDescription'),
            icon: 'clipboard-list',
            color: 'var(--wa-color-purple-60)',
        },
        {
            value: PERMISSION_MODE.DEFAULT,
            label: i18n.global.t('agentSettings.permission.default'),
            description: i18n.global.t('agentSettings.antigravity.defaultDescription'),
            icon: 'eye',
            color: 'var(--wa-color-green-60)',
        },
        {
            value: PERMISSION_MODE.ACCEPT_EDITS,
            label: i18n.global.t('agentSettings.permission.acceptEdits'),
            description: i18n.global.t('agentSettings.antigravity.acceptEditsDescription'),
            icon: 'pen-to-square',
            color: 'var(--wa-color-yellow-60)',
        },
        {
            value: PERMISSION_MODE.AUTO,
            label: i18n.global.t('agentSettings.permission.auto'),
            description: i18n.global.t('agentSettings.antigravity.autoDescription'),
            icon: 'shield-check',
            color: 'var(--wa-color-orange-60)',
        },
    ],
    effort: [
        { value: EFFORT.LOW,    label: i18n.global.t('agentSettings.effort.low'),    display_label: i18n.global.t('agentSettings.effort.lowDisplay') },
        { value: EFFORT.MEDIUM, label: i18n.global.t('agentSettings.effort.medium'), display_label: i18n.global.t('agentSettings.effort.mediumDisplay') },
        { value: EFFORT.HIGH,   label: i18n.global.t('agentSettings.effort.high'),   display_label: i18n.global.t('agentSettings.effort.highDisplay') },
        { value: EFFORT.X_HIGH, label: i18n.global.t('agentSettings.effort.xhigh'),  display_label: i18n.global.t('agentSettings.effort.xhighDisplay') },
    ],
})

const MODEL_LABELS = { 'gemini-4-hydrogen': 'Gemini Hydrogen', 'gemini-helium': 'Gemini Helium' }

/**
 * Antigravity (``agy``) provider helpers. Messages, attachments (as files only), interrupt, usage
 * quotas and the model, thinking level and permission mode settings; there is no status page,
 * command or auth surface yet.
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

    getCommandActivationChars() {
        return ['/']
    }

    tracksUsage() {
        return true
    }

    // ``agy`` is asked for its quotas each time: nothing to read from or dump to a file.
    supportsUsageFiles() {
        return false
    }

    // No price table: no cost beside the quotas.
    hasUsageCosts() {
        return false
    }

    supportsUsageRefresh() {
        return true
    }

    async requestUsageRefresh() {
        // Lazy import: the ws module imports the WebSocket composable.
        const { sendCheckUsage } = await import('./ws')
        sendCheckUsage()
    }

    // The window is a fact of the session, not a setting: it has a label but no choices.
    getChoiceLabel(field, value) {
        if (field === 'context_max' && value === CONTEXT_WINDOW) return '1M'
        return super.getChoiceLabel(field, value)
    }

    getAgentSettingsCategories() {
        return useAntigravityStore().agentSettingsCategories
    }

    getAgentSettingsChoices() {
        return AGENT_SETTINGS_CHOICES()
    }

    getUntrustedPermissionModes() {
        return UNTRUSTED_PERMISSION_MODES
    }

    getDefaultValue(field) {
        const binding = DEFAULT_BINDINGS[field]
        return binding ? useAntigravityStore()[binding.getter] : null
    }

    setDefaultValue(field, value) {
        const binding = DEFAULT_BINDINGS[field]
        if (binding) useAntigravityStore()[binding.setter](value)
    }

    getSyncedSettingsKeys() {
        return Object.keys(SYNCED_KEYS)
    }

    applySyncedSettings(settings) {
        if (!settings || typeof settings !== 'object') return
        for (const [key, field] of Object.entries(SYNCED_KEYS)) {
            if (key in settings) this.setDefaultValue(field, settings[key])
        }
    }

    getSyncedSettings() {
        return Object.fromEntries(Object.entries(SYNCED_KEYS).map(([key, field]) => [key, this.getDefaultValue(field)]))
    }

    getModelRegistry() {
        return useAntigravityStore().modelRegistry
    }

    getModelLabel(selectedModel) {
        return MODEL_LABELS[selectedModel] ?? selectedModel ?? ''
    }

    getModelShortLabel(selectedModel) {
        return this.getModelLabel(selectedModel).replace(/^Gemini /, '')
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
