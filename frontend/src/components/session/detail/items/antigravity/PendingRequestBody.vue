<script setup>
// A tool approval raised by ``agy``. It offers two answers, this call only: allow or deny.
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { canStealFocus } from '../../../../../utils/focusGuard'

const props = defineProps({
    pendingRequest: { type: Object, required: true },
    isResponding: { type: Boolean, default: false },
    sessionId: { type: String, required: true },
})
const emit = defineEmits(['submit'])

const toolInput = computed(() => JSON.stringify(props.pendingRequest.tool_input ?? {}, null, 2))

const approveButtonRef = ref(null)
function focusApproveButton() {
    nextTick(() => {
        if (canStealFocus()) approveButtonRef.value?.focus()
    })
}
onMounted(focusApproveButton)
watch(() => props.pendingRequest?.request_id, focusApproveButton)
</script>

<template>
    <div class="antigravity-pending-body">
        <code class="tool-name">{{ pendingRequest.tool_name }}</code>
        <pre class="tool-input">{{ toolInput }}</pre>
        <div class="actions">
            <wa-button
                variant="danger"
                appearance="outlined"
                size="small"
                :loading="isResponding"
                :disabled="isResponding"
                @click="emit('submit', { decision: 'deny' })"
            >{{ $t('session.approval.deny') }}</wa-button>
            <wa-button
                ref="approveButtonRef"
                class="auto-focused"
                variant="brand"
                size="small"
                :loading="isResponding"
                :disabled="isResponding"
                @click="emit('submit', { decision: 'allow' })"
            >{{ $t('session.approval.approve') }}</wa-button>
        </div>
    </div>
</template>

<style scoped>
.antigravity-pending-body {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
    flex: 1;
    min-height: 0;
    overflow-y: auto;
}

.tool-name,
.tool-input {
    font-family: var(--wa-font-family-mono);
    font-size: var(--wa-font-size-s);
}

.tool-input {
    margin: 0;
    padding: var(--wa-space-s);
    background: var(--wa-color-neutral-fill-quiet);
    border-radius: var(--wa-border-radius-m);
    white-space: pre-wrap;
    word-break: break-word;
    overflow: auto;
}

.actions {
    display: flex;
    justify-content: flex-end;
    gap: var(--wa-space-s);
}

wa-button.auto-focused:focus-within::part(base) {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}
</style>
