// @vitest-environment jsdom
/**
 * 「办理」抽屉里的异步会话通用件。
 *
 * 它只做一件事：把后端三种回包形状摊平成 `{sessionId, text}` 并轮询到终态。
 * 锁的正是那两条纪律：**终态判据要宽松**（各域 status 词表不一致）、
 * **同一时间只跑一件**（新动作顶掉旧会话，别人的进度不长在我这一行）。
 */
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useActionSession } from "./use-action-session";

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("useActionSession", () => {
  it("同步完成的动作不轮询：直接显示后端原话", async () => {
    const probe = vi.fn();
    const { result } = renderHook(() => useActionSession());

    await act(async () => {
      await result.current.run(
        "archive",
        async () => ({ text: "已归档", done: true }),
        probe,
      );
    });

    expect(result.current.statusOf("archive")).toEqual({
      text: "已归档",
      running: false,
    });
    expect(probe).not.toHaveBeenCalled();
  });

  it("有 sessionId 时轮询，转到终态就停", async () => {
    const probe = vi
      .fn()
      .mockResolvedValueOnce({ status: "running", message: "执行中" })
      .mockResolvedValueOnce({ status: "completed", message: "立案成功" });

    const { result } = renderHook(() => useActionSession());

    await act(async () => {
      await result.current.run(
        "filing",
        async () => ({ sessionId: 7, text: "已提交" }),
        probe,
      );
    });
    expect(result.current.statusOf("filing")).toEqual({
      text: "已提交",
      running: true,
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });

    // 文案格式是「状态 · 说明」，这里只关心状态词与 running
    expect(result.current.statusOf("filing")?.running).toBe(true);
    expect(result.current.statusOf("filing")?.text).toContain("执行中");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(result.current.statusOf("filing")?.running).toBe(false);
    expect(result.current.statusOf("filing")?.text).toContain("立案成功");
  });

  it("终态判据宽松：`cancelled` 也算终态，不再每 3 秒问一次", async () => {
    const probe = vi.fn().mockResolvedValue({ status: "cancelled" });

    const { result } = renderHook(() => useActionSession());
    await act(async () => {
      await result.current.run("oa", async () => ({ sessionId: 1 }), probe);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });

    expect(result.current.statusOf("oa")?.running).toBe(false);
    const callsAfterFirstTick = probe.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000);
    });
    expect(probe.mock.calls.length).toBe(callsAfterFirstTick);
  });

  it("轮询抛错：贴后端原话并停止", async () => {
    const probe = vi.fn().mockRejectedValue(new Error("网络断了"));

    const { result } = renderHook(() => useActionSession());
    await act(async () => {
      await result.current.run("filing", async () => ({ sessionId: 2 }), probe);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });

    expect(result.current.statusOf("filing")).toEqual({
      text: "网络断了",
      running: false,
    });
  });

  it("发起失败：用调用点给的兜底话，且不轮询", async () => {
    const probe = vi.fn();
    const { result } = renderHook(() => useActionSession());

    await act(async () => {
      await result.current.run(
        "filing",
        async () => Promise.reject(new Error("")),
        probe,
        "提交失败",
      );
    });

    expect(result.current.statusOf("filing")).toEqual({
      text: "提交失败",
      running: false,
    });
    expect(probe).not.toHaveBeenCalled();
  });

  it("轮询到上限：必须复位 running（不得留下永久转圈 + 永久禁点）", async () => {
    // 回归锚点（2026-12-02 立案会话 112）：后端线程被 --reload 杀掉后会话永远
    // in_progress，这里以前只 clearInterval 不写状态，于是按钮永久 disabled。
    const probe = vi.fn().mockResolvedValue({ status: "in_progress" });

    const { result } = renderHook(() => useActionSession());
    await act(async () => {
      await result.current.run(
        "oa",
        async () => ({ sessionId: 9, text: "执行中" }),
        probe,
      );
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000 * 452);
    });

    const run = result.current.statusOf("oa");
    expect(run?.running).toBe(false);
    // 文案里必须说清「可能还在执行」与「怎么继续看」，不能只给一个「超时」
    expect(run?.text).toContain("没拿到结果");
    expect(run?.text).toContain("刷新页面");

    // 到上限后不再继续问了
    const callsAtCap = probe.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(probe.mock.calls.length).toBe(callsAtCap);
  });

  it("同一时间只跑一件：新 key 顶掉旧会话，旧 key 查不到状态", async () => {
    const { result } = renderHook(() => useActionSession());

    await act(async () => {
      await result.current.run(
        "a",
        async () => ({ text: "a 完成", done: true }),
        vi.fn(),
      );
    });
    await act(async () => {
      await result.current.run(
        "b",
        async () => ({ text: "b 完成", done: true }),
        vi.fn(),
      );
    });

    expect(result.current.statusOf("a")).toBeNull();
    expect(result.current.statusOf("b")).toEqual({
      text: "b 完成",
      running: false,
    });
  });
});
