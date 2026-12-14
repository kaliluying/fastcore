<template>
  <div class="crud-export-modal-host">
    <!-- 导出弹窗 -->
    <FaDialog
      v-model="exportsModalVisible"
      :title="t('exportDialog.title')"
      width="600px"
      dialog-class="crud-embed-dialog"
      modal-class="crud-embed-dialog"
      :before-close="handleBeforeClose"
      @close="handleCloseExportsModal"
    >
      <!-- 滚动 -->
      <ElScrollbar max-height="60vh">
        <!-- 表单 -->
        <ElForm
          ref="exportsFormRef"
          :style="'padding-right: var(--el-dialog-padding-primary)'"
          :model="exportsFormData"
          :rules="exportsFormRules"
        >
          <ElFormItem :label="t('exportDialog.filename')" prop="filename">
            <ElInput
              v-model="exportsFormData.filename"
              :placeholder="t('exportDialog.filenamePlaceholder')"
              clearable
            />
          </ElFormItem>
          <ElFormItem :label="t('exportDialog.sheetname')" prop="sheetname">
            <ElInput
              v-model="exportsFormData.sheetname"
              :placeholder="t('exportDialog.sheetnamePlaceholder')"
              clearable
            />
          </ElFormItem>
          <ElFormItem :label="t('exportDialog.origin')" prop="origin">
            <ElSelect v-model="exportsFormData.origin">
              <ElOption
                :label="t('exportDialog.originCurrent')"
                :value="ExportsOriginEnum.CURRENT"
                :disabled="!pageData?.length"
              />
              <ElOption
                :label="t('exportDialog.originSelected')"
                :value="ExportsOriginEnum.SELECTED"
                :disabled="!selectionData?.length"
              />
              <ElOption
                :label="t('exportDialog.originRemote')"
                :value="ExportsOriginEnum.REMOTE"
                :disabled="!remoteExportEnabled"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem :label="t('exportDialog.fields')" prop="fields">
            <ElCheckboxGroup v-model="exportsFormData.fields">
              <template v-for="col in cols" :key="col.prop">
                <ElCheckbox v-if="col.prop" :value="col.prop" :label="col.label" />
              </template>
            </ElCheckboxGroup>
          </ElFormItem>
        </ElForm>
      </ElScrollbar>
      <!-- 弹窗底部操作按钮 -->
      <template #footer>
        <div :style="'padding-right: var(--el-dialog-padding-primary)'">
          <ElButton type="primary" :loading="exporting" @click="handleExportsSubmit">{{
            t("modal.confirm")
          }}</ElButton>
          <ElButton :disabled="exporting" @click="handleCloseExportsModal">{{
            t("modal.cancel")
          }}</ElButton>
        </div>
      </template>
    </FaDialog>
  </div>
</template>

<script lang="ts" setup>
import type { IContentConfig, IObject } from "@/components/modal/types";
import { useThrottleFn } from "@vueuse/core";
import { type FormInstance, type FormRules, ElMessage } from "element-plus";
import { nextTick, ref, reactive, computed } from "vue";
import { saveXlsxDownload } from "@/utils/common";
import { t } from "@/locales";
import type { Column as ExcelColumn } from "exceljs";

defineOptions({ name: "FaExportDialog", inheritAttrs: false });

/**
 * 导出模态框组件属性定义
 */
interface Props {
  /** 内容配置 */
  contentConfig: Pick<
    IContentConfig,
    "permPrefix" | "cols" | "exportsAction" | "exportsBlobAction"
  >;
  /** 查询参数 */
  queryParams?: IObject;
  /** 页面数据 */
  pageData?: object[];
  /** 选中数据 */
  selectionData?: object[];
}

// 定义接收的属性
const props = withDefaults(defineProps<Props>(), {});

const remoteExportEnabled = computed(
  () => !!(props.contentConfig.exportsAction || props.contentConfig.exportsBlobAction)
);

// 定义模型值（控制弹窗显示/隐藏）
const exportsModalVisible = defineModel<boolean>("modelValue", {
  required: true,
  default: false,
});

/**
 * 导出数据源枚举
 */
enum ExportsOriginEnum {
  /** 当前数据 */
  CURRENT = "current",
  /** 选中数据 */
  SELECTED = "selected",
  /** 远程数据 */
  REMOTE = "remote",
}

const exportsFormRef = ref<FormInstance>();
const exportsFormData = reactive({
  filename: "",
  sheetname: "",
  fields: [] as string[],
  origin: ExportsOriginEnum.CURRENT,
});
const exportsFormRules = computed<FormRules>(() => ({
  fields: [{ required: true, message: t("exportDialog.fieldsRequired") }],
  origin: [{ required: true, message: t("exportDialog.originRequired") }],
}));

// 表格列（拷贝后再补默认值，避免在 computed 内原地修改 props）
const cols = computed(() =>
  props.contentConfig.cols.map((rawCol) => {
    const col = { ...rawCol };
    if (col.initFn) {
      col.initFn(col);
    }
    if (col.show === undefined) {
      col.show = true;
    }
    if (col.prop !== undefined && col.columnKey === undefined && col["column-key"] === undefined) {
      col.columnKey = col.prop;
    }
    if (
      col.type === "selection" &&
      col.reserveSelection === undefined &&
      col["reserve-selection"] === undefined
    ) {
      // 配合表格row-key实现跨页多选
      col.reserveSelection = true;
    }
    return col;
  })
);

// 初始化字段
const initFields = () => {
  const fields: string[] = [];
  cols.value.forEach((item) => {
    if (item.prop !== undefined) {
      fields.push(item.prop);
    }
  });
  exportsFormData.fields = fields;
};

// 初始化
initFields();

const exporting = ref(false);

const handleBeforeClose = (done: () => void) => {
  if (exporting.value) return;
  done();
};

// 关闭导出弹窗
function handleCloseExportsModal() {
  if (exporting.value) return;
  exportsModalVisible.value = false;
  exportsFormRef.value?.resetFields();
  nextTick(() => {
    exportsFormRef.value?.clearValidate();
  });
}

// 导出
async function handleExports() {
  try {
    const filename = exportsFormData.filename
      ? exportsFormData.filename
      : props.contentConfig.permPrefix || "export";
    const sheetname = exportsFormData.sheetname ? exportsFormData.sheetname : "sheet";
    let remoteRows: object[] | undefined;

    if (exportsFormData.origin === ExportsOriginEnum.REMOTE) {
      const lastFormData = props.queryParams ?? {};
      if (props.contentConfig.exportsBlobAction) {
        const blob = await props.contentConfig.exportsBlobAction(lastFormData);
        saveXlsxDownload(blob, filename as string);
        ElMessage.success(t("exportDialog.exportSuccess"));
        return;
      }
      if (props.contentConfig.exportsAction) {
        remoteRows = await props.contentConfig.exportsAction(lastFormData);
      } else {
        ElMessage.error(t("exportDialog.missingAction"));
        return;
      }
    }

    const { default: ExcelJS } = await import("exceljs");
    const workbook = new ExcelJS.Workbook();
    const worksheet = workbook.addWorksheet(sheetname);
    const columns: Partial<ExcelColumn>[] = [];
    cols.value.forEach((col) => {
      if (col.label && col.prop && exportsFormData.fields.includes(col.prop)) {
        columns.push({ header: col.label, key: col.prop });
      }
    });
    worksheet.columns = columns;

    if (exportsFormData.origin === ExportsOriginEnum.REMOTE) {
      worksheet.addRows(remoteRows ?? []);
      const buffer = await workbook.xlsx.writeBuffer();
      saveXlsxDownload(buffer, filename as string);
    } else if (exportsFormData.origin === ExportsOriginEnum.SELECTED) {
      const rows = props.selectionData ?? [];
      worksheet.addRows(rows);
      const buffer = await workbook.xlsx.writeBuffer();
      saveXlsxDownload(buffer, filename as string);
    } else {
      const rows = props.pageData ?? [];
      worksheet.addRows(rows);
      const buffer = await workbook.xlsx.writeBuffer();
      saveXlsxDownload(buffer, filename as string);
    }
    ElMessage.success(t("exportDialog.exportSuccess"));
  } catch (error) {
    console.error("导出失败:", error);
    ElMessage.error(t("exportDialog.exportFailed"));
  }
}

// 导出确认
const handleExportsSubmit = useThrottleFn(async () => {
  if (exporting.value) return;
  const form = exportsFormRef.value;
  if (!form) return;
  const valid = await form.validate().catch(() => false);
  if (!valid) return;
  exporting.value = true;
  try {
    await handleExports();
    exportsModalVisible.value = false;
    form.resetFields();
    nextTick(() => {
      form.clearValidate();
    });
  } finally {
    exporting.value = false;
  }
}, 3000);

// 提供给父组件的方法
defineExpose({
  handleCloseExportsModal,
});
</script>
