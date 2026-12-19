// frontend/src/providers/antigravity/store.js

import { defineStore, acceptHMRUpdate } from 'pinia'
import { ref } from 'vue'
import { EFFORT, PERMISSION_MODE, UNTRUSTED_PERMISSION_MODES } from './constants'

export const useAntigravityStore = defineStore('antigravity', () => {
    // Synced defaults of new sessions.
    const defaultModel = ref(null)
    const defaultEffort = ref(null)
    const defaultPermissionMode = ref(null)
    const defaultUntrustedPermissionMode = ref(null)

    function setDefaultModel(value) {
        if (typeof value === 'string' && value.length > 0) defaultModel.value = value
    }
    function setDefaultEffort(value) {
        if (Object.values(EFFORT).includes(value)) defaultEffort.value = value
    }
    function setDefaultPermissionMode(value) {
        if (Object.values(PERMISSION_MODE).includes(value)) defaultPermissionMode.value = value
    }
    function setDefaultUntrustedPermissionMode(value) {
        if (UNTRUSTED_PERMISSION_MODES.includes(value)) defaultUntrustedPermissionMode.value = value
    }

    // Usage quotas: ``null`` until the bootstrap seed or the first ``usage_updated`` push.
    const usage = ref(null)
    const usageRefreshing = ref(false)

    function setUsage(success, reason, raw, computed) {
        usage.value = { success, reason, raw, computed }
        if (reason === 'manual') usageRefreshing.value = false
    }
    function setUsageRefreshing(value) {
        usageRefreshing.value = !!value
    }

    // Seeded from the bootstrap payload.
    const agentSettingsCategories = ref({ live: [], idle: [], startup: [] })
    const modelRegistry = ref([])

    function setAgentSettingsCategories(value) {
        if (!value || typeof value !== 'object') return
        agentSettingsCategories.value = {
            live: Array.isArray(value.live) ? value.live : [],
            idle: Array.isArray(value.idle) ? value.idle : [],
            startup: Array.isArray(value.startup) ? value.startup : [],
        }
    }
    function setModelRegistry(registry) {
        modelRegistry.value = Array.isArray(registry) ? registry : []
    }

    return {
        defaultModel,
        defaultEffort,
        defaultPermissionMode,
        defaultUntrustedPermissionMode,
        setDefaultModel,
        setDefaultEffort,
        setDefaultPermissionMode,
        setDefaultUntrustedPermissionMode,
        usage,
        usageRefreshing,
        setUsage,
        setUsageRefreshing,
        agentSettingsCategories,
        setAgentSettingsCategories,
        modelRegistry,
        setModelRegistry,
    }
})

if (import.meta.hot) {
    import.meta.hot.accept(acceptHMRUpdate(useAntigravityStore, import.meta.hot))
}
