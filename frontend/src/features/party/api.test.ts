/**
 * 当事人库**唯一的数据出口**（`features/party/api.ts`）。
 *
 * 为什么值得钉：
 * 1. 路径。这个文件的头注释写着「此前同一件事散在 4 处…改成一处才不会再漂」——
 *    一旦有人把 `clients/${id}/co-parties` 拼成 `co-parties?client_id=`，类型检查照样过、
 *    mock 掉 api 的组件测试也照样绿（它们根本不看 URL），只有真机上 404。
 *    所以这里断言的是**拼出来的 URL 本身**。
 * 2. `toQuery` 的「空值不下发」。后端默认序是 `updated_desc`，如果前端把默认值也写进
 *    查询串，地址栏与请求就会各有一套默认，改一边忘一边的表现是「分享出去的链接顺序不对」。
 *
 * `@/lib/api` 被整块替掉：node 单测不该发网络请求，也证不了「到底调了谁」。
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

import type { PartyListFilter } from "./types";

const h = vi.hoisted(() => {
  const calls: Array<{ method: string; path: string; opts?: unknown }> = [];
  const make = (method: string) => (path: string, opts?: unknown) => {
    calls.push({ method, path, opts });
    return { json: async () => ({ ok: true }) };
  };
  return {
    calls,
    factory: () => ({
      get: make("GET"),
      post: make("POST"),
      put: make("PUT"),
      delete: make("DELETE"),
    }),
  };
});

vi.mock("@/lib/api", () => ({ createApiClient: h.factory }));

/** 取第 n 条记录（`noUncheckedIndexedAccess` 下要显式收窄成非 undefined） */
function req(n = 0): { method: string; path: string; opts?: unknown } {
  const call = calls[n];
  if (!call) throw new Error(`没有记录到第 ${n} 个请求`);
  return call;
}

/** 该次请求的 searchParams */
function paramsOf(n = 0): Record<string, string> {
  return ((req(n).opts ?? {}) as { searchParams?: Record<string, string> }).searchParams ?? {};
}

const api = await import("./api");
const { calls } = h;

/** 一份「什么都没筛」的基线，用例只改自己关心的字段 */
function baseFilter(over: Partial<PartyListFilter> = {}): PartyListFilter {
  return {
    page: 1,
    pageSize: 50,
    sort: "updated_desc",
    keyword: "",
    side: "all",
    clientType: "all",
    hasCases: false,
    onlyDuplicates: false,
    ...over,
  } as PartyListFilter;
}

beforeEach(() => {
  calls.length = 0;
});

describe("toQuery：空值一律不下发", () => {
  it("默认筛选只发分页两个参数（sort 默认序不进请求）", () => {
    expect(api.toQuery(baseFilter())).toEqual({ page: "1", page_size: "50" });
  });

  it("sort 非默认才下发", () => {
    expect(
      api.toQuery(baseFilter({ sort: "name_asc" as PartyListFilter["sort"] })),
    ).toMatchObject({
      sort: "name_asc",
    });
  });

  it("keyword 去掉首尾空格；纯空格视为没有", () => {
    expect(api.toQuery(baseFilter({ keyword: "  张三  " }))).toMatchObject({
      keyword: "张三",
    });
    expect(api.toQuery(baseFilter({ keyword: "   " }))).not.toHaveProperty(
      "keyword",
    );
  });

  it("side / client_type 只在非 all 时下发", () => {
    expect(
      api.toQuery(baseFilter({ side: "ours" as PartyListFilter["side"] })),
    ).toMatchObject({ side: "ours" });
    expect(
      api.toQuery(baseFilter({ side: "ours" as PartyListFilter["side"] })),
    ).not.toHaveProperty("client_type");
  });

  it('两个布尔开关下发的字面量是 "true"（后端按字符串解析）', () => {
    const q = api.toQuery(baseFilter({ hasCases: true, onlyDuplicates: true }));
    expect(q.has_cases).toBe("true");
    expect(q.duplicates).toBe("true");
  });
});

describe("路径必须与后端 router 逐字对齐（前缀单数 client / 路径段复数 clients）", () => {
  it("库列表：GET clients/paged，且带上 toQuery 的结果", () => {
    void api.listParties(baseFilter({ keyword: "李四" }));
    expect(calls[0]).toMatchObject({ method: "GET", path: "clients/paged" });
    expect(
      paramsOf(),
    ).toMatchObject({
      keyword: "李四",
    });
  });

  it("详情 / 改档 / 建档", () => {
    void api.getParty(9);
    void api.updateParty(9, { name: "张三" });
    void api.createParty({ name: "张三" } as never);

    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      "GET clients/9",
      "PUT clients/9",
      "POST clients",
    ]);
  });

  it("关联影响面 / 对手方 / 历史（三个子资源各是独立的段）", () => {
    void api.getPartyRelations(9);
    void api.listCoParties(9);
    void api.getPartyHistory(9);

    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      "GET clients/9/relations",
      "GET clients/9/co-parties",
      "GET clients/9/history",
    ]);
    expect(
      paramsOf(2),
    ).toEqual({
      page: "1",
      page_size: "20",
    });
  });

  it("财产线索：列表/新建挂在当事人下，改删挂在线索自己下", () => {
    void api.listPropertyClues(9);
    void api.createPropertyClue(9, { clueType: "bank" } as never);
    void api.updatePropertyClue(31, { content: "x" } as never);
    void api.deletePropertyClue(31);

    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      "GET clients/9/property-clues",
      "POST clients/9/property-clues",
      "PUT property-clues/31",
      "DELETE property-clues/31",
    ]);
  });

  it("附件与证件删除（顶层资源，不再带当事人 id）", () => {
    void api.deleteClueAttachment(5);
    void api.deleteIdentityDoc(6);

    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      "DELETE property-clue-attachments/5",
      "DELETE identity-docs/6",
    ]);
  });

  it("线索正文模板按类型查", () => {
    void api.getPropertyClueTemplate("bank");
    expect(calls[0]).toMatchObject({
      method: "GET",
      path: "property-clues/content-template",
    });
    expect(
      paramsOf(),
    ).toEqual({
      clue_type: "bank",
    });
  });
});
