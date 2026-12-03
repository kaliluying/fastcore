<!-- 账号密码登录表单 -->
<template>
  <div>
    <ElForm
      ref="formRef"
      :model="loginForm"
      :rules="rules"
      :key="formKey"
      class="login-page-form"
      label-position="top"
      hide-required-asterisk
      :validate-on-rule-change="false"
      :disabled="loading"
      :aria-busy="loading"
      @submit.prevent="!loading && emit('submit')"
    >
      <ElFormItem prop="username" :label="$t('login.label.username')">
        <ElInput
          class="custom-height"
          v-model.trim="loginForm.username"
          name="username"
          :aria-label="$t('login.placeholder.username')"
          autocomplete="username"
          clearable
          :placeholder="$t('login.placeholder.username')"
        >
          <template #prefix>
            <ElIcon><User /></ElIcon>
          </template>
        </ElInput>
      </ElFormItem>

      <ElTooltip :visible="isCapsLock" :content="$t('login.capsLock')" placement="right">
        <ElFormItem prop="password" :label="$t('login.label.password')">
          <ElInput
            class="custom-height"
            v-model="loginForm.password"
            type="password"
            name="password"
            :aria-label="$t('login.placeholder.password')"
            autocomplete="current-password"
            show-password
            clearable
            :placeholder="$t('login.placeholder.password')"
            @keyup="onPasswordKeyup"
          >
            <template #prefix>
              <ElIcon><Lock /></ElIcon>
            </template>
          </ElInput>
        </ElFormItem>
      </ElTooltip>

      <ElFormItem v-if="captchaEnabled" prop="captcha" :label="$t('login.label.captcha')">
        <div class="captcha-row flex w-full items-center gap-3">
          <ElInput
            v-model.trim="loginForm.captcha"
            class="custom-height min-w-0 flex-1"
            autocomplete="off"
            maxlength="8"
            :aria-label="$t('login.captchaCode')"
            :placeholder="$t('loginCaptcha.placeholder')"
          />
          <button
            type="button"
            class="captcha-image shrink-0 overflow-hidden rounded border border-(--el-border-color)"
            :disabled="captchaLoading"
            :aria-label="$t('loginCaptcha.refreshAria')"
            @click="emit('refresh-captcha')"
          >
            <img v-if="captchaImage" :src="captchaImage" :alt="$t('loginCaptcha.imgAlt')" />
            <span v-else>{{ $t("loginCaptcha.refreshBtn") }}</span>
          </button>
        </div>
      </ElFormItem>

      <div class="login-form-tail flex flex-col gap-[1.1rem]">
        <ElCheckbox v-model="loginForm.remember" class="login-remember self-start text-sm">
          {{ $t("login.rememberPwd") }}
        </ElCheckbox>
        <div>
          <ElButton
            class="login-submit-btn h-11 w-full text-base font-medium"
            type="primary"
            native-type="submit"
            :loading="loading"
            v-ripple
          >
            {{ $t("login.btnText") }}
          </ElButton>
        </div>
      </div>
    </ElForm>
  </div>
</template>

<script setup lang="ts">
import { Lock, User } from "@element-plus/icons-vue";
import type { LoginFormData } from "@/api/module_system/auth";
import type { FormRules } from "element-plus";

const loginForm = defineModel<LoginFormData>("loginForm", { required: true });

defineOptions({ name: "FaLoginAccountForm" });

interface Props {
  rules: FormRules;
  formKey: number | string;
  loading: boolean;
  captchaEnabled?: boolean;
  captchaImage?: string;
  captchaLoading?: boolean;
}

withDefaults(defineProps<Props>(), {
  captchaEnabled: false,
  captchaImage: "",
  captchaLoading: false,
});

interface Emits {
  submit: [];
  "refresh-captcha": [];
}

const emit = defineEmits<Emits>();

const formRef = ref();
const isCapsLock = ref(false);

function onPasswordKeyup(event: KeyboardEvent) {
  if (event instanceof KeyboardEvent) {
    isCapsLock.value = event.getModifierState("CapsLock");
  }
}

defineExpose({
  validate: () => formRef.value?.validate?.(),
  clearValidate: () => formRef.value?.clearValidate?.(),
});
</script>

<style scoped lang="scss">
@use "../fa-login";
</style>
