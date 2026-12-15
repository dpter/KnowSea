<script setup lang="ts">
import { computed } from 'vue'
import MarkdownIt from 'markdown-it'

const props = defineProps<{ content: string }>()
const md = new MarkdownIt({ html: false, breaks: true }).disable('image')
const rendered = computed(() => md.render(props.content))
</script>

<template><div class="markdown-answer" v-html="rendered" /></template>

<style scoped>
.markdown-answer { overflow-wrap: anywhere; max-width: 100%; overflow-x: auto; }
.markdown-answer :deep(> :first-child) { margin-top: 0; }
.markdown-answer :deep(> :last-child) { margin-bottom: 0; }
.markdown-answer :deep(pre) { padding: 12px; border-radius: 6px; background: #182335; color: #eef3ff; overflow: auto; }
.markdown-answer :deep(table) { border-collapse: collapse; background: white; }
.markdown-answer :deep(th), .markdown-answer :deep(td) { border: 1px solid #dbe4f5; padding: 5px 10px; }
.markdown-answer :deep(th) { background: #eef3ff; }
.markdown-answer :deep(blockquote) { margin: 8px 0; padding-left: 12px; border-left: 3px solid #9ab7f8; }
.markdown-answer :deep(ul), .markdown-answer :deep(ol) { padding-left: 22px; }
</style>
