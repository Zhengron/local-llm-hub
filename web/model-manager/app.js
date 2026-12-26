const cards = document.querySelector('#cards');
const template = document.querySelector('#service-card');
const notice = document.querySelector('#notice');
let sessionToken = '';

async function ensureSession() {
  if (sessionToken) return sessionToken;
  const response = await fetch('/api/session', {cache: 'no-store', credentials: 'same-origin'});
  if (!response.ok) throw new Error(`session HTTP ${response.status}`);
  const result = await response.json();
  if (!result.token) throw new Error('管理会话令牌缺失');
  sessionToken = result.token;
  return sessionToken;
}

async function apiFetch(path, payload, retry = true) {
  const token = await ensureSession();
  const response = await fetch(path, {
    method: 'POST',
    cache: 'no-store',
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      'X-Local-Model-Manager-Token': token,
    },
    body: JSON.stringify(payload),
  });
  if (response.status === 403 && retry) {
    sessionToken = '';
    return apiFetch(path, payload, false);
  }
  return response;
}
let state = null;

function showNotice(message, error = false) {
  notice.hidden = !message;
  notice.textContent = message || '';
  notice.className = `notice${error ? ' error' : ''}`;
}

function fmtMiB(value) {
  if (value == null) return '--';
  return `${(value / 1024).toFixed(1)} / ${(state.gpu.total_mib / 1024).toFixed(1)} GiB`;
}

function render(next) {
  state = next;
  const services = (state.services || []).filter(item => item.visible !== false);
  const running = services.filter(item => item.running).length;
  document.querySelector('#running-count').textContent = running;
  document.querySelector('#model-count').textContent = services.length;
  document.querySelector('#gpu-memory').textContent = state.gpu ? fmtMiB(state.gpu.used_mib) : '--';
  document.querySelector('#gpu-name').textContent = state.gpu ? `${state.gpu.name} / ${state.gpu.utilization_percent}%` : 'nvidia-smi 不可用';
  document.querySelector('#last-sync').textContent = `同步 ${new Date().toLocaleTimeString()}`;
  cards.replaceChildren();
  if (!services.length) { cards.innerHTML = '<div class="empty">SERVICE_CATALOG.json 没有可显示的模型</div>'; return; }
  services.forEach(item => {
    const node = template.content.cloneNode(true);
    const card = node.querySelector('.service-card');
    card.classList.toggle('running', item.running);
    node.querySelector('.status-label').textContent = item.running ? 'RUNNING' : item.access === 'cli' ? 'CLI ONLY' : 'READY';
    node.querySelector('h2').textContent = item.display_name;
    node.querySelector('.access-badge').textContent = item.access;
    node.querySelector('.model-id').textContent = item.model_ids.join('  ·  ');
    node.querySelector('.service-notes').textContent = item.notes || '';
    const tags = node.querySelector('.tags');
    item.capabilities.forEach(tag => { const span = document.createElement('span'); span.className = 'tag'; span.textContent = tag; tags.appendChild(span); });
    node.querySelector('.protocol').textContent = item.protocol;
    node.querySelector('.gpu-mode').textContent = item.gpu_mode;
    node.querySelector('.endpoint-api').textContent = item.endpoint || '无 HTTP API';
    node.querySelector('.endpoint-webui').textContent = item.webui_url || item.webui_note || '无独立 WebUI';
    if (item.webui_url) {
      const link = document.createElement('a');
      link.href = item.webui_url;
      link.textContent = item.webui_url;
      link.target = '_blank';
      link.rel = 'noopener';
      node.querySelector('.endpoint-webui').replaceChildren(link);
    }
    const start = node.querySelector('.start');
    const stop = node.querySelector('.stop');
    const switchButton = node.querySelector('.switch');
    const runButton = node.querySelector('.run');
    const cancelButton = node.querySelector('.cancel-task');
    const form = node.querySelector('.task-form');
    const cli = item.access === 'cli';
    start.disabled = cli || item.running;
    stop.disabled = cli || !item.running;
    switchButton.disabled = cli || item.running;
    start.style.display = cli ? 'none' : '';
    stop.style.display = cli ? 'none' : '';
    switchButton.style.display = cli ? 'none' : '';
    runButton.style.display = cli ? '' : 'none';
    cancelButton.style.display = cli && item.task && item.task.status === 'running' ? '' : 'none';
    runButton.disabled = !cli || Boolean(item.task && item.task.status === 'running');
    node.querySelector('.task-status').textContent = item.task ? `任务 ${item.task.id} · ${item.task.status.toUpperCase()}${item.task.output ? ` · ${item.task.output}` : ''}` : '';
    node.querySelector('.cli-hint').textContent = cli ? `命令入口: ${item.command}` : '';
    start.addEventListener('click', () => act('start', item.id));
    stop.addEventListener('click', () => act('stop', item.id));
    switchButton.addEventListener('click', () => act('switch', item.id));
    runButton.addEventListener('click', () => { form.hidden = false; runButton.disabled = true; });
    node.querySelector('.close-form').addEventListener('click', () => { form.hidden = true; runButton.disabled = false; });
    cancelButton.addEventListener('click', () => cancelTask(item.task.id));
    form.addEventListener('submit', event => submitTask(event, item.id, card));
    node.querySelector('.frame-fields').hidden = item.id !== 'minimax-h3';
    if (item.id === 'minimax-h3') {
      node.querySelector('.task-width').value = 640;
      node.querySelector('.task-height').value = 384;
      Object.assign(node.querySelector('.task-frames'), { value: 124, min: 5, max: 362, step: 17 });
      Object.assign(node.querySelector('.task-steps'), { value: 8, max: 30 });
    }
    if (item.task) {
      const logLink = node.querySelector('.task-log');
      logLink.hidden = false;
      logLink.href = `/api/tasks/${encodeURIComponent(item.task.id)}/log`;
      const outputLink = node.querySelector('.task-download');
      outputLink.hidden = item.task.status !== 'succeeded' || !item.task.output;
      outputLink.href = `/api/tasks/${encodeURIComponent(item.task.id)}/output`;
    }
    if (item.id === 'minimax-h3-raven') {
      node.querySelector('.prompt-field').hidden = true;
      node.querySelectorAll('.task-grid label').forEach(label => { label.hidden = true; });
      node.querySelector('.run-confirm').textContent = '运行兼容性探针';
    }
    if (!['minimax-h3-aftermidnight', 'minimax-h3-pinkfluffy'].includes(item.id)) node.querySelector('.lora-field').hidden = true;
    cards.appendChild(node);
  });
}

async function refresh() {
  try {
    const response = await fetch('/api/state', { cache: 'no-store' });
    if (!response.ok) throw new Error(`state HTTP ${response.status}`);
    const next = await response.json();
    if (!document.querySelector('.task-form:not([hidden])')) render(next);
  } catch (error) { showNotice(`状态读取失败: ${error.message}`, true); }
}

async function act(action, service) {
  const target = action === 'stop-all' ? '全部服务' : service;
  const verb = action === 'switch' ? '正在切换' : action === 'start' ? '正在启动' : '正在停止';
  showNotice(`${verb} ${target} ...`);
  document.querySelectorAll('button').forEach(button => { button.disabled = true; });
  try {
    const payload = action === 'stop-all' ? {} : {service};
    const response = await apiFetch(`/api/${action}`, payload);
    const result = await response.json();
    if (action === 'stop-all' && Array.isArray(result.failures) && result.failures.length) {
      const failed = result.failures.map(item => item.service).join('、');
      showNotice(`全部停止部分完成：已停止 ${(result.stopped || []).length} 个，失败 ${result.failures.length} 个（${failed}）`, true);
      await refresh();
      return;
    }
    if (!response.ok || !result.ok) throw new Error(result.error || `HTTP ${response.status}`);
    showNotice(action === 'stop-all' ? `全部停止完成：${(result.stopped || []).length} 个服务` : `${service} ${action} 完成`);
    await refresh();
  } catch (error) { showNotice(`${target} 操作失败: ${error.message}`, true); await refresh(); }
  finally {
    document.querySelector('#refresh').disabled = false;
    document.querySelector('#stop-all').disabled = false;
  }
}

async function submitTask(event, service, node) {
  event.preventDefault();
  const value = selector => node.querySelector(selector).value;
  const params = { prompt: value('.task-prompt'), output: value('.task-output'), width: Number(value('.task-width')), height: Number(value('.task-height')), video_frames: Number(value('.task-frames')), steps: Number(value('.task-steps')), seed: Number(value('.task-seed')), lora_strength: Number(value('.task-lora')) };
  if (service === 'minimax-h3') {
    if (value('.task-first-frame')) params.first_frame = value('.task-first-frame');
    if (value('.task-last-frame')) params.last_frame = value('.task-last-frame');
  }
  if (!params.output) delete params.output;
  if (!params.prompt) delete params.prompt;
  showNotice(`正在提交 ${service} 任务 ...`);
  node.querySelector('.run-confirm').disabled = true;
  try {
    const response = await apiFetch('/api/run', {service, params, switch: true});
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error || `HTTP ${response.status}`);
    showNotice(`任务 ${result.task.id} 已启动`);
    node.querySelector('.task-form').hidden = true;
    await refresh();
  } catch (error) { showNotice(`${service} 任务失败: ${error.message}`, true); node.querySelector('.run-confirm').disabled = false; }
}

async function cancelTask(taskId) {
  showNotice(`正在取消任务 ${taskId} ...`);
  try {
    const response = await apiFetch(`/api/tasks/${taskId}/cancel`, {});
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error || `HTTP ${response.status}`);
    showNotice(`任务 ${taskId} 已取消`);
    await refresh();
  } catch (error) { showNotice(`取消失败: ${error.message}`, true); }
}

document.querySelector('#refresh').addEventListener('click', refresh);
document.querySelector('#stop-all').addEventListener('click', () => act('stop-all'));
ensureSession().then(refresh).catch(error => showNotice(`管理会话初始化失败: ${error.message}`, true));
setInterval(refresh, 4000);
