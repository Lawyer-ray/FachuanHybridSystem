/**
 * 企业查询链路（`searchCompanies` / `prefillCompany` / `createClient`）。
 *
 * 这里钉的不是返回值，而是**三个容易被悄悄改掉的请求参数**——它们每一个都有代价可查：
 *
 * | 参数 | 去掉之后的症状 |
 * |---|---|
 * | `retry: 0` | ky 默认对 5xx 重试 2 次；背后是 MCP 调企查查（单次 30s），一次失败就是 **90 秒静默等待**，律师只看到转圈 |
 * | `timeout: 45s` | 退回 ky 默认 10s，比后端 provider 超时（30s）还短 → **替后端提前放弃**，真实原因被换成通用超时提示 |
 * | `provider` 缺省值 | 后端不知道查哪家，或前端把「用户选的」和「默认的」混成两套默认 |
 *
 * 这三条都写进了实现处的注释，但注释拦不住改动；断言拦得住。
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => {
  const calls: Array<{ method: string; path: string; opts?: unknown }> = [];
  let payload: unknown = { items: [] };
  const make = (method: string) => (path: string, opts?: unknown) => {
    calls.push({ method, path, opts });
    return { json: async () => payload };
  };
  return {
    calls,
    setPayload: (p: unknown) => {
      payload = p;
    },
    factory: () => ({
      get: make("GET"),
      post: make("POST"),
      put: make("PUT"),
      delete: make("DELETE"),
    }),
  };
});

vi.mock("@/lib/api", () => ({ createApiClient: h.factory }));

const mod = await import("./enterprise-lookup");
const { calls } = h;

/** 取第 n 条记录；类型上不是 undefined（noUncheckedIndexedAccess 下要显式收窄） */
function req(n = 0): { method: string; path: string; opts?: unknown } {
  const call = calls[n];
  if (!call) throw new Error(`没有记录到第 ${n} 个请求`);
  return call;
}

/** 该次请求的 opts（测试关心的是 retry / timeout / searchParams） */
function optsOf(n = 0): Opts {
  return (req(n).opts ?? {}) as Opts;
}

type Opts = {
  searchParams?: Record<string, string>;
  retry?: number;
  timeout?: number;
};

beforeEach(() => {
  calls.length = 0;
  h.setPayload({ items: [] });
});

describe("searchCompanies", () => {
  it("空关键词直接返回 []，一次请求都不发（避免把全网企业都拉回来）", async () => {
    await expect(mod.searchCompanies("")).resolves.toEqual([]);
    await expect(mod.searchCompanies("   ")).resolves.toEqual([]);
    expect(calls).toHaveLength(0);
  });

  it("关键词去首尾空格，provider 缺省 qichacha，limit 固定 8", async () => {
    await mod.searchCompanies("  测试关键词 ");
    expect(req()).toMatchObject({
      method: "GET",
      path: "clients/enterprise/search",
    });
    expect(optsOf().searchParams).toEqual({
      keyword: "测试关键词",
      limit: "8",
      provider: "qichacha",
    });
  });

  it("显式 provider 覆盖默认值", async () => {
    await mod.searchCompanies("测试关键词", { provider: "tianyancha" });
    expect(optsOf().searchParams?.provider).toBe("tianyancha");
  });

  it("不重试且超时 45s（否则一次 5xx 会静默等 90 秒、或比后端先放弃）", async () => {
    await mod.searchCompanies("测试关键词");
    const opts = optsOf();
    expect(opts.retry).toBe(0);
    expect(opts.timeout).toBe(45_000);
  });

  it("后端没给 items 时返回空数组而不是 undefined（调用方直接 .map）", async () => {
    h.setPayload({});
    await expect(mod.searchCompanies("测试关键词")).resolves.toEqual([]);
  });

  it("原样透传 signal（切页时要能取消在途请求）", async () => {
    const ac = new AbortController();
    await mod.searchCompanies("测试关键词", { signal: ac.signal });
    expect((req().opts as { signal?: AbortSignal }).signal).toBe(ac.signal);
  });
});

describe("prefillCompany", () => {
  it("company_id + 默认 provider，同样不重试、超时 45s", async () => {
    h.setPayload({ name: "测试关键词" });
    await mod.prefillCompany("cid-123");

    expect(req()).toMatchObject({
      method: "GET",
      path: "clients/enterprise/prefill",
    });
    expect(optsOf().searchParams).toEqual({
      company_id: "cid-123",
      provider: "qichacha",
    });
    expect(optsOf().retry).toBe(0);
    expect(optsOf().timeout).toBe(45_000);
  });
});

describe("createClient", () => {
  it("POST clients，body 原样透传（成功返回 id 用于挂到项目当事人上）", async () => {
    h.setPayload({ id: 42, name: "测试关键词" });
    const input = { name: "测试关键词", client_type: "company" } as never;

    await expect(mod.createClient(input)).resolves.toEqual({
      id: 42,
      name: "测试关键词",
    });
    expect(req()).toMatchObject({ method: "POST", path: "clients" });
    expect((req().opts as { json?: unknown }).json).toBe(input);
  });
});

describe("enrichParties", () => {
  it("POST clients/enterprise/enrich-parties：body 带 parties，超时 60s、retry 0", async () => {
    h.setPayload({ provider: "qichacha", items: [], total: 0 });
    await mod.enrichParties([{ name: "测试企业", entity_type: "legal", credit_code: "TESTCODE" }]);

    expect(req()).toMatchObject({ method: "POST", path: "clients/enterprise/enrich-parties" });
    const opts = req().opts as { json?: unknown; retry?: number; timeout?: number };
    expect(opts.json).toEqual({ parties: [{ name: "测试企业", entity_type: "legal", credit_code: "TESTCODE" }] });
    expect(opts.retry).toBe(0);
    expect(opts.timeout).toBe(60_000);
  });

  it("传了 provider 才放进 body", async () => {
    h.setPayload({ provider: "tianyancha", items: [], total: 0 });
    await mod.enrichParties([{ name: "测试企业" }], { provider: "tianyancha" });
    expect((req().opts as { json?: unknown }).json).toEqual({
      parties: [{ name: "测试企业" }],
      provider: "tianyancha",
    });
  });
});

describe("约定表", () => {
  it("默认 provider 必须在白名单里（否则界面上选了也没人认）", () => {
    const values = mod.ENTERPRISE_PROVIDERS.map((p) => p.value) as string[];
    expect(values).toContain(mod.DEFAULT_ENTERPRISE_PROVIDER);
  });
});
