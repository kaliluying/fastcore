<template>
  <div class="model-config-page">
    <FaAiPageHeader
      :title="t('ai.modelConfig.title')"
      :description="t('ai.modelConfig.description')"
    />

    <ElCard shadow="never">
      <template #header>
        <div class="card-header">
          <div class="header-title">
            <span>{{ t("ai.modelConfig.chatModel") }}</span>
            <ElTag effect="plain" type="info">{{ protocolLabel }}</ElTag>
          </div>
          <div class="header-actions">
            <ElButton :icon="Refresh" :loading="loading" @click="loadConfig">{{
              t("ai.common.refresh")
            }}</ElButton>
            <ElButton
              v-auth="'module_ai:model_config:update'"
              type="primary"
              :icon="Check"
              :loading="saving"
              :disabled="loading || loadError"
              @click="saveConfig"
            >
              {{ t("ai.common.save") }}
            </ElButton>
          </div>
        </div>
      </template>

      <FaAsyncState
        v-if="loadError"
        state="error"
        :title="t('ai.modelConfig.loadErrorTitle')"
        :description="t('ai.modelConfig.loadErrorDesc')"
      >
        <template #action
          ><ElButton :loading="loading" @click="loadConfig">{{
            t("ai.common.retry")
          }}</ElButton></template
        >
      </FaAsyncState>

      <ElForm
        ref="formRef"
        v-loading="loading"
        :model="form"
        :rules="rules"
        class="model-form"
        label-width="104px"
        :label-position="isNarrowViewport ? 'top' : 'right'"
      >
        <ElFormItem :label="t('ai.modelConfig.protocolLabel')" prop="chat_protocol">
          <ElSelect v-model="form.chat_protocol" :disabled="!canEdit" class="form-control">
            <ElOption label="OpenAI · Chat Completions" value="openai" />
            <ElOption label="OpenAI · Responses" value="openai_responses" />
            <ElOption label="Anthropic Claude" value="anthropic" />
          </ElSelect>
        </ElFormItem>
        <ElFormItem :label="t('ai.modelConfig.baseUrlLabel')" prop="openai_base_url">
          <ElInput v-model="form.openai_base_url" :disabled="!canEdit" autocomplete="url" />
        </ElFormItem>
        <ElFormItem :label="t('ai.modelConfig.modelNameLabel')" prop="openai_model">
          <div class="model-picker">
            <ElAutocomplete
              ref="modelInputRef"
              v-model="form.openai_model"
              :disabled="!canEdit"
              :fetch-suggestions="suggestModels"
              :placeholder="t('ai.modelConfig.modelPlaceholder')"
              class="model-picker-input"
              @input="showAllModels = false"
            />
            <ElButton
              :icon="Refresh"
              :loading="fetchingModels"
              :disabled="!canEdit"
              @click="fetchModels"
              >{{ t("ai.modelConfig.fetchModels") }}</ElButton
            >
          </div>
        </ElFormItem>
        <ElFormItem label="API Key" prop="openai_api_key">
          <ElInput
            v-model="form.openai_api_key"
            :disabled="!canEdit"
            type="password"
            show-password
            autocomplete="new-password"
          />
          <ElTag
            class="key-status"
            :type="config?.openai_api_key_configured ? 'success' : 'danger'"
            effect="plain"
          >
            {{
              config?.openai_api_key_configured
                ? t("ai.modelConfig.apiKeyConfigured")
                : t("ai.modelConfig.apiKeyUnconfigured")
            }}
          </ElTag>
        </ElFormItem>
      </ElForm>

      <ElDivider content-position="left">{{ t("ai.modelConfig.capabilityDivider") }}</ElDivider>
      <p class="check-note">
        {{ t("ai.modelConfig.capabilityNote") }}
      </p>
      <ElButton
        v-auth="'module_ai:model_config:update'"
        :loading="checking"
        :disabled="loading || loadError || !canEdit"
        @click="checkCapabilities"
        >{{ t("ai.modelConfig.checkCapabilitiesBtn") }}</ElButton
      >
      <ElDescriptions
        v-if="capabilityCheck"
        :column="1"
        border
        class="check-results"
        aria-live="polite"
      >
        <ElDescriptionsItem
          v-for="result in capabilityCheck.results"
          :key="result.capability"
          :label="capabilityLabels[result.capability]"
        >
          <ElTag :type="result.status === 'passed' ? 'success' : 'danger'">{{
            result.status === "passed"
              ? t("ai.modelConfig.capPassed")
              : t("ai.modelConfig.capFailed")
          }}</ElTag>
          {{ result.message }} · {{ result.latency_ms }} ms
        </ElDescriptionsItem>
      </ElDescriptions>
      <p v-if="checkError" role="alert">{{ checkError }}</p>

      <ElDivider content-position="left">{{ t("ai.modelConfig.vectorDivider") }}</ElDivider>
      <ElDescriptions :column="isNarrowViewport ? 1 : 2" border>
        <ElDescriptionsItem :label="t('ai.modelConfig.embeddingProvider')">
          <ElTag :type="config?.embedding_provider === 'local' ? 'success' : 'warning'">
            {{ config?.embedding_provider || "-" }}
          </ElTag>
        </ElDescriptionsItem>
        <ElDescriptionsItem :label="t('ai.modelConfig.embeddingModel')">{{
          embeddingModelLabel
        }}</ElDescriptionsItem>
        <ElDescriptionsItem :label="t('ai.modelConfig.chromaPersistDir')">{{
          config?.chroma_persist_dir || "-"
        }}</ElDescriptionsItem>
        <ElDescriptionsItem :label="t('ai.modelConfig.chromaCollection')">{{
          config?.chroma_collection_name || "-"
        }}</ElDescriptionsItem>
      </ElDescriptions>
    </ElCard>
    <ElCard shadow="never" class="usage-card"><UsagePanel :self-only="false" /></ElCard>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import { useMediaQuery } from "@vueuse/core";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import FaAiPageHeader from "@/views/module_ai/components/FaAiPageHeader.vue";
import FaAsyncState from "@/components/feedback/fa-async-state/index.vue";
import { Check, Refresh } from "@element-plus/icons-vue";
import { useAuth } from "@/hooks/core/useAuth";
import UsagePanel from "./UsagePanel.vue";
import AiChatAPI, {
  type AiModelConfig,
  type AiModelConfigUpdate,
  type AiModelCapabilityCheck,
} from "@/api/module_ai/chat";
import { t } from "@/locales";

defineOptions({ name: "AiModelConfig" });

const checking = ref(false);
const checkErrorState = ref(false);
const checkError = computed(() => (checkErrorState.value ? t("ai.modelConfig.checkFailed") : ""));
const capabilityCheck = ref<AiModelCapabilityCheck>();
const capabilityLabels = computed(() => ({
  complete: t("ai.modelConfig.capComplete"),
  stream: t("ai.modelConfig.capStream"),
  tools: t("ai.modelConfig.capTools"),
}));
const checkCapabilities = async () => {
  await formRef.value?.validate();
  checking.value = true;
  checkErrorState.value = false;
  capabilityCheck.value = undefined;
  const request = {
    ...form,
    ...(form.openai_api_key?.trim()
      ? { openai_api_key: form.openai_api_key.trim() }
      : { openai_api_key: undefined }),
  };
  const selection = JSON.stringify(form);
  try {
    const res = await AiChatAPI.checkModelCapabilities(request);
    if (selection === JSON.stringify(form)) capabilityCheck.value = res.data.data;
  } catch {
    checkErrorState.value = true;
  } finally {
    checking.value = false;
  }
};

const loading = ref(false);
const loadError = ref(false);
const isNarrowViewport = useMediaQuery("(max-width: 640px)");
const saving = ref(false);
const fetchingModels = ref(false);
const showAllModels = ref(false);
const modelOptions = ref<{ value: string }[]>([]);
const modelInputRef = ref<{ focus: () => void }>();
const config = ref<AiModelConfig>();
const formRef = ref<FormInstance>();
const { hasAuth } = useAuth();
const canEdit = computed(() => hasAuth("module_ai:model_config:update"));
const form = reactive<AiModelConfigUpdate>({
  chat_protocol: "openai",
  openai_base_url: "",
  openai_model: "",
  openai_api_key: "",
});
const rules = computed<FormRules<AiModelConfigUpdate>>(() => ({
  openai_base_url: [
    { required: true, message: t("ai.modelConfig.baseUrlRequired"), trigger: "blur" },
  ],
  openai_model: [{ required: true, message: t("ai.modelConfig.modelRequired"), trigger: "blur" }],
}));

const embeddingModelLabel = computed(() => {
  if (!config.value) return "-";
  return config.value.embedding_provider === "local"
    ? config.value.local_embedding_model || "-"
    : config.value.openai_embedding_model || "-";
});

const protocolLabel = computed(
  () =>
    ({
      openai: "OpenAI · Chat Completions",
      openai_responses: "OpenAI · Responses",
      anthropic: "Anthropic Claude",
    })[form.chat_protocol]
);

const suggestModels = (query: string, callback: (items: { value: string }[]) => void) => {
  if (showAllModels.value) {
    callback(modelOptions.value);
    return;
  }
  const normalized = query.trim().toLowerCase();
  callback(modelOptions.value.filter((item) => item.value.toLowerCase().includes(normalized)));
};

watch(
  () => [form.chat_protocol, form.openai_base_url, form.openai_api_key, form.openai_model],
  ([newProto, newUrl, newKey], oldVal) => {
    capabilityCheck.value = undefined;
    const [oldProto, oldUrl, oldKey] = oldVal ?? [];
    if (newProto !== oldProto || newUrl !== oldUrl || newKey !== oldKey) {
      modelOptions.value = [];
      showAllModels.value = false;
    }
  }
);

const fetchModels = async () => {
  fetchingModels.value = true;
  const selection = [form.chat_protocol, form.openai_base_url, form.openai_api_key].join("\n");
  try {
    const res = await AiChatAPI.listProviderModels({
      chat_protocol: form.chat_protocol,
      openai_base_url: form.openai_base_url,
      ...(form.openai_api_key?.trim() ? { openai_api_key: form.openai_api_key.trim() } : {}),
    });
    if (selection !== [form.chat_protocol, form.openai_base_url, form.openai_api_key].join("\n"))
      return;
    modelOptions.value = (res.data.data || []).map((value) => ({ value }));
    showAllModels.value = true;
    await nextTick();
    modelInputRef.value?.focus();
    ElMessage.success(
      t("ai.modelConfig.fetchedModelsSuccess", { count: modelOptions.value.length })
    );
  } finally {
    fetchingModels.value = false;
  }
};

const applyConfig = (value?: AiModelConfig) => {
  config.value = value;
  if (!value) return;
  form.chat_protocol = value.chat_protocol;
  form.openai_base_url = value.openai_base_url;
  form.openai_model = value.openai_model;
  form.openai_api_key = "";
};

const loadConfig = async () => {
  loading.value = true;
  loadError.value = false;
  try {
    const res = await AiChatAPI.getModelConfig();
    applyConfig(res.data?.data);
  } catch {
    loadError.value = true;
  } finally {
    loading.value = false;
  }
};

const saveConfig = async () => {
  await formRef.value?.validate();
  saving.value = true;
  try {
    const body: AiModelConfigUpdate = {
      chat_protocol: form.chat_protocol,
      openai_base_url: form.openai_base_url,
      openai_model: form.openai_model,
    };
    if (form.openai_api_key?.trim()) body.openai_api_key = form.openai_api_key.trim();
    const res = await AiChatAPI.updateModelConfig(body);
    applyConfig(res.data?.data);
    ElMessage.success(t("ai.modelConfig.saveSuccess"));
  } finally {
    saving.value = false;
  }
};

onMounted(loadConfig);
</script>

<style scoped>
.usage-card,
.check-results {
  margin-top: 16px;
}

.check-note {
  line-height: 1.6;
  color: var(--fa-color-text-muted);
}

.model-config-page {
  min-width: 0;
}

.model-config-page :deep(.el-descriptions__cell) {
  overflow-wrap: anywhere;
}

.card-header {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.header-title,
.header-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.model-form {
  max-width: 760px;
}

.form-control {
  width: 100%;
}

.model-picker {
  display: flex;
  gap: 8px;
  width: 100%;
  min-width: 0;
}

.model-picker-input {
  flex: 1;
  min-width: 0;
}

.key-status {
  margin-top: 8px;
}

@media (width <= 640px) {
  .model-picker {
    flex-direction: column;
  }

  .model-picker-input {
    width: 100%;
  }

  .model-picker > .el-button {
    align-self: flex-start;
  }

  .card-header {
    flex-direction: column;
    align-items: flex-start;
  }

  .header-actions {
    justify-content: flex-end;
    width: 100%;
  }
}
</style>
