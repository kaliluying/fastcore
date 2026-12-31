<template>
  <div class="fa-citation-list">
    <template v-if="citations && citations.length > 0">
      <div v-for="(citation, index) in citations" :key="citation.id" class="fa-citation-item">
        <div class="fa-citation-item__header">
          <span class="fa-citation-item__number fa-data fa-num">{{ index + 1 }}</span>
          <button
            type="button"
            class="fa-citation-item__title"
            :class="{ 'fa-citation-item__title--link': isNavigableCitation(citation) }"
            :aria-label="
              isNavigableCitation(citation)
                ? t('ai.citationList.jumpToChunkAria', { title: citation.title })
                : undefined
            "
            @click="handleCitationClick(citation)"
          >
            {{ citation.title }}
          </button>
          <button
            type="button"
            class="fa-citation-item__expand"
            :aria-expanded="expandedIds.has(citation.id) ? 'true' : 'false'"
            :aria-label="t('ai.citationList.expandAria', { title: citation.title })"
            @click="toggleExpand(citation.id)"
          >
            <Icon
              :icon="expandedIds.has(citation.id) ? 'ri:arrow-up-s-line' : 'ri:arrow-down-s-line'"
            />
          </button>
        </div>
        <div
          v-if="
            citation.document_id != null ||
            citation.chunk_index != null ||
            isNavigableCitation(citation)
          "
          class="fa-citation-item__meta fa-data fa-num"
        >
          <span v-if="citation.document_id != null">{{
            t("ai.citationList.documentLabel", { id: citation.document_id })
          }}</span>
          <span v-if="citation.chunk_index != null">{{
            t("ai.citationList.chunkLabel", { index: citation.chunk_index })
          }}</span>
          <button
            v-if="isNavigableCitation(citation)"
            type="button"
            class="fa-citation-item__jump"
            :aria-label="t('ai.citationList.jumpToChunkAria', { title: citation.title })"
            @click="navigateToCitation(citation)"
          >
            {{ t("ai.citationList.viewOriginalChunk") }}
          </button>
        </div>
        <div
          v-if="expandedIds.has(citation.id) && citation.snippet"
          class="fa-citation-item__snippet"
        >
          {{ citation.snippet }}
        </div>
      </div>
    </template>
    <div v-else class="fa-citation-list__empty">{{ t("ai.citationList.empty") }}</div>
  </div>
</template>

<script setup lang="ts">
import { ref } from "vue";
import { Icon } from "@iconify/vue";
import { useRouter } from "vue-router";
import { t } from "@/locales";

defineOptions({ name: "FaCitationList" });

import type { ChatCitation } from "../chat/types";

defineProps<{ citations: ChatCitation[] }>();
const emit = defineEmits<{ select: [citation: ChatCitation] }>();

const router = useRouter();
const expandedIds = ref(new Set<string>());

function isPositiveInt(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value > 0;
}

function isNonNegativeInt(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isNavigableCitation(citation: ChatCitation): boolean {
  return isPositiveInt(citation.document_id);
}

function buildCitationRouteQuery(citation: ChatCitation): Record<string, string> {
  const query: Record<string, string> = {};
  if (isPositiveInt(citation.knowledge_base_id)) {
    query.knowledgeBaseId = String(citation.knowledge_base_id);
  }
  if (isPositiveInt(citation.document_id)) {
    query.documentId = String(citation.document_id);
  }
  if (isNonNegativeInt(citation.chunk_index)) {
    query.chunkIndex = String(citation.chunk_index);
  }
  if (typeof citation.chunk_id === "string" && citation.chunk_id.trim()) {
    query.chunkId = citation.chunk_id.trim();
  }
  return query;
}

function navigateToCitation(citation: ChatCitation) {
  if (!isNavigableCitation(citation) || !router) return;
  void router.push({
    path: "/ai/document",
    query: buildCitationRouteQuery(citation),
  });
}

function handleCitationClick(citation: ChatCitation) {
  emit("select", citation);
  if (isNavigableCitation(citation)) {
    navigateToCitation(citation);
  }
}

function toggleExpand(id: string) {
  const next = new Set(expandedIds.value);
  if (next.has(id)) {
    next.delete(id);
  } else {
    next.add(id);
  }
  expandedIds.value = next;
}
</script>

<style scoped lang="scss">
.fa-citation-list {
  display: flex;
  flex-direction: column;
  gap: 10px;

  &__empty {
    padding: 16px;
    font-size: var(--fa-text-body);
    color: var(--fa-color-text-muted);
    text-align: center;
  }
}

.fa-citation-item {
  position: relative;
  overflow: hidden;
  background: var(--fa-color-surface);
  border: 1px solid var(--fa-color-border);
  border-radius: var(--fa-radius-control);
  box-shadow: var(--fa-soft-shadow);
  transition:
    transform var(--fa-motion-control),
    border-color var(--fa-motion-control),
    box-shadow var(--fa-motion-control);

  &:hover {
    border-color: color-mix(in srgb, var(--theme-color) 40%, var(--fa-color-border));
    box-shadow: var(--fa-panel-shadow);
    transform: translateY(-1px);
  }

  &__header {
    display: flex;
    gap: 8px;
    align-items: center;
    padding: 8px 10px;
    background: transparent;
  }

  &__number {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    width: 22px;
    height: 22px;
    font-size: 11px;
    font-weight: 600;
    color: var(--theme-color);
    background: color-mix(in srgb, var(--theme-color) 12%, transparent);
    border-radius: 6px;
  }

  &__title {
    flex: 1;
    min-width: 0;
    padding: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 13px;
    font-weight: 550;
    line-height: var(--fa-leading-normal);
    color: var(--el-text-color-primary);
    text-align: left;
    overflow-wrap: anywhere;
    white-space: normal;
    cursor: pointer;
    background: none;
    border: none;
    transition: color 0.15s ease;

    &:hover {
      color: var(--theme-color);
    }

    &:focus-visible {
      outline: 2px solid var(--theme-color);
      outline-offset: 2px;
      border-radius: 4px;
    }

    &--link {
      text-decoration: underline;
      text-decoration-color: color-mix(in srgb, var(--theme-color) 40%, transparent);
      text-underline-offset: 3px;
    }
  }

  &__expand {
    display: flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    color: var(--fa-color-text-muted);
    cursor: pointer;
    background: none;
    border: none;
    border-radius: var(--fa-radius-control);
    transition:
      background-color 0.15s ease,
      color 0.15s ease;

    &:hover {
      color: var(--fa-color-text);
      background: var(--fa-hover-color);
    }

    &:focus-visible {
      outline: 2px solid var(--theme-color);
      outline-offset: 2px;
    }
  }

  &__meta {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    padding: 0 10px 8px 38px;
    font-size: 11px;
    color: var(--fa-color-text-muted);

    span {
      padding: 1px 6px;
      background: var(--fa-color-canvas);
      border: 1px solid var(--fa-color-border);
      border-radius: 4px;
    }
  }

  &__jump {
    padding: 1px 6px;
    font: inherit;
    font-size: 11px;
    font-weight: 500;
    color: var(--theme-color);
    cursor: pointer;
    background: color-mix(in srgb, var(--theme-color) 8%, transparent);
    border: 1px solid color-mix(in srgb, var(--theme-color) 28%, transparent);
    border-radius: 4px;
    transition:
      background-color 0.15s ease,
      border-color 0.15s ease;

    &:hover {
      background: color-mix(in srgb, var(--theme-color) 16%, transparent);
      border-color: var(--theme-color);
    }

    &:focus-visible {
      outline: 2px solid var(--theme-color);
      outline-offset: 2px;
    }
  }

  &__snippet {
    padding: 8px 12px;
    font-size: var(--fa-text-caption);
    line-height: 1.55;
    color: var(--fa-color-text-muted);
    overflow-wrap: anywhere;
    white-space: pre-wrap;
    background: var(--fa-color-surface-raised);
    border-top: 1px dashed var(--fa-color-border);
  }

  @media (prefers-reduced-motion: reduce) {
    transition: none;

    &:hover {
      transform: none;
    }
  }
}

@media (width <= 768px) {
  .fa-citation-item__expand {
    width: 44px;
    height: 44px;
  }

  .fa-citation-item__title {
    min-height: 44px;
  }
}
</style>
