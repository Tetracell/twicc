<script setup>
/**
 * Antigravity tool_use: one planner line can carry several calls (answered by
 * as many following lines, paired by the backend). Each call gets its own
 * card, with the line's thinking above them.
 */
import { computed } from 'vue'
import { plannerToolCalls } from '../../../../../providers/antigravity/canonical'
import ToolUseContent from '../ToolUseContent.vue'
import Reasoning from './Reasoning.vue'

const props = defineProps({
    content: { type: Object, required: true },
    projectId: { type: String, required: true },
    sessionId: { type: String, required: true },
    parentSessionId: { type: String, default: null },
    lineNum: { type: Number, required: true },
})

const calls = computed(() => plannerToolCalls(props.content))
</script>

<template>
    <Reasoning :data="content" :session-id="sessionId" :line-num="lineNum" />
    <ToolUseContent
        v-for="call in calls"
        :key="call.id"
        :name="call.name"
        :input="call.input"
        :tool-id="call.id"
        :project-id="projectId"
        :session-id="sessionId"
        :parent-session-id="parentSessionId"
        :line-num="lineNum"
        :timestamp="content?.created_at"
    />
</template>
