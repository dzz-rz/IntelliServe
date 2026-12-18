/* 种子数据与场景归属断言，直接运行：node frontend/prototype/tests/data.test.js */
const data = require('../js/data.js');
const scenarios = require('../js/scenarios.js');
const jsonData = require('../../../backend/data/mock-orders.json');

let passed = 0;
const failures = [];
function check(name, actual, expected) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (ok) passed++;
  else failures.push(`${name}\n  expected: ${JSON.stringify(expected)}\n  actual:   ${JSON.stringify(actual)}`);
}
const byId = (id) => data.orders.find((o) => o.order_id === id);
const idsOf = (uid) => data.orders.filter((o) => o.user_id === uid).map((o) => o.order_id);

check('两个演示账号', data.users.map((u) => u.username), ['demo1', 'demo2']);
check('演示密码', data.users.map((u) => u.password), ['demo1234', 'demo1234']);
check('U10001 订单', idsOf('U10001'), ['1001', '1002', '1003', '1005', '1010']);
check('U10002 订单', idsOf('U10002'), ['1004', '1006', '1007', '1008', '1009']);
check('1001 有运费险', byId('1001').has_freight_insurance, true);
check('1002 有运费险', byId('1002').has_freight_insurance, true);
check('1003 无运费险', byId('1003').has_freight_insurance, false);
check('1009 订单已退款', byId('1009').status, '已退款');
check('1008 商品售后中', byId('1008').items[0].after_sales_status, '售后中');
check('全部商品有品类', data.orders.every((o) => o.items.every((i) => i.category)), true);
check('品类映射', data.orders.flatMap((o) => o.items.map((i) => i.name + ':' + i.category)), [
  '蓝色卫衣:服饰', '灰色短裤:服饰', '无线耳机:数码', '保温杯:家居', '运动鞋:鞋',
  '双肩包:箱包', '台灯:家居', '机械键盘:数码', '条纹衬衫:服饰', '棒球帽:服饰', '蓝色卫衣:服饰',
]);
check('场景数 13', scenarios.length, 13);
check('U10001 场景', scenarios.filter((s) => s.user_id === 'U10001').map((s) => s.no), [1, 2, 3, 4, 6, 11, 12, 13]);
check('U10002 场景', scenarios.filter((s) => s.user_id === 'U10002').map((s) => s.no), [5, 7, 8, 9, 10]);

// data.js 与 backend/data/mock-orders.json 同步（原型用 emoji，省略 image 字段）
function withoutImages(orders) {
  return orders.map((o) => ({
    ...o,
    items: o.items.map((i) => {
      const { image, ...rest } = i;
      return rest;
    }),
  }));
}
check('用户与 JSON 一致', data.users, jsonData.users);
check('订单与 JSON 一致', data.orders, withoutImages(jsonData.orders));

if (failures.length) {
  console.error(`\n✗ ${failures.length} 条失败，${passed} 条通过\n`);
  failures.forEach((f) => console.error('  - ' + f));
  process.exit(1);
}
console.log(`✓ 全部通过：${passed} 条断言`);
