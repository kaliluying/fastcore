<template>
  <span class="answer-feedback">
    <ElButton
      link
      :type="rating === 'helpful' ? 'success' : undefined"
      :loading="saving && target === 'helpful'"
      :disabled="saving"
      :aria-pressed="rating === 'helpful'"
      @click="submit('helpful')"
      >{{ t("ai.feedback.helpful") }}</ElButton
    >
    <ElButton
      link
      :type="rating === 'incorrect' ? 'warning' : undefined"
      :disabled="saving"
      :aria-pressed="rating === 'incorrect'"
      @click="openIssueDialog"
      >{{ t("ai.feedback.reportIssue") }}</ElButton
    >
    <span v-if="rating" role="status">{{ t("ai.feedback.submitted") }}</span>
    <span v-if="!dialogOpen && error" role="alert">{{ error }}</span>
    <ElDialog
      v-model="dialogOpen"
      :title="t('ai.feedback.dialogTitle')"
      width="min(92vw, 480px)"
      append-to-body
      :close-on-click-modal="false"
    >
      <label :for="commentId">{{ t("ai.feedback.promptLabel") }}</label>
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

<style scoped>
.answer-feedback {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}

.answer-feedback > span {
  font-size: var(--fa-text-caption);
  color: var(--fa-color-text-secondary);
}

label {
  display: block;
  margin-bottom: 8px;
}
</style>
