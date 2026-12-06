<!-- 列表选择器 -->
<template>
  <FaTableSelect
    :text="text"
    :select-config="selectConfig"
    @confirm-click="handleConfirm"
    @clear-click="handleClearSelection"
  >
    <template #status="scope">
      <ElTag :type="scope.row?.[scope.prop ?? ''] === '0' ? 'success' : 'danger'">
        {{
          scope.row?.[scope.prop ?? ""] === "0" ? t("userSelect.enabled") : t("userSelect.disabled")
        }}
      </ElTag>
    </template>
  </FaTableSelect>
</template>

<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { ISelectConfig } from "@/components/others/fa-table-select/index.vue";
import type { UserPageQuery } from "@/api/module_system/user";
import UserAPI from "@/api/module_system/user";
import { t } from "@/locales";

defineOptions({ name: "FaUserTableSelect" });

interface Props {
  modelValue?: number;
}

const props = withDefaults(defineProps<Props>(), {});

interface Emits {
  confirmClick: [data: IUser[]];
  "update:modelValue": [val: number | undefined];
}

const emit = defineEmits<Emits>();

const selectConfig = computed<ISelectConfig<UserPageQuery>>(() => ({
  pk: "id",
  /** 与 FaSearchBar 栅格内 ElInput 一致，占满表单项内容区 */
  width: "100%",
  placeholder: t("userSelect.placeholder"),
  popover: {
    width: 720, // 弹出层宽度，提升可用性（约 720px）
  },
  formItems: [
    {
      type: "select",
      label: t("userSelect.statusLabel"),
      prop: "status",
      initialValue: "0",
      attrs: {
        placeholder: t("userSelect.allPlaceholder"),
        clearable: true,
        style: {
          width: "140px",
        },
      },
      options: [
        { label: t("userSelect.enabled"), value: "0" },
        { label: t("userSelect.disabled"), value: "1" },
      ],
    },
  ],
  async indexAction(params: UserPageQuery) {
    // 映射查询参数到后端接口
    const query: UserPageQuery & { status?: string | boolean } = { ...params };
    // 清理空字符串/空值，避免后端 422
    (Object.keys(query) as Array<keyof typeof query>).forEach((k) => {
      const v = query[k];
      if (v === "" || v === null || v === undefined) {
        delete query[k];
      }
    });
    // 规范化状态为布尔值
    if (typeof query.status === "string") {
      if (query.status === "true") query.status = true;
      else if (query.status === "false") query.status = false;
    }
    // 请求用户分页列表并适配 TableSelect 需要的结构
    const res = await UserAPI.listUser(query);
    return {
      total: res.data.data.total,
      list: res.data.data.items,
    };
  },
  tableColumns: [
    { type: "selection", width: 50, align: "center" },
    { label: t("userSelect.idColumn"), align: "center", prop: "id", width: 100 },
    { label: t("userSelect.usernameColumn"), align: "center", prop: "username" },
    { label: t("userSelect.nicknameColumn"), align: "center", prop: "name", width: 120 },
    {
      label: t("userSelect.statusColumn"),
      align: "center",
      prop: "status",
      templet: "custom",
      slotName: "status",
    },
  ],
}));

interface IUser {
  id: number;
  username: string;
  name: string;
  mobile?: string;
  gender?: string;
  avatar?: string;
  email?: string | null;
  status?: number;
  role_names?: string[];
  created_time?: string;
}
const selectedUser = ref<IUser>();
function handleConfirm(data: object[]) {
  const users = data.filter((item): item is IUser => typeof (item as IUser).id === "number");
  selectedUser.value = users[0];
  const id = selectedUser.value?.id;
  emit("update:modelValue", id);
  emit("confirmClick", users);
}
function handleClearSelection() {
  selectedUser.value = undefined;
  emit("update:modelValue", undefined);
}

// 当父组件重置 v-model（modelValue）为 undefined 时，清空本地显示
watch(
  () => props.modelValue,
  (val) => {
    if (val === undefined || val === null) {
      selectedUser.value = undefined;
    }
  }
);

const text = computed(() => {
  return selectedUser.value ? `${selectedUser.value.username} - ${selectedUser.value.name}` : "";
});
</script>
