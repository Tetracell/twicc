<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { annotationValueText, ORCHESTRATION_PROCESS_STATUS } from '../../utils/orchestrationView'
import { sessionRouteLocation } from '../../utils/sessionRoute'
import CostDisplay from '../ui/CostDisplay.vue'
import ProviderIcon from '../ui/ProviderIcon.vue'

const props = defineProps({
    sessionId: { type: String, required: true },
})

const store = useDataStore()
const settings = useSettingsStore()
const route = useRoute()
const session = computed(() => store.getSession(props.sessionId))
const title = computed(() => session.value?.title?.trim() || props.sessionId.slice(0, 8))
const target = computed(() => sessionRouteLocation(session.value, route))
const processStatus = computed(() =>
    ORCHESTRATION_PROCESS_STATUS[store.getProcessState(props.sessionId)?.state] ?? ORCHESTRATION_PROCESS_STATUS.dead,
)
const annotation = computed(() => {
    const annotations = session.value?.annotations
    return annotations && Object.hasOwn(annotations, 'status') ? annotationValueText(annotations.status) : ''
})
</script>

<template>
    <RouterLink v-if="session" :to="target" class="child-session-chip" :title="title">
        <ProviderIcon :provider="session.provider" />
        <span
            class="child-process-state"
            role="img"
            :aria-label="$t(processStatus.label)"
            :title="$t(processStatus.label)"
            :style="{ backgroundColor: processStatus.color }"
        ></span>
        <span class="child-title">{{ title }}</span>
        <span v-if="annotation" class="child-annotation" :title="annotation">{{ annotation }}</span>
        <CostDisplay v-if="settings.areCostsShown && session.total_cost > 0" :cost="session.total_cost" />
    </RouterLink>
</template>

<style scoped>
.child-session-chip {
    display: inline-flex;
    flex: none;
    align-items: center;
    gap: var(--wa-space-2xs);
    padding: var(--wa-space-3xs) var(--wa-space-xs);
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-pill);
    color: var(--wa-color-text-normal);
    text-decoration: none;
    white-space: nowrap;
}

.child-session-chip:hover {
    background: var(--wa-color-surface-raised);
}

.child-process-state {
    flex: none;
    inline-size: 0.5em;
    block-size: 0.5em;
    border-radius: 50%;
}

.child-title, .child-annotation {
    overflow: hidden;
    text-overflow: ellipsis;
}

.child-title {
    max-inline-size: 16ch;
}

.child-annotation {
    max-inline-size: 12ch;
    color: var(--wa-color-text-quiet);
}
</style>
