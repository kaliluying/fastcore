<template>
  <div class="online-user-list">
    <div v-loading="loading" class="online-user-scroll">
      <div
        v-for="item in rows"
        :key="item.session_id"
        role="button"
        tabindex="0"
        class="online-user-item"
        :class="{ 'is-selected': item.session_id === localSelected }"
        @click="handleSelect(item.session_id)"
        @keydown.enter.self="handleSelect(item.session_id)"
        @keydown.space.prevent.self="handleSelect(item.session_id)"
      >
        <span class="online-user-avatar" :style="avatarStyle(item)">
          {{ userInitial(item) }}
        </span>
        <span class="online-user-main">
          <span class="online-user-top">
            <strong>{{ item.name || item.user_name || t("system.online.unknownUser") }}</strong>
            <em class="is-online">{{ t("system.online.onlineBadge") }}</em>
            <em v-if="item.is_current" class="is-current">{{ t("system.online.currentBadge") }}</em>
          </span>
          <span class="online-user-meta">
            <span><FaSvgIcon icon="ri:global-line" />{{ item.ipaddr || "—" }}</span>
            <span
              ><FaSvgIcon icon="ri:map-pin-line" />{{
                item.login_location || t("system.online.unknownLocation")
              }}</span
            >
          </span>
          <span class="online-user-meta">
            <span>
              <FaSvgIcon icon="ri:computer-line" />{{
                item.browser || t("system.online.unknownBrowser")
              }}
              · {{ item.os || t("system.online.unknownOs") }}
            </span>
            <span
              ><FaSvgIcon icon="ri:time-line" />{{
                formatDateTimeOrFallback(item.login_time)
              }}</span
            >
          </span>
        </span>
        <button
          v-hasPerm="['module_system:online:delete']"
          type="button"
          class="online-kick"
          :title="t('system.online.kickTitle')"
          :disabled="kickingId === item.session_id"
          @click.stop="kickSession(item)"
        >
          {{ t("system.online.kickBtn") }}
        </button>
      </div>
      <div v-if="!rows.length && !loading" class="online-user-empty">
        {{ t("system.online.noOnlineUsers") }}
      </div>
    </div>

    <ElPagination
      v-model:current-page="pageNo"
      v-model:page-size="pageSize"
      class="online-user-pagination"
      layout="prev, pager, next"
      :total="total"
      :pager-count="5"
      size="small"
      @current-change="loadRows"
    />

    <div class="online-status-bottom">
      <span><i class="is-online" />{{ t("system.online.onlineBadge") }}</span>
      <span><i class="is-offline" />{{ t("system.online.offlineLegend") }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import FaSvgIcon from "@/components/base/fa-svg-icon/index.vue";
import OnlineAPI, { type OnlineUserItem } from "@/api/module_system/online";
import { confirmDelete } from "@/hooks/core/useConfirm";
import { redirectToLogin } from "@/utils/auth";
import { formatDateTimeOrFallback } from "@/utils/common";
import { t } from "@/locales";

defineOptions({ name: "OnlineUserList" });

const props = withDefaults(
  defineProps<{
    searchIp?: string;
    searchLocation?: string;
    selectedSessionId?: string | null;
    refreshKey?: number;
  }>(),
  { searchIp: "", searchLocation: "", selectedSessionId: null, refreshKey: 0 }
);

const emit = defineEmits<{ selectUser: [sessionId: string]; kicked: [sessionId: string] }>();

const rows = ref<OnlineUserItem[]>([]);
const localSelected = ref<string | null>(null);
const pageNo = ref(1);
const pageSize = ref(10);
const total = ref(0);
const loading = ref(false);
const kickingId = ref<string | null>(null);
let searchTimer: ReturnType<typeof setTimeout> | undefined;

watch(
  () => props.selectedSessionId,
  (value) => {
    localSelected.value = value ?? null;
  },
  { immediate: true }
);

function handleSelect(sessionId: string): void {
  localSelected.value = localSelected.value === sessionId ? null : sessionId;
  emit("selectUser", sessionId);
}

function search(): void {
  pageNo.value = 1;
  void loadRows();
}

async function kickSession(item: OnlineUserItem): Promise<void> {
  const displayName = item.name || item.user_name || item.session_id;
  const prompt = item.is_current
    ? t("system.online.kickCurrentPrompt", { name: displayName })
    : t("system.online.kickOtherPrompt", { name: displayName });
  try {
    await confirmDelete(prompt);
  } catch {
    return;
  }

  kickingId.value = item.session_id;
  try {
    await OnlineAPI.forceLogout(item.session_id);
    if (item.is_current) {
      await redirectToLogin(t("system.online.kickedCurrentRedirect"));
      return;
    }
    ElMessage.success(t("system.online.kickSuccess"));
    emit("kicked", item.session_id);
  } finally {
    kickingId.value = null;
  }
}

async function loadRows(): Promise<void> {
  loading.value = true;
  try {
    const res = await OnlineAPI.list({
      page_no: pageNo.value,
      page_size: pageSize.value,
      ipaddr: props.searchIp.trim() || undefined,
      login_location: props.searchLocation.trim() || undefined,
    });
    rows.value = res.data.data?.items ?? [];
    total.value = res.data.data?.total ?? 0;
    if (!rows.value.length && pageNo.value > 1) {
      pageNo.value -= 1;
      await loadRows();
      return;
    }
    if (!props.selectedSessionId) {
      const current = rows.value.find((item) => item.is_current);
      if (current) {
        localSelected.value = current.session_id;
        emit("selectUser", current.session_id);
      }
    }
  } catch {
    rows.value = [];
    total.value = 0;
  } finally {
    loading.value = false;
  }
}

watch(
  () => [props.searchIp, props.searchLocation],
  () => {
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = setTimeout(search, 300);
  }
);

watch(
  () => props.refreshKey,
  () => void loadRows()
);

onMounted(() => void loadRows());

function userInitial(row: OnlineUserItem): string {
  return (row.name || row.user_name || "U").trim().slice(0, 1).toUpperCase();
}

function avatarStyle(row: OnlineUserItem): Record<string, string> {
  const source = row.session_id || row.user_name || "online";
  let hash = 0;
  for (let i = 0; i < source.length; i += 1) hash = (hash * 31 + source.charCodeAt(i)) % 360;
  return {
    background: `linear-gradient(135deg, hsl(${hash} 62% 54%), hsl(${(hash + 38) % 360} 68% 46%))`,
  };
}
</script>

<style scoped lang="scss">
.online-user-list {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

.online-user-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

.online-user-item {
  display: flex;
  flex: none;
  gap: 9px;
  align-items: flex-start;
  width: 100%;
  padding: 9px 8px;
  margin-bottom: 4px;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 1px solid transparent;
  border-radius: 9px;
  transition: 0.18s ease;
}

.online-user-item:hover {
  background: var(--default-box-color);
}

.online-user-item.is-selected {
  background: color-mix(in srgb, var(--el-color-primary) 8%, var(--default-box-color));
  border-color: color-mix(in srgb, var(--el-color-primary) 35%, transparent);
}

.online-user-avatar {
  display: grid;
  flex: none;
  place-items: center;
  width: 30px;
  height: 30px;
  font-size: 12px;
  font-weight: 700;
  color: #fff;
  border-radius: 50%;
}

.online-user-main {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.online-user-top {
  display: flex;
  gap: 6px;
  align-items: center;
}

.online-user-top strong {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 12px;
  color: var(--fa-color-text);
  white-space: nowrap;
}

.online-user-top em {
  flex: none;
  padding: 1px 4px;
  font-size: 9px;
  font-style: normal;
  border-radius: 3px;
}

.online-user-top .is-online {
  color: var(--el-color-success);
  background: color-mix(in srgb, var(--el-color-success) 10%, transparent);
}

.online-user-top .is-current {
  color: var(--el-color-primary);
  background: color-mix(in srgb, var(--el-color-primary) 12%, transparent);
}

.online-user-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 8px;
  font-size: 10px;
  color: var(--fa-color-text-muted);
}

.online-user-meta span {
  display: inline-flex;
  gap: 3px;
  align-items: center;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.online-kick {
  flex: none;
  padding: 2px 6px;
  font-size: 10px;
  color: var(--el-color-danger);
  cursor: pointer;
  background: color-mix(in srgb, var(--el-color-danger) 8%, transparent);
  border: 1px solid color-mix(in srgb, var(--el-color-danger) 20%, transparent);
  border-radius: 4px;
  opacity: 0;
  transition: opacity 0.16s ease;
}

.online-user-item:hover .online-kick,
.online-user-item.is-selected .online-kick {
  opacity: 1;
}

@media (hover: none) {
  .online-kick {
    opacity: 1;
  }
}

.online-user-empty {
  padding: 40px 0;
  font-size: 11px;
  color: var(--fa-color-text-muted);
  text-align: center;
}

.online-user-pagination {
  justify-content: center;
  padding: 6px 0;
  border-top: 1px solid var(--fa-color-border);
}

.online-status-bottom {
  display: flex;
  flex: none;
  gap: 16px;
  align-items: center;
  justify-content: flex-end;
  padding: 9px 2px 2px;
  margin-top: auto;
  font-size: 10px;
  color: var(--fa-color-text-muted);
  border-top: 1px solid var(--fa-color-border);
}

.online-status-bottom span {
  display: inline-flex;
  gap: 6px;
  align-items: center;
}

.online-status-bottom i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.online-status-bottom .is-online {
  background: var(--el-color-success);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--el-color-success) 12%, transparent);
}

.online-status-bottom .is-offline {
  background: var(--el-color-danger);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--el-color-danger) 12%, transparent);
}
</style>
