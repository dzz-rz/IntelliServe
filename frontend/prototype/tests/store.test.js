/* localStorage 存储层断言，直接运行：node frontend/prototype/tests/store.test.js */
const data = require('../js/data.js');
const { createStore, remainingAutoAdvanceMs } = require('../js/store.js');

let passed = 0;
const failures = [];
function check(name, actual, expected) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (ok) passed++;
  else failures.push(`${name}\n  expected: ${JSON.stringify(expected)}\n  actual:   ${JSON.stringify(actual)}`);
}
function memStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
  };
}
let clock = 1000;
const storage = memStorage();
const store = createStore(storage, data, { now: () => clock });

// 登录与会话
check('错误密码', store.login('demo1', 'x').ok, false);
check('正确登录', store.login('demo1', 'demo1234').ok, true);
check('当前用户', store.getCurrentUser().user_id, 'U10001');
check('会话持久化', createStore(storage, data).getCurrentUser().user_id, 'U10001');

// 用户隔离
const c1 = store.createConversation('U10001');
check('他人拿不到会话', store.getConversation('U10002', c1.id), null);
check('U10001 不含 1004', store.findOrder('U10001', '1004'), null);
check('U10001 订单数', store.getOrders('U10001').length, 5);

// 会话排序与标题
clock = 2000;
const c2 = store.createConversation('U10001');
check('最近会话在前', store.listConversations('U10001').map((c) => c.id), [c2.id, c1.id]);
clock = 3000;
const m1 = store.appendMessage('U10001', c1.id, { role: 'user', kind: 'text', text: '一二三四五六七八九十一二三四五六七八九十多出来的字' });
check('消息 ID', m1.id, 'M1');
check('标题截前 20 字', store.getConversation('U10001', c1.id).title, '一二三四五六七八九十一二三四五六七八九十');
check('首条后标题稳定', store.appendMessage('U10001', c1.id, { role: 'user', kind: 'text', text: '再说一句' }).text, '再说一句');
check('标题不重复更新', store.getConversation('U10001', c1.id).title, '一二三四五六七八九十一二三四五六七八九十');
check('更新消息', store.updateMessage('U10001', c1.id, m1.id, { locked: true }).locked, true);

// 任务与会话状态
const t1 = store.createTask('U10001', c1.id, { route: 'return', orderId: '1001', itemId: '1001-1', step: 'confirm' });
check('任务 ID', t1.id, 'T1');
store.setConversationState('U10001', c1.id, { activeTaskId: t1.id, pendingClarification: 'category' });
check('活动任务', store.getConversation('U10001', c1.id).activeTaskId, 'T1');
check('澄清状态', store.getConversation('U10001', c1.id).pendingClarification, 'category');
store.updateTask('U10001', c1.id, t1.id, { step: 'pending_pickup' });
check('任务更新', store.getTask('U10001', c1.id, t1.id).step, 'pending_pickup');

// 全局售后状态与订单联动
store.markItemAfterSales('U10001', '1001', '1001-1');
check('创建任务标记售后中', store.findItem('U10001', '1001', '1001-1').after_sales_status, '售后中');
store.markItemRefunded('U10001', '1001', '1001-1');
check('单件退款不改订单', store.findOrder('U10001', '1001').status, '已签收');
store.markItemRefunded('U10001', '1001', '1001-2');
check('全部退款改订单', store.findOrder('U10001', '1001').status, '已退款');
store.markOrderRefunded('U10002', '1004');
check('整单退款', store.findOrder('U10002', '1004').items.map((i) => i.after_sales_status), ['已退款']);

// 自动流转剩余时间
check('未到期待续算', remainingAutoAdvanceMs({ autoAdvanceAt: 5000 }, 3000), 2000);
check('已到期立即完成', remainingAutoAdvanceMs({ autoAdvanceAt: 5000 }, 6000), 0);
check('无计划返回 null', remainingAutoAdvanceMs({}, 6000), null);

// 重置
store.reset();
check('重置保留登录', store.getCurrentUser().user_id, 'U10001');
check('重置清空会话', store.listConversations('U10001').length, 0);
check('重置恢复订单', store.findOrder('U10002', '1004').status, '未发货');
check('重置恢复售后状态', store.findItem('U10001', '1001', '1001-1').after_sales_status, '无');

if (failures.length) {
  console.error(`\n✗ ${failures.length} 条失败，${passed} 条通过\n`);
  failures.forEach((f) => console.error('  - ' + f));
  process.exit(1);
}
console.log(`✓ 全部通过：${passed} 条断言`);
