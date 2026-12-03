<template>
  <ElDrawer
    ref="drawerRef"
    v-model="visible"
    :size="size"
    :direction="direction"
    :show-close="false"
    :class="drawerClassMerged"
    destroy-on-close
    v-bind="drawerAttrs"
    :before-close="handleBeforeClose"
    @close="emit('close')"
    @opened="emit('opened')"
  >
    <template #header>
      <div class="core-overlay-drawer__header">
        <span class="core-overlay-drawer__title">{{ title }}</span>
        <div class="core-overlay-drawer__actions">
          <ElTooltip :content="t('modal.close')" placement="top">
            <FaIconButton
              class="core-overlay-icon-btn"
              icon="ri:close-line"
              :label="t('modal.closeDrawer')"
              @click="drawerRef?.handleClose()"
            />
          </ElTooltip>
        </div>
      </div>
    </template>
    <slot />
    <template v-if="$slots.footer" #footer>
      <slot name="footer" />
    </template>
    <template v-else-if="formMode" #footer>
      <div class="fa-drawer-footer" :style="'padding-right: var(--el-drawer-padding-primary)'">
        <ElButton v-if="formMode !== 'detail'" :disabled="confirmLoading" @click="handleCancel">
          {{ resolvedCancelText }}
        </ElButton>
        <ElButton type="primary" :loading="confirmLoading" @click="emit('confirm')">
          {{ resolvedConfirmText }}
        </ElButton>
      </div>
    </template>
  </ElDrawer>
</template>

<script setup lang="ts">
import type { DrawerProps, DrawerInstance } from "element-plus";
import { computed, ref, useAttrs } from "vue";
import FaIconButton from "@/components/widget/fa-icon-button/index.vue";
import { useFormCloseGuard } from "@/hooks/core/useCrudForm";
import { t } from "@/locales";

defineOptions({ name: "FaDrawer", inheritAttrs: false });

interface Props {
  modelValue: boolean;
  title?: string;
  size?: string | number;
  direction?: "rtl" | "ltr" | "ttb" | "btt";
  /** 透传到 el-drawer 的 class */
  drawerClass?: string;
  /** 表单模式：detail 仅显示确定；create/update 显示取消+确定 */
  formMode?: "detail" | "create" | "update";
  /** 确定按钮 loading 状态 */
  confirmLoading?: boolean;
  formData?: object;
  /** 确定按钮文本 */
  confirmText?: string;
  /** 取消按钮文本 */
  cancelText?: string;
}

const props = withDefaults(defineProps<Props>(), {
  direction: "rtl",
});

const resolvedConfirmText = computed(() => props.confirmText || t("modal.confirm"));
const resolvedCancelText = computed(() => props.cancelText || t("modal.cancel"));

interface Emits {
  "update:modelValue": [v: boolean];
  close: [];
  opened: [];
  /** 点击取消按钮 */
  cancel: [];
  /** 点击确定按钮 */
  confirm: [];
}

const emit = defineEmits<Emits>();

const attrs = useAttrs();
const drawerRef = ref<DrawerInstance>();
const canClose = useFormCloseGuard({
  visible: () => props.modelValue,
  formData: () => (props.formMode === "detail" ? undefined : props.formData),
  submitting: () => !!props.confirmLoading,
});

async function handleBeforeClose(done: (cancel?: boolean) => void) {
  if (!(await canClose()) || props.confirmLoading) return;
  const beforeClose = (attrs.beforeClose ?? attrs["before-close"]) as DrawerProps["beforeClose"];
  if (beforeClose) beforeClose(done);
  else done();
}

function handleCancel() {
  void handleBeforeClose((cancel) => {
    if (!cancel) emit("cancel");
  });
}

const visible = computed({
  get: () => props.modelValue,
  set: (v: boolean) => emit("update:modelValue", v),
});

const drawerClassMerged = computed(() => {
  const a = attrs.class;
  return [props.drawerClass, a].filter(Boolean);
});

const drawerAttrs = computed(() => {
  const a = { ...attrs } as Record<string, unknown>;
  delete a.class;
  return a as Partial<Omit<DrawerProps, "modelValue">>;
});
</script>

<style scoped lang="scss">
.core-overlay-drawer__header {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  padding-right: 4px;
}

.core-overlay-drawer__title {
  font-size: 16px;
  font-weight: 500;
  color: var(--el-text-color-primary);
}

.fa-drawer-footer {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
  padding-top: 4px;

  :deep(.el-button) {
    transition: all 0.2s ease;

    &:hover {
      box-shadow: 0 4px 12px rgb(0 0 0 / 10%);
      transform: translateY(-2px);
    }
  }
}

.core-overlay-drawer__actions {
  display: inline-flex;
  flex-shrink: 0;
  gap: 4px;
  align-items: center;
  margin-left: auto;

  :deep(.core-overlay-icon-btn) {
    min-width: 32px;
    padding: 6px;
    border-radius: var(--el-border-radius-base);

    &:hover {
      color: var(--theme-color);
    }
  }
}
</style>
