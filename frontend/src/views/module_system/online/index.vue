<template>
  <div class="fa-full-height management-page online-page">
    <FaPageHeader
      title="在线用户"
      description="查看当前活跃登录会话，核对设备与登录地点并按需强制下线。"
    >
      <template #actions>
        <ElButton
          :aria-expanded="showFilters"
          aria-controls="online-filters"
          @click="showFilters = !showFilters"
        >
          {{ showFilters ? "收起筛选" : "展开筛选" }}
        </ElButton>
        <ElButton :loading="loading" @click="refreshAll">刷新列表</ElButton>
        <ElButton
          v-hasPerm="['module_system:online:delete']"
          type="danger"
          plain
          :loading="clearing"
          :disabled="otherSessionsCount === 0"
          @click="handleClearOthers"
        >
          强退其他全部
        </ElButton>
      </template>
    </FaPageHeader>

    <section class="online-metrics" aria-label="在线概览">
      <article v-for="card in statCards" :key="card.key" class="online-metric" :class="card.tone">
        <span class="online-metric__label">{{ card.label }}</span>
        <strong class="online-metric__value">{{ card.value }}</strong>
        <span class="online-metric__hint">{{ card.hint }}</span>
      </article>
    </section>

    <div class="fa-management-page">
      <ElCard v-show="showFilters" id="online-filters" shadow="never" class="online-filter-card">
        <ElForm class="online-filters" :inline="true" :model="query" @submit.prevent="handleSearch">
          <ElFormItem label="账号 / 昵称">
            <ElInput
              v-model="query.name"
              placeholder="输入登录账号或昵称"
              clearable
              maxlength="64"
              @keyup.enter="handleSearch"
            />
          </ElFormItem>
          <ElFormItem label="登录 IP">
            <ElInput
              v-model="query.ipaddr"
              placeholder="输入 IP 地址"
              clearable
              maxlength="64"
              @keyup.enter="handleSearch"
            />
          </ElFormItem>
          <ElFormItem label="登录地点">
            <ElInput
              v-model="query.login_location"
              placeholder="输入登录地点"
              clearable
              maxlength="64"
              @keyup.enter="handleSearch"
            />
          </ElFormItem>
          <ElFormItem>
            <ElButton type="primary" :loading="loading" @click="handleSearch">查询</ElButton>
            <ElButton @click="resetQuery">重置</ElButton>
          </ElFormItem>
        </ElForm>
      </ElCard>

      <ElCard shadow="never" class="fa-table-card">
        <div class="management-list-heading">
          <h2>活跃会话</h2>
          <span role="status">共 {{ total }} 个在线会话</span>
        </div>

        <FaAsyncState
          v-if="loadError"
          state="error"
          title="在线会话加载失败"
          description="当前筛选条件已保留，请重试。"
        >
          <template #action>
            <ElButton :loading="loading" @click="refreshAll">重试加载</ElButton>
          </template>
        </FaAsyncState>

        <ElTable
          v-else
          v-loading="loading"
          :data="rows"
          row-key="session_id"
          empty-text="当前没有匹配的在线会话"
        >
          <ElTableColumn label="用户" min-width="200">
            <template #default="{ row }">
              <div class="online-user-cell">
                <div class="online-user-cell__title">
                  <strong>{{ row.name || row.user_name || "未知用户" }}</strong>
                  <ElTag v-if="row.is_current" size="small" type="success" effect="light">
                    当前会话
                  </ElTag>
                  <ElTag v-if="row.is_superuser" size="small" type="warning" effect="plain">
                    超管
                  </ElTag>
                </div>
                <span class="online-user-cell__sub">{{ row.user_name || "-" }}</span>
              </div>
            </template>
          </ElTableColumn>
          <ElTableColumn prop="login_type" label="登录方式" width="110">
            <template #default="{ row }">
              <span>{{ row.login_type || "-" }}</span>
            </template>
          </ElTableColumn>
          <ElTableColumn prop="ipaddr" label="登录 IP" min-width="140" show-overflow-tooltip>
            <template #default="{ row }">
              <span>{{ row.ipaddr || "-" }}</span>
            </template>
          </ElTableColumn>
          <ElTableColumn
            prop="login_location"
            label="登录地点"
            min-width="150"
            show-overflow-tooltip
          >
            <template #default="{ row }">
              <span>{{ row.login_location || "-" }}</span>
            </template>
          </ElTableColumn>
          <ElTableColumn prop="os" label="操作系统" min-width="120" show-overflow-tooltip>
            <template #default="{ row }">
              <span>{{ row.os || "-" }}</span>
            </template>
          </ElTableColumn>
          <ElTableColumn prop="browser" label="浏览器" min-width="130" show-overflow-tooltip>
            <template #default="{ row }">
              <span>{{ row.browser || "-" }}</span>
            </template>
          </ElTableColumn>
          <ElTableColumn label="登录时间" min-width="176">
            <template #default="{ row }">
              <span>{{ formatDateTimeOrFallback(row.login_time) }}</span>
            </template>
          </ElTableColumn>
          <!-- @vue-generic {OnlineUserItem} -->
          <ElTableColumn label="操作" width="110" fixed="right">
            <template #default="{ row }">
              <ElButton
                v-hasPerm="['module_system:online:delete']"
                link
                type="danger"
                :loading="kickingId === row.session_id"
                :disabled="kickingId !== null || clearing"
                @click="handleForceLogout(row)"
              >
                强制下线
              </ElButton>
            </template>
          </ElTableColumn>
        </ElTable>

        <ElPagination
          v-model:current-page="query.page_no"
          v-model:page-size="query.page_size"
          class="online-pagination"
          :total="total"
          :page-sizes="[10, 20, 50]"
          layout="total, sizes, prev, pager, next"
          @size-change="handleSizeChange"
          @current-change="loadRows"
        />
      </ElCard>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import OnlineAPI, { type OnlineOverview, type OnlineUserItem } from "@/api/module_system/online";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import FaPageHeader from "@/components/layouts/fa-page-header/index.vue";
import { confirmDelete } from "@/hooks/core/useConfirm";
import { redirectToLogin } from "@/utils/auth";
import { formatDateTimeOrFallback } from "@/utils/common";

defineOptions({ name: "OnlineUser", inheritAttrs: false });

const showFilters = ref(true);
const loading = ref(false);
const clearing = ref(false);
const loadError = ref(false);
const kickingId = ref<string | null>(null);
const rows = ref<OnlineUserItem[]>([]);
const total = ref(0);

const overview = ref<OnlineOverview>({
  online_sessions: 0,
  online_users: 0,
  today_login_count: 0,
  today_unique_users: 0,
  today_failed_count: 0,
});

const query = reactive({
  page_no: 1,
  page_size: 10,
  name: "",
  ipaddr: "",
  login_location: "",
});

const otherSessionsCount = computed(() => Math.max(0, overview.value.online_sessions - 1));

const statCards = computed(() => [
  {
    key: "online_sessions",
    label: "当前在线会话",
    value: overview.value.online_sessions,
    hint: "Redis 活跃令牌数",
    tone: "is-primary",
  },
  {
    key: "online_users",
    label: "在线用户",
    value: overview.value.online_users,
    hint: "按账号去重统计",
    tone: "is-success",
  },
  {
    key: "today_login_count",
    label: "今日登录",
    value: overview.value.today_login_count,
    hint: "含成功与失败记录",
    tone: "is-primary",
  },
  {
    key: "today_unique_users",
    label: "今日独立用户",
    value: overview.value.today_unique_users,
    hint: "今日成功登录账号",
    tone: "is-success",
  },
  {
    key: "today_failed_count",
    label: "今日失败登录",
    value: overview.value.today_failed_count,
    hint: overview.value.today_failed_count > 0 ? "建议排查异常来源" : "今日暂无失败",
    tone: overview.value.today_failed_count > 0 ? "is-danger" : "",
  },
]);

async function loadOverview() {
  try {
    const res = await OnlineAPI.overview();
    if (res.data.data) {
      overview.value = res.data.data;
    }
  } catch {
    // 概览加载失败不阻断在线列表展示
  }
}

async function loadRows() {
  loading.value = true;
  loadError.value = false;
  try {
    const res = await OnlineAPI.list({
      page_no: query.page_no,
      page_size: query.page_size,
      name: query.name.trim() || undefined,
      ipaddr: query.ipaddr.trim() || undefined,
      login_location: query.login_location.trim() || undefined,
    });
    const pageData = res.data.data;
    rows.value = pageData?.items ?? [];
    total.value = pageData?.total ?? 0;
    if (!rows.value.length && query.page_no > 1) {
      query.page_no -= 1;
      await loadRows();
    }
  } catch {
    loadError.value = true;
  } finally {
    loading.value = false;
  }
}

async function refreshAll() {
  await Promise.all([loadOverview(), loadRows()]);
}

function handleSearch() {
  query.page_no = 1;
  void loadRows();
}

function handleSizeChange() {
  query.page_no = 1;
  void loadRows();
}

function resetQuery() {
  query.name = "";
  query.ipaddr = "";
  query.login_location = "";
  query.page_no = 1;
  void loadRows();
}

async function handleForceLogout(item: OnlineUserItem) {
  const displayName = item.name || item.user_name || item.session_id;
  const prompt = item.is_current
    ? `确认强制下线当前会话（${displayName}）？下线后您将立即退出登录。`
    : `确认强制下线「${displayName}」的登录会话？`;
  try {
    await confirmDelete(prompt);
  } catch {
    return;
  }

  kickingId.value = item.session_id;
  try {
    await OnlineAPI.forceLogout(item.session_id);
    if (item.is_current) {
      await redirectToLogin("当前会话已强制下线，请重新登录");
      return;
    }
    ElMessage.success("强制下线成功");
    await refreshAll();
  } finally {
    kickingId.value = null;
  }
}

async function handleClearOthers() {
  try {
    await confirmDelete("确认强制下线除当前会话外的全部在线用户？");
  } catch {
    return;
  }

  clearing.value = true;
  try {
    const res = await OnlineAPI.clear(true);
    const count = res.data.data?.cleared_count ?? 0;
    ElMessage.success(count > 0 ? `已强制下线 ${count} 个其他会话` : "当前没有其他在线会话");
    await refreshAll();
  } finally {
    clearing.value = false;
  }
}

onMounted(() => {
  void refreshAll();
});
</script>

<style scoped lang="scss">
.online-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.online-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr));
  gap: 12px;
}

.online-metric {
  display: grid;
  gap: 6px;
  min-width: 0;
  padding: 16px 18px;
  background: var(--fa-glass-bg, var(--fa-color-surface));
  border: 1px solid var(--fa-glass-border, var(--fa-color-border));
  border-radius: var(--fa-radius-panel);
  box-shadow: var(--fa-shadow-bento, var(--fa-soft-shadow));
}

.online-metric__label {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--fa-color-text-muted);
}

.online-metric__value {
  font-size: 28px;
  font-weight: 680;
  font-variant-numeric: tabular-nums;
  line-height: 1.1;
  color: var(--fa-color-text);
}

.online-metric__hint {
  font-size: 12px;
  color: var(--fa-color-text-muted);
}

.online-metric.is-danger .online-metric__value {
  color: var(--el-color-danger);
}

.online-filter-card {
  margin-bottom: 12px;
}

.online-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
}

.online-user-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.online-user-cell__title {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.online-user-cell__sub {
  font-size: 12px;
  color: var(--fa-color-text-muted);
}

.online-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}
</style>
