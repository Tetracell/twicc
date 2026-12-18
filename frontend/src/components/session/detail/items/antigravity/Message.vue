<script setup>
/**
 * Antigravity user and assistant messages. A planner line that has both text
 * and thinking is one assistant message: its thinking comes first.
 */
import { computed } from 'vue'
import { plannerText, userRequestText } from '../../../../../providers/antigravity/canonical'
import TextContent from '../TextContent.vue'
import Reasoning from './Reasoning.vue'

const props = defineProps({
    data: { type: Object, required: true },
    kind: {
        type: String,
        required: true,
        validator: (value) => ['user_message', 'assistant_message'].includes(value),
    },
    inlineContext: { type: Object, default: null },
    sessionId: { type: String, required: true },
    lineNum: { type: Number, required: true },
})

const text = computed(() => (props.kind === 'user_message' ? userRequestText(props.data) : plannerText(props.data)))
</script>

<template>
    <Reasoning v-if="kind === 'assistant_message'" :data="data" :session-id="sessionId" :line-num="lineNum" />
    <TextContent
        v-if="text"
        :text="text"
        :inline-context="kind === 'assistant_message' ? inlineContext : null"
        :role="kind === 'user_message' ? 'user' : 'assistant'"
    />
</template>
