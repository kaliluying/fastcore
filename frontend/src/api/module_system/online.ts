import { request } from "@/utils/http";

const API_PATH = "/system/online";

export interface OnlineQuery extends PageQuery {
  name?: string;
  ipaddr?: string;
  login_location?: string;
}

export interface OnlineUserItem {
  session_id: string;
  user_id: number;
  is_superuser: boolean;
  user_status: number;
  name?: string | null;
  user_name?: string | null;
  mobile?: string | null;
  email?: string | null;
  avatar?: string | null;
  ipaddr?: string | null;
  login_location?: string | null;
  os?: string | null;
  browser?: string | null;
  login_time?: string | null;
  login_type?: string | null;
  is_current: boolean;
}

export interface OnlineOverview {
  online_sessions: number;
  online_users: number;
  today_login_count: number;
  today_unique_users: number;
  today_failed_count: number;
}

export interface OnlineClearResult {
  cleared_count: number;
}

export interface OnlineLoginRecordQuery extends PageQuery {
  username?: string;
}

export interface OnlineLoginRecord {
  id: number;
  username: string;
  status: number;
  login_ip?: string | null;
  login_location?: string | null;
  request_os?: string | null;
  request_browser?: string | null;
  msg?: string | null;
  created_time: string;
}

const OnlineAPI = {
  list(query?: OnlineQuery) {
    return request<ApiResponse<PageResult<OnlineUserItem>>>({
      url: `${API_PATH}/list`,
      method: "get",
      params: query,
    });
  },

  overview() {
    return request<ApiResponse<OnlineOverview>>({
      url: `${API_PATH}/overview`,
      method: "get",
    });
  },

  loginRecords(query?: OnlineLoginRecordQuery) {
    return request<ApiResponse<PageResult<OnlineLoginRecord>>>({
      url: `${API_PATH}/login-records`,
      method: "get",
      params: query,
    });
  },

  current() {
    return request<ApiResponse<OnlineUserItem[]>>({
      url: `${API_PATH}/current`,
      method: "get",
    });
  },

  forceLogout(sessionId: string) {
    return request<ApiResponse<null>>({
      url: `${API_PATH}/delete`,
      method: "delete",
      data: { session_id: sessionId },
      showSuccessMessage: false,
    });
  },

  revokeCurrentSession(sessionId: string) {
    return request<ApiResponse<null>>({
      url: `${API_PATH}/current`,
      method: "delete",
      data: { session_id: sessionId },
      showSuccessMessage: false,
    });
  },

  clear(excludeCurrent = true) {
    return request<ApiResponse<OnlineClearResult>>({
      url: `${API_PATH}/clear`,
      method: "delete",
      params: { exclude_current: excludeCurrent },
      showSuccessMessage: false,
    });
  },
};

export default OnlineAPI;
