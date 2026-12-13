<template>
  <div class="fa-full-height online-page">
    <FaPageHeader
      class="online-header"
      :title="t('system.online.title')"
      :description="t('system.online.description')"
    />

    <section class="online-stats" :aria-label="t('system.online.statsAria')">
      <article v-for="card in statCards" :key="card.key" class="online-stat-card">
        <span class="online-stat-icon" :class="card.tone">
          <FaSvgIcon :icon="card.icon" />
        </span>
        <span class="online-stat-main">
          <small>{{ card.label }}</small>
          <strong>{{ card.value }}</strong>
        </span>
      </article>
    </section>

    <div class="online-stage">
      <div class="online-stage__map">
        <OnlineWorldMap
          :selected-session-id="selectedSessionId"
          :refresh-key="refreshKey"
          @select-user="selectSession"
        />
      </div>

      <aside class="online-stage__side">
        <ElTabs v-model="sideTab" class="online-side-tabs">
          <ElTabPane :label="t('system.online.onlineUsersTab')" name="online">
            <div class="online-side-pane">
              <div class="online-side-search">
                <ElInput
                  v-model="searchIp"
                  :placeholder="t('system.online.ipPlaceholder')"
                  clearable
                />
                <ElInput
                  v-model="searchLocation"
                  :placeholder="t('system.online.locationPlaceholder')"
                  clearable
                />
              </div>

              <div class="online-side-title">
                <span
                  >{{ t("system.online.listHeading") }}
                  <small>{{ t("system.online.listSubheading") }}</small></span
                >
                <ElButton
                  v-hasPerm="['module_system:online:delete']"
                  link
                  type="danger"
                  size="small"
                  :loading="clearing"
                  :disabled="otherSessionsCount === 0"
                  @click="handleClearAll"
                >
                  {{ t("system.online.clearAllBtn") }}
                </ElButton>
              </div>

              <OnlineUserList
                :search-ip="searchIp"
                :search-location="searchLocation"
                :selected-session-id="selectedSessionId"
                :refresh-key="refreshKey"
                @select-user="selectSession"
                @kicked="handleKicked"
              />
            </div>
          </ElTabPane>
          <ElTabPane :label="t('system.online.recentLoginsTab')" name="login">
            <div class="online-side-pane">
              <OnlineLoginList :refresh-key="refreshKey" />
            </div>
          </ElTabPane>
        </ElTabs>
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import FaSvgIcon from "@/components/base/fa-svg-icon/index.vue";
import FaPageHeader from "@/components/layouts/fa-page-header/index.vue";
import OnlineAPI, { type OnlineOverview } from "@/api/module_system/online";
import { confirmDelete } from "@/hooks/core/useConfirm";
import OnlineWorldMap from "./components/OnlineWorldMap.vue";
import OnlineUserList from "./components/OnlineUserList.vue";
import OnlineLoginList from "./components/OnlineLoginList.vue";
import { t } from "@/locales";

defineOptions({ name: "OnlineUser", inheritAttrs: false });

const clearing = ref(false);
const searchIp = ref("");
const searchLocation = ref("");
const selectedSessionId = ref<string | null>(null);
const refreshKey = ref(0);
const sideTab = ref("online");

const overview = ref<OnlineOverview>({
  online_sessions: 0,
  online_users: 0,
  today_login_count: 0,
  today_unique_users: 0,
  today_failed_count: 0,
});

const otherSessionsCount = computed(() => Math.max(0, overview.value.online_sessions - 1));

const statCards = computed(() => [
  {
    key: "online_sessions",
    label: t("system.online.statOnlineSessions"),
    value: overview.value.online_sessions,
    icon: "ri:user-voice-line",
    tone: "primary",
  },
  {
    key: "online_users",
    label: t("system.online.statOnlineUsers"),
    value: overview.value.online_users,
    icon: "ri:team-line",
    tone: "success",
  },
  {
    key: "today_login_count",
    label: t("system.online.statTodayLogins"),
    value: overview.value.today_login_count,
    icon: "ri:login-box-line",
    tone: "primary",
  },
  {
    key: "today_unique_users",
    label: t("system.online.statTodayUniqueUsers"),
    value: overview.value.today_unique_users,
    icon: "ri:user-star-line",
    tone: "success",
  },
  {
    key: "today_failed_count",
    label: t("system.online.statTodayFailed"),
    value: overview.value.today_failed_count,
    icon: "ri:error-warning-line",
    tone: "danger",
  },
]);

async function loadOverview(): Promise<void> {
  try {
    const res = await OnlineAPI.overview();
    overview.value = res.data.data;
  } catch {
    // 统计失败不阻断地图与会话列表
  }
}

function selectSession(sessionId: string): void {
  selectedSessionId.value = selectedSessionId.value === sessionId ? null : sessionId;
}

function handleKicked(sessionId: string): void {
  if (selectedSessionId.value === sessionId) selectedSessionId.value = null;
  refreshKey.value += 1;
}

watch(refreshKey, () => void loadOverview());
onMounted(() => void loadOverview());

async function handleClearAll(): Promise<void> {
  try {
    await confirmDelete(t("system.online.confirmClearAll"));
  } catch {
    return;
  }

  clearing.value = true;
  try {
    const res = await OnlineAPI.clear(true);
    const count = res.data.data?.cleared_count ?? 0;
    ElMessage.success(
      count > 0
        ? t("system.online.clearedOtherSessions", { count })
        : t("system.online.noOtherSessions")
    );
    selectedSessionId.value = null;
    refreshKey.value += 1;
  } finally {
    clearing.value = false;
  }
}
</script>

<style scoped lang="scss">
.online-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
  min-height: 0;
}

.online-header {
  flex: none;
}

.online-stats {
  display: grid;
  flex: none;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}

.online-stat-card {
  display: flex;
  gap: 10px;
  align-items: center;
  min-width: 0;
  padding: 10px 12px;
  background: var(--default-box-color);
  border: 1px solid var(--fa-color-border);
  border-radius: 10px;
}

.online-stat-icon {
  display: grid;
  flex: none;
  place-items: center;
  width: 30px;
  height: 30px;
  font-size: 15px;
  border-radius: 8px;
}

.online-stat-icon.primary {
  color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}

.online-stat-icon.success {
  color: var(--el-color-success);
  background: var(--el-color-success-light-9);
}

.online-stat-icon.danger {
  color: var(--el-color-danger);
  background: var(--el-color-danger-light-9);
}

.online-stat-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.online-stat-main small {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 11px;
  color: var(--fa-color-text-muted);
  white-space: nowrap;
}

.online-stat-main strong {
  font-size: 20px;
  font-weight: 650;
  font-variant-numeric: tabular-nums;
  line-height: 1.2;
  color: var(--fa-color-text);
}

.online-stage {
  position: relative;
  display: flex;
  flex: 1;
  min-height: 460px;
}

.online-stage__map {
  width: 100%;
  height: 100%;
}

.online-stage__map :deep(.online-map-card) {
  height: 100%;
  margin-bottom: 0;
}

.online-stage__map :deep(.online-map-main) {
  padding-right: 360px;
}

.online-stage__side {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  z-index: 20;
  display: flex;
  flex-direction: column;
  width: 360px;
  min-height: 0;
  padding: 14px;
  overflow: hidden;
  background: color-mix(in srgb, var(--default-box-color) 92%, transparent);
  border: 1px solid var(--fa-color-border);
  border-radius: 0 10px 10px 0;
  box-shadow: -18px 0 42px rgb(15 35 60 / 12%);
  backdrop-filter: blur(18px);
}

.online-side-tabs {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

.online-side-tabs :deep(.el-tabs__content) {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
}

.online-side-tabs :deep(.el-tab-pane) {
  display: flex;
  flex: 1;
  height: 100%;
  min-height: 0;
}

.online-side-pane {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
}

.online-side-search {
  display: grid;
  gap: 8px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--fa-color-border);
}

.online-side-title {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 4px 2px 2px;
}

.online-side-title span {
  display: inline-flex;
  gap: 6px;
  align-items: baseline;
  font-size: 12px;
  font-weight: 650;
  color: var(--fa-color-text);
}

.online-side-title small {
  font-size: 10px;
  color: var(--fa-color-text-muted);
}

@media (width <= 900px) {
  .online-page {
    height: auto;
  }

  .online-stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .online-stage {
    flex-direction: column;
    height: auto;
    min-height: 0;
  }

  .online-stage__map {
    height: 440px;
  }

  .online-stage__map :deep(.online-map-main) {
    padding-right: 0;
  }

  .online-stage__side {
    position: relative;
    inset: auto;
    width: 100%;
    height: 500px;
    margin-top: 10px;
    border-radius: 10px;
  }
}
</style>
