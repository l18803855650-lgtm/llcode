export const cnStatus = {
  idle: '空闲',
  queued: '排队中',
  running: '执行中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  processing: '处理中',
};

export const cnMode = {
  chat: '对话',
  run: '运行',
  procedure: '流程',
  build: '构建',
  plan: '规划',
};

export const cnBackend = {
  auto: '自动',
  llm: '大模型',
  codex: '本地 Codex',
  local: '本地智能体',
};

export const cnReasoning = {
  low: '低',
  medium: '中',
  high: '高',
  default: '默认',
  auto: '自动',
};

export const cnAgentStatus = {
  ready: '已就绪',
  warning: '有警告',
  missing: '未发现',
  error: '异常',
};

export function cnValue(map, value, fallback = '-') {
  if (value === undefined || value === null || value === '') return fallback;
  return map[value] || value;
}

export function projectLabel(value) {
  if (!value || value === 'global') return '全局';
  return value;
}

export function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

export function shortText(value, size = 42) {
  const text = String(value || '').trim();
  return text.length > size ? `${text.slice(0, size)}…` : text;
}

export function timeText(value) {
  if (!value) return '-';
  const ms = Number(value) < 10000000000 ? Number(value) * 1000 : Number(value);
  if (!Number.isFinite(ms)) return '-';
  return new Date(ms).toLocaleString('zh-CN', { hour12: false });
}

export function statusClass(status) {
  if (status === 'completed') return 'good';
  if (status === 'running' || status === 'queued') return 'active';
  if (status === 'failed' || status === 'cancelled') return 'bad';
  return 'muted';
}

export function statusBadge(status) {
  const safe = escapeHtml(status || 'idle');
  return `<span class="badge ${statusClass(status)}">${cnStatus[status] || safe}</span>`;
}

export function normalizeAgents(detected) {
  if (!detected) return [];
  if (Array.isArray(detected)) return detected;
  return Object.entries(detected).map(([name, row]) => ({ name, ...(row || {}) }));
}

export function renderMarkdownLite(text) {
  const escaped = escapeHtml(text || '');
  return escaped
    .replace(/```([\s\S]*?)```/g, '<pre><code>$1</code></pre>')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\n/g, '<br>');
}

export function skeleton(label = '正在加载') {
  return `<div class="empty"><span class="spinner"></span>${label}…</div>`;
}

export function empty(label) {
  return `<div class="empty">${escapeHtml(label)}</div>`;
}

export function metric(label, value, tone = '') {
  return `
    <div class="metric ${tone}">
      <span>${escapeHtml(label)}</span>
      <strong>${escapeHtml(value)}</strong>
    </div>
  `;
}

export function agentRows(agents) {
  if (!agents.length) return empty('还没有检测到本机智能体');
  return agents.map((agent) => `
    <div class="list-row">
      <div>
        <strong>${escapeHtml(agent.name)}</strong>
        <p>${escapeHtml(agent.version || agent.message || agent.error || cnValue(cnAgentStatus, agent.status, '未返回版本'))}</p>
      </div>
      <span class="badge ${agent.found ? 'good' : 'muted'}">${agent.found ? '已就绪' : '未发现'}</span>
    </div>
  `).join('');
}

export function executionRows(executions, onClickAttr = true) {
  if (!executions.length) return empty('暂无执行历史');
  return executions.map((item) => `
    <div class="exec-row" ${onClickAttr ? `data-exec="${escapeHtml(item.execution_id)}"` : ''}>
      <div>
        <strong>${escapeHtml(shortText(item.task || '未命名任务', 56))}</strong>
        <p>${escapeHtml(item.execution_id)} · ${escapeHtml(cnValue(cnMode, item.mode, '对话'))} · ${timeText(item.updated_at || item.started_at)}</p>
      </div>
      ${statusBadge(item.status)}
    </div>
  `).join('');
}

export function taskRows(tasks) {
  if (!tasks || !tasks.length) return empty('本次执行没有拆分子任务');
  return tasks.map((task) => `
    <div class="task-row">
      <span class="task-dot ${statusClass(task.status)}"></span>
      <div>
        <strong>${escapeHtml(task.name || task.id || '子任务')}</strong>
        <p>${escapeHtml(task.agent || '智能体')} · ${escapeHtml(cnValue(cnStatus, task.status, '排队中'))}</p>
      </div>
    </div>
  `).join('');
}

export function logRows(logs) {
  if (!logs || !logs.length) return empty('暂无运行日志');
  return logs.slice(-80).map((line) => `
    <div class="log-line">
      <span>${escapeHtml(line.timestamp || '')}</span>
      <p>${escapeHtml(line.text || '')}</p>
    </div>
  `).join('');
}
