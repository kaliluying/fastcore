<template>
  <span class="answer-feedback">
    <ElButton
      link
      size="small"
      class="feedback-btn"
      :class="{ 'is-active-helpful': rating === 'helpful' }"
      :type="rating === 'helpful' ? 'success' : undefined"
      :loading="saving && target === 'helpful'"
      :disabled="saving"
      :aria-pressed="rating === 'helpful'"
      @click="submit('helpful')"
    >
      <FaSvgIcon
        :icon="rating === 'helpful' ? 'ri:thumb-up-fill' : 'ri:thumb-up-line'"
        class="feedback-icon"
        aria-hidden="true"
      />
      <span>{{ t("ai.feedback.helpful") }}</span>
    </ElButton>
    <ElButton
      link
      size="small"
      class="feedback-btn"
      :class="{ 'is-active-incorrect': rating === 'incorrect' }"
      :type="rating === 'incorrect' ? 'warning' : undefined"
      :disabled="saving"
      :aria-pressed="rating === 'incorrect'"
      @click="openIssueDialog"
    >
      <FaSvgIcon
        :icon="rating === 'incorrect' ? 'ri:flag-fill' : 'ri:flag-line'"
        class="feedback-icon"
        aria-hidden="true"
      />
      <span>{{ t("ai.feedback.reportIssue") }}</span>
    </ElButton>
    <span v-if="rating" class="feedback-status" role="status">{{
      t("ai.feedback.submitted")
    }}</span>
    <span v-if="!dialogOpen && error" class="feedback-error" role="alert">{{ error }}</span>
    <ElDialog
      v-model="dialogOpen"
      :title="t('ai.feedback.dialogTitle')"
      width="min(92vw, 480px)"
      append-to-body
      :close-on-click-modal="false"
    >
      <label :for="commentId">{{ t("ai.feedback.promptLabel") }}</label>
      <!-- 本地数据库保留最多 2000 字符；同步至 LangSmith 时后端按 MAX_FEEDBACK_COMMENT_CHARS=500 截断脱敏。 -->
      <ElInput
        :id="commentId"
        v-model="comment"
        type="textarea"
        :rows="4"
        maxlength="2000"
        show-word-limit
        :placeholder="t('ai.feedback.placeholder')"
      />
      <p v-if="error" role="alert">{{ error }}</p>
      <template #footer>
        <ElButton :disabled="saving" @click="dialogOpen = false">{{
          t("ai.common.cancel")
        }}</ElButton>
        <ElButton type="primary" :loading="saving" @click="submit('incorrect')">{{
          t("ai.feedback.saveFeedback")
        }}</ElButton>
      </template>
    </ElDialog>
  </span>
</template>

<script setup lang="ts">
import { ref, useId, watch } from "vue";
import FaSvgIcon from "@/components/base/fa-svg-icon/index.vue";
import QualityAPI, { type AnswerFeedback } from "@/api/module_ai/quality";
import { t } from "@/locales";

const props = defineProps<{
  sessionId: string;
  runId: string;
  initialRating?: AnswerFeedback["rating"];
  initialComment?: string;
}>();
const commentId = useId();
const rating = ref(props.initialRating);
const target = ref<AnswerFeedback["rating"]>();
const saving = ref(false);
const dialogOpen = ref(false);
const comment = ref(props.initialComment || "");
const error = ref("");
watch(
  () => props.initialRating,
  (value) => {
    rating.value = value;
  }
);
watch(
  () => props.initialComment,
  (value) => {
    comment.value = value || "";
  }
);

function openIssueDialog() {
  error.value = "";
  dialogOpen.value = true;
}

async function submit(value: AnswerFeedback["rating"]) {
  if (saving.value) return;
  saving.value = true;
  target.value = value;
  error.value = "";
  try {
    await QualityAPI.feedback({
      session_id: props.sessionId,
      run_id: props.runId,
      rating: value,
      comment: value === "incorrect" ? comment.value : "",
    });
    rating.value = value;
    dialogOpen.value = false;
  } catch {
    error.value = t("ai.feedback.saveFailed");
    if (value === "incorrect") {
      dialogOpen.value = true;
    }
  } finally {
    saving.value = false;
  }
}
</script>

<style lang="scss" scoped>
.answer-feedback {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }

  :deep(.feedback-btn) {
    display: inline-flex;
    align-items: center;
    height: 28px;
    padding: 0 10px;
    font-size: 12px;
    font-weight: 500;
    color: var(--fa-color-text-muted);
    background: var(--fa-glass-bg-inset);
    border: 1px solid var(--fa-glass-border);
    border-radius: var(--fa-radius-control);
    transition:
      color var(--fa-motion-control),
      background-color var(--fa-motion-control),
      border-color var(--fa-motion-control);

    > span {
      display: inline-flex;
      gap: 5px;
      align-items: center;
    }

    .feedback-icon {
      flex-shrink: 0;
      font-size: 13px;
    }

    &:hover:not(:disabled) {
      color: var(--theme-color);
      background: var(--fa-glass-bg-elevated);
      border-color: color-mix(in srgb, var(--theme-color) 35%, var(--fa-glass-border));
    }

    &.is-active-helpful {
      color: var(--el-color-success);
      background: color-mix(in srgb, var(--el-color-success) 10%, var(--fa-glass-bg-inset));
      border-color: color-mix(in srgb, var(--el-color-success) 32%, var(--fa-glass-border));
    }

    &.is-active-incorrect {
      color: var(--el-color-warning);
      background: color-mix(in srgb, var(--el-color-warning) 10%, var(--fa-glass-bg-inset));
      border-color: color-mix(in srgb, var(--el-color-warning) 32%, var(--fa-glass-border));
    }
  }
}

.feedback-status {
  font-size: var(--fa-text-caption);
  color: var(--fa-color-text-muted);
}

.feedback-error {
  font-size: var(--fa-text-caption);
  color: var(--el-color-danger);
}

label {
  display: block;
  margin-bottom: 8px;
}

@media (prefers-reduced-motion: reduce) {
  .answer-feedback :deep(.feedback-btn) {
    transition: none;
  }
}
</style>
