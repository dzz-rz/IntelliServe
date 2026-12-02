/** 文档第 10 节「演示验收场景」，点击即注入一条顾客发言 */
(function (root) {
  const SCENARIOS = [
    {
      no: 1,
      user_id: 'U10001',
      title: '1001 退蓝色卫衣',
      text: '我要退订单 1001 的蓝色卫衣',
      note: '选原因 → 面单 → 我已寄出 → 5 秒后已退款',
    },
    {
      no: 2,
      user_id: 'U10001',
      title: '1001 退灰色短裤',
      text: '退一下订单 1001 的灰色短裤',
      note: '同订单多商品，一次只退一件',
    },
    {
      no: 3,
      user_id: 'U10001',
      title: '1002 已完成订单退货',
      text: '我要退无线耳机',
      note: '已完成订单也可退',
    },
    {
      no: 4,
      user_id: 'U10001',
      title: '1003 签收超 7 天',
      text: '我要退保温杯',
      note: '提示超期，不出确认卡',
    },
    {
      no: 5,
      user_id: 'U10002',
      title: '1004 未发货直接退款',
      text: '运动鞋不要了，退款',
      note: '确认后立即已退款，无面单',
    },
    {
      no: 6,
      user_id: 'U10001',
      title: '1005 在途直接退款',
      text: '双肩包我要退款',
      note: '说“退款”走退款，说“退货”也走退款',
    },
    {
      no: 7,
      user_id: 'U10002',
      title: '1006 已取消',
      text: '台灯我要退款',
      note: '兜底话术，不出卡',
    },
    {
      no: 8,
      user_id: 'U10002',
      title: '1007 待支付',
      text: '机械键盘能退吗',
      note: '提示先完成支付',
    },
    {
      no: 9,
      user_id: 'U10002',
      title: '1008 售后中',
      text: '退条纹衬衫',
      note: '不能重复发起',
    },
    {
      no: 10,
      user_id: 'U10002',
      title: '1009 已退款',
      text: '棒球帽退一下',
      note: '提示已退款',
    },
    {
      no: 11,
      user_id: 'U10001',
      title: '1010 与 1001 同名',
      text: '退蓝色卫衣',
      note: '两笔订单同名 → 出现候选列表',
    },
    {
      no: 12,
      user_id: 'U10001',
      title: '退货中插问物流',
      text: '我要退订单 1001 的蓝色卫衣',
      note: '再点右侧订单 1005，然后点“回到上一个问题”',
    },
    {
      no: 13,
      user_id: 'U10001',
      title: '两个任务挂起后恢复',
      text: '我要退订单 1001 的蓝色卫衣',
      note: '再发“退灰色短裤”→ 回到上一个问题 → 任务列表',
    },
  ];

  root.SCENARIOS = SCENARIOS;
  if (typeof module !== 'undefined' && module.exports) module.exports = SCENARIOS;
})(typeof globalThis !== 'undefined' ? globalThis : this);
