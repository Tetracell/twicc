<script setup>
// DeleteSessionsDialog.vue - Confirms the permanent deletion of sessions.
//
// Mounted once in App.vue, opened by the `twicc:open-delete-sessions-dialog`
// window event (session menu and multi-selection actions).
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useDataStore } from '../../stores/data'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'

const route = useRoute()
const router = useRouter()
const store = useDataStore()

const dialogRef = ref(null)
const sessionIds = ref([])
const isDeleting = ref(false)
const error = ref(null)
// Refused sessions of the last request: the dialog then only reports them.
const refused = ref([])

const count = computed(() => sessionIds.value.length)
const runningCount = computed(() => refused.value.filter(r => r.reason === 'running').length)
const failedCount = computed(() => refused.value.filter(r => r.reason === 'files').length)

function open(ids) {
    if (isDeleting.value) return
    sessionIds.value = [...ids]
    error.value = null
    refused.value = []
    if (dialogRef.value) dialogRef.value.open = true
}

function close() {
    if (dialogRef.value) dialogRef.value.open = false
}

/** Leave the page of a deleted session for its project (or for all projects). */
function leaveDeleted(deleted) {
    if (!deleted.includes(route.params.sessionId)) return
    const target = String(route.name).startsWith('projects-')
        ? { name: 'projects-all' }
        : { name: 'project', params: { projectId: route.params.projectId } }
    router.push({ ...target, query: route.query })
}

async function handleDelete() {
    if (isDeleting.value) return
    isDeleting.value = true
    error.value = null
    try {
        const result = await store.deleteSessions(sessionIds.value)
        leaveDeleted(result.deleted)
        // A session that no longer exists is what was asked for.
        refused.value = result.refused.filter(r => r.reason !== 'not_found')
        if (!refused.value.length) close()
    } catch (err) {
        error.value = err.uiMessage || err.message || localUiMessage('session.delete.requestFailed')
    } finally {
        isDeleting.value = false
    }
}

defineExpose({ open })
</script>

<template>
    <wa-dialog ref="dialogRef" :label="$t('session.delete.title', { count }, count)">
        <template v-if="refused.length">
            <wa-callout v-if="runningCount" variant="warning">{{ $t('session.delete.running', { count: runningCount }, runningCount) }}</wa-callout>
            <wa-callout v-if="failedCount" variant="danger">{{ $t('session.delete.failed', { count: failedCount }, failedCount) }}</wa-callout>
        </template>
        <template v-else>
            <p>{{ $t('session.delete.warning') }}</p>
            <wa-callout v-if="error" variant="danger">{{ resolveUiMessage(error) }}</wa-callout>
        </template>

        <wa-button slot="footer" variant="neutral" appearance="plain" @click="close">
            {{ refused.length ? $t('common.actions.close') : $t('common.actions.cancel') }}
        </wa-button>
        <wa-button v-if="!refused.length" slot="footer" variant="danger" :loading="isDeleting" @click="handleDelete">
            <wa-icon slot="start" name="trash"></wa-icon>
            {{ $t('common.actions.delete') }}
        </wa-button>
    </wa-dialog>
</template>

<style scoped>
wa-dialog {
    --width: min(30rem, calc(100vw - 2rem));
}
</style>
