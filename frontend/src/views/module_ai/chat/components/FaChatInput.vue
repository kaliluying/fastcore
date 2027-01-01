<template>
  <div class="chat-input" :class="{ 'chat-input--disabled': isInputDisabled }">
    <div class="input-wrapper">
      <p v-if="blockedReason" class="input-blocked-banner" role="status">
        <ElIcon class="blocked-icon"><Warning /></ElIcon>
        <span>{{ blockedReason }}</span>
      </p>
      <div v-if="uploadedFiles.length > 0" class="uploaded-files">
        <div v-for="file in uploadedFiles" :key="file.id" class="file-item">
          <ElIcon class="file-icon"><Document /></ElIcon>
          <span class="file-name">{{ file.name }}</span>
          <span>{{
            file.status === "uploading"
              ? t("ai.chatInput.parsing")
              : file.status === "error"
                ? file.error
                : t("ai.chatInput.parsed")
          }}</span>
          <ElButton v-if="file.status === 'error'" link @click="parseFile(file)">{{
            t("ai.chatInput.retry")
          }}</ElButton>
          <ElButton
            text
            :aria-label="t('ai.chatInput.removeFileAria', { name: file.name })"
            :disabled="sending"
            @click="removeFile(file.id)"
            ><ElIcon><Close /></ElIcon
          ></ElButton>
        </div>
      </div>
      <div class="input-container">
        <ElForm>
          <ElInput
            v-model="inputMessage"
            type="textarea"
            :aria-label="t('ai.chatInput.inputAria')"
            :placeholder="placeholder"
            :disabled="isInputDisabled"
            :autosize="{ minRows: isNarrowViewport ? 2 : 3, maxRows: isNarrowViewport ? 4 : 6 }"
            resize="none"
            class="message-input"
            maxlength="8000"
            show-word-limit
            @keydown="handleKeydown"
            @compositionstart="isComposing = true"
            @compositionend="isComposing = false"
          />
        </ElForm>
        <div class="input-footer">
          <div class="input-actions input-actions--leading">
            <ElUpload
              ref="uploadRef"
              :auto-upload="false"
              :show-file-list="false"
              :on-change="handleFileChange"
              :accept="DOCUMENT_ACCEPT"
              :multiple="true"
            >
              <ElButton
                class="upload-btn"
                circle
                :aria-label="t('ai.chatInput.addAttachmentAria')"
                :disabled="isInputDisabled || sending"
                ><FaSvgIcon icon="ri:add-line"
              /></ElButton>
            </ElUpload>
            <span class="composer-divider" aria-hidden="true"></span>
            <span class="composer-mode">
              <FaSvgIcon icon="ri:chat-3-line" />
              {{ t("ai.chatInput.modeLabel") }}
            </span>
            <ElTooltip
              v-if="canWriteTools"
              :content="t('ai.chatInput.allowWriteToolsTip')"
              placement="top"
            >
              <button
                type="button"
                class="composer-write-toggle"
                :class="{ 'is-active': allowWriteTools }"
                :aria-pressed="allowWriteTools"
                :aria-label="t('ai.chatInput.allowWriteToolsAria')"
                :disabled="isInputDisabled || sending"
                @click="emit('update:allowWriteTools', !allowWriteTools)"
              >
                <FaSvgIcon icon="ri:edit-2-line" />
                <span>{{ t("ai.chatInput.allowWriteTools") }}</span>
              </button>
            </ElTooltip>
          </div>
          <div class="input-actions input-actions--trailing">
            <span class="input-hint">{{ t("ai.chatInput.hint") }}</span>
            <span class="composer-status" :class="{ 'composer-status--offline': isInputDisabled }">
              <i aria-hidden="true"></i
              >{{
                sending
                  ? t("ai.chatInput.generating")
                  : blockedReason
                    ? t("ai.chatInput.blockedStatus")
                    : t("ai.chatInput.ready")
              }}
            </span>
            <ElButton
              v-if="!sending"
              :disabled="
                (!inputMessage.trim() && uploadedFiles.length === 0) ||
                isInputDisabled ||
                sending ||
                uploadedFiles.some((file) => file.status !== 'ready')
              "
              class="send-button"
              type="primary"
              circle
              :aria-label="t('ai.chatInput.sendAria')"
              @click="handleSend"
            >
              <FaSvgIcon icon="ri:arrow-up-line" />
            </ElButton>
            <ElButton
              v-else
              class="send-button stop-button"
              circle
              :aria-label="t('ai.chatInput.stopAria')"
              @click="emit('stop')"
            >
              <FaSvgIcon icon="ri:stop-fill" />
            </ElButton>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed } from "vue";
import { useMediaQuery } from "@vueuse/core";
import { Document, Close, Warning } from "@element-plus/icons-vue";
import type { UploadFile, UploadInstance } from "element-plus";
import type { UploadedFile } from "../types";
import { AiChatAPI } from "@/api/module_ai/chat";
import { DOCUMENT_ACCEPT, DOCUMENT_FORMAT_LABEL, isSupportedDocument } from "../../documentFormats";
import { ElMessage } from "element-plus";
import { t } from "@/locales";

interface Props {
  disabled?: boolean;
  sending?: boolean;
  blockedReason?: string;
  canWriteTools?: boolean;
  allowWriteTools?: boolean;
}

interface Emits {
  (e: "send", message: string, files?: UploadedFile[]): void;
  (e: "stop"): void;
  (e: "update:allowWriteTools", value: boolean): void;
}

const props = withDefaults(defineProps<Props>(), {
  disabled: false,
  sending: false,
  blockedReason: "",
  canWriteTools: false,
  allowWriteTools: false,
});

const emit = defineEmits<Emits>();

const inputMessage = ref("");
const isComposing = ref(false);
const isNarrowViewport = useMediaQuery("(max-width: 640px)");
const uploadRef = ref<UploadInstance>();
const uploadedFiles = ref<UploadedFile[]>([]);

const isInputDisabled = computed(() => props.disabled || Boolean(props.blockedReason));

const placeholder = computed(() => {
  if (props.sending) return t("ai.chatInput.sendingPlaceholder");
  if (props.blockedReason) return t("ai.chatInput.pendingApprovalPlaceholder");
  return t("ai.chatInput.defaultPlaceholder");
});

const handleFileChange = (uploadFile: UploadFile) => {
  const file = uploadFile.raw;
  if (!file) return;

  const maxSize = 10 * 1024 * 1024;
  if (props.sending || uploadedFiles.value.length >= 5) {
    ElMessage.warning(t("ai.chatInput.maxFilesWarning"));
    return;
  }
  if (!isSupportedDocument(file.name)) {
    ElMessage.error(t("ai.chatInput.unsupportedFormat", { formats: DOCUMENT_FORMAT_LABEL }));
    return;
  }
  if (file.size > maxSize) {
    ElMessage.error(t("ai.chatInput.fileTooLarge"));
    return;
  }

  const uploadedFile: UploadedFile = {
    id: Date.now().toString() + Math.random().toString(36).substr(2),
    name: file.name,
    size: file.size,
    type: file.type,
    file,
    status: "uploading",
  };

  uploadedFiles.value.push(uploadedFile);
  void parseFile(uploadedFiles.value[uploadedFiles.value.length - 1]!);
};

const parseFile = async (file: UploadedFile) => {
  if (!file.file) return;
  file.status = "uploading";
  file.error = undefined;
  const body = new FormData();
  body.append("file", file.file);
  try {
    const response = await AiChatAPI.parseAttachment(body);
    Object.assign(file, response.data.data, { status: "ready" });
    if (file.truncated) ElMessage.warning(t("ai.chatInput.truncatedWarning", { name: file.name }));
  } catch {
    file.status = "error";
    file.error = t("ai.chatInput.parseFailed");
  }
};

const removeFile = (id: string) => {
  const index = uploadedFiles.value.findIndex((f) => f.id === id);
  if (index > -1) {
    uploadedFiles.value.splice(index, 1);
  }
};

const handleKeydown = (event: Event | KeyboardEvent) => {
  if (!(event instanceof KeyboardEvent)) return;
  if (
    event.key !== "Enter" ||
    event.shiftKey ||
    event.ctrlKey ||
    event.altKey ||
    event.metaKey ||
    event.isComposing ||
    event.keyCode === 229 ||
    isComposing.value
  )
    return;
  event.preventDefault();
  handleSend();
};

const handleSend = () => {
  const message = inputMessage.value.trim();
  if (
    (!message && uploadedFiles.value.length === 0) ||
    isInputDisabled.value ||
    props.sending ||
    isComposing.value ||
    uploadedFiles.value.some((file) => file.status !== "ready")
  ) {
    return;
  }
  emit("send", message, uploadedFiles.value.length > 0 ? [...uploadedFiles.value] : undefined);
};

defineExpose({
  clearDraft: (sentMessage: string) => {
    if (inputMessage.value.trim() !== sentMessage.trim()) return;
    inputMessage.value = "";
    uploadedFiles.value = [];
    uploadRef.value?.clearFiles();
  },
  focus: () => {
    const input = document.querySelector(".message-input textarea") as HTMLTextAreaElement;
    input?.focus();
  },
});
</script>

<style lang="scss" scoped>
.chat-input {
  color: var(--fa-color-text);
  background: transparent;
}

.input-wrapper {
  box-sizing: border-box;
  width: 100%;
  max-width: 900px;
  padding: 16px 20px 18px;
  margin: 0 auto;
}

.input-blocked-banner {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 8px 12px;
  margin: 0 0 10px;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--el-color-warning-dark-2);
  background: color-mix(in srgb, var(--el-color-warning) 10%, var(--fa-color-surface));
  border: 1px solid color-mix(in srgb, var(--el-color-warning) 30%, transparent);
  border-radius: var(--fa-radius-control);

  .blocked-icon {
    flex-shrink: 0;
    font-size: 15px;
  }
}

.uploaded-files {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  max-height: 88px;
  margin-bottom: 10px;
  overflow-y: auto;
}

.file-item {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  max-width: 100%;
  padding: 4px 10px;
  font-size: 12px;
  background: var(--fa-glass-bg-inset);
  border: 1px solid var(--fa-glass-border);
  border-radius: 14px;
  box-shadow: var(--fa-shadow-bento);
  -webkit-backdrop-filter: var(--fa-glass-blur);
  backdrop-filter: var(--fa-glass-blur);
}

.file-name {
  max-width: 160px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.input-container {
  position: relative;
  padding: 14px 18px 12px;
  overflow: hidden;
  color: var(--fa-color-text);
  background: var(--fa-color-surface);
  border: 1px solid var(--fa-glass-border);
  border-radius: var(--fa-radius-bento);
  box-shadow: var(--fa-shadow-bento);
  -webkit-backdrop-filter: var(--fa-glass-blur);
  backdrop-filter: var(--fa-glass-blur);
  transition:
    border-color var(--fa-motion-control),
    box-shadow var(--fa-motion-control);

  &:focus-within {
    border-color: color-mix(in srgb, var(--theme-color) 65%, var(--fa-glass-border));
    box-shadow:
      0 0 0 3px color-mix(in srgb, var(--theme-color) 16%, transparent),
      var(--fa-shadow-bento-hover);
  }
}

.input-footer,
.input-actions,
.composer-mode {
  display: flex;
  gap: 8px;
  align-items: center;
}

.composer-status {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  font-size: 11px;
  color: var(--fa-color-text-muted);

  i {
    width: 6px;
    height: 6px;
    background: var(--fa-color-success);
    border-radius: 50%;
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--fa-color-success) 12%, transparent);
  }

  &--offline i {
    background: var(--fa-color-text-muted);
    box-shadow: none;
  }
}

.message-input :deep(.el-textarea__inner) {
  min-height: 72px !important;
  max-height: 180px;
  padding: 4px 2px 18px;
  line-height: 1.55;
  color: var(--fa-color-text);
  background: transparent !important;
  border: 0 !important;
  border-radius: 0;
  box-shadow: none !important;

  &::placeholder {
    color: var(--fa-color-text-muted);
  }
}

.message-input :deep(.el-input__count) {
  right: 2px;
  bottom: 2px;
  color: var(--fa-color-text-muted);
  background: transparent;
}

.input-footer {
  justify-content: space-between;
  min-height: 34px;
  padding-top: 4px;
  margin-top: 2px;
}

.input-hint {
  font-size: 12px;
  color: var(--fa-color-text-muted);
}

.input-actions {
  flex-shrink: 0;

  &--leading {
    color: var(--fa-color-text);
  }

  &--trailing {
    gap: 12px;
  }

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.composer-mode {
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 500;
  color: var(--theme-color);
  background: color-mix(in srgb, var(--theme-color) 10%, transparent);
  border: 1px solid color-mix(in srgb, var(--theme-color) 18%, transparent);
  border-radius: 8px;
}

.composer-write-toggle {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  padding: 3px 10px;
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  color: var(--fa-color-text-muted);
  cursor: pointer;
  background: var(--fa-glass-bg-inset);
  border: 1px solid var(--fa-glass-border);
  border-radius: 8px;
  transition:
    color var(--fa-motion-control),
    background-color var(--fa-motion-control),
    border-color var(--fa-motion-control);

  &:hover:not(:disabled),
  &:focus-visible {
    color: var(--theme-color);
    outline: none;
    border-color: color-mix(in srgb, var(--theme-color) 40%, var(--fa-glass-border));
  }

  &.is-active {
    color: var(--el-color-warning-dark-2);
    background: color-mix(in srgb, var(--el-color-warning) 12%, transparent);
    border-color: color-mix(in srgb, var(--el-color-warning) 35%, transparent);
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.6;
  }
}

.composer-divider {
  width: 1px;
  height: 18px;
  background: var(--fa-glass-border);
}

.upload-btn,
.send-button {
  width: 36px;
  height: 36px;
  padding: 0;
  border: 0;
  box-shadow: none;
}

.upload-btn {
  color: var(--fa-color-text);
  background: var(--fa-glass-bg-inset);
  border: 1px solid var(--fa-glass-border);
  box-shadow: var(--fa-shadow-bento);
  transition:
    color var(--fa-motion-control),
    background-color var(--fa-motion-control),
    border-color var(--fa-motion-control),
    transform var(--fa-motion-control),
    box-shadow var(--fa-motion-control);

  &:hover,
  &:focus-visible {
    color: var(--theme-color);
    background: var(--fa-hover-color);
    border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-glass-border));
    box-shadow: var(--fa-shadow-bento-hover);
    transform: translateY(-1px);
  }
}

.send-button {
  color: var(--el-color-white);
  background: var(--theme-color);
  box-shadow: 0 4px 14px color-mix(in srgb, var(--theme-color) 32%, transparent);
  transition:
    transform var(--fa-motion-control),
    background-color var(--fa-motion-control),
    box-shadow var(--fa-motion-control);

  &:not(:disabled):hover,
  &:not(:disabled):focus-visible {
    background: var(--el-color-primary-dark-2);
    box-shadow: 0 6px 18px color-mix(in srgb, var(--theme-color) 45%, transparent);
    transform: translateY(-1px);
  }

  &:not(:disabled):active {
    transform: scale(0.92);
  }

  &:disabled {
    color: var(--fa-color-text-muted);
    background: var(--fa-glass-bg-inset);
    border: 1px solid var(--fa-glass-border);
    box-shadow: none;
  }

  &.stop-button {
    background: var(--el-color-danger);

    &:hover,
    &:focus-visible {
      background: var(--el-color-danger-dark-2);
      box-shadow: 0 6px 18px color-mix(in srgb, var(--el-color-danger) 45%, transparent);
      transform: translateY(-1px);
    }
  }
}

.upload-btn:focus-visible,
.send-button:focus-visible {
  outline: 2px solid var(--theme-color);
  outline-offset: 2px;
}

@media (prefers-reduced-motion: reduce) {
  .input-container,
  .upload-btn,
  .send-button {
    transition: none;

    &:active {
      transform: none;
    }
  }
}

@media (width <= 768px) {
  .upload-btn,
  .send-button {
    width: 44px;
    height: 44px;
  }
}

@media (width <= 640px) {
  .input-wrapper {
    padding: 10px 12px 12px;
  }

  .input-container {
    padding: 12px 14px 10px;
    border-radius: 18px;
  }

  .input-hint {
    display: none;
  }

  .message-input :deep(.el-textarea__inner) {
    min-height: 64px !important;
    max-height: 120px;
  }

  .composer-mode {
    max-width: 120px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}
</style>
