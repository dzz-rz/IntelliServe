/* ==========================================================
   售后对话页原型 · 应用外壳
   登录 / 多会话 / 消息渲染 / 售后任务状态机（v0.8）
   ========================================================== */
(function () {
  'use strict';

  const { createEngine, REASONS, STATUS_KIND, formatMoney } = window.AfterSalesEngine;
  const { createStore, remainingAutoAdvanceMs } = window.AfterSalesStore;
  const data = window.MOCK_DATA;
  const store = createStore(localStorage, data);

  const AUTO_ADVANCE_MS = 5000;
  const RETURN_STEPS = ['待寄回', '待商家收货', '已退款'];
  const CATEGORIES = ['服饰', '鞋', '箱包', '数码', '家居'];
  const WELCOME_TEXT =
    '你好，我是售后助手 👋\n退货、退款、查订单都可以直接跟我说。比如「退那件蓝色卫衣」「订单 1005 到哪了」。';
  const NOT_FOUND =
    '没有找到你说的商品。可以说商品名或订单号，比如「退蓝色卫衣」「订单 1001」。';
  const UNKNOWN =
    '这个我暂时帮不上忙。退货、退款、查订单都可以找我；其他问题可以在订单页联系人工客服。';
  const QUERY_EMPTY = '你想查哪一笔订单？';

  const $ = (sel) => document.querySelector(sel);
  const loginView = $('#login-view');
  const workspace = $('#workspace');
  const loginForm = $('#login-form');
  const loginUsername = $('#login-username');
  const loginPassword = $('#login-password');
  const loginError = $('#login-error');
  const chatLog = $('#chat-log');
  const composer = $('#composer');
  const input = $('#chat-input');
  const convList = $('#conv-list');
  const orderList = $('#order-list');
  const modalRoot = $('#modal-root');

  let currentConvId = null;
  let engineUser = null;
  let engine = null;
  const timers = new Map();

  /* ---------------- 基础工具 ---------------- */

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function money(n) {
    return formatMoney(n);
  }

  function emoji(name) {
    return (data.ITEM_EMOJI && data.ITEM_EMOJI[name]) || '📦';
  }

  function pad(n) {
    return String(n).padStart(2, '0');
  }

  function fmtTime(ms) {
    const d = new Date(ms);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function fmtConvTime(ms) {
    const d = new Date(ms);
    const now = new Date();
    const sameDay = d.getFullYear() === now.getFullYear() &&
      d.getMonth() === now.getMonth() &&
      d.getDate() === now.getDate();
    return sameDay
      ? `${pad(d.getHours())}:${pad(d.getMinutes())}`
      : `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function navigate(hash) {
    if (location.hash === hash) route();
    else location.hash = hash;
  }

  function getStore() {
    return store;
  }

  function getUser() {
    return store.getCurrentUser();
  }

  function getConv() {
    const user = getUser();
    if (!user || !currentConvId) return null;
    return store.getConversation(user.user_id, currentConvId);
  }

  function getEngine() {
    const user = getUser();
    if (!user) return null;
    if (engineUser !== user.user_id) {
      engineUser = user.user_id;
      engine = createEngine(store.getOrders(user.user_id), data.reference_date);
    }
    return engine;
  }

  function findOrder(orderId) {
    const user = getUser();
    return user ? store.findOrder(user.user_id, orderId) : null;
  }

  function findItem(orderId, itemId) {
    const user = getUser();
    return user ? store.findItem(user.user_id, orderId, itemId) : null;
  }

  function getMessage(msgId) {
    const conv = getConv();
    return conv ? conv.messages.find((m) => m.id === msgId) || null : null;
  }

  function getTask(taskId) {
    const conv = getConv();
    return conv ? conv.tasks[taskId] || null : null;
  }

  function scrollBottom() {
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  function uniqueOrders(list) {
    const seen = new Set();
    return list.filter((o) => (seen.has(o.order_id) ? false : seen.add(o.order_id)));
  }

  function unfinishedTasks(conv) {
    return Object.values(conv.tasks || {}).filter((t) => t.step !== 'done');
  }

  function convHasRunningTask(conv) {
    return unfinishedTasks(conv).length > 0;
  }

  /* ---------------- 视图切换 ---------------- */

  function showLogin() {
    loginView.hidden = false;
    workspace.hidden = true;
    document.title = '登录 · 售后助手';
  }

  function showWorkspace() {
    loginView.hidden = true;
    workspace.hidden = false;
  }

  function currentRoute() {
    const m = location.hash.match(/^#\/c\/(C\d+)$/);
    return m ? { view: 'chat', convId: m[1] } : { view: 'login' };
  }

  function route() {
    const user = getUser();
    const r = currentRoute();

    if (!user) {
      currentConvId = null;
      if (location.hash !== '#/login') {
        location.hash = '#/login';
        return;
      }
      showLogin();
      return;
    }

    if (r.view === 'login') {
      enterLatestConversation(user.user_id);
      return;
    }

    const conv = store.getConversation(user.user_id, r.convId);
    if (!conv) {
      enterLatestConversation(user.user_id);
      return;
    }

    currentConvId = conv.id;
    showWorkspace();
    renderAll();
  }

  function enterLatestConversation(userId) {
    const latest = store.listConversations(userId)[0];
    if (latest) {
      navigate('#/c/' + latest.id);
      return;
    }
    const conv = createConversationWithWelcome(userId);
    navigate('#/c/' + conv.id);
  }

  function createConversationWithWelcome(userId) {
    const conv = store.createConversation(userId);
    store.appendMessage(userId, conv.id, {
      role: 'bot',
      kind: 'text',
      text: WELCOME_TEXT,
    });
    return conv;
  }

  /* ---------------- 登录 / 登出 ---------------- */

  loginForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const result = store.login(loginUsername.value.trim(), loginPassword.value);
    if (!result.ok) {
      loginError.textContent = '用户名或密码不正确';
      loginError.classList.add('show');
      return;
    }
    loginError.classList.remove('show');
    loginError.textContent = '';
    loginPassword.value = '';
    engineUser = null;
    const user = store.getCurrentUser();
    enterLatestConversation(user.user_id);
  });

  document.querySelectorAll('[data-fill-user]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const account = (data.users || []).find((u) => u.username === btn.dataset.fillUser);
      if (!account) return;
      loginUsername.value = account.username;
      loginPassword.value = account.password;
      loginError.classList.remove('show');
      loginPassword.focus();
    });
  });

  $('#logout-btn').addEventListener('click', () => {
    clearTimers();
    store.logout();
    currentConvId = null;
    engineUser = null;
    loginError.classList.remove('show');
    loginUsername.value = '';
    loginPassword.value = '';
    navigate('#/login');
  });

  /* ---------------- 会话列表 ---------------- */

  $('#new-conv-btn').addEventListener('click', () => {
    const user = getUser();
    if (!user) return;
    const conv = createConversationWithWelcome(user.user_id);
    navigate('#/c/' + conv.id);
  });

  function renderConversationList() {
    const user = getUser();
    convList.innerHTML = '';
    if (!user) return;

    const list = store.listConversations(user.user_id);
    if (!list.length) {
      const empty = document.createElement('p');
      empty.className = 'panel-hint';
      empty.style.padding = '6px 8px';
      empty.textContent = '还没有会话，点上方「新建会话」。';
      convList.appendChild(empty);
      return;
    }

    list.forEach((conv) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'conv-item' + (conv.id === currentConvId ? ' is-active' : '');
      const title = document.createElement('span');
      title.className = 'ctitle';
      title.textContent = conv.title || '新会话';
      const meta = document.createElement('span');
      meta.className = 'cmeta';
      const time = document.createElement('span');
      time.textContent = fmtConvTime(conv.updatedAt);
      meta.appendChild(time);
      if (convHasRunningTask(conv)) {
        const badge = document.createElement('span');
        badge.className = 'badge-task';
        badge.textContent = '进行中';
        meta.appendChild(badge);
      }
      btn.appendChild(title);
      btn.appendChild(meta);
      btn.addEventListener('click', () => {
        if (isNarrow()) workspace.classList.remove('conv-open');
        navigate('#/c/' + conv.id);
      });
      convList.appendChild(btn);
    });
  }

  /* ---------------- 渲染入口 ---------------- */

  function renderAll() {
    const user = getUser();
    if (!user) return;
    $('#current-user-name').textContent = user.name;
    $('#chat-user-name').textContent = user.name;
    renderConversationList();
    renderChat();
    renderOrderPanel();
    renderScenarioPanel();
    renderCounters();
    updateToggleLabels();
    scheduleAllTimers(user.user_id);
  }

  function renderChat() {
    const conv = getConv();
    chatLog.innerHTML = '';
    if (!conv) return;
    conv.messages.forEach((msg) => {
      chatLog.appendChild(renderMessage(msg));
    });
    scrollBottom();
    document.title = (conv.title || '新会话') + ' · 售后助手';
  }

  function renderMessage(msg) {
    const node = document.createElement('div');
    node.className = 'msg ' + (msg.role === 'user' ? 'user' : 'bot');
    node.dataset.msgId = msg.id;

    if (msg.kind === 'text') {
      const bubble = document.createElement('div');
      bubble.className = 'bubble';
      bubble.textContent = msg.text || '';
      node.appendChild(bubble);
      return node;
    }

    node.classList.add('card-msg');
    if (msg.kind === 'order') {
      const order = findOrder(msg.orderId);
      node.innerHTML = order ? orderCardHTML(order, msg.title) : '';
      return node;
    }
    if (msg.kind === 'candidate') {
      node.innerHTML = candidateCardHTML(msg);
      return node;
    }
    if (msg.kind === 'confirm') {
      node.innerHTML = confirmCardHTML(msg.taskId);
      return node;
    }
    if (msg.kind === 'progress') {
      node.innerHTML = progressCardHTML(msg.taskId);
      return node;
    }
    if (msg.kind === 'category-ask') {
      node.innerHTML = categoryAskCardHTML(msg);
      return node;
    }
    if (msg.kind === 'task-list') {
      node.innerHTML = taskListCardHTML(msg);
      return node;
    }

    const placeholder = document.createElement('div');
    placeholder.className = 'bubble';
    placeholder.textContent = '（卡片渲染待接入）';
    node.appendChild(placeholder);
    return node;
  }

  function rerenderMessage(msgId) {
    const msg = getMessage(msgId);
    const node = chatLog.querySelector(`[data-msg-id="${msgId}"]`);
    if (!msg || !node) return;
    const next = renderMessage(msg);
    node.replaceWith(next);
  }

  function lockMessage(msgId, tip) {
    const user = getUser();
    const conv = getConv();
    if (!user || !conv) return;
    store.updateMessage(user.user_id, conv.id, msgId, { locked: true, lockedTip: tip });
    rerenderMessage(msgId);
  }

  function pushMessage(partial) {
    const user = getUser();
    const conv = getConv();
    if (!user || !conv) return null;
    const msg = store.appendMessage(user.user_id, conv.id, partial);
    renderConversationList();
    if (conv.id === currentConvId) {
      chatLog.appendChild(renderMessage(msg));
      scrollBottom();
    }
    return msg;
  }

  /* ---------------- 卡片 HTML ---------------- */

  function productRowHTML(item, amount) {
    return `
      <div class="prod-row">
        <span class="thumb">${emoji(item.name)}</span>
        <span class="prod-main">
          <b>${esc(item.name)}</b>
          <small>${esc(item.spec)}</small>
        </span>
        <span class="prod-price">${money(amount == null ? item.paid_amount : amount)}</span>
      </div>`;
  }

  function orderCardHTML(order, title) {
    const items = order.items.map((i) => productRowHTML(i)).join('');
    const logi = order.logistics;
    const logiRows = logi
      ? `<dt>运单号</dt><dd>${esc(logi.carrier)} ${esc(logi.tracking_no)}</dd>
         <dt>最新物流</dt><dd>${esc(logi.latest_node)}</dd>
         <dt>更新时间</dt><dd>${esc(logi.updated_at)}</dd>`
      : `<dt>物流</dt><dd>${order.status === '未发货' ? '商家尚未发货' : '暂无物流信息'}</dd>`;
    return `
      <div class="card">
        <div class="card-title">
          <span>${esc(title || '订单 ' + order.order_id)}</span>
          <span class="badge ${STATUS_KIND[order.status] || 'muted'}">${esc(order.status)}</span>
        </div>
        <div class="order-items">${items}</div>
        <dl class="kv">
          <dt>订单实付</dt><dd class="num">${money(order.total_paid)}</dd>
          ${logiRows}
          <dt>下单时间</dt><dd>${esc(order.created_at)}</dd>
        </dl>
      </div>`;
  }

  function candidateCardHTML(msg) {
    const rows = (msg.rows || []).map((row) => {
      const order = findOrder(row.orderId);
      if (!order) return '';
      const item = row.itemId ? findItem(row.orderId, row.itemId) : null;
      const label = item ? item.name : order.items.map((i) => i.name).join(' / ');
      const sub = item
        ? `订单 ${order.order_id} · ${order.status} · ${item.spec}`
        : `订单 ${order.order_id} · ${order.status} · 实付 ${money(order.total_paid)}`;
      const amount = item ? item.paid_amount : order.total_paid;
      return `
        <button class="cand-row" type="button" data-action="pick"
          data-mode="${esc(msg.mode || 'query')}" data-order="${order.order_id}"
          data-item="${item ? item.item_id : ''}" ${msg.locked ? 'disabled' : ''}>
          <span class="thumb">${emoji(item ? item.name : order.items[0].name)}</span>
          <span class="prod-main"><b>${esc(label)}</b><small>${esc(sub)}</small></span>
          <span class="prod-price">${money(amount)}</span>
          <span class="cand-arrow">›</span>
        </button>`;
    }).join('');

    const locked = msg.locked
      ? `<div class="card-actions"><div class="locked-tip">${esc(msg.lockedTip || '✓ 已选择')}</div></div>`
      : '';

    return `
      <div class="card ${msg.locked ? 'locked' : ''}" data-card="candidate">
        <div class="card-title">
          <span>${esc(msg.title || '请选择')}</span>
          <span class="card-sub">${(msg.rows || []).length} 个结果</span>
        </div>
        <div class="cand-list">${rows}</div>
        ${locked}
      </div>`;
  }

  function categoryAskCardHTML(msg) {
    const answered = msg.answeredCategory;
    const chips = (msg.categories || CATEGORIES).map((c) => `
      <button class="btn-line" type="button" data-action="pick-category"
        data-category="${esc(c)}" ${answered ? 'disabled' : ''}>${esc(c)}</button>`).join('');
    return `
      <div class="card ${answered ? 'locked' : ''}" data-card="category">
        <div class="card-title">
          <span>您想退什么类型的商品？</span>
          <span class="card-sub">${answered ? esc(answered) : '选择或直接说'}</span>
        </div>
        <div class="reasons">${chips}</div>
      </div>`;
  }

  function stepLabel(task) {
    return task.step === 'confirm' ? '待确认'
      : task.step === 'pending_pickup' ? '待寄回'
        : task.step === 'merchant' ? '待商家收货' : '已完成';
  }

  function taskListCardHTML(msg) {
    const conv = getConv();
    const rows = (msg.taskIds || []).map((id) => {
      const task = getTask(id);
      if (!task || task.step === 'done') return '';
      const item = findItem(task.orderId, task.itemId);
      if (!item) return '';
      return `
        <div class="task-row">
          <span class="thumb">${emoji(item.name)}</span>
          <span class="prod-main">
            <b>${esc(item.name)}</b>
            <small>${task.route === 'return' ? '退货' : '退款'} · ${stepLabel(task)}</small>
          </span>
          <button class="btn-line" type="button" data-action="resume-task" data-task="${task.id}">
            ${conv && conv.activeTaskId === task.id ? '继续' : '恢复'}
          </button>
        </div>`;
    }).join('');
    return `
      <div class="card" data-card="task-list">
        <div class="card-title"><span>有 ${(msg.taskIds || []).length} 个未完成任务</span><span class="card-sub">选择要继续的</span></div>
        ${rows}
      </div>`;
  }

  function confirmCardHTML(taskId) {
    const task = getTask(taskId);
    if (!task) return '';
    const order = findOrder(task.orderId);
    const item = findItem(task.orderId, task.itemId);
    if (!order || !item) return '';

    if (task.step !== 'confirm') {
      const isReturn = task.route === 'return';
      const tip = isReturn
        ? `✓ 已确认 · 退货原因：${esc(task.reason || '—')}`
        : '✓ 已确认退款';
      return `
        <div class="card locked" data-card="confirm" data-task="${task.id}">
          <div class="card-title">
            <span>${isReturn ? '确认退货' : '确认退款'}</span>
            <span class="pill ok">已确认</span>
          </div>
          ${productRowHTML(item, isReturn ? item.paid_amount : order.total_paid)}
          <div class="card-actions"><div class="locked-tip">${tip}</div></div>
        </div>`;
    }

    if (task.route === 'return') {
      const days = getEngine().daysSinceSigned(order);
      const reasons = REASONS.map((r) => `
        <label class="reason">
          <input type="radio" name="reason-${task.id}" value="${esc(r)}">
          <span>${esc(r)}</span>
        </label>`).join('');
      return `
        <div class="card" data-card="confirm" data-task="${task.id}">
          <div class="card-title"><span>确认退货</span><span class="pill brand">可退</span></div>
          ${productRowHTML(item)}
          <p class="note">签收第 ${days} 天，仍在 7 天退货期内；退款按商品实付，运费不退。</p>
          <div class="reasons">${reasons}</div>
          <p class="form-error">请先选择一个退货原因</p>
          <div class="card-actions">
            <button class="btn-primary" type="button" data-action="confirm-return" data-task="${task.id}">确认退货</button>
          </div>
        </div>`;
    }

    const note = order.status === '未发货'
      ? '订单尚未发货，无需寄回，确认后直接退款。'
      : '包裹仍在途中，确认后直接退款，无需寄回。';
    return `
      <div class="card" data-card="confirm" data-task="${task.id}">
        <div class="card-title"><span>确认退款</span><span class="pill brand">${esc(order.status)}</span></div>
        ${productRowHTML(item, order.total_paid)}
        <p class="note">${note}</p>
        <div class="card-actions">
          <button class="btn-primary" type="button" data-action="confirm-refund" data-task="${task.id}">确认退款 ${money(order.total_paid)}</button>
        </div>
      </div>`;
  }

  function progressInner(task) {
    const order = findOrder(task.orderId);
    const item = findItem(task.orderId, task.itemId);
    if (!order || !item) return '';

    const isReturn = task.route === 'return';
    const statusText = task.step === 'pending_pickup'
      ? '待寄回'
      : task.step === 'merchant' ? '待商家收货' : '已退款';
    const statusKind = task.step === 'done' ? 'ok' : task.step === 'merchant' ? 'info' : 'warn';
    const idx = task.step === 'done' ? RETURN_STEPS.length
      : task.step === 'pending_pickup' ? 0 : 1;

    const timeline = isReturn
      ? `<div class="timeline">${RETURN_STEPS.map((s, i) => `
          <span class="tstep ${i < idx ? 'done' : ''} ${i === idx ? 'current' : ''}">
            <span class="dotn">${i < idx ? '✓' : i + 1}</span>${s}
          </span>`).join('')}</div>`
      : '';

    const rows = [
      `<dt>退款金额</dt><dd class="num">${money(isReturn ? item.paid_amount : order.total_paid)}</dd>`,
      `<dt>${isReturn ? '退货原因' : '售后原因'}</dt><dd>${esc(task.reason || '—')}</dd>`,
    ];
    if (isReturn) rows.push(`<dt>运单号</dt><dd>${esc(task.waybill || '—')}</dd>`);
    rows.push(`<dt>申请时间</dt><dd>${esc(task.applyTime || '—')}</dd>`);
    rows.push(`<dt>退款时间</dt><dd>${esc(task.refundTime || '—')}</dd>`);

    const actions = task.step === 'pending_pickup'
      ? `<div class="card-actions"><button class="btn-line" type="button" data-action="open-label" data-task="${task.id}">查看面单</button></div>`
      : '';

    const auto = task.step === 'merchant'
      ? `<div class="auto-wrap">
           <div class="auto-bar"><i></i></div>
           <p class="auto-tip">商家收货后自动退款，约 5 秒</p>
         </div>`
      : '';

    return `
      <div class="card-title"><span>售后进度</span><span class="pill ${statusKind}">${statusText}</span></div>
      ${timeline}
      ${productRowHTML(item, isReturn ? item.paid_amount : order.total_paid)}
      <dl class="kv">${rows.join('')}</dl>
      ${actions}${auto}`;
  }

  function progressCardHTML(taskId) {
    const task = getTask(taskId);
    if (!task) return '';
    return `<div class="card card-progress" data-progress="${task.id}">${progressInner(task)}</div>`;
  }

  function refreshProgress(taskId) {
    const conv = getConv();
    if (!conv) return;
    const msg = conv.messages.find((m) => m.kind === 'progress' && m.taskId === taskId);
    if (msg) rerenderMessage(msg.id);
  }

  function pushProgress(task) {
    pushMessage({ role: 'bot', kind: 'progress', taskId: task.id });
  }

  /* ---------------- 输入与意图 ---------------- */

  composer.addEventListener('submit', (e) => {
    e.preventDefault();
    const value = input.value;
    input.value = '';
    input.focus();
    handleUserInput(value);
  });

  function handleUserInput(raw) {
    const text = String(raw || '').trim();
    if (!text) return;
    closeModal();
    pushMessage({ role: 'user', kind: 'text', text });
    const eng = getEngine();
    if (!eng) return;

    const conv = getConv();
    if (conv && conv.pendingClarification === 'category') {
      if (handleCategoryAnswer(text)) return;
    }

    const intent = eng.detectIntent(text);
    if (intent === 'resume') return handleResume();
    if (intent === 'query') {
      suspendActive();
      return handleQuery(text);
    }
    if (intent === 'faq') {
      suspendActive();
      return handleFaq(text);
    }
    if (intent === 'return' || intent === 'refund') return handleAfterSales(text);

    // 没听懂时不打断正在办理的任务
    pushMessage({ role: 'bot', kind: 'text', text: UNKNOWN });
  }

  function pushOrderCard(order, title) {
    pushMessage({ role: 'bot', kind: 'order', orderId: order.order_id, title: title || '' });
  }

  function handleQuery(text) {
    const user = getUser();
    const eng = getEngine();
    const r = eng.resolveTargets(text);

    if (r.order) {
      pushOrderCard(r.order);
      return;
    }

    if (r.targets.length) {
      const orders = uniqueOrders(r.targets.map((t) => t.order));
      if (orders.length === 1) {
        pushOrderCard(orders[0]);
        return;
      }
      pushMessage({
        role: 'bot',
        kind: 'candidate',
        mode: 'query',
        title: '找到多笔订单，请选择',
        rows: orders.map((o) => ({ orderId: o.order_id, itemId: null })),
        locked: false,
      });
      return;
    }

    // 提到了订单号但当前用户订单集里没有：按用户隔离口径返回「没找到」
    if (/10\d{2}/.test(text)) {
      pushMessage({ role: 'bot', kind: 'text', text: NOT_FOUND });
      return;
    }

    pushMessage({ role: 'bot', kind: 'text', text: QUERY_EMPTY });
    const recent = store.getOrders(user.user_id)
      .slice()
      .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))
      .slice(0, 5);
    if (recent.length) {
      pushMessage({
        role: 'bot',
        kind: 'candidate',
        mode: 'query',
        title: '最近的订单',
        rows: recent.map((o) => ({ orderId: o.order_id, itemId: null })),
        locked: false,
      });
    }
  }

  function handleCategoryAnswer(text) {
    const user = getUser();
    const conv = getConv();
    const eng = getEngine();
    if (!user || !conv || !eng) return false;

    const clearPending = () => store.setConversationState(user.user_id, conv.id, { pendingClarification: null });
    const decision = eng.classifyPendingCategoryInput(text);

    // 明确的查询 / FAQ / 恢复不应被当成品类回答；保留澄清状态，方便继续回答品类
    if (decision.kind === 'faq') {
      handleFaq(text);
      return true;
    }
    if (decision.kind === 'resume') {
      handleResume();
      return true;
    }
    if (decision.kind === 'query') {
      suspendActive();
      handleQuery(text);
      return true;
    }

    if (decision.kind === 'target') {
      clearPending();
      markCategoryAnswered('已按商品 / 订单定位');
      if (decision.targets.length > 1) {
        suspendActive();
        pushMessage({
          role: 'bot',
          kind: 'candidate',
          mode: 'after-sales',
          title: '找到多件商品，先确认是哪一件',
          rows: decision.targets.map((t) => ({ orderId: t.order.order_id, itemId: t.item.item_id })),
          locked: false,
        });
      } else {
        proceedAfterSales(decision.targets[0].order, decision.targets[0].item);
      }
      return true;
    }

    if (decision.kind === 'category') {
      clearPending();
      markCategoryAnswered(decision.category);
      proceedByCategory(decision.category);
      return true;
    }

    // 无关输入：保留 pendingClarification，品类卡仍可继续点击
    return false;
  }

  function markCategoryAnswered(label) {
    const user = getUser();
    const conv = getConv();
    if (!user || !conv) return;
    const msg = conv.messages.slice().reverse()
      .find((m) => m.kind === 'category-ask' && !m.answeredCategory);
    if (msg) {
      store.updateMessage(user.user_id, conv.id, msg.id, { answeredCategory: label });
      rerenderMessage(msg.id);
    }
  }

  function proceedByCategory(category) {
    const hits = getEngine().findProductsByCategory(category);
    if (!hits.length) {
      pushMessage({ role: 'bot', kind: 'text', text: `没找到${category}类商品，可以说具体商品名或订单号。` });
      return;
    }
    if (hits.length === 1) {
      proceedAfterSales(hits[0].order, hits[0].item);
      return;
    }
    suspendActive();
    pushMessage({
      role: 'bot',
      kind: 'candidate',
      mode: 'after-sales',
      title: `找到 ${hits.length} 件${category}类商品，选择要退的那一件`,
      rows: hits.map((t) => ({ orderId: t.order.order_id, itemId: t.item.item_id })),
      locked: false,
    });
  }

  function handleFaq(text) {
    if (/运费|邮费|谁出/.test(text)) {
      const r = getEngine().resolveTargets(text);
      const order = r.order || (r.targets[0] && r.targets[0].order);
      if (order) {
        pushMessage({
          role: 'bot',
          kind: 'text',
          text: order.has_freight_insurance
            ? `订单 ${order.order_id} 有运费险，退货寄回运费由商家承担。退款金额不含运费。`
            : `订单 ${order.order_id} 没有运费险，寄回运费需要您承担。退款金额不含运费。`,
        });
      } else {
        pushMessage({
          role: 'bot',
          kind: 'text',
          text: '有运费险的订单，退货寄回运费由商家承担；没有运费险的订单由顾客承担。退款金额不含运费。',
        });
      }
    } else if (/到账/.test(text)) {
      pushMessage({ role: 'bot', kind: 'text', text: '退款会原路退回。演示中确认后立即到账，真实场景一般 1–3 个工作日。' });
    } else if (/地址|怎么寄/.test(text)) {
      pushMessage({ role: 'bot', kind: 'text', text: '确认退货后会生成寄回面单，上面有寄回地址和收件人，照面单寄回即可。' });
    } else {
      pushMessage({ role: 'bot', kind: 'text', text: '你是想问运费、到账时间，还是怎么寄回？说得具体一点我再答。' });
    }
  }

  function handleResume() {
    const conv = getConv();
    if (!conv) return;
    const ids = [];
    if (conv.activeTaskId && conv.tasks[conv.activeTaskId] &&
      conv.tasks[conv.activeTaskId].step !== 'done') {
      ids.push(conv.activeTaskId);
    }
    (conv.suspendedTaskIds || []).forEach((id) => {
      const task = conv.tasks[id];
      if (task && task.step !== 'done' && ids.indexOf(id) === -1) ids.push(id);
    });

    if (!ids.length) {
      pushMessage({ role: 'bot', kind: 'text', text: '现在没有可以恢复的任务。' });
      return;
    }
    if (ids.length === 1) {
      resumeTask(conv.tasks[ids[0]]);
      return;
    }
    pushMessage({ role: 'bot', kind: 'task-list', taskIds: ids });
  }

  function resumeTask(task) {
    const user = getUser();
    let conv = getConv();
    if (!user || !conv || !task) return;

    if (conv.activeTaskId && conv.activeTaskId !== task.id) {
      const prev = conv.tasks[conv.activeTaskId];
      if (prev && prev.step !== 'done') {
        store.setConversationState(user.user_id, conv.id, {
          suspendedTaskIds: Array.from(new Set([...(conv.suspendedTaskIds || []), prev.id])),
        });
      }
    }
    conv = getConv();
    store.setConversationState(user.user_id, conv.id, {
      activeTaskId: task.id,
      suspendedTaskIds: (conv.suspendedTaskIds || []).filter((id) => id !== task.id),
    });

    const item = findItem(task.orderId, task.itemId);
    pushMessage({
      role: 'bot',
      kind: 'text',
      text: `好的，接着刚才的「${item ? item.name : '商品'}」${task.route === 'return' ? '退货' : '退款'}。`,
    });

    if (task.step === 'confirm') {
      pushMessage({ role: 'bot', kind: 'confirm', taskId: task.id });
    } else if (task.step === 'pending_pickup') {
      showLabelModal(task);
    } else if (task.step === 'merchant') {
      pushMessage({ role: 'bot', kind: 'text', text: '商家正在收货确认，约 5 秒后自动退款，不用重复操作。' });
    }
    renderCounters();
    renderConversationList();
  }

  function inServiceText(order, item) {
    const user = getUser();
    if (!user) return '该商品正在售后处理中，不能重复发起。';
    const owner = store.listConversations(user.user_id).find((c) =>
      Object.values(c.tasks).some((t) =>
        t.step !== 'done' && t.orderId === order.order_id && t.itemId === item.item_id));
    if (owner && owner.id === currentConvId) {
      return `「${esc(item.name)}」正在售后处理中，可以在上面的进度卡查看。`;
    }
    if (owner) {
      return `「${esc(item.name)}」正在会话「${esc(owner.title)}」中办理，请切换到左侧对应会话继续。`;
    }
    return `「${esc(item.name)}」正在售后处理中，不能重复发起。`;
  }

  function handleAfterSales(text) {
    const user = getUser();
    const conv = getConv();
    const plan = getEngine().planAfterSales(text);

    if (plan.action === 'not-found') {
      pushMessage({ role: 'bot', kind: 'text', text: NOT_FOUND });
      return;
    }

    if (plan.action === 'ask-category') {
      suspendActive();
      markCategoryAnswered('已重新询问');
      store.setConversationState(user.user_id, conv.id, { pendingClarification: 'category' });
      pushMessage({
        role: 'bot',
        kind: 'category-ask',
        categories: CATEGORIES,
        answeredCategory: null,
      });
      return;
    }

    if (plan.action === 'category') {
      proceedByCategory(plan.category);
      return;
    }

    if (plan.action === 'candidate') {
      suspendActive();
      pushMessage({
        role: 'bot',
        kind: 'candidate',
        mode: 'after-sales',
        title: '找到多件商品，先确认是哪一件',
        rows: plan.targets.map((t) => ({ orderId: t.order.order_id, itemId: t.item.item_id })),
        locked: false,
      });
      return;
    }

    if (plan.action === 'target') {
      proceedAfterSales(plan.targets[0].order, plan.targets[0].item);
    }
  }

  function fallbackText(order, item, verdict) {
    switch (verdict.reason) {
      case 'cancelled':
        return `订单 ${order.order_id} 已经取消了，不需要再申请退款。如果还需要这件商品，可以重新下单。`;
      case 'unpaid':
        return `订单 ${order.order_id} 还没有支付。完成支付后才能申请售后哦。`;
      case 'in_service':
        return inServiceText(order, item);
      case 'refunded':
        return `「${esc(item.name)}」已经退款完成，无需再次申请。`;
      case 'expired':
        return `订单 ${order.order_id} 的「${esc(item.name)}」签收已 ${verdict.days} 天，超过 7 天无理由退货期，无法退货。`;
      default:
        return '这个订单暂时不支持售后，可以联系人工客服进一步处理。';
    }
  }

  /* ---------------- 售后任务 ---------------- */

  function suspendActive() {
    const user = getUser();
    const conv = getConv();
    if (!user || !conv || !conv.activeTaskId) return;
    const active = conv.tasks[conv.activeTaskId];
    if (!active || active.step === 'done') {
      store.setConversationState(user.user_id, conv.id, { activeTaskId: null });
    } else {
      const suspended = Array.from(new Set([...(conv.suspendedTaskIds || []), active.id]));
      store.setConversationState(user.user_id, conv.id, {
        activeTaskId: null,
        suspendedTaskIds: suspended,
      });
    }
    renderCounters();
    renderConversationList();
  }

  function proceedAfterSales(order, item) {
    const user = getUser();
    const conv = getConv();
    if (!user || !conv) return;

    const existing = unfinishedTasks(conv)
      .find((t) => t.orderId === order.order_id && t.itemId === item.item_id);
    if (existing) {
      pushMessage({ role: 'bot', kind: 'text', text: '这件商品已经在办理中，继续完成上面的卡片就好。' });
      return;
    }

    const verdict = getEngine().evaluate(order, item);
    if (verdict.route === 'none') {
      pushMessage({ role: 'bot', kind: 'text', text: fallbackText(order, item, verdict) });
      return;
    }

    suspendActive();
    store.markItemAfterSales(user.user_id, order.order_id, item.item_id);
    const task = store.createTask(user.user_id, conv.id, {
      route: verdict.route,
      orderId: order.order_id,
      itemId: item.item_id,
      step: 'confirm',
      reason: null,
      applyTime: null,
      refundTime: null,
      waybill: null,
      shippedAt: null,
      autoAdvanceAt: null,
    });
    store.setConversationState(user.user_id, conv.id, { activeTaskId: task.id });
    pushMessage({ role: 'bot', kind: 'confirm', taskId: task.id });
    renderCounters();
    renderConversationList();
  }

  function genWaybill() {
    return 'SF' + String(760000000000 + Math.floor(Math.random() * 80000000));
  }

  function confirmReturn(task, card, msgId) {
    if (!task || task.step !== 'confirm') return;
    const checked = card.querySelector('input[type="radio"]:checked');
    const error = card.querySelector('.form-error');
    if (!checked) {
      if (error) {
        error.classList.remove('show');
        void error.offsetWidth;
        error.classList.add('show');
      }
      return;
    }
    const user = getUser();
    const conv = getConv();
    if (!user || !conv) return;

    store.updateTask(user.user_id, conv.id, task.id, {
      reason: checked.value,
      step: 'pending_pickup',
      applyTime: fmtTime(Date.now()),
      waybill: genWaybill(),
    });
    if (error) error.classList.remove('show');
    rerenderMessage(msgId);
    const updated = store.getTask(user.user_id, conv.id, task.id);
    pushProgress(updated);
    showLabelModal(updated);
    renderCounters();
    renderConversationList();
  }

  function confirmRefund(task, card, msgId) {
    if (!task || task.step !== 'confirm') return;
    const user = getUser();
    const conv = getConv();
    if (!user || !conv) return;

    const nowText = fmtTime(Date.now());
    store.updateTask(user.user_id, conv.id, task.id, {
      step: 'done',
      reason: '顾客申请退款',
      applyTime: nowText,
      refundTime: nowText,
    });
    store.markOrderRefunded(user.user_id, task.orderId);
    if (conv.activeTaskId === task.id) {
      store.setConversationState(user.user_id, conv.id, { activeTaskId: null });
    }
    rerenderMessage(msgId);
    const updated = store.getTask(user.user_id, conv.id, task.id);
    pushProgress(updated);
    renderCounters();
    renderConversationList();
    renderOrderPanel();
  }

  function markShipped(task) {
    const user = getUser();
    const conv = getConv();
    if (!user || !conv || !task || task.step !== 'pending_pickup') return;
    const now = Date.now();
    store.updateTask(user.user_id, conv.id, task.id, {
      step: 'merchant',
      shippedAt: now,
      autoAdvanceAt: now + AUTO_ADVANCE_MS,
    });
    closeModal();
    refreshProgress(task.id);
    const updated = store.getTask(user.user_id, conv.id, task.id);
    scheduleAutoAdvance(conv.id, updated);
    renderCounters();
    renderConversationList();
  }

  function completeTask(convId, taskId) {
    const user = getUser();
    if (!user) return;
    const conv = store.getConversation(user.user_id, convId);
    if (!conv) return;
    const task = conv.tasks[taskId];
    if (!task || task.step !== 'merchant') return;

    store.updateTask(user.user_id, convId, taskId, {
      step: 'done',
      refundTime: fmtTime(Date.now()),
    });
    store.markItemRefunded(user.user_id, task.orderId, task.itemId);

    const patch = {};
    if (conv.activeTaskId === taskId) patch.activeTaskId = null;
    const suspended = (conv.suspendedTaskIds || []).filter((id) => id !== taskId);
    if (suspended.length !== (conv.suspendedTaskIds || []).length) patch.suspendedTaskIds = suspended;
    if (Object.keys(patch).length) store.setConversationState(user.user_id, convId, patch);

    if (convId === currentConvId) {
      refreshProgress(taskId);
      renderCounters();
    }
    renderConversationList();
    renderOrderPanel();
  }

  function scheduleAutoAdvance(convId, task) {
    const key = convId + ':' + task.id;
    if (timers.has(key)) {
      clearTimeout(timers.get(key));
      timers.delete(key);
    }
    const remaining = remainingAutoAdvanceMs(task, Date.now());
    if (remaining === null) return;
    if (remaining <= 0) {
      completeTask(convId, task.id);
      return;
    }
    const timer = setTimeout(() => {
      timers.delete(key);
      completeTask(convId, task.id);
    }, remaining);
    timers.set(key, timer);
  }

  function scheduleAllTimers(userId) {
    store.listConversations(userId).forEach((conv) => {
      Object.values(conv.tasks).forEach((task) => {
        if (task.step === 'merchant') scheduleAutoAdvance(conv.id, task);
      });
    });
  }

  /* ---------------- 面单弹窗 ---------------- */

  function showLabelModal(task) {
    const order = findOrder(task.orderId);
    const item = findItem(task.orderId, task.itemId);
    if (!order || !item) return;
    modalRoot.innerHTML = `
      <div class="mask" data-modal="mask">
        <div class="modal" role="dialog" aria-modal="true" aria-label="退货面单">
          <div class="modal-head">
            <div>
              <h3>退货面单</h3>
              <p>顺丰速运 · 模拟面单</p>
            </div>
            <button class="icon-btn" type="button" data-modal="close" aria-label="关闭">✕</button>
          </div>
          <div class="waybill">
            <div class="waybill-to">
              <span>寄回至</span>
              <b>售后仓 · 王师傅</b>
              <p>浙江省杭州市余杭区文一西路 969 号 3 号楼</p>
              <p>138****6688</p>
            </div>
            <div class="barcode" aria-hidden="true"></div>
            <div class="waybill-no">${esc(task.waybill)}</div>
            <div class="waybill-meta">${esc(item.name)} · ${esc(item.spec)} · 订单 ${order.order_id}</div>
          </div>
          <p class="modal-tip">请把商品装好交给快递员，寄出后点下方「我已寄出」。</p>
          <div class="modal-actions">
            <button class="ghost-btn" type="button" data-modal="close">稍后寄出</button>
            <button class="btn-primary" type="button" data-modal="shipped" data-task="${task.id}">我已寄出</button>
          </div>
        </div>
      </div>`;
  }

  function closeModal() {
    modalRoot.innerHTML = '';
  }

  /* ---------------- 交互绑定 ---------------- */

  chatLog.addEventListener('click', (e) => {
    const trigger = e.target.closest('[data-action]');
    if (!trigger) return;
    const action = trigger.dataset.action;
    const node = trigger.closest('[data-msg-id]');
    const msgId = node ? node.dataset.msgId : null;

    if (action === 'pick') {
      if (!node) return;
      const order = findOrder(trigger.dataset.order);
      const item = trigger.dataset.item ? findItem(trigger.dataset.order, trigger.dataset.item) : null;
      if (!order) return;
      lockMessage(msgId, '✓ 已选择');
      if (trigger.dataset.mode === 'query') {
        pushOrderCard(order);
      } else if (item) {
        proceedAfterSales(order, item);
      }
      return;
    }

    if (action === 'pick-category') {
      handleUserInput(trigger.dataset.category);
      return;
    }
    if (action === 'resume-task') {
      const target = getTask(trigger.dataset.task);
      if (target) resumeTask(target);
      return;
    }

    const task = trigger.dataset.task ? getTask(trigger.dataset.task) : null;
    if (!task) return;
    if (action === 'confirm-return') confirmReturn(task, trigger.closest('[data-card="confirm"]'), msgId);
    if (action === 'confirm-refund') confirmRefund(task, trigger.closest('[data-card="confirm"]'), msgId);
    if (action === 'open-label') showLabelModal(task);
  });

  chatLog.addEventListener('change', (e) => {
    if (e.target.matches('input[type="radio"]')) {
      const error = e.target.closest('.card') && e.target.closest('.card').querySelector('.form-error');
      if (error) error.classList.remove('show');
    }
  });

  modalRoot.addEventListener('click', (e) => {
    const trigger = e.target.closest('[data-modal="close"], [data-modal="shipped"]');
    if (trigger) {
      if (trigger.dataset.modal === 'close') closeModal();
      else markShipped(getTask(trigger.dataset.task));
      return;
    }
    if (e.target.classList.contains('mask')) closeModal();
  });

  function renderOrderPanel() {
    const user = getUser();
    if (!user) return;
    const orders = store.getOrders(user.user_id);
    const badge = $('#order-badge');
    if (badge) badge.textContent = String(orders.length);

    orderList.innerHTML = orders.map((o) => {
      const names = o.items.map((i) => i.name).join(' / ');
      const kind = STATUS_KIND[o.status] || 'muted';
      const refunded = o.items.every((i) => i.after_sales_status === '已退款');
      const price = o.status === '待支付' ? '待支付' : money(o.total_paid);
      return `
        <button class="order-row ${refunded ? 'done' : ''}" type="button" data-order-query="${o.order_id}">
          <span class="oname">${esc(names)}</span>
          <span class="badge ${kind}">${esc(o.status)}</span>
          <span class="oid">订单 ${o.order_id}</span>
          <span class="oprice">${price}</span>
        </button>`;
    }).join('');
  }

  orderList.addEventListener('click', (e) => {
    const row = e.target.closest('[data-order-query]');
    if (!row) return;
    if (isNarrow()) workspace.classList.remove('panel-open');
    handleUserInput('查一下订单 ' + row.dataset.orderQuery);
  });

  function renderScenarioPanel() {
    const user = getUser();
    if (!user) return;
    const all = window.SCENARIOS || [];
    const own = all.filter((s) => s.user_id === user.user_id);
    const other = all.filter((s) => s.user_id !== user.user_id);
    const badge = $('#scenario-badge');
    if (badge) badge.textContent = String(own.length);

    const otherUser = data.users.find((u) => u.user_id !== user.user_id);
    const hint = $('#scenario-hint');
    if (hint) {
      hint.textContent = otherUser
        ? `当前账号可演示 ${own.length} 条；其余 ${other.length} 条请切换到 ${otherUser.username}。`
        : `当前账号可演示 ${own.length} 条。`;
    }

    $('#scenario-list').innerHTML = own.map((s) => `
      <button class="scenario" type="button" data-scenario="${s.no}">
        <span class="no">${s.no}</span>
        <span class="txt"><b>${esc(s.title)}</b><small>${esc(s.note)}</small></span>
      </button>`).join('');
  }

  function isPanelDrawer() {
    return window.matchMedia('(max-width: 1279px)').matches;
  }

  function resetDemo() {
    if (!window.confirm('重置将清空两个用户的会话与售后状态，恢复演示数据，确定吗？')) return;
    clearTimers();
    store.reset();
    engineUser = null;
    currentConvId = null;
    workspace.classList.remove('panel-open', 'conv-open');
    const user = getUser();
    if (!user) {
      navigate('#/login');
      return;
    }
    const conv = createConversationWithWelcome(user.user_id);
    navigate('#/c/' + conv.id);
  }

  function renderCounters() {
    const conv = getConv();
    const activeCount = conv && conv.activeTaskId && conv.tasks[conv.activeTaskId] &&
      conv.tasks[conv.activeTaskId].step !== 'done' ? 1 : 0;
    const suspendedCount = conv
      ? (conv.suspendedTaskIds || []).filter((id) => conv.tasks[id] && conv.tasks[id].step !== 'done').length
      : 0;
    $('#active-count').textContent = String(activeCount);
    $('#task-count').textContent = String(suspendedCount);
  }

  function isNarrow() {
    return window.matchMedia('(max-width: 1099px)').matches;
  }

  function updateToggleLabels() {
    const panelBtn = $('#panel-toggle');
    if (isPanelDrawer()) {
      panelBtn.textContent = workspace.classList.contains('panel-open') ? '收起面板' : '演示面板';
    } else {
      panelBtn.textContent = workspace.classList.contains('panel-collapsed') ? '显示面板' : '隐藏面板';
    }
  }

  function clearTimers() {
    timers.forEach((id) => clearTimeout(id));
    timers.clear();
  }

  /* ---------------- 演示面板与抽屉 ---------------- */

  document.querySelectorAll('[data-tab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('[data-tab]').forEach((b) => {
        const on = b === btn;
        b.classList.toggle('is-active', on);
        b.setAttribute('aria-selected', String(on));
      });
      document.querySelectorAll('[data-tab-panel]').forEach((panel) => {
        panel.classList.toggle('is-active', panel.dataset.tabPanel === btn.dataset.tab);
      });
    });
  });

  $('#scenario-list').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-scenario]');
    if (!btn) return;
    const scenario = (window.SCENARIOS || []).find((s) => String(s.no) === btn.dataset.scenario);
    if (!scenario) return;
    if (isPanelDrawer()) workspace.classList.remove('panel-open');
    handleUserInput(scenario.text);
  });

  $('#resume-quick').addEventListener('click', () => {
    if (isPanelDrawer()) workspace.classList.remove('panel-open');
    handleUserInput('回到上一个问题');
  });

  $('#reset-btn').addEventListener('click', resetDemo);

  $('#panel-toggle').addEventListener('click', () => {
    if (isPanelDrawer()) workspace.classList.toggle('panel-open');
    else workspace.classList.toggle('panel-collapsed');
    updateToggleLabels();
  });

  $('#conv-toggle').addEventListener('click', () => {
    workspace.classList.toggle('conv-open');
  });

  window.addEventListener('resize', () => {
    if (!isPanelDrawer()) workspace.classList.remove('panel-open');
    if (!isNarrow()) workspace.classList.remove('conv-open');
    updateToggleLabels();
  });

  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    closeModal();
    workspace.classList.remove('panel-open', 'conv-open');
    updateToggleLabels();
  });

  /* ---------------- 启动 ---------------- */

  window.addEventListener('hashchange', route);
  if (!location.hash) location.hash = '#/login';
  route();
})();
