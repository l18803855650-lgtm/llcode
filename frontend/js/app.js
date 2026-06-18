import { api, ApiError } from './api.js';
import {
  agentRows,
  cnBackend,
  cnMode,
  cnReasoning,
  cnStatus,
  cnValue,
  empty,
  escapeHtml,
  executionRows,
  logRows,
  metric,
  normalizeAgents,
  projectLabel,
  renderMarkdownLite,
  shortText,
  skeleton,
  statusBadge,
  taskRows,
  timeText,
} from './components.js';

const state = {
  view: 'overview',
  connected: false,
  security: null,
  status: null,
  memory: null,
  providers: [],
  settings: null,
  executions: [],
  selectedExecution: null,
  conversations: [],
  activeConversationId: '',
  messages: [],
  feishu: null,
  approval: null,
  stream: null,
  streamReply: '',
  streamReasoning: '',
  clientId: `llcode-${Date.now()}-${Math.random().toString(16).slice(2)}`,
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const titles = {
  overview: ['总览', '查看后端连接、本机智能体、当前模型接入与最近执行。'],
  tasks: ['任务', '发送新任务，观察执行状态、子任务和日志。'],
  models: ['模型', '管理模型接入与主智能体编排参数。'],
  memory: ['记忆', '查看工作记忆、事件、语义事实和流程记忆。'],
  feishu: ['飞书', '配置飞书长连接、二维码和桥接状态。'],
};

function setNotice(message = '', tone = 'info') {
  const box = $('#notice');
  if (!message) {
    box.className = 'notice hidden';
    box.textContent = '';
    return;
  }
  box.className = `notice ${tone}`;
  box.textContent = message;
}

function setConnection(ok, label) {
  state.connected = ok;
  const side = $('#sideConnection');
  side.innerHTML = `<span class="dot ${ok ? 'good' : 'bad'}"></span><span>${escapeHtml(label)}</span>`;
}

function setView(view) {
  state.view = view;
  $$('.nav-item').forEach((btn) => btn.classList.toggle('active', btn.dataset.view === view));
  const [title, subtitle] = titles[view] || titles.overview;
  $('#pageTitle').textContent = title;
  $('#pageSubtitle').textContent = subtitle;
  render();
}

async function goToView(view) {
  setView(view);
  await refreshForView();
}

async function safeLoad(name, fn, silent = false) {
  try {
    return await fn();
  } catch (error) {
    if (!silent) showError(`${name}失败`, error);
    return null;
  }
}

function showError(prefix, error) {
  const message = error instanceof ApiError ? error.message : (error?.message || String(error));
  setNotice(`${prefix}：${message}`, 'error');
}

async function connect() {
  setNotice('');
  try {
    state.security = await api.security();
    await loadCore();
    setConnection(true, '后端已连接');
    return true;
  } catch (error) {
    setConnection(false, '后端未连接');
    showError('连接后端', error);
    return false;
  }
}

async function loadCore() {
  const [status, executions, approval] = await Promise.all([
    api.request('/api/status'),
    api.request('/api/executions?limit=30'),
    api.request('/api/approval/pending').catch(() => ({ active: false })),
  ]);
  state.status = status;
  state.executions = executions.executions || [];
  state.approval = approval?.active ? approval : null;
  if (state.selectedExecution?.execution_id) {
    const updated = state.executions.find((item) => item.execution_id === state.selectedExecution.execution_id);
    if (updated) state.selectedExecution = updated;
  }
  renderApproval();
}

async function loadMemory() {
  state.memory = await api.request('/api/memory');
}

async function loadModels() {
  const [providers, settings] = await Promise.all([
    api.request('/api/providers'),
    api.request('/api/settings'),
  ]);
  state.providers = providers.providers || [];
  state.settings = settings || {};
}

async function loadFeishu() {
  state.feishu = await api.request('/api/feishu/status');
}

async function loadConversations() {
  const data = await api.request('/api/v1/conversations');
  state.conversations = data.conversations || [];
  if (!state.activeConversationId && state.conversations[0]) {
    state.activeConversationId = state.conversations[0].conversation_id;
  }
  if (state.activeConversationId) {
    const messages = await api.request(`/api/v1/conversations/${state.activeConversationId}/messages`);
    state.messages = messages.messages || [];
  }
}

async function refreshForView() {
  await safeLoad('刷新核心状态', loadCore, true);
  if (state.view === 'memory') await safeLoad('读取记忆', loadMemory);
  if (state.view === 'models') await safeLoad('读取模型', loadModels);
  if (state.view === 'feishu') await safeLoad('读取飞书状态', loadFeishu);
  if (state.view === 'tasks') await safeLoad('读取会话', loadConversations, true);
  render();
}

function render() {
  const app = $('#app');
  if (!state.connected && !state.status) {
    app.innerHTML = renderDisconnected();
    bindCommon();
    return;
  }
  if (state.view === 'overview') app.innerHTML = renderOverview();
  if (state.view === 'tasks') app.innerHTML = renderTasks();
  if (state.view === 'models') app.innerHTML = renderModels();
  if (state.view === 'memory') app.innerHTML = renderMemory();
  if (state.view === 'feishu') app.innerHTML = renderFeishu();
  bindCommon();
}

function renderDisconnected() {
  return `
    <div class="empty-screen">
      <div class="empty-mark">LL</div>
      <h2>连接 LLCode 后端</h2>
      <p>请先启动后端：<code>llcode ui</code>，然后连接默认地址 <code>http://127.0.0.1:8765</code>。</p>
      <button class="primary" id="emptyConnect">连接设置</button>
    </div>
  `;
}

function renderOverview() {
  const status = state.status || {};
  const provider = status.active_provider || {};
  const project = status.active_project || {};
  const agents = normalizeAgents(status.detected_agents);
  const readyAgents = agents.filter((agent) => agent.found).length;
  const running = state.executions.find((item) => item.status === 'running');

  return `
    <div class="overview-grid">
      <section class="panel hero-panel">
        <div>
          <p class="eyebrow">本地后端工作台</p>
          <h2>${running ? '任务正在执行' : '后端已连接'}</h2>
          <p>${escapeHtml(running ? shortText(running.task, 80) : '可以发送任务、查看执行、管理模型与记忆。')}</p>
        </div>
        <div class="hero-actions">
          <button class="primary" data-view-link="tasks">发送任务</button>
          <button class="ghost" data-view-link="models">检查模型</button>
        </div>
      </section>

      <section class="metric-grid">
        ${metric('本机智能体', `${readyAgents}/${agents.length || 0}`, readyAgents ? 'good' : '')}
        ${metric('当前模型接入', provider.name || '未配置', provider.is_real_key ? 'good' : '')}
        ${metric('执行状态', cnValue(cnStatus, status.execution_status, '空闲'), status.execution_status === 'running' ? 'active' : '')}
        ${metric('当前项目', projectLabel(project.name), '')}
      </section>

      <section class="panel">
        <div class="section-head">
          <h3>本机智能体</h3>
          <button class="ghost small" id="refreshAgents">刷新</button>
        </div>
        <div class="list">${agentRows(agents)}</div>
      </section>

      <section class="panel">
        <div class="section-head">
          <h3>执行历史</h3>
          <button class="ghost small" data-view-link="tasks">查看全部</button>
        </div>
        <div class="list compact">${executionRows(state.executions.slice(0, 6))}</div>
      </section>

      <section class="panel wide">
        <div class="section-head">
          <h3>后端摘要</h3>
          ${state.approval ? '<span class="badge warn">审批等待中</span>' : '<span class="badge good">审批队列空</span>'}
        </div>
        <div class="summary-grid">
          <div><span>后端</span><strong>${escapeHtml(cnValue(cnBackend, status.backend, '自动'))}</strong></div>
          <div><span>模型</span><strong>${escapeHtml(provider.model || '-')}</strong></div>
          <div><span>审批</span><strong>${escapeHtml(status.settings?.approval_mode || '-')}</strong></div>
          <div><span>规划</span><strong>${escapeHtml(status.settings?.planning_mode || '-')}</strong></div>
        </div>
      </section>
    </div>
  `;
}

function renderTasks() {
  const active = state.selectedExecution || state.executions[0] || null;
  const running = state.executions.find((item) => item.status === 'running');
  const logs = active?.logs || [];
  return `
    <div class="task-layout">
      <section class="panel task-compose">
        <div class="section-head">
          <h3>发送任务</h3>
          ${running ? statusBadge('running') : '<span class="badge good">空闲</span>'}
        </div>
        <textarea id="taskInput" rows="6" placeholder="例如：检查后端执行模块，给出可优化项，并生成计划。"></textarea>
        <div class="task-options">
          <label><input type="checkbox" id="planMode"> 规划模式</label>
          <select id="reasoningEffort">
            <option value="">默认推理</option>
            <option value="low">低</option>
            <option value="medium">中</option>
            <option value="high">高</option>
          </select>
        </div>
        <div class="button-row">
          <button class="primary" id="sendTask">发送任务</button>
          ${running ? `<button class="danger" data-cancel="${escapeHtml(running.execution_id)}">打断执行</button>` : ''}
        </div>
      </section>

      <section class="panel live-panel">
        <div class="section-head">
          <h3>执行详情</h3>
          ${active ? statusBadge(active.status) : '<span class="badge muted">未选择</span>'}
        </div>
        ${active ? `
          <div class="detail-head">
            <strong>${escapeHtml(shortText(active.task, 88))}</strong>
            <p>${escapeHtml(active.execution_id)} · ${escapeHtml(cnValue(cnMode, active.mode, '对话'))} · ${timeText(active.updated_at || active.started_at)}</p>
          </div>
          <div class="phase">${escapeHtml(active.phase || '无阶段信息')}</div>
          ${state.streamReasoning ? `<details open><summary>推理过程</summary><div class="markdown">${renderMarkdownLite(state.streamReasoning)}</div></details>` : ''}
          ${state.streamReply ? `<div class="reply markdown">${renderMarkdownLite(state.streamReply)}</div>` : ''}
          ${active.reply ? `<div class="reply markdown">${renderMarkdownLite(active.reply)}</div>` : ''}
          ${active.error ? `<div class="error-box">${escapeHtml(active.error)}</div>` : ''}
          <h4>子任务</h4>
          <div class="task-list">${taskRows(active.tasks)}</div>
          <h4>运行日志</h4>
          <div class="logs">${logRows(logs)}</div>
        ` : empty('请选择一条执行记录，或发送新任务')}
      </section>

      <section class="panel history-panel">
        <div class="section-head">
          <h3>执行历史</h3>
          <button class="ghost small" id="refreshExecutions">刷新</button>
        </div>
        <div class="exec-list">${executionRows(state.executions)}</div>
      </section>
    </div>
  `;
}

function renderModels() {
  if (!state.providers.length && !state.settings) return skeleton('正在读取模型配置');
  const active = state.status?.active_provider?.name || '';
  const providerCards = state.providers.length ? state.providers.map((provider) => `
    <div class="provider-card">
      <div>
        <strong>${escapeHtml(provider.name)}</strong>
        <p>${escapeHtml(provider.model || '-')}</p>
        <span>${escapeHtml(provider.base_url || '-')}</span>
      </div>
      <div class="provider-actions">
        ${provider.active || provider.name === active ? '<span class="badge good">当前模型接入</span>' : `<button class="ghost small" data-activate="${escapeHtml(provider.name)}">设为主模型</button>`}
        <button class="ghost small" data-test-provider="${escapeHtml(provider.name)}">测试</button>
      </div>
    </div>
  `).join('') : empty('还没有配置模型接入');

  return `
    <div class="model-layout">
      <section class="panel">
        <div class="section-head"><h3>当前模型</h3></div>
        <div class="summary-grid two">
          <div><span>模型接入</span><strong>${escapeHtml(state.status?.active_provider?.name || '未配置')}</strong></div>
          <div><span>模型</span><strong>${escapeHtml(state.status?.active_provider?.model || '-')}</strong></div>
          <div><span>主后端</span><strong>${escapeHtml(cnValue(cnBackend, state.settings?.main_backend, '-'))}</strong></div>
          <div><span>推理强度</span><strong>${escapeHtml(cnValue(cnReasoning, state.settings?.reasoning_effort, '默认'))}</strong></div>
        </div>
      </section>
      <section class="panel">
        <div class="section-head"><h3>模型接入列表</h3></div>
        <div class="provider-list">${providerCards}</div>
      </section>
      <section class="panel">
        <div class="section-head"><h3>新增或更新模型接入</h3></div>
        <form class="form" id="providerForm">
          <label><span>名称</span><input name="name" placeholder="deepseek"></label>
          <label><span>模型</span><input name="model" placeholder="deepseek-chat"></label>
          <label><span>接口地址</span><input name="base_url" placeholder="https://api.deepseek.com/v1"></label>
          <label><span>访问密钥</span><input name="api_key" type="password" placeholder="sk-..."></label>
          <label><span>上下文窗口</span><input name="max_tokens" type="number" value="128000"></label>
          <label class="checkline"><input name="activate" type="checkbox" checked> 保存后设为主模型接入</label>
          <button class="primary" type="submit">保存模型接入</button>
        </form>
      </section>
    </div>
  `;
}

function renderMemory() {
  if (!state.memory) return skeleton('正在读取记忆');
  const core = state.memory.core || {};
  const events = state.memory.events || [];
  const facts = state.memory.facts || [];
  const procedures = state.memory.procedures || [];
  return `
    <div class="memory-layout">
      <section class="panel wide">
        <div class="section-head"><h3>工作记忆</h3></div>
        <div class="summary-grid">
          <div><span>当前项目</span><strong>${escapeHtml(projectLabel(core.current_project))}</strong></div>
          <div><span>项目说明</span><strong>${escapeHtml(shortText(core.project_brief || '暂无', 60))}</strong></div>
          <div><span>用户画像</span><strong>${escapeHtml(shortText(core.user_profile || '暂无', 60))}</strong></div>
          <div><span>固定事实</span><strong>${escapeHtml((core.pinned_facts || []).length)}</strong></div>
        </div>
      </section>
      <section class="panel">
        <div class="section-head"><h3>最近事件</h3><span class="badge muted">${events.length} 条</span></div>
        <div class="list">${events.length ? events.slice().reverse().slice(0, 20).map((event) => `
          <div class="list-row vertical">
            <strong>${escapeHtml(shortText(event.action || event.user_message || '事件', 54))}</strong>
            <p>${escapeHtml(shortText(event.result || '', 92))}</p>
          </div>
        `).join('') : empty('暂无事件记忆')}</div>
      </section>
      <section class="panel">
        <div class="section-head"><h3>语义事实</h3><span class="badge muted">${facts.length} 条</span></div>
        <div class="list">${facts.length ? facts.slice(-24).map((fact) => `
          <div class="list-row vertical">
            <strong>${escapeHtml(fact.subject)} · ${escapeHtml(fact.relation)}</strong>
            <p>${escapeHtml(fact.obj)}</p>
          </div>
        `).join('') : empty('暂无语义事实')}</div>
      </section>
      <section class="panel wide">
        <div class="section-head"><h3>流程记忆</h3><span class="badge muted">${procedures.length} 个</span></div>
        <div class="procedure-grid">${procedures.length ? procedures.map((item) => `
          <div class="procedure">
            <strong>${escapeHtml(item.name)}</strong>
            <p>${escapeHtml(item.description || '暂无说明')}</p>
            <span>${escapeHtml((item.steps || []).length)} 个步骤 · 使用 ${escapeHtml(item.usage || 0)} 次</span>
          </div>
        `).join('') : empty('暂无流程记忆')}</div>
      </section>
    </div>
  `;
}

function renderFeishu() {
  if (!state.feishu) return skeleton('正在读取飞书状态');
  const fs = state.feishu;
  return `
    <div class="feishu-layout">
      <section class="panel">
        <div class="section-head">
          <h3>飞书桥接</h3>
          ${fs.connected ? '<span class="badge good">已连接</span>' : '<span class="badge muted">未连接</span>'}
        </div>
        <div class="summary-grid two">
          <div><span>配置</span><strong>${fs.configured ? '已配置' : '未配置'}</strong></div>
          <div><span>运行</span><strong>${fs.running ? '运行中' : '未运行'}</strong></div>
          <div><span>回复后端</span><strong>${escapeHtml(fs.reply_backend || '-')}</strong></div>
          <div><span>自动回复</span><strong>${fs.auto_reply ? '开启' : '关闭'}</strong></div>
        </div>
        ${fs.last_error ? `<div class="error-box">${escapeHtml(fs.last_error)}</div>` : ''}
        <div class="button-row">
          <button class="primary" id="startFeishu">启动连接</button>
          <button class="ghost" id="stopFeishu">停止连接</button>
          <button class="ghost" id="makeQr">生成二维码</button>
        </div>
      </section>
      <section class="panel">
        <div class="section-head"><h3>凭证</h3></div>
        <form class="form" id="feishuForm">
          <label><span>应用编号</span><input name="app_id" value="${escapeHtml(fs.app_id || '')}" placeholder="cli_xxx"></label>
          <label><span>应用密钥</span><input name="app_secret" type="password" placeholder="留空则不修改"></label>
          <label><span>加密密钥</span><input name="encrypt_key" type="password" placeholder="可选"></label>
          <button class="primary" type="submit">保存凭证</button>
        </form>
      </section>
      <section class="panel">
        <div class="section-head"><h3>二维码</h3></div>
        ${fs.qr ? `<img class="qr" src="${escapeHtml(fs.qr)}" alt="飞书二维码">` : empty('生成后会显示在这里')}
      </section>
    </div>
  `;
}

function renderApproval() {
  const modal = $('#approvalModal');
  if (!state.approval) {
    modal.classList.add('hidden');
    return;
  }
  $('#approvalBody').innerHTML = `
    <div class="approval-detail">
      <p><span>智能体</span><strong>${escapeHtml(state.approval.agent || '-')}</strong></p>
      <p><span>任务</span><strong>${escapeHtml(state.approval.task || state.approval.task_desc || '-')}</strong></p>
      <p><span>原因</span><strong>${escapeHtml(state.approval.reason || '-')}</strong></p>
    </div>
  `;
  modal.classList.remove('hidden');
}

function bindCommon() {
  $$('[data-view-link]').forEach((item) => {
    item.onclick = () => goToView(item.dataset.viewLink);
  });
  const emptyConnect = $('#emptyConnect');
  if (emptyConnect) emptyConnect.onclick = openConnectModal;

  $$('.exec-row[data-exec]').forEach((row) => {
    row.onclick = async () => {
      await selectExecution(row.dataset.exec);
      if (state.view !== 'tasks') setView('tasks');
      render();
    };
  });
  $$('[data-cancel]').forEach((button) => {
    button.onclick = () => cancelExecution(button.dataset.cancel);
  });

  const send = $('#sendTask');
  if (send) send.onclick = sendTask;

  const refreshExecutions = $('#refreshExecutions');
  if (refreshExecutions) refreshExecutions.onclick = async () => {
    await safeLoad('刷新执行历史', loadCore);
    render();
  };

  const providerForm = $('#providerForm');
  if (providerForm) providerForm.onsubmit = saveProvider;

  $$('[data-activate]').forEach((button) => {
    button.onclick = () => activateProvider(button.dataset.activate);
  });
  $$('[data-test-provider]').forEach((button) => {
    button.onclick = () => testProvider(button.dataset.testProvider);
  });

  const feishuForm = $('#feishuForm');
  if (feishuForm) feishuForm.onsubmit = saveFeishu;
  const startFeishu = $('#startFeishu');
  if (startFeishu) startFeishu.onclick = () => feishuAction('/api/feishu/start');
  const stopFeishu = $('#stopFeishu');
  if (stopFeishu) stopFeishu.onclick = () => feishuAction('/api/feishu/stop');
  const makeQr = $('#makeQr');
  if (makeQr) makeQr.onclick = () => feishuAction('/api/feishu/qr');
}

async function selectExecution(id) {
  const exec = await safeLoad('读取执行详情', () => api.request(`/api/executions/${id}`), true);
  if (exec) state.selectedExecution = exec;
}

async function sendTask() {
  const input = $('#taskInput');
  const message = input.value.trim();
  if (!message) {
    setNotice('请输入任务内容。', 'warn');
    return;
  }
  setNotice('');
  state.streamReply = '';
  state.streamReasoning = '';
  try {
    const result = await api.request('/api/chat', {
      method: 'POST',
      body: JSON.stringify({
        message,
        plan_mode: $('#planMode').checked,
        reasoning_effort: $('#reasoningEffort').value,
        client_id: state.clientId,
      }),
    });
    input.value = '';
    await loadCore();
    await selectExecution(result.execution_id);
    openStream(result.execution_id);
    render();
  } catch (error) {
    showError('发送任务', error);
  }
}

function openStream(executionId) {
  if (state.stream) state.stream.close();
  const source = new EventSource(api.streamUrl(state.clientId));
  state.stream = source;

  source.addEventListener('reasoning', (event) => {
    const data = JSON.parse(event.data || '{}');
    state.streamReasoning += data.text || '';
    render();
  });
  source.addEventListener('token', (event) => {
    const data = JSON.parse(event.data || '{}');
    state.streamReply += data.text || '';
    render();
  });
  source.addEventListener('phase', async () => {
    await selectExecution(executionId);
    render();
  });
  source.addEventListener('done', async () => {
    source.close();
    state.stream = null;
    state.streamReply = '';
    state.streamReasoning = '';
    await loadCore();
    await selectExecution(executionId);
    render();
  });
  source.addEventListener('error', async () => {
    source.close();
    state.stream = null;
    await pollExecution(executionId);
  });
}

async function pollExecution(executionId) {
  const timer = setInterval(async () => {
    const exec = await safeLoad('轮询执行', () => api.request(`/api/executions/${executionId}`), true);
    if (!exec) return;
    state.selectedExecution = exec;
    const index = state.executions.findIndex((item) => item.execution_id === executionId);
    if (index >= 0) state.executions[index] = exec;
    render();
    if (!['running', 'queued'].includes(exec.status)) clearInterval(timer);
  }, 1500);
}

async function cancelExecution(executionId) {
  await safeLoad('打断执行', () => api.request(`/api/executions/${executionId}/cancel`, { method: 'POST' }));
  await loadCore();
  await selectExecution(executionId);
  render();
}

async function saveProvider(event) {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.currentTarget).entries());
  data.max_tokens = Number(data.max_tokens || 128000);
  data.activate = !!event.currentTarget.elements.activate.checked;
  try {
    await api.request('/api/providers', { method: 'POST', body: JSON.stringify(data) });
    await loadModels();
    await loadCore();
    setNotice('模型接入已保存。', 'success');
    render();
  } catch (error) {
    showError('保存模型接入', error);
  }
}

async function activateProvider(name) {
  await safeLoad('激活模型接入', () => api.request('/api/providers/activate', {
    method: 'POST',
    body: JSON.stringify({ name }),
  }));
  await loadModels();
  await loadCore();
  render();
}

async function testProvider(name) {
  const provider = state.providers.find((item) => item.name === name);
  if (!provider) return;
  const result = await safeLoad('测试模型接入', () => api.request('/api/providers/test', {
    method: 'POST',
    body: JSON.stringify(provider),
  }));
  if (result) setNotice(`测试结果：${result.tested ? '成功' : '失败'}。${result.message || ''}`, result.tested ? 'success' : 'warn');
}

async function saveFeishu(event) {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.currentTarget).entries());
  Object.keys(data).forEach((key) => {
    if (!data[key]) delete data[key];
  });
  await safeLoad('保存飞书凭证', () => api.request('/api/feishu/credentials', {
    method: 'POST',
    body: JSON.stringify(data),
  }));
  await loadFeishu();
  render();
}

async function feishuAction(path) {
  await safeLoad('飞书操作', () => api.request(path, { method: 'POST', body: JSON.stringify({}) }));
  await loadFeishu();
  render();
}

function bindShell() {
  $$('.nav-item').forEach((button) => {
    button.onclick = () => goToView(button.dataset.view);
  });
  $('#refreshAll').onclick = refreshForView;
  $('#openConnect').onclick = openConnectModal;
  $('#closeConnect').onclick = () => $('#connectModal').classList.add('hidden');
  $('#closeApproval').onclick = () => $('#approvalModal').classList.add('hidden');
  $('#saveConnect').onclick = async () => {
    api.saveConnection($('#apiBase').value.trim(), $('#apiToken').value.trim());
    $('#connectModal').classList.add('hidden');
    await connect();
    render();
  };
  $('#clearConnect').onclick = () => {
    api.clearConnection();
    $('#apiBase').value = api.baseUrl;
    $('#apiToken').value = '';
  };
  $$('[data-approval]').forEach((button) => {
    button.onclick = async () => {
      if (!state.approval) return;
      await safeLoad('提交审批', () => api.request('/api/approval/action', {
        method: 'POST',
        body: JSON.stringify({
          id: state.approval.id,
          action: button.dataset.approval,
          reason: '前端控制台审批',
        }),
      }));
      state.approval = null;
      renderApproval();
    };
  });
}

function openConnectModal() {
  $('#apiBase').value = api.baseUrl;
  $('#apiToken').value = api.token;
  $('#connectModal').classList.remove('hidden');
}

async function boot() {
  bindShell();
  $('#apiBase').value = api.baseUrl;
  $('#apiToken').value = api.token;
  render();
  const ok = await connect();
  if (!ok) {
    openConnectModal();
  }
  render();
  setInterval(async () => {
    if (!state.connected) return;
    await safeLoad('自动刷新', loadCore, true);
    if (state.view === 'overview' || state.view === 'tasks') render();
  }, 4000);
}

document.addEventListener('DOMContentLoaded', boot);
