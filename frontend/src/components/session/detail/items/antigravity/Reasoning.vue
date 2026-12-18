<script setup>
/**
 * Antigravity thinking: the ``thinking`` text of a planner line, shown with
 * the same collapsible card as Codex reasoning (which takes a list of summary
 * entries, so the single text is wrapped into one).
 */
import { computed } from 'vue'
import { plannerThinking } from '../../../../../providers/antigravity/canonical'
import CodexReasoning from '../codex/Reasoning.vue'

const props = defineProps({
    data: { type: Object, required: true },
    sessionId: { type: String, required: true },
    lineNum: { type: Number, required: true },
})

const text = computed(() => plannerThinking(props.data))
const asSummary = computed(() => ({ payload: { summary: [{ type: 'summary_text', text: text.value }] } }))
</script>

<template>
    <CodexReasoning v-if="text" :data="asSummary" :session-id="sessionId" :line-num="lineNum" />
</template>
