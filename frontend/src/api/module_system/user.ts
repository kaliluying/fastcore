import { request } from "@/utils/http";
import type { MenuTable, MenuForm } from "@/api/module_platform/menu";

const API_PATH = "/system/user";

export const UserAPI = {
  getCurrentUserInfo() {
    return request<ApiResponse<UserInfo>>({
      url: `${API_PATH}/current/info`,
      method: "get",
    });
  },

  uploadCurrentUserAvatar(body: FormData) {
    return request<ApiResponse<UploadFilePath>>({
      url: `/common/file/upload?upload_type=avatar`,
      method: "post",
      data: body,
      headers: { "Content-Type": "multipart/form-data" },
    });
  },

  updateCurrentUserInfo(body: InfoFormState) {
    return request<ApiResponse<UserInfo>>({
      url: `${API_PATH}/current/info/update`,
      method: "put",
      data: body,
    });
  },

  changeCurrentUserPassword(body: PasswordFormState) {
    return request<ApiResponse>({
      url: `${API_PATH}/password/change`,
      method: "put",
      data: body,
    });
  },

  resetUserPassword(id: number, body: ResetPasswordForm) {
    return request<ApiResponse>({
      url: `${API_PATH}/password/reset/${id}`,
      method: "put",
      data: body,
    });
  },

  listUser(query: UserPageQuery) {
    return request<ApiResponse<PageResult<UserInfo>>>({
      url: `${API_PATH}/list`,
      method: "get",
      params: query,
    });
  },

  detailUser(id: number) {
    return request<ApiResponse<UserInfo>>({
      url: `${API_PATH}/detail/${id}`,
      method: "get",
    });
  },

  createUser(body: UserForm) {
    return request<ApiResponse>({
      url: `${API_PATH}/create`,
      method: "post",
      data: body,
    });
  },

  updateUser(id: number, body: UserForm) {
    return request<ApiResponse>({
      url: `${API_PATH}/update/${id}`,
      method: "put",
      data: body,
    });
  },

  deleteUser(body: number[]) {
    return request<ApiResponse>({
      url: `${API_PATH}/delete`,
      method: "delete",
      data: body,
    });
  },

  batchUser(body: BatchType) {
    return request<ApiResponse>({
      url: `${API_PATH}/status/batch`,
      method: "patch",
      data: body,
    });
  },

  exportUser(query: UserExportQuery) {
    return request<Blob>({
      url: `${API_PATH}/export`,
      method: "get",
      params: query,
      responseType: "blob",
    });
  },

  downloadTemplateUser() {
    return request<ApiResponse>({
      url: `${API_PATH}/import/template`,
      method: "get",
      responseType: "blob",
    });
  },

  importUser(body: FormData) {
    return request<ApiResponse<UserImportResult | string>>({
      url: `${API_PATH}/import/data`,
      method: "post",
      data: body,
      headers: {
        "Content-Type": "multipart/form-data",
      },
      showSuccessMessage: false,
    });
  },
};

export default UserAPI;

export interface UserImportResult {
  success_count: number;
  failed_count: number;
  errors: Array<{ row: number; message: string }>;
  created_passwords?: Array<{ username: string; password: string }>;
  message: string;
}

export interface UserPageQuery extends PageQuery, UserByQueryParams {
  username?: string;
  name?: string;
  mobile?: string;
  email?: string;
}

/** 导出接口不分页，查询参数不含分页字段。 */
export type UserExportQuery = Omit<UserPageQuery, "page_no" | "page_size">;

export interface searchSelectDataType {
  name?: string;
  status?: number;
}

export interface UserInfo extends BaseType {
  username?: string;
  name?: string;
  avatar?: string;
  email?: string;
  mobile?: string;
  gender?: string;
  password?: string;
  menus?: MenuTable[];
  permissions?: string[];
  modules?: string[];
  roles?: roleSelectorType[];
  role_names?: roleSelectorType["name"][];
  role_ids?: roleSelectorType["id"][];
  is_superuser?: boolean;
  last_login?: string;
  created_by?: CommonType;
  updated_by?: CommonType;
  deleted_by?: CommonType;
  gitee_login?: string;
  github_login?: string;
  wx_login?: string;
  qq_login?: string;
  status?: number;
  description?: string;
  must_change_password?: boolean;
}

export interface roleSelectorType {
  id?: number;
  name?: string;
  code?: string;
  status?: number;
  description?: string;
  menus?: MenuForm[];
}

export interface InfoFormState {
  id?: number;
  name?: string;
  gender?: string | null;
  mobile?: string | null;
  email?: string | null;
  username?: string;
  roles?: roleSelectorType[];
  avatar?: string;
  created_time?: string;
  updated_time?: string;
}

export interface PasswordFormState {
  old_password: string;
  new_password: string;
}

export interface ResetPasswordForm {
  password: string;
}

export interface UserForm extends BaseFormType {
  username?: string;
  name?: string;
  role_ids?: number[];
  role_names?: string[];
  password?: string;
  gender?: string;
  email?: string;
  mobile?: string;
  is_superuser?: boolean;
  avatar?: string;
  status?: number;
  description?: string;
}

export interface CurrentUserFormState {
  name?: string;
  gender?: string | null;
  mobile?: string;
  email?: string;
  avatar?: string;
}
