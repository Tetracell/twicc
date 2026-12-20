<script setup>
/**
 * Antigravity user and assistant messages. A planner line that has both text
 * and thinking is one assistant message: its thinking comes first.
 *
 * ``agy`` takes attachments as files only, so a user message has no native
 * media: its strip comes from the attachment manifest (``twicc_attachments``)
 * or, before the real line arrives, from the optimistic bubble's items.
 */
import { computed } from 'vue'
import { plannerText, userRequestText } from '../../../../../providers/antigravity/canonical'
import { messageAttachmentLayout } from '../../../../../utils/attachmentStrip'
import { useAttachmentStripContext } from '../../../../../composables/useAttachmentStripContext'
import AttachmentStrip from '../../../../media/AttachmentStrip.vue'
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

const { share: attachmentShareMode, openArtifact } = useAttachmentStripContext(() => props.sessionId)
const attachmentStrip = computed(() => {
    if (props.kind !== 'user_message') return null
    return messageAttachmentLayout(props.data, [], { share: attachmentShareMode }).strip
})
</script>

<template>
    <Reasoning v-if="kind === 'assistant_message'" :data="data" :session-id="sessionId" :line-num="lineNum" />
    <AttachmentStrip
        v-if="attachmentStrip?.length"
        :items="attachmentStrip"
        @open-artifact="openArtifact"
    />
    <TextContent
        v-if="text"
        :text="text"
        :inline-context="kind === 'assistant_message' ? inlineContext : null"
        :role="kind === 'user_message' ? 'user' : 'assistant'"
    />
</template>
