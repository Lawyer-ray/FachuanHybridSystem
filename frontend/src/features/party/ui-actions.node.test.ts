/**
 * 当事人域的 UI 动作（`ui-actions.ts`）—— 三条动作都只**广播一个窗口事件**、不碰数据。
 *
 * 为什么这几条必须钉住：
 * 1. `detail` 是模型看到的唯一一句话。写成「已新建当事人」会把「弹窗开了」汇报成既成事实，
 *    模型就会对律师说档案已经建好了。所以每条的文案都要断言到「还没落库」这一层。
 * 2. id 守卫挡的是灰度期旧前端 / 经过一轮 JSON 往返的参数（`1` 与 `"1"` 的区别），
 *    不是「模型乱填」——registry 已经拦了那一种。
 * 3. 两条 `open-*` 动作只差「开哪扇门」，参数校验与失败分类必须一模一样：分开写迟早
 *    出现「改了一条的校验、另一条没改」。
 *
 * `execute` 的返回类型是 `UiToolOutcome | Promise<UiToolOutcome>`，所以用 `run()` 统一
 * await 成值再窄化——否则每个用例都要写一遍 `await Promise.resolve(...)`。
 */

import { describe, expect, it, vi } from "vitest";

import type {
  PageUiAction,
  UiActionRequest,
  UiToolOutcome,
  UiToolPorts,
} from "@/features/copilot/ui-tools/contract";

import {
  PARTY_UI_ACTION_EVENT,
  partyActionFromRequest,
  uiActions,
} from "./ui-actions";

/** 端口桩：这三条动作只用 `dispatch`，其余按契约补齐 */
function makePorts(): UiToolPorts {
  return {
    navigate: vi.fn(),
    currentPath: vi.fn(() => "/clients"),
    toast: vi.fn(),
    dispatch: vi.fn(),
    openCopilot: vi.fn(),
  };
}

/** 按名字取那一条；缺了就在这炸，不让每条用例各自 `find` 一遍 */
function action(name: string): PageUiAction {
  const found = uiActions.find((entry) => entry.action === name);
  if (!found) throw new Error(`uiActions 里没有 ${name}`);
  return found;
}

/** 跑一条动作，同时把端口桩交回来（要断言 dispatch 收到了什么） */
async function run(
  name: string,
  args: Record<string, unknown> = {},
): Promise<{ outcome: UiToolOutcome; ports: UiToolPorts }> {
  const ports = makePorts();
  const outcome = await Promise.resolve(action(name).execute(args, ports));
  return { outcome, ports };
}

/** 队列里的请求帧：`partyActionFromRequest` 只读 `action` 与 `args`，其余按契约补齐 */
function req(
  actionName: string,
  args: Record<string, unknown>,
): UiActionRequest {
  return { callId: "c1", action: actionName, args, route: null };
}

describe("当事人 UI 动作清单", () => {
  it("清单里就是这三条，没有多的", () => {
    expect(uiActions.map((entry) => entry.action)).toEqual([
      "ui_party_open_create",
      "ui_party_open_preview",
      "ui_party_open_share_link",
    ]);
  });

  it("建档：广播 open-create（不带 id），文案明确说「表单还没填、也没有落库」", async () => {
    const { outcome, ports } = await run("ui_party_open_create");

    expect(ports.dispatch).toHaveBeenCalledWith(PARTY_UI_ACTION_EVENT, {
      action: "open-create",
    });
    expect(outcome.ok).toBe(true);
    if (outcome.ok) {
      expect(outcome.detail).toContain("建档弹窗");
      expect(outcome.detail).toContain("还没填");
      expect(outcome.detail).toContain("没有落库");
    }
  });
});

describe("针对某个当事人的两条动作（open-preview / open-share-link）", () => {
  it.each([
    ["ui_party_open_preview", "open-preview"],
    ["ui_party_open_share_link", "open-share-link"],
  ])("%s：合法 id 广播 %s 并带上 id", async (tool, kind) => {
    const { outcome, ports } = await run(tool, { id: 7 });

    expect(ports.dispatch).toHaveBeenCalledWith(PARTY_UI_ACTION_EVENT, {
      action: kind,
      id: 7,
    });
    expect(outcome.ok).toBe(true);
    if (outcome.ok) expect(outcome.detail).toContain("#7");
  });

  it("补料链接：文案必须说明「链接还没生成」，否则模型会汇报成已发送", async () => {
    const { outcome } = await run("ui_party_open_share_link", { id: 3 });
    expect(outcome.ok).toBe(true);
    if (outcome.ok) {
      expect(outcome.detail).toContain("链接还没生成");
      expect(outcome.detail).toContain("等律师点生成");
    }
  });

  // 守卫的形状：正整数才算数。字符串 "7"、0、负数、小数、缺失、null 全部拒
  it.each([
    ["缺 id", {}],
    ['字符串 "7"', { id: "7" }],
    ["0", { id: 0 }],
    ["负数", { id: -1 }],
    ["小数", { id: 1.5 }],
    ["null", { id: null }],
    ["NaN", { id: Number.NaN }],
  ])("%s → invalid_args，且一次都不广播", async (_label, args) => {
    const { outcome, ports } = await run("ui_party_open_preview", args);

    expect(outcome.ok).toBe(false);
    if (!outcome.ok) {
      expect(outcome.code).toBe("invalid_args");
      expect(outcome.message).toContain("要正整数");
    }
    expect(ports.dispatch).not.toHaveBeenCalled();
  });

  it("两条动作的失败文案同源（改一条不能漏另一条）", async () => {
    const preview = await run("ui_party_open_preview", { id: 0 });
    const share = await run("ui_party_open_share_link", { id: 0 });

    expect(preview.outcome.ok).toBe(false);
    expect(share.outcome.ok).toBe(false);
    if (!preview.outcome.ok && !share.outcome.ok) {
      expect(preview.outcome.code).toBe(share.outcome.code);
      expect(preview.outcome.message).toBe(share.outcome.message);
    }
  });
});

describe("队列载荷 → 页面事件 detail（partyActionFromRequest）", () => {
  it.each([
    ["ui_party_open_create", "open-create"],
    ["ui_party_open_preview", "open-preview"],
    ["ui_party_open_share_link", "open-share-link"],
  ])("%s → %s", (tool, kind) => {
    expect(partyActionFromRequest(req(tool, {}))?.action).toBe(kind);
  });

  it("本来就不属于本页的动作返回 null（队列里可能有别人的）", () => {
    expect(
      partyActionFromRequest(req("ui_workbench_open_phase", {})),
    ).toBeNull();
  });

  it("合法 id 照抄；不合法的 id 直接丢掉而不是原样传给页面", () => {
    expect(
      partyActionFromRequest(req("ui_party_open_preview", { id: 12 })),
    ).toEqual({
      action: "open-preview",
      id: 12,
    });
    expect(
      partyActionFromRequest(req("ui_party_open_preview", { id: "12" })),
    ).toEqual({
      action: "open-preview",
    });
    expect(partyActionFromRequest(req("ui_party_open_preview", {}))).toEqual({
      action: "open-preview",
    });
  });
});
