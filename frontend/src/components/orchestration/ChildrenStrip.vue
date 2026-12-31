<script setup>
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useDataStore } from '../../stores/data'
import { sessionRouteLocation } from '../../utils/sessionRoute'
import ChildSessionChip from './ChildSessionChip.vue'

const props = defineProps({
    sessionId: { type: String, required: true },
    projectId: { type: String, required: true },
})

const store = useDataStore()
const route = useRoute()
const childIds = computed(() => store.getDirectChildIds(props.sessionId))
const orchestrationRoute = computed(() => sessionRouteLocation(
    { id: props.sessionId, project_id: props.projectId }, route, { tab: 'orchestration' },
))
</script>

<template>
    <nav v-if="childIds?.size" class="children-strip" :aria-label="$t('session.orchestration.directChildren')">
        <div class="children-strip-chips">
            <ChildSessionChip v-for="id in childIds" :key="id" :session-id="id" />
        </div>
        <RouterLink class="children-strip-link" :to="orchestrationRoute">
            {{ $t('session.tabs.orchestration') }}
        </RouterLink>
    </nav>
</template>

<style scoped>
.children-strip {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    padding: var(--wa-space-2xs) var(--wa-space-s);
    border-block-start: 1px solid var(--wa-color-surface-border);
    font-size: var(--wa-font-size-s);
}

.children-strip-chips {
    display: flex;
    flex: 1;
    gap: var(--wa-space-xs);
    min-width: 0;
    overflow-x: auto;
    padding: var(--wa-space-3xs);
}

.children-strip-link {
    flex: none;
}
</style>
