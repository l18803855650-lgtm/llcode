const STORAGE_KEY = 'llcode.frontend.connection';

export class ApiError extends Error {
  constructor(code, message, detail = null) {
    super(message || code);
    this.name = 'ApiError';
    this.code = code;
    this.detail = detail;
  }
}

export class ApiClient {
  constructor() {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
    this.baseUrl = saved.baseUrl || 'http://127.0.0.1:8765';
    this.token = saved.token || '';
    this.csrfToken = '';
    this.authRequired = false;
    this.csrfEnabled = false;
  }

  saveConnection(baseUrl, token) {
    this.baseUrl = (baseUrl || 'http://127.0.0.1:8765').replace(/\/$/, '');
    this.token = token || '';
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      baseUrl: this.baseUrl,
      token: this.token,
    }));
  }

  clearConnection() {
    localStorage.removeItem(STORAGE_KEY);
    this.baseUrl = 'http://127.0.0.1:8765';
    this.token = '';
    this.csrfToken = '';
  }

  headers(method = 'GET') {
    const headers = { Accept: 'application/json' };
    if (method !== 'GET') headers['Content-Type'] = 'application/json';
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    if (this.csrfEnabled && this.csrfToken && method !== 'GET') {
      headers['X-CSRF-Token'] = this.csrfToken;
    }
    return headers;
  }

  async security() {
    const data = await this.request('/api/security', { skipSecurity: true });
    this.authRequired = !!data.auth_required;
    this.csrfEnabled = !!data.csrf_enabled;
    this.csrfToken = data.csrf_token || '';
    return data;
  }

  async request(path, options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    const url = `${this.baseUrl}${path.startsWith('/') ? '' : '/'}${path}`;
    const init = {
      ...options,
      method,
      headers: {
        ...this.headers(method),
        ...(options.headers || {}),
      },
    };
    delete init.skipSecurity;

    let response;
    try {
      response = await fetch(url, init);
    } catch (error) {
      throw new ApiError('network_error', '无法连接后端，请确认 API 服务已启动。', error);
    }

    let body = null;
    try {
      body = await response.json();
    } catch (error) {
      throw new ApiError('bad_response', `后端响应不是 JSON：${response.status}`, error);
    }

    if (body && typeof body === 'object' && 'ok' in body) {
      if (body.ok) return body.data || {};
      throw new ApiError(
        body.error?.code || `http_${response.status}`,
        body.error?.message || body.message || '请求失败',
        body.error?.detail || body,
      );
    }

    if (!response.ok) {
      throw new ApiError(`http_${response.status}`, `请求失败：${response.status}`, body);
    }
    return body || {};
  }

  streamUrl(clientId) {
    const url = `${this.baseUrl}/api/v1/chat/stream/${encodeURIComponent(clientId)}`;
    if (!this.token) return url;
    return `${url}?token=${encodeURIComponent(this.token)}`;
  }
}

export const api = new ApiClient();
