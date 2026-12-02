/**
 * 订单 store：右栏「我的订单」的分页列表与刷新状态。
 *
 * 约束：
 * - 首屏加载 20 条；「加载更多」追加下一页；
 * - 任务完成或确认退款后调用 refresh()，重拉已加载的所有页，避免第 2 页之后的订单状态滞后；
 * - 错误只展示文案，不抛出到页面级异常。
 */
import { defineStore } from "pinia";
import { computed, ref } from "vue";

import type { OrderListItem, Page } from "api-types";

import { get } from "@/api/http";

/** 订单右栏每页数量；与 API 默认 page_size 保持一致。 */
const ORDERS_PAGE_SIZE = 20;

export const useOrdersStore = defineStore("orders", () => {
  const items = ref<OrderListItem[]>([]);
  /** 当前用户订单总数；用于判断是否还有下一页。 */
  const total = ref(0);
  /** 已加载到的页码；从 1 开始。 */
  const page = ref(1);
  /** 首屏或加载更多请求进行中。 */
  const loading = ref(false);
  /** 后台刷新进行中；与 loading 分开，避免刷新时闪骨架屏。 */
  const refreshing = ref(false);
  /** 最近一次请求失败的展示文案；成功时清空。 */
  const error = ref("");
  /** 是否已完成过至少一次首屏请求。 */
  const loaded = ref(false);

  const hasMore = computed<boolean>(() => items.value.length < total.value);

  /**
   * 请求指定页的订单列表。
   *
   * @param targetPage 目标页码，从 1 开始。
   * @returns 后端分页结果。
   */
  async function fetchPage(targetPage: number): Promise<Page<OrderListItem>> {
    return get<Page<OrderListItem>>(
      `/api/v1/orders?page=${targetPage}&page_size=${ORDERS_PAGE_SIZE}`,
    );
  }

  /** 加载第一页；成功后替换列表并记录总数。 */
  async function loadFirstPage(): Promise<void> {
    if (loading.value || refreshing.value) {
      return;
    }
    loading.value = true;
    error.value = "";
    try {
      const data = await fetchPage(1);
      items.value = data.items;
      total.value = data.total;
      page.value = 1;
      loaded.value = true;
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : "订单加载失败";
    } finally {
      loading.value = false;
    }
  }

  /** 追加下一页；没有更多时直接返回。 */
  async function loadMore(): Promise<void> {
    if (loading.value || refreshing.value || !hasMore.value) {
      return;
    }
    loading.value = true;
    error.value = "";
    try {
      const nextPage = page.value + 1;
      const data = await fetchPage(nextPage);
      items.value = [...items.value, ...data.items];
      total.value = data.total;
      page.value = nextPage;
      loaded.value = true;
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : "订单加载失败";
    } finally {
      loading.value = false;
    }
  }

  /**
   * 重拉第 1 页到当前页，保留已加载的分页深度。
   *
   * 若订单总数变小，页码收敛到实际最后一页；`refreshing` 期间不展示骨架屏。
   */
  async function refresh(): Promise<void> {
    if (refreshing.value || loading.value) {
      return;
    }
    refreshing.value = true;
    error.value = "";
    try {
      const lastLoadedPage = Math.max(1, page.value);
      const collected: OrderListItem[] = [];
      let latestTotal = total.value;
      for (let current = 1; current <= lastLoadedPage; current += 1) {
        const data = await fetchPage(current);
        collected.push(...data.items);
        latestTotal = data.total;
        if (data.items.length === 0) {
          break;
        }
      }
      items.value = collected;
      total.value = latestTotal;
      const lastPage = Math.max(1, Math.ceil(latestTotal / ORDERS_PAGE_SIZE));
      page.value = Math.min(lastLoadedPage, lastPage);
      loaded.value = true;
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : "订单刷新失败";
    } finally {
      refreshing.value = false;
    }
  }

  /** 清空列表、分页与加载状态；退出登录或切换账号时调用。 */
  function reset(): void {
    items.value = [];
    total.value = 0;
    page.value = 1;
    loading.value = false;
    refreshing.value = false;
    error.value = "";
    loaded.value = false;
  }

  return {
    items,
    total,
    page,
    loading,
    refreshing,
    error,
    loaded,
    hasMore,
    loadFirstPage,
    loadMore,
    refresh,
    reset,
  };
});
