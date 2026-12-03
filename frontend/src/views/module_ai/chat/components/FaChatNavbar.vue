<template>
  <div class="chat-navbar">
    <div class="navbar-left">
      <button
        type="button"
        class="collapse-btn"
        :aria-label="t('ai.chatNavbar.toggleSidebarAria')"
        @click="toggleSidebar"
      >
        <FaSvgIcon
          v-if="!props.isSidebarCollapsed"
          :icon="resolveIconForFaSvgIcon('layout_leftbar_close_line')"
          class="size-6"
        />
        <FaSvgIcon
          v-else
          :icon="resolveIconForFaSvgIcon('layout_leftbar_open_line')"
          class="size-6"
        />
      </button>
      <h1 class="workspace-title">{{ t("ai.chatNavbar.title") }}</h1>
    </div>
    <div class="navbar-right">
      <ElSelect
        :model-value="knowledgeBaseIds"
        multiple
        collapse-tags
        collapse-tags-tooltip
        clearable
        filterable
        class="knowledge-select"
        :aria-label="t('ai.chatNavbar.knowledgeSelectAria')"
        :placeholder="t('ai.chatNavbar.knowledgePlaceholder')"
        :no-data-text="t('ai.chatNavbar.noKnowledgeText')"
        @update:model-value="handleKnowledgeChange"
      >
        <ElOption
          v-for="item in knowledgeBases"
          :key="item.id"
          :label="item.name"
          :value="item.id || 0"
        />
      </ElSelect>
      <ElButton v-if="hasMessages" text :icon="Delete" @click="handleClearChat">{{
        t("ai.chatNavbar.clearChat")
      }}</ElButton>
      <ElButton text @click="emit('show-evidence')">{{ t("ai.chatNavbar.evidence") }}</ElButton>
      <ElButton text @click="emit('show-usage')">{{ t("ai.chatNavbar.todayUsage") }}</ElButton>
      <slot />
    </div>
  </div>
</template>

<script setup lang="ts">
import { resolveIconForFaSvgIcon } from "@utils";
import { computed } from "vue";
import { Delete } from "@element-plus/icons-vue";
import type { KnowledgeBase } from "@/api/module_ai/knowledge";
import { t } from "@/locales";

interface Props {
  messageCount: number;
  isSidebarCollapsed?: boolean;
  knowledgeBases?: KnowledgeBase[];
  knowledgeBaseIds?: number[];
}

interface Emits {
  (e: "clear-chat"): void;
  (e: "toggle-sidebar"): void;
  (e: "show-evidence"): void;
  (e: "show-usage"): void;
  (e: "update:knowledgeBaseIds", value: number[]): void;
}

const props = withDefaults(defineProps<Props>(), {
  isSidebarCollapsed: false,
  knowledgeBases: () => [],
  knowledgeBaseIds: () => [],
});
const emit = defineEmits<Emits>();

const hasMessages = computed(() => props.messageCount > 0);

const handleClearChat = () => {
  emit("clear-chat");
};

const toggleSidebar = () => {
  emit("toggle-sidebar");
};

const handleKnowledgeChange = (value: number[]) => {
  emit("update:knowledgeBaseIds", value);
};
</script>

<style lang="scss" scoped>
.chat-navbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 10px 16px;
  color: var(--fa-color-text);
  background: var(--fa-color-surface);
  border-bottom: 1px solid var(--fa-card-border);
  backdrop-filter: blur(14px) saturate(180%);
}

.navbar-left,
.navbar-right {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.navbar-right {
  flex: 1 1 320px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.navbar-left {
  flex-shrink: 0;
}

.workspace-title {
  flex-shrink: 0;
  margin: 0;
  font-size: 15px;
  font-weight: 650;
  letter-spacing: -0.01em;
  white-space: nowrap;
}

.collapse-btn {
  display: grid;
  flex-shrink: 0;
  place-items: center;
  width: 34px;
  height: 34px;
  padding: 0;
  color: inherit;
  cursor: pointer;
  background: transparent;
  border: 1px solid var(--fa-color-border);
  border-radius: var(--fa-radius-control);
  transition:
    background-color var(--fa-motion-control),
    border-color var(--fa-motion-control),
    color var(--fa-motion-control);

  &:hover {
    color: var(--theme-color);
    background: var(--fa-hover-color);
    border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-color-border));
  }

  &:focus-visible {
    outline: 2px solid var(--theme-color);
    outline-offset: 2px;
  }
}

.knowledge-select {
  width: 220px;

  :deep(.el-select__wrapper) {
    border-radius: var(--fa-radius-control);
  }
}

.navbar-right :deep(.el-button) {
  margin: 0;
  font-size: 13px;
  color: var(--fa-color-text);
  border-radius: var(--fa-radius-control);
  transition:
    background-color var(--fa-motion-control),
    color var(--fa-motion-control);

  &:hover {
    color: var(--theme-color);
    background: var(--fa-hover-color);
  }
}

@media (prefers-reduced-motion: reduce) {
  .collapse-btn,
  .navbar-right :deep(.el-button) {
    transition: none;
  }
}

@media (width <= 1024px) {
  .chat-navbar {
    gap: 8px;
    padding: 8px 12px;
  }

  .navbar-right {
    gap: 4px;
  }
}

@media (width <= 768px) {
  .collapse-btn,
  .navbar-right :deep(.el-button) {
    min-height: 44px;
  }
}

@media (width <= 640px) {
  .navbar-right {
    width: 100%;
  }

  .knowledge-select {
    flex: 0 0 100%;
    width: 100%;
    min-width: 0;
  }

  .navbar-right :deep(.el-button) {
    padding: 8px;
    font-size: 12px;
  }
}
</style>
