/* 纯逻辑层断言，直接运行：node frontend/prototype/tests/engine.test.js */
const data = require('../js/data.js');
const { createEngine, REASONS } = require('../js/engine.js');

const u1Orders = data.orders.filter((o) => o.user_id === 'U10001');
const u2Orders = data.orders.filter((o) => o.user_id === 'U10002');
const u1 = createEngine(u1Orders, data.reference_date);
const u2 = createEngine(u2Orders, data.reference_date);
const byId = (id) => data.orders.find((o) => o.order_id === id);

let passed = 0;
const failures = [];

function check(name, actual, expected) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (ok) passed++;
  else failures.push(`${name}\n    expected: ${JSON.stringify(expected)}\n    actual:   ${JSON.stringify(actual)}`);
}

// --- 天数计算（自然日，基准 2026-11-30） ---
check('1001 签收 3 天', u1.daysSinceSigned(byId('1001')), 3);
check('1003 签收 10 天', u1.daysSinceSigned(byId('1003')), 10);
check('1010 签收 6 天', u1.daysSinceSigned(byId('1010')), 6);
check('1009 签收 7 天（边界）', u1.daysSinceSigned(byId('1009')), 7);
check('1004 未签收返回 null', u1.daysSinceSigned(byId('1004')), null);

// --- 链路由订单状态决定，不由用词决定 ---
check('已签收说“退款”走退货', u1.evaluate(byId('1001'), byId('1001').items[0]).route, 'return');
check('在途说“退货”走退款', u1.evaluate(byId('1005'), byId('1005').items[0]).route, 'refund');
check('未发货走直接退款', u2.evaluate(byId('1004'), byId('1004').items[0]).route, 'refund');
check('已完成订单也可退', u1.evaluate(byId('1002'), byId('1002').items[0]).route, 'return');
check('1010 第 6 天仍可退', u1.evaluate(byId('1010'), byId('1010').items[0]).route, 'return');

// --- 兜底 ---
check('1003 超期', u1.evaluate(byId('1003'), byId('1003').items[0]).route, 'none');
check('1003 超期原因', u1.evaluate(byId('1003'), byId('1003').items[0]).reason, 'expired');
check('1008 售后中', u2.evaluate(byId('1008'), byId('1008').items[0]).reason, 'in_service');
check('1009 已退款', u2.evaluate(byId('1009'), byId('1009').items[0]).reason, 'refunded');
check('1006 已取消', u2.evaluate(byId('1006'), byId('1006').items[0]).reason, 'cancelled');
check('1007 待支付', u2.evaluate(byId('1007'), byId('1007').items[0]).reason, 'unpaid');

// --- 定位（当前用户订单集） ---
check('订单号识别 1005', u1.extractOrderId('查下订单1005'), '1005');
check('不存在的订单号返回 null', u1.extractOrderId('订单 9999'), null);
check('U10002 解析不到 1005 订单号', u2.extractOrderId('查下订单1005'), null);
check('蓝色卫衣命中 2 条', u1.findProducts('退蓝色卫衣').length, 2);
check('唯一商品唯一命中', u1.findProducts('退无线耳机').length, 1);
check('无商品命中', u1.findProducts('我要退货').length, 0);
check('U10001 看不到他人机械键盘', u1.findProducts('机械键盘').length, 0);
check('按订单+商品精确定位', u1.resolveTargets('退订单1001的蓝色卫衣').targets.map((t) => t.item.item_id), ['1001-1']);
check('只给订单号时列出该订单两件商品', u1.resolveTargets('退订单1001').targets.map((t) => t.item.item_id), ['1001-1', '1001-2']);
check('同名商品给出 2 个候选', u1.resolveTargets('退蓝色卫衣').targets.map((t) => t.order.order_id), ['1001', '1010']);
check('U10002 定位不到 U10001 的订单', u2.resolveTargets('退订单1001').targets.length, 0);

// --- 品类归一化与筛选 ---
check('衣服归一为服饰', u1.resolveCategory('衣服'), '服饰');
check('服装归一为服饰', u1.resolveCategory('服装'), '服饰');
check('鞋子归一为鞋', u1.resolveCategory('鞋子'), '鞋');
check('包归一为箱包', u1.resolveCategory('包'), '箱包');
check('电子归一为数码', u1.resolveCategory('电子'), '数码');
check('生活用品归一为家居', u1.resolveCategory('生活用品'), '家居');
check('无品类词返回 null', u1.resolveCategory('我要退货'), null);
check('U10001 服饰候选 3 件', u1.findProductsByCategory('服饰').map((t) => t.item.item_id), ['1001-1', '1001-2', '1010-1']);
check('U10001 数码候选 1 件', u1.findProductsByCategory('数码').map((t) => t.item.item_id), ['1002-1']);
check('U10002 数码候选 1 件', u2.findProductsByCategory('数码').map((t) => t.item.item_id), ['1007-1']);
check('U10002 服饰候选 2 件', u2.findProductsByCategory('服饰').map((t) => t.item.item_id), ['1008-1', '1009-1']);

// --- 意图 ---
check('恢复意图', u1.detectIntent('回到上一个问题'), 'resume');
check('查询意图', u1.detectIntent('订单1005到哪了'), 'query');
check('查询订单意图', u1.detectIntent('查一下订单 1001'), 'query');
check('退款进度是查询而非退款', u1.detectIntent('退款的进度'), 'query');
check('FAQ 运费', u1.detectIntent('运费谁出'), 'faq');
check('订单号+运费识别为 FAQ', u1.detectIntent('订单1001的运费谁出'), 'faq');
check('退货意图', u1.detectIntent('我要退货'), 'return');
check('退款意图', u1.detectIntent('运动鞋不要了，退款'), 'refund');
check('无关问题', u1.detectIntent('今天天气怎么样'), 'unknown');
check('能退吗识别为退货', u1.detectIntent('机械键盘能退吗'), 'return');
check('“退X”短句识别为退货', u1.detectIntent('退灰色短裤'), 'return');

// --- 待品类状态与首轮售后计划 ---
const pendingQuery = u1.classifyPendingCategoryInput('查一下订单 1005');
check('待品类时明确查询', pendingQuery.kind, 'query');
check('待品类时 FAQ', u1.classifyPendingCategoryInput('双肩包运费谁出').kind, 'faq');
const pendingTarget = u1.classifyPendingCategoryInput('订单 1002 的无线耳机');
check('待品类时商品定位', [pendingTarget.kind, pendingTarget.targets.map((t) => t.item.item_id)], ['target', ['1002-1']]);
const pendingCat = u2.classifyPendingCategoryInput('我要退鞋');
check('待品类时品类词', [pendingCat.kind, pendingCat.category], ['category', '鞋']);
check('待品类时无关输入', u1.classifyPendingCategoryInput('你好').kind, 'other');
check('待品类时恢复', u1.classifyPendingCategoryInput('回到上一个问题').kind, 'resume');
check('待品类时他人订单号走查询', u1.classifyPendingCategoryInput('订单1004').kind, 'query');

const planShoe = u2.planAfterSales('我要退鞋');
check('首轮品类词直接筛选', [planShoe.action, planShoe.category], ['category', '鞋']);
check('首轮未指定问品类', u1.planAfterSales('我要退货').action, 'ask-category');
const planHoodie = u1.planAfterSales('退蓝色卫衣');
check('首轮同名商品候选', [planHoodie.action, planHoodie.targets.length], ['candidate', 2]);
const planTarget = u1.planAfterSales('我要退订单 1001 的蓝色卫衣');
check('首轮订单商品定位', [planTarget.action, planTarget.targets[0].item.item_id], ['target', '1001-1']);
check('首轮他人订单没找到', u1.planAfterSales('退订单1004').action, 'not-found');
check('首轮品类词服饰', u1.planAfterSales('我要退衣服').category, '服饰');

// --- 原因选项 ---
check('退货原因 5 项', REASONS.length, 5);

if (failures.length) {
  console.error(`\n✗ ${failures.length} 条失败，${passed} 条通过\n`);
  failures.forEach((f) => console.error('  - ' + f));
  process.exit(1);
}
console.log(`✓ 全部通过：${passed} 条断言`);
