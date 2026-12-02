/**
 * 原型存储层：用 localStorage 模拟服务端的用户 / 会话 / 消息 / 任务 / 售后状态。
 * 浏览器挂 window.AfterSalesStore；Node 下导出，便于用内存 storage 跑断言。
 */
(function (root, factory) {
  const api = factory();
  root.AfterSalesStore = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const KEY = 'asproto.v08';
  const VERSION = 1;
  const STATE_KEYS = ['activeTaskId', 'suspendedTaskIds', 'pendingClarification', 'title'];

  function clone(v) {
    return JSON.parse(JSON.stringify(v));
  }

  function remainingAutoAdvanceMs(task, now) {
    if (!task || task.autoAdvanceAt == null) return null;
    return Math.max(0, task.autoAdvanceAt - now);
  }

  function createStore(storage, seedData, options) {
    options = options || {};
    const now = options.now || (() => Date.now());
    let db = read();

    function read() {
      let raw = null;
      try {
        raw = storage.getItem(KEY);
      } catch (e) {
        return null;
      }
      if (!raw) return null;
      try {
        const parsed = JSON.parse(raw);
        return parsed && parsed.version === VERSION ? parsed : null;
      } catch (e) {
        return null;
      }
    }

    function seedDb() {
      const users = {};
      for (const u of seedData.users) {
        users[u.user_id] = {
          account: { user_id: u.user_id, username: u.username, name: u.name },
          orders: clone(seedData.orders.filter((o) => o.user_id === u.user_id)),
          conversations: [],
          convSeq: 0,
        };
      }
      return { version: VERSION, session: null, users };
    }

    function save() {
      try {
        storage.setItem(KEY, JSON.stringify(db));
      } catch (e) {
        /* file:// 或隐私模式下写入失败时退化为内存态 */
      }
    }

    if (!db) {
      db = seedDb();
      save();
    }

    function bucket(userId) {
      return db.users[userId] || null;
    }

    function getConversation(userId, convId) {
      const b = bucket(userId);
      if (!b) return null;
      return b.conversations.find((c) => c.id === convId) || null;
    }

    /* ---------------- 登录 ---------------- */

    function login(username, password) {
      const match = (seedData.users || []).find(
        (u) => u.username === username && u.password === password
      );
      if (!match) return { ok: false, error: 'invalid_credentials' };
      db.session = {
        sid: 'S' + Math.random().toString(36).slice(2, 10),
        userId: match.user_id,
      };
      save();
      return {
        ok: true,
        user: { user_id: match.user_id, username: match.username, name: match.name },
      };
    }

    function logout() {
      db.session = null;
      save();
    }

    function getSession() {
      return db.session ? { sid: db.session.sid, userId: db.session.userId } : null;
    }

    function getCurrentUser() {
      if (!db.session) return null;
      const b = bucket(db.session.userId);
      return b ? b.account : null;
    }

    function getUser(userId) {
      const b = bucket(userId);
      return b ? b.account : null;
    }

    /* ---------------- 订单 / 商品 ---------------- */

    function getOrders(userId) {
      const b = bucket(userId);
      return b ? b.orders : [];
    }

    function findOrder(userId, orderId) {
      return getOrders(userId).find((o) => o.order_id === String(orderId)) || null;
    }

    function findItem(userId, orderId, itemId) {
      const order = findOrder(userId, orderId);
      return (order && order.items.find((i) => i.item_id === itemId)) || null;
    }

    function markItemAfterSales(userId, orderId, itemId) {
      const order = findOrder(userId, orderId);
      if (!order) return;
      const item = order.items.find((i) => i.item_id === itemId);
      if (!item) return;
      item.after_sales_status = '售后中';
      save();
    }

    function markItemRefunded(userId, orderId, itemId) {
      const order = findOrder(userId, orderId);
      if (!order) return;
      const item = order.items.find((i) => i.item_id === itemId);
      if (!item) return;
      item.after_sales_status = '已退款';
      if (order.items.every((i) => i.after_sales_status === '已退款')) {
        order.status = '已退款';
      }
      save();
    }

    function markOrderRefunded(userId, orderId) {
      const order = findOrder(userId, orderId);
      if (!order) return;
      order.items.forEach((i) => { i.after_sales_status = '已退款'; });
      order.status = '已退款';
      save();
    }

    /* ---------------- 会话 / 消息 ---------------- */

    function listConversations(userId) {
      const b = bucket(userId);
      if (!b) return [];
      return b.conversations.slice().sort((a, c) => c.updatedAt - a.updatedAt);
    }

    function createConversation(userId) {
      const b = bucket(userId);
      if (!b) return null;
      const t = now();
      b.convSeq += 1;
      const conv = {
        id: 'C' + b.convSeq,
        title: '新会话',
        createdAt: t,
        updatedAt: t,
        messages: [],
        tasks: {},
        msgSeq: 0,
        taskSeq: 0,
        activeTaskId: null,
        suspendedTaskIds: [],
        pendingClarification: null,
      };
      b.conversations.push(conv);
      save();
      return conv;
    }

    function setConversationState(userId, convId, patch) {
      const conv = getConversation(userId, convId);
      if (!conv) return null;
      for (const key of STATE_KEYS) {
        if (Object.prototype.hasOwnProperty.call(patch, key)) conv[key] = patch[key];
      }
      save();
      return conv;
    }

    function appendMessage(userId, convId, message) {
      const conv = getConversation(userId, convId);
      if (!conv) return null;
      const t = now();
      conv.msgSeq += 1;
      const msg = Object.assign({}, message, { id: 'M' + conv.msgSeq, createdAt: t });
      conv.messages.push(msg);
      conv.updatedAt = t;
      if (
        msg.role === 'user' &&
        msg.kind === 'text' &&
        conv.title === '新会话' &&
        String(msg.text || '').trim()
      ) {
        conv.title = String(msg.text).slice(0, 20);
      }
      save();
      return msg;
    }

    function updateMessage(userId, convId, msgId, patch) {
      const conv = getConversation(userId, convId);
      if (!conv) return null;
      const msg = conv.messages.find((m) => m.id === msgId);
      if (!msg) return null;
      Object.assign(msg, patch);
      save();
      return msg;
    }

    /* ---------------- 任务 ---------------- */

    function createTask(userId, convId, taskData) {
      const conv = getConversation(userId, convId);
      if (!conv) return null;
      conv.taskSeq += 1;
      const task = Object.assign({}, taskData, {
        id: 'T' + conv.taskSeq,
        createdAt: now(),
      });
      conv.tasks[task.id] = task;
      save();
      return task;
    }

    function getTask(userId, convId, taskId) {
      const conv = getConversation(userId, convId);
      if (!conv) return null;
      return conv.tasks[taskId] || null;
    }

    function updateTask(userId, convId, taskId, patch) {
      const task = getTask(userId, convId, taskId);
      if (!task) return null;
      Object.assign(task, patch);
      save();
      return task;
    }

    /* ---------------- 演示重置 ---------------- */

    function reset() {
      const session = db.session;
      db = seedDb();
      if (session && db.users[session.userId]) db.session = session;
      save();
    }

    return {
      login,
      logout,
      getSession,
      getCurrentUser,
      getUser,
      getOrders,
      findOrder,
      findItem,
      markItemAfterSales,
      markItemRefunded,
      markOrderRefunded,
      listConversations,
      createConversation,
      getConversation,
      setConversationState,
      appendMessage,
      updateMessage,
      createTask,
      getTask,
      updateTask,
      reset,
    };
  }

  return { createStore, remainingAutoAdvanceMs };
});
