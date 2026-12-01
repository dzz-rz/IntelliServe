/**
 * 售后对话的纯逻辑层：意图识别 / 订单商品定位 / 资格判断。
 * 不依赖 DOM，可在浏览器与 Node 中同时运行，便于直接跑断言。
 */
(function (root, factory) {
  const api = factory();
  root.AfterSalesEngine = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  const ALIASES = {
    蓝色卫衣: ['蓝色卫衣', '卫衣'],
    灰色短裤: ['灰色短裤', '短裤'],
    无线耳机: ['无线耳机', '耳机'],
    保温杯: ['保温杯', '水杯', '杯子'],
    运动鞋: ['运动鞋', '鞋子', '运动鞋'],
    双肩包: ['双肩包', '背包'],
    台灯: ['台灯', '灯'],
    机械键盘: ['机械键盘', '键盘'],
    条纹衬衫: ['条纹衬衫', '衬衫'],
    棒球帽: ['棒球帽', '帽子', '帽'],
  };

  const REASONS = ['7天无理由', '质量问题', '尺寸不合适', '发错货', '其他'];

  /** 品类与同义词映射（Q8） */
  const CATEGORY_SYNONYMS = [
    ['服饰', ['服饰', '衣服', '服装']],
    ['鞋', ['鞋', '鞋子']],
    ['箱包', ['箱包', '背包', '包']],
    ['数码', ['数码', '电子']],
    ['家居', ['家居', '生活用品']],
  ];

  const STATUS_KIND = {
    已签收: 'ok',
    已完成: 'ok',
    未发货: 'info',
    在途: 'info',
    已取消: 'muted',
    待支付: 'warn',
    已退款: 'ok',
  };

  function parseDate(value) {
    if (!value) return null;
    const m = String(value).match(/(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?/);
    if (!m) return null;
    return new Date(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0));
  }

  function dateOnly(d) {
    return new Date(d.getFullYear(), d.getMonth(), d.getDate());
  }

  function formatMoney(n) {
    return '¥' + Number(n || 0).toFixed(2);
  }

  function createEngine(orders, referenceDate) {
    const REF = parseDate(referenceDate) || new Date();

    function daysSinceSigned(order) {
      const signed = parseDate(order && order.signed_at);
      if (!signed) return null;
      const diff = dateOnly(REF).getTime() - dateOnly(signed).getTime();
      return Math.round(diff / 86400000);
    }

    function findByOrderId(orderId) {
      return orders.find((o) => o.order_id === String(orderId)) || null;
    }

    function extractOrderId(text) {
      const matches = String(text || '').match(/10\d{2}/g) || [];
      for (const id of matches) {
        if (findByOrderId(id)) return id;
      }
      return null;
    }

    function findProducts(text) {
      const t = String(text || '');
      const hits = [];
      const seen = new Set();
      for (const order of orders) {
        for (const item of order.items) {
          const aliases = ALIASES[item.name] || [item.name];
          if (aliases.some((a) => t.includes(a))) {
            const key = order.order_id + '/' + item.item_id;
            if (!seen.has(key)) {
              seen.add(key);
              hits.push({ order, item });
            }
          }
        }
      }
      return hits;
    }

    function resolveCategory(text) {
      const t = String(text || '');
      for (const [category, words] of CATEGORY_SYNONYMS) {
        if (words.some((w) => t.includes(w))) return category;
      }
      return null;
    }

    function findProductsByCategory(category) {
      const hits = [];
      for (const order of orders) {
        for (const item of order.items) {
          if (item.category === category) hits.push({ order, item });
        }
      }
      return hits;
    }

    /**
     * 待品类澄清状态下，判断这一轮输入该怎么处理。
     * 明确的查询 / FAQ / 恢复不能被当成品类回答；裸商品名 / 订单号仍按售后目标处理。
     */
    function classifyPendingCategoryInput(text) {
      const t = String(text || '').trim();
      const intent = detectIntent(t);
      if (intent === 'faq') return { kind: 'faq' };
      if (intent === 'resume') return { kind: 'resume' };

      const explicitQuery = /(查一下|查下|查询|查订单|到哪|在哪|物流|快递|进度|状态)/.test(t);
      if (intent === 'query' && explicitQuery) return { kind: 'query' };

      const r = resolveTargets(t);
      if (r.targets.length) return { kind: 'target', targets: r.targets };
      if (intent === 'query') return { kind: 'query' };

      const category = resolveCategory(t);
      if (category) return { kind: 'category', category };
      return { kind: 'other' };
    }

    /** 首轮售后请求的计划：目标 / 候选 / 品类 / 没找到 / 问品类 */
    function planAfterSales(text) {
      const r = resolveTargets(text);
      if (r.targets.length) {
        return r.targets.length > 1
          ? { action: 'candidate', targets: r.targets }
          : { action: 'target', targets: r.targets };
      }
      if (/10\d{2}/.test(String(text || ''))) return { action: 'not-found' };
      const category = resolveCategory(text);
      if (category) return { action: 'category', category };
      return { action: 'ask-category' };
    }

    function detectIntent(text) {
      const t = String(text || '').trim();
      if (!t) return 'unknown';
      const strongAction = /(我要退|我想退|想退|能退吗|可以退|申请退|帮我退|退一下|退掉|退那件|不要了|不想要|取消订单)/.test(t);
      const querySignal = /(进度|到哪|在哪|状态|查|物流|快递|订单|单号|10\d{2})/.test(t);

      if (/(回到|恢复|返回|继续).{0,4}(上一个|上个|刚才)|上一个(问题|任务)|回到刚才|继续刚才/.test(t)) {
        return 'resume';
      }
      // FAQ 关键词优先于订单号：例如「订单1001的运费谁出」应读取该订单运费险
      if (/(运费|邮费|谁出|多久到账|几天到账|到账时间|退货地址|寄回地址|时效|怎么寄)/.test(t)) {
        return 'faq';
      }
      if (querySignal && !strongAction) return 'query';
      if (/(退款|退钱)/.test(t)) return 'refund';
      if (/(退货|退掉|退一下|退那件|我要退|想退|能退|可以退|寄回|退回去|退了|^退)/.test(t)) return 'return';
      if (/(订单|物流|快递|包裹|10\d{2})/.test(t)) return 'query';
      if (/(不要了|不想要|取消订单|申请退)/.test(t)) return 'refund';
      return 'unknown';
    }

    function resolveTargets(text) {
      const orderId = extractOrderId(text);
      const products = findProducts(text);
      if (orderId) {
        const order = findByOrderId(orderId);
        const inOrder = products.filter((p) => p.order.order_id === orderId);
        const items = inOrder.length ? inOrder.map((p) => p.item) : order.items;
        return { orderId, order, targets: items.map((item) => ({ order, item })), byOrder: true };
      }
      if (products.length) {
        return { orderId: null, order: null, targets: products, byOrder: false };
      }
      return { orderId: null, order: null, targets: [], byOrder: false };
    }

    function evaluate(order, item) {
      if (!order) return { route: 'none', reason: 'unsupported' };
      if (order.status === '已取消') return { route: 'none', reason: 'cancelled' };
      if (order.status === '待支付') return { route: 'none', reason: 'unpaid' };
      if (order.status === '已退款') return { route: 'none', reason: 'refunded' };
      if (item && item.after_sales_status === '售后中') return { route: 'none', reason: 'in_service' };
      if (item && item.after_sales_status === '已退款') return { route: 'none', reason: 'refunded' };
      if (order.status === '未发货' || order.status === '在途') return { route: 'refund', reason: null };
      if (order.status === '已签收' || order.status === '已完成') {
        const days = daysSinceSigned(order);
        if (days !== null && days > 7) return { route: 'none', reason: 'expired', days };
        return { route: 'return', reason: null, days };
      }
      return { route: 'none', reason: 'unsupported' };
    }

    return {
      orders,
      referenceDate: REF,
      daysSinceSigned,
      extractOrderId,
      findProducts,
      resolveCategory,
      findProductsByCategory,
      classifyPendingCategoryInput,
      planAfterSales,
      detectIntent,
      resolveTargets,
      evaluate,
      findByOrderId,
      formatMoney,
    };
  }

  return { createEngine, REASONS, STATUS_KIND, formatMoney, parseDate };
});
