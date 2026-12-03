<template>
  <section v-loading="loading" class="usage-panel" :aria-label="t('ai.usagePanel.sectionAria')">
    <div class="usage-toolbar">
      <h3>{{ canManage ? t("ai.usagePanel.adminTitle") : t("ai.usagePanel.selfTitle") }}</h3>
      <ElButton :loading="loading" @click="loadUsage">{{
        t("ai.usagePanel.refreshUsage")
      }}</ElButton>
    </div>
    <FaAsyncState
      v-if="loadError"
      state="error"
      :title="t('ai.usagePanel.loadErrorTitle')"
      :description="t('ai.usagePanel.loadErrorDesc')"
    >
      <template #action
        ><ElButton @click="loadUsage">{{ t("ai.common.retry") }}</ElButton></template
      >
    </FaAsyncState>
    <template v-else-if="usage">
      <ElForm v-if="canManage" :inline="!isNarrow" class="quota-form">
        <ElFormItem :label="t('ai.usagePanel.userLabel')">
          <ElSelect
            v-model="selectedUser"
            :disabled="loading || saving"
            :aria-label="t('ai.usagePanel.selectUserAria')"
            @change="loadUsage"
          >
            <ElOption
              v-for="user in users"
              :key="user.id"
              :label="user.username"
              :value="user.id"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem :label="t('ai.usagePanel.dailyLimitLabel')">
          <ElInputNumber
            v-model="dailyLimit"
            :disabled="loading || saving"
            :min="0"
            :max="1000000"
            :precision="0"
            :placeholder="t('ai.usagePanel.unlimited')"
            :aria-label="t('ai.usagePanel.dailyLimitLabel')"
          />
        </ElFormItem>
        <ElFormItem
          ><ElButton :disabled="saving || loading" @click="saveQuota">{{
            t("ai.usagePanel.saveQuota")
          }}</ElButton></ElFormItem
        >
      </ElForm>
      <ElDescriptions :column="isNarrow ? 1 : 3" border>
        <ElDescriptionsItem :label="t('ai.usagePanel.statDateLabel')">{{
          t("ai.usagePanel.statDateValue", { day: usage.day })
        }}</ElDescriptionsItem>
        <ElDescriptionsItem :label="t('ai.usagePanel.callsLabel')">{{
          t("ai.usagePanel.callsUnit", { count: usage.calls })
        }}</ElDescriptionsItem>
        <ElDescriptionsItem :label="t('ai.usagePanel.remainingLabel')">{{
          usage.remaining === null
            ? t("ai.usagePanel.unlimited")
            : t("ai.usagePanel.callsUnit", { count: usage.remaining })
        }}</ElDescriptionsItem>
      </ElDescriptions>
      <p class="usage-note">
        {{ t("ai.usagePanel.quotaNote") }}
      </p>
      <FaTable :data="usage.items" :loading="loading" :empty-text="t('ai.usagePanel.emptyTable')">
        <ElTableColumn :label="t('ai.usagePanel.colModelProtocol')" min-width="200"
          ><template #default="{ row }"
            >{{ row.model }} · {{ row.protocol }}</template
          ></ElTableColumn
        >
        <ElTableColumn :label="t('ai.usagePanel.colPurpose')" min-width="110"
          ><template #default="{ row }">{{
            purposeLabels[row.purpose] || row.purpose
          }}</template></ElTableColumn
        >
        <ElTableColumn :label="t('ai.usagePanel.colStatus')" min-width="90"
          ><template #default="{ row }">{{
            statusLabels[row.status] || row.status
          }}</template></ElTableColumn
        >
        <ElTableColumn prop="calls" :label="t('ai.usagePanel.colCalls')" min-width="100" />
        <ElTableColumn :label="t('ai.usagePanel.colTokens')" min-width="210">
          <template #default="{ row }">
            {{ row.input_tokens ?? t("ai.common.unknown") }} /
            {{ row.output_tokens ?? t("ai.common.unknown") }} /
            {{ row.total_tokens ?? t("ai.common.unknown") }}
            <span v-if="row.known_usage_calls < row.calls">{{
              t("ai.usagePanel.unknownTotalCalls", { count: row.calls - row.known_usage_calls })
            }}</span>
          </template>
        </ElTableColumn>
        <ElTableColumn :label="t('ai.usagePanel.colAvgLatency')" min-width="110"
          ><template #default="{ row }">{{
            row.latency_ms === null ? t("ai.common.unknown") : `${Math.round(row.latency_ms)} ms`
          }}</template></ElTableColumn
        >
      </FaTable>
      <p class="usage-note">
        {{ t("ai.usagePanel.usageNote") }}
      </p>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useMediaQuery } from "@vueuse/core";
import { useUserStore } from "@stores";
import { ElMessage } from "element-plus";
import AiChatAPI, { type AiUsageSummary } from "@/api/module_ai/chat";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import FaTable from "@/components/tables/fa-table/index.vue";
import { t } from "@/locales";

const props = withDefaults(defineProps<{ selfOnly?: boolean }>(), { selfOnly: true });
const userStore = useUserStore();
const canManage = computed(() => !props.selfOnly && userStore.basicInfo?.is_superuser === true);
const isNarrow = useMediaQuery("(max-width: 640px)");
const loading = ref(false);
const saving = ref(false);
const loadError = ref(false);
const usage = ref<AiUsageSummary>();
const users = ref<{ id: number; username: string }[]>([]);
const selectedUser = ref<number>();
const dailyLimit = ref<number>();
const purposeLabels = computed<Record<string, string>>(() => ({
  chat: t("ai.usagePanel.purposeChat"),
  chat_stream: t("ai.usagePanel.purposeChatStream"),
  tools: t("ai.usagePanel.purposeTools"),
  agent: t("ai.usagePanel.purposeAgent"),
  memory: t("ai.usagePanel.purposeMemory"),
  capability_check: t("ai.usagePanel.purposeCapabilityCheck"),
}));
const statusLabels = computed<Record<string, string>>(() => ({
  pending: t("ai.usagePanel.statusPending"),
  succeeded: t("ai.usagePanel.statusSucceeded"),
  failed: t("ai.usagePanel.statusFailed"),
  cancelled: t("ai.usagePanel.statusCancelled"),
}));

async function loadUsage() {
  loading.value = true;
  loadError.value = false;
  const selection = selectedUser.value;
  try {
    const res = canManage.value
      ? await AiChatAPI.getAdminUsage(selection)
      : await AiChatAPI.getUsage();
    if (selection !== selectedUser.value) return;
    usage.value = res.data.data;
    selectedUser.value = usage.value.user_id;
    if (usage.value.users) users.value = usage.value.users;
    dailyLimit.value = usage.value.daily_limit ?? undefined;
  } catch {
    loadError.value = true;
  } finally {
    loading.value = false;
  }
}

async function saveQuota() {
  if (!selectedUser.value || !canManage.value) return;
  saving.value = true;
  const selected = selectedUser.value;
  try {
    const res = await AiChatAPI.updateUsageQuota(selected, dailyLimit.value ?? null);
    if (selected === selectedUser.value) usage.value = res.data.data;
    ElMessage.success(t("ai.usagePanel.quotaUpdated"));
  } finally {
    saving.value = false;
  }
}

onMounted(loadUsage);
</script>

<style scoped>
.usage-panel {
  min-width: 0;
}

.usage-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}

.usage-toolbar h3 {
  margin: 0;
  font-size: 16px;
}

.usage-note {
  font-size: 12px;
  line-height: 1.6;
  color: var(--fa-color-text-muted);
}

.quota-form :deep(.el-select) {
  min-width: 160px;
}
</style>
