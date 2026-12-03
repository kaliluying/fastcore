<template>
  <div class="profile-page">
    <FaPageHeader
      :title="t('system.profile.title')"
      :description="t('system.profile.description')"
    />

    <section
      class="account-surface"
      :aria-label="t('system.profile.accountSettingsAria')"
      :aria-busy="loading"
    >
      <header class="identity-header">
        <img
          v-if="avatar && !avatarFailed"
          :src="avatar"
          :alt="t('system.profile.avatarAlt')"
          class="identity-avatar"
          @error="avatarFailed = true"
        />
        <div v-else class="identity-avatar identity-avatar--fallback" aria-hidden="true">
          <FaSvgIcon icon="ri:user-3-line" />
        </div>
        <div class="identity-copy">
          <span class="identity-kicker">{{ t("system.profile.currentAccountKicker") }}</span>
          <h2>
            {{
              currentUser?.name || currentUser?.username || t("system.profile.currentUserFallback")
            }}
          </h2>
          <p class="identity-account">{{ currentUser?.username || "-" }}</p>
        </div>
        <span class="identity-role">{{ roleLabel }}</span>
      </header>

      <div class="detail-panel">
        <ElTabs v-model="activeTab" @tab-change="changeTab">
          <ElTabPane :label="t('system.profile.tabBasic')" name="info">
            <div class="panel-intro">
              <h3>{{ t("system.profile.basicIntroTitle") }}</h3>
              <p>{{ t("system.profile.basicIntroDesc") }}</p>
            </div>
            <ElAlert
              v-if="loadError"
              :title="loadError"
              type="error"
              show-icon
              :closable="false"
              class="load-alert"
            >
              <template #default>
                <ElButton link type="primary" :loading="loading" @click="loadProfile">{{
                  t("system.profile.reloadProfile")
                }}</ElButton>
              </template>
            </ElAlert>
            <ElForm
              v-else
              ref="profileFormRef"
              v-loading="loading"
              :model="profileForm"
              :rules="profileRules"
              :disabled="loading || saving"
              label-position="top"
              class="profile-form profile-form--info"
              @submit.prevent="saveProfile"
            >
              <ElFormItem :label="t('system.profile.usernameLabel')">
                <ElInput :model-value="currentUser?.username || ''" disabled />
              </ElFormItem>
              <ElFormItem :label="t('system.profile.nameLabel')" prop="name">
                <ElInput
                  v-model="profileForm.name"
                  maxlength="32"
                  show-word-limit
                  autocomplete="name"
                />
              </ElFormItem>
              <ElFormItem :label="t('system.profile.emailLabel')" prop="email">
                <ElInput
                  v-model="profileForm.email"
                  type="email"
                  autocomplete="email"
                  :placeholder="t('system.profile.optionalPlaceholder')"
                />
              </ElFormItem>
              <ElFormItem :label="t('system.profile.mobileLabel')" prop="mobile">
                <ElInput
                  v-model="profileForm.mobile"
                  autocomplete="tel"
                  inputmode="tel"
                  maxlength="11"
                  :placeholder="t('system.profile.optionalPlaceholder')"
                />
              </ElFormItem>
              <ElFormItem :label="t('system.profile.genderLabel')" prop="gender">
                <ElSelect v-model="profileForm.gender" class="full-width">
                  <ElOption :label="t('system.profile.genderMale')" value="0" />
                  <ElOption :label="t('system.profile.genderFemale')" value="1" />
                  <ElOption :label="t('system.profile.genderUnknown')" value="2" />
                </ElSelect>
              </ElFormItem>
              <ElAlert
                v-if="profileError"
                :title="profileError"
                type="error"
                show-icon
                :closable="false"
                class="form-feedback"
              />
              <div class="form-actions">
                <span class="save-state" role="status">{{
                  hasProfileChanges
                    ? t("system.profile.unsavedChanges")
                    : t("system.profile.syncedChanges")
                }}</span>
                <ElButton
                  type="primary"
                  native-type="submit"
                  :loading="saving"
                  :disabled="loading || !currentUser || !hasProfileChanges"
                  >{{ t("system.profile.saveProfile") }}</ElButton
                >
              </div>
            </ElForm>
          </ElTabPane>

          <ElTabPane :label="t('system.profile.tabPassword')" name="password">
            <div class="panel-intro">
              <h3>{{ t("system.profile.securityIntroTitle") }}</h3>
              <p>{{ t("system.profile.securityIntroDesc") }}</p>
            </div>
            <ElAlert
              v-if="currentUser?.must_change_password"
              :title="t('system.profile.mustChangePassword')"
              type="warning"
              show-icon
              :closable="false"
              class="form-feedback"
            />
            <p class="form-hint">
              <FaSvgIcon icon="ri:information-line" />{{ t("system.profile.passwordHint") }}
            </p>
            <ElForm
              ref="passwordFormRef"
              :model="passwordForm"
              :rules="passwordRules"
              :disabled="changingPassword"
              label-position="top"
              class="profile-form profile-form--password"
              @submit.prevent="changePassword"
            >
              <ElFormItem
                :label="t('system.profile.currentPasswordLabel')"
                prop="old_password"
                class="password-current"
              >
                <ElInput
                  v-model="passwordForm.old_password"
                  type="password"
                  show-password
                  autocomplete="current-password"
                />
              </ElFormItem>
              <ElFormItem :label="t('system.profile.newPasswordLabel')" prop="new_password">
                <ElInput
                  v-model="passwordForm.new_password"
                  type="password"
                  show-password
                  autocomplete="new-password"
                />
              </ElFormItem>
              <ElFormItem :label="t('system.profile.confirmPasswordLabel')" prop="confirm_password">
                <ElInput
                  v-model="passwordForm.confirm_password"
                  type="password"
                  show-password
                  autocomplete="new-password"
                />
              </ElFormItem>
              <ElAlert
                v-if="passwordError"
                :title="passwordError"
                type="error"
                show-icon
                :closable="false"
                class="form-feedback"
              />
              <div class="form-actions">
                <ElButton type="primary" native-type="submit" :loading="changingPassword">{{
                  t("system.profile.changePasswordBtn")
                }}</ElButton>
              </div>
            </ElForm>
          </ElTabPane>

          <ElTabPane :label="t('system.profile.tabSessions')" name="sessions">
            <div class="panel-intro sessions-header">
              <div>
                <h3>{{ t("system.profile.sessionsIntroTitle") }}</h3>
                <p>{{ t("system.profile.sessionsIntroDesc") }}</p>
              </div>
              <ElButton :loading="sessionsLoading" @click="loadSessions">{{
                t("system.profile.refreshSessions")
              }}</ElButton>
            </div>

            <ElAlert
              v-if="sessionsError"
              :title="sessionsError"
              type="error"
              show-icon
              :closable="false"
              class="load-alert"
            >
              <template #default>
                <ElButton link type="primary" :loading="sessionsLoading" @click="loadSessions">{{
                  t("system.profile.reloadSessions")
                }}</ElButton>
              </template>
            </ElAlert>

            <div v-else v-loading="sessionsLoading" class="session-list">
              <div v-if="!sessions.length && !sessionsLoading" class="session-empty">
                {{ t("system.profile.sessionsEmpty") }}
              </div>
              <article v-for="item in sessions" :key="item.session_id" class="session-item">
                <div class="session-item__main">
                  <div class="session-item__title">
                    <strong
                      >{{ item.browser || t("system.profile.unknownBrowser") }} ·
                      {{ item.os || t("system.profile.unknownOs") }}</strong
                    >
                    <ElTag v-if="item.is_current" size="small" type="success" effect="light">
                      {{ t("system.profile.currentDeviceTag") }}
                    </ElTag>
                    <ElTag v-if="item.login_type" size="small" type="info" effect="plain">
                      {{ item.login_type }}
                    </ElTag>
                  </div>
                  <p class="session-item__meta">
                    <span>{{ t("system.profile.ipPrefix") }}{{ item.ipaddr || "-" }}</span>
                    <span
                      >{{ t("system.profile.locationPrefix")
                      }}{{ item.login_location || "-" }}</span
                    >
                    <span
                      >{{ t("system.profile.loginTimePrefix")
                      }}{{ formatDateTimeOrFallback(item.login_time) }}</span
                    >
                  </p>
                </div>
                <ElButton
                  link
                  type="danger"
                  :loading="revokingSessionId === item.session_id"
                  :disabled="revokingSessionId !== null"
                  @click="revokeSession(item)"
                >
                  {{ t("system.profile.revokeDeviceBtn") }}
                </ElButton>
              </article>
            </div>
          </ElTabPane>
        </ElTabs>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { useUserStore } from "@stores";
import OnlineAPI, { type OnlineUserItem } from "@/api/module_system/online";
import UserAPI, { type UserInfo } from "@/api/module_system/user";
import FaPageHeader from "@/components/layouts/fa-page-header/index.vue";
import { confirmDelete } from "@/hooks/core/useConfirm";
import { redirectToLogin } from "@/utils/auth";
import { formatDateTimeOrFallback } from "@/utils/common";
import { t } from "@/locales";

defineOptions({ name: "Profile" });

const route = useRoute();
const router = useRouter();
const userStore = useUserStore();
const activeTab = ref("info");
const loading = ref(false);
const saving = ref(false);
const changingPassword = ref(false);
const sessionsLoading = ref(false);
const revokingSessionId = ref<string | null>(null);
const loadError = ref("");
const profileError = ref("");
const passwordError = ref("");
const sessionsError = ref("");
const sessions = ref<OnlineUserItem[]>([]);
const avatarFailed = ref(false);
const currentUser = ref<UserInfo>();
const profileFormRef = ref<FormInstance>();
const passwordFormRef = ref<FormInstance>();
const profileForm = reactive({ name: "", email: "", mobile: "", gender: "2" });
const passwordForm = reactive({ old_password: "", new_password: "", confirm_password: "" });
const avatar = computed(() => currentUser.value?.avatar || "");
const roleLabel = computed(
  () =>
    currentUser.value?.roles
      ?.map((role) => role.name)
      .filter(Boolean)
      .join(t("system.profile.roleJoiner")) ||
    (userStore.info.is_superuser
      ? t("system.profile.superAdminRole")
      : t("system.profile.userRole"))
);
const hasProfileChanges = computed(
  () =>
    Boolean(currentUser.value) &&
    (profileForm.name.trim() !== (currentUser.value?.name || "") ||
      profileForm.email.trim() !== (currentUser.value?.email || "") ||
      profileForm.mobile.trim() !== (currentUser.value?.mobile || "") ||
      profileForm.gender !== (currentUser.value?.gender || "2"))
);

const profileRules = computed<FormRules>(() => ({
  name: [
    {
      required: true,
      whitespace: true,
      message: t("system.profile.nameRequired"),
      trigger: "blur",
    },
  ],
  email: [{ type: "email", message: t("system.profile.emailInvalid"), trigger: "blur" }],
  mobile: [{ pattern: /^1\d{10}$/, message: t("system.profile.mobileInvalid"), trigger: "blur" }],
}));
const passwordRules = computed<FormRules>(() => ({
  old_password: [
    {
      required: true,
      min: 6,
      max: 128,
      message: t("system.profile.currentPasswordRule"),
      trigger: "blur",
    },
  ],
  new_password: [
    {
      required: true,
      min: 6,
      max: 128,
      message: t("system.profile.newPasswordRule"),
      trigger: "blur",
    },
  ],
  confirm_password: [
    { required: true, message: t("system.profile.confirmPasswordRequired"), trigger: "blur" },
    {
      validator: (_rule, value, callback) =>
        callback(
          value === passwordForm.new_password
            ? undefined
            : new Error(t("system.profile.passwordMismatch"))
        ),
      trigger: "blur",
    },
  ],
}));

watch(
  () => route.query.tab,
  (tab) => {
    if (tab === "password" || tab === "sessions") {
      activeTab.value = tab;
      if (tab === "sessions") {
        void loadSessions();
      }
      return;
    }
    activeTab.value = "info";
  },
  { immediate: true }
);

function changeTab(tab: string | number): void {
  const next = tab === "password" || tab === "sessions" ? tab : "info";
  if (next === "sessions") {
    void loadSessions();
  }
  void router.replace({ name: "Profile", query: next === "info" ? {} : { tab: next } });
}

async function loadProfile(): Promise<void> {
  if (loading.value) return;
  loading.value = true;
  loadError.value = "";
  try {
    const response = await UserAPI.getCurrentUserInfo();
    const user = response.data.data;
    currentUser.value = user;
    profileForm.name = user.name || "";
    profileForm.email = user.email || "";
    profileForm.mobile = user.mobile || "";
    profileForm.gender = user.gender || "2";
    avatarFailed.value = false;
  } catch {
    loadError.value = t("system.profile.loadProfileFailed");
  } finally {
    loading.value = false;
  }
}

async function saveProfile(): Promise<void> {
  if (saving.value || loading.value || !currentUser.value) return;
  saving.value = true;
  profileError.value = "";
  let saved = false;
  try {
    if (!(await profileFormRef.value?.validate().catch(() => false))) return;
    const name = profileForm.name.trim();
    const email = profileForm.email.trim();
    const mobile = profileForm.mobile.trim();
    const changes: {
      name?: string;
      email?: string | null;
      mobile?: string | null;
      gender?: string;
    } = {};
    if (name !== (currentUser.value?.name || "")) changes.name = name;
    if (email !== (currentUser.value?.email || "")) changes.email = email || null;
    if (mobile !== (currentUser.value?.mobile || "")) changes.mobile = mobile || null;
    if (profileForm.gender !== (currentUser.value?.gender || "2"))
      changes.gender = profileForm.gender;
    if (Object.keys(changes).length === 0) {
      ElMessage.info(t("system.profile.noProfileChanges"));
      return;
    }

    await UserAPI.updateCurrentUserInfo(changes);
    saved = true;
    await userStore.getUserInfo();
    await loadProfile();
    ElMessage.success(t("system.profile.profileSaved"));
  } catch {
    profileError.value = saved
      ? t("system.profile.profileSavedRefreshFailed")
      : t("system.profile.profileSaveFailed");
  } finally {
    saving.value = false;
  }
}

async function changePassword(): Promise<void> {
  if (changingPassword.value) return;
  changingPassword.value = true;
  passwordError.value = "";
  let changed = false;
  try {
    if (!(await passwordFormRef.value?.validate().catch(() => false))) return;
    if (passwordForm.new_password !== passwordForm.confirm_password) {
      passwordError.value = t("system.profile.passwordMismatch");
      return;
    }
    if (passwordForm.new_password === passwordForm.old_password) {
      passwordError.value = t("system.profile.passwordSameAsOld");
      return;
    }

    await UserAPI.changeCurrentUserPassword({
      old_password: passwordForm.old_password,
      new_password: passwordForm.new_password,
    });
    changed = true;
    passwordForm.old_password = "";
    passwordForm.new_password = "";
    passwordForm.confirm_password = "";
    ElMessage.success(t("system.profile.passwordChangedRelogin"));
    await userStore.logout();
  } catch {
    passwordError.value = changed
      ? t("system.profile.passwordChangedManualRelogin")
      : t("system.profile.passwordChangeFailed");
  } finally {
    changingPassword.value = false;
  }
}

async function loadSessions(): Promise<void> {
  if (sessionsLoading.value) return;
  sessionsLoading.value = true;
  sessionsError.value = "";
  try {
    const response = await OnlineAPI.current();
    sessions.value = response.data.data ?? [];
  } catch {
    sessionsError.value = t("system.profile.loadSessionsFailed");
  } finally {
    sessionsLoading.value = false;
  }
}

async function revokeSession(item: OnlineUserItem): Promise<void> {
  const label = `${item.browser || t("system.profile.unknownBrowser")} · ${item.os || t("system.profile.unknownOs")}`;
  const prompt = item.is_current
    ? t("system.profile.revokeCurrentPrompt", { label })
    : t("system.profile.revokeOtherPrompt", { label });
  try {
    await confirmDelete(prompt);
  } catch {
    return;
  }

  revokingSessionId.value = item.session_id;
  try {
    await OnlineAPI.revokeCurrentSession(item.session_id);
    if (item.is_current) {
      await redirectToLogin(t("system.profile.currentDeviceRevoked"));
      return;
    }
    ElMessage.success(t("system.profile.deviceRevokedSuccess"));
    await loadSessions();
  } finally {
    revokingSessionId.value = null;
  }
}

onMounted(loadProfile);
</script>

<style scoped>
.profile-page {
  width: 100%;
  max-width: 1120px;
  margin: 0 auto;
}

.account-surface {
  overflow: hidden;
  background: var(--fa-color-surface, var(--el-bg-color));
  border: 1px solid var(--fa-color-border, var(--el-border-color));
  border-radius: var(--fa-radius-panel, 14px);
  box-shadow: var(--fa-soft-shadow);
}

.identity-header {
  display: flex;
  gap: 18px;
  align-items: center;
  min-height: 128px;
  padding: 24px 32px;
  border-bottom: 1px solid var(--fa-color-border, var(--el-border-color));
}

.identity-avatar {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 68px;
  height: 68px;
  overflow: hidden;
  font-size: 28px;
  color: var(--fa-color-accent, var(--el-color-primary));
  object-fit: cover;
  background: var(--el-color-primary-light-9);
  border: 1px solid var(--fa-color-border, var(--el-border-color));
  border-radius: 12px;
}

.identity-copy {
  flex: 1;
  min-width: 0;
}

.identity-kicker {
  display: block;
  margin-bottom: 5px;
  font-size: 12px;
  color: var(--fa-color-text-muted, var(--el-text-color-secondary));
}

.identity-copy h2 {
  margin: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: 20px;
  font-weight: 680;
  color: var(--fa-color-text, var(--el-text-color-primary));
  white-space: nowrap;
}

.identity-account {
  margin: 5px 0 0;
  font-size: 13px;
  color: var(--fa-color-text-muted, var(--el-text-color-secondary));
}

.identity-role {
  flex: 0 1 auto;
  max-width: 40%;
  padding: 6px 10px;
  margin-left: auto;
  font-size: 12px;
  line-height: 1.6;
  color: var(--fa-color-text, var(--el-text-color-primary));
  overflow-wrap: anywhere;
  background: var(--el-fill-color-light);
  border: 1px solid var(--fa-color-border, var(--el-border-color));
  border-radius: var(--fa-radius-control, 10px);
}

.detail-panel {
  min-width: 0;
}

.detail-panel :deep(.el-tabs) {
  padding: 0;
  margin: 0;
  background: transparent;
  border: 0;
  border-radius: 0;
}

.detail-panel :deep(.el-tabs__header) {
  padding: 16px 32px 15px;
  border-bottom: 1px solid var(--fa-color-border, var(--el-border-color));
}

.detail-panel :deep(.el-tabs__content) {
  padding: 30px 32px 32px;
}

.panel-intro {
  margin-bottom: 25px;
}

.panel-intro h3 {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
  color: var(--fa-color-text, var(--el-text-color-primary));
}

.panel-intro p {
  margin: 7px 0 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--fa-color-text-muted, var(--el-text-color-secondary));
}

.profile-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 24px;
  max-width: 840px;
}

.profile-form--password {
  max-width: 680px;
}

.password-current {
  grid-column: 1 / -1;
  max-width: calc(50% - 12px);
}

.full-width {
  width: 100%;
}

.form-actions {
  display: flex;
  grid-column: 1 / -1;
  justify-content: flex-end;
  padding-top: 22px;
  margin-top: 4px;
  border-top: 1px solid var(--fa-color-border, var(--el-border-color));
}

.save-state {
  margin-right: auto;
  font-size: 12px;
  line-height: 1.5;
  color: var(--fa-color-text-muted, var(--el-text-color-secondary));
}

.form-feedback {
  grid-column: 1 / -1;
}

.profile-page :deep(button:focus-visible),
.profile-page :deep(.el-tabs__item:focus-visible) {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 3px;
}

.form-hint {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  max-width: 680px;
  padding: 12px 14px;
  margin: 0 0 22px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--fa-color-text-muted, var(--el-text-color-secondary));
  background: var(--el-fill-color-light);
  border-radius: 5px;
}

.form-hint :deep(.fa-svg-icon) {
  flex: none;
  margin-top: 2px;
}

.load-alert {
  margin-top: 16px;
}

@media (width <= 680px) {
  .identity-header {
    min-height: 108px;
    padding: 20px;
  }

  .identity-avatar {
    width: 56px;
    height: 56px;
    font-size: 23px;
  }

  .identity-copy h2 {
    font-size: 17px;
  }

  .detail-panel :deep(.el-tabs__header) {
    padding: 12px 20px;
  }

  .detail-panel :deep(.el-tabs__content) {
    padding: 24px 20px;
  }
}

@media (width <= 520px) {
  .identity-header {
    flex-wrap: wrap;
    gap: 12px;
  }

  .identity-role {
    max-width: 100%;
    margin-left: 0;
  }

  .profile-form {
    grid-template-columns: 1fr;
    gap: 4px;
  }

  .password-current {
    grid-column: auto;
    max-width: none;
  }

  .form-actions {
    flex-wrap: wrap;
    grid-column: auto;
  }

  .form-actions :deep(.el-button) {
    width: 100%;
    min-height: 44px;
  }
}

.sessions-header {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.session-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.session-item {
  display: flex;
  gap: 16px;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border: 1px solid var(--fa-color-border, var(--el-border-color));
  border-radius: var(--fa-radius-control, 10px);
}

.session-item__main {
  min-width: 0;
}

.session-item__title {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-bottom: 6px;
}

.session-item__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  margin: 0;
  font-size: 12.5px;
  color: var(--fa-color-text-muted, var(--el-text-color-secondary));
}

.session-empty {
  padding: 24px 0;
  font-size: 13px;
  color: var(--fa-color-text-muted, var(--el-text-color-secondary));
  text-align: center;
}
</style>
