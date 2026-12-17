import { useCallback, useEffect, useRef, useState } from "react";
import { errMessage } from "@/lib/errors";

/**
 * 「办理」抽屉里的**异步会话**通用件：发起 → 轮询 → 把后端原话贴在行里。
 *
 * ═══ 为什么抽出来 ═══
 * 抽屉里的动作分属四个后端域（一张网立案 / 担保 / 律所 OA / 归档），回包形状
 * 三种：`{session_id, status, message}`、`{id, status, error_message}`、
 * 以及同步直接返回（归档）。放在组件里时每个域都要抄一遍 setInterval + 清理 +
 * 终态判定，四处判定词表必然会漂。这里只做一件事：**把回包摊平成
 * `{sessionId, text}`，其余交给调用点**。
 *
 * ═══ 三条纪律（都是踩过的）═══
 * 1. **终态判据必须宽松**：后端各链路的 status 词表不完全一致
 *    （running / in_progress / completed / failed / cancelled…），所以除了
 *    「出现失败或完成字样」，再加一个轮询上限，免得一个卡死的会话把抽屉钉在原地。
 * 2. **到了上限必须复位 `running`**：只 `clearInterval` 不写状态，按钮会永久
 *    转圈 + 永久禁点，用户连重试的入口都没有（2026-12-02 立案会话 112 的现场：
 *    后端线程被 `--reload` 杀掉，前端就这样挂了 15 分钟没人能重试）。
 * 3. **同一时间只跑一件**：`session` 只有一个槽位（带 key）。这不是省事——
 *    四行同时跑四种浏览器自动化，人根本看不过来谁是谁。
 */

/** 行内运行态：`running` 为真时按钮禁点、行内显示转圈 */
export type ActionRun = { text: string; running: boolean };

/** 发起动作的归一化结果（回包形状差异在调用点摊平，不泄漏到这里） */
export type ActionStarted = {
  /** 有会话 id 才轮询；同步完成的动作（归档）不给 */
  sessionId?: number | null;
  /** 首帧文案：后端已经回了什么就先显示什么，不要先编一句「已提交」 */
  text?: string;
  /** 同步完成（无需轮询） */
  done?: boolean;
};

/** 轮询读回包的形状：只要这几个字段，各域都有或可以没有 */
export type ActionProbeResult = {
  status?: unknown;
  message?: unknown;
  error_message?: unknown;
  success?: unknown;
};

const TERMINAL = /fail|error|cancel|complet|done|success/i;

/**
 * 后端各域的 status 是**英文枚举原值**（`completed` / `in_progress` / `failed`…），
 * 直接拼进界面就是一句英文（截图里那条孤零零的 `completed` 就是这么来的）：
 * 既像系统报错，又会和下面的里程碑结论打架（脚本跑完了 ≠ 卷号已回写）。
 * 这里只做「词表 → 中文」一件事；未收录的词原样透出，不吞掉未知状态。
 */
const STATUS_LABELS: Record<string, string> = {
  completed: "已完成",
  done: "已完成",
  success: "已完成",
  succeeded: "已完成",
  running: "执行中",
  in_progress: "执行中",
  starting: "执行中",
  pending: "排队中",
  queued: "排队中",
  failed: "失败",
  error: "失败",
  cancelled: "已取消",
  canceled: "已取消",
  timeout: "超时",
};

export function statusLabel(v: unknown): string {
  const raw = typeof v === "string" ? v.trim() : "";
  if (!raw) return "";
  return STATUS_LABELS[raw.toLowerCase()] ?? raw;
}
const POLL_INTERVAL_MS = 2000;
/**
 * 轮询上限：450 次 × 2s = **15 分钟**。
 *
 * 以前的 90 次（3 分钟）本身就与实际时长矛盾：律所 OA 建卷一次要跑「SSO 扫码（最长
 * 180 秒）+ 填表 + 上传合同附件」，正常也要几分钟。同一个仓库里另一个轮询入口
 * （`archive/use-archive-checklist.ts`）早就是 450 次，
 * 只有抽屉这一个是 3 分钟——于是「正常在跑」也会被判定超时。
 *
 * 注意「超时」不是判死手段：真死了的会话由后端心跳判死（约 2 分钟）并以 `failed`
 * 回包，这里到上限时只是**诚实地说实话并放开按钮**。
 */
const MAX_TICKS = 450;

/** 到达轮询上限时的文案（`超时` 前缀复用 `STATUS_LABELS.timeout`，不另造词） */
const POLL_EXHAUSTED_TEXT = `${statusLabel("timeout")} · 15 分钟内没拿到结果：任务可能仍在 OA 里执行，刷新页面可继续查看，也可以稍后重试`;

/** 只认字符串：回包字段是 `unknown`，`String({})` 会得到 '[object Object]' 这种垃圾文案 */
function asText(v: unknown): string {
  return typeof v === "string" ? v : "";
}

function readProbe(s: ActionProbeResult): { text: string; done: boolean } {
  const status = asText(s.status);
  const message = asText(s.message) || asText(s.error_message);
  return {
    text:
      [statusLabel(status), message].filter(Boolean).join(" · ") || "运行中…",
    done: TERMINAL.test(status),
  };
}

export function useActionSession() {
  const [session, setSession] = useState<{
    key: string;
    run: ActionRun;
  } | null>(null);
  const timerRef = useRef<number | null>(null);
  /** 世代号：每次发起/停止都 +1，晚到的旧 start/probe 回包比对不上就丢弃 */
  const genRef = useRef(0);
  useEffect(
    () => () => {
      genRef.current += 1;
      if (timerRef.current) window.clearInterval(timerRef.current);
    },
    [],
  );

  const stop = useCallback(() => {
    genRef.current += 1;
    if (timerRef.current) window.clearInterval(timerRef.current);
    timerRef.current = null;
  }, []);

  const poll = useCallback(
    (
      key: string,
      sessionId: number,
      probe: (id: number) => Promise<ActionProbeResult>,
      gen: number,
    ) => {
      let ticks = 0;
      timerRef.current = window.setInterval(() => {
        if (genRef.current !== gen) return;
        ticks += 1;
        void probe(sessionId)
          .then((s) => {
            // 慢 probe 在终态/新 run 之后才回来（或同一轮晚于 done）：丢弃，
            // 否则会把已停表的一行写回 running:true 或盖掉新 key 的状态。
            if (genRef.current !== gen) return;
            const { text, done } = readProbe(s);
            if (done) {
              setSession({ key, run: { text, running: false } });
              stop();
              return;
            }
            // 到上限：**必须把 running 复位成 false**。只停表不写状态的话，行里会永远
            // 停在最后一次探测到的「执行中」+ 转圈，按钮 disabled 也就再没有重试入口。
            if (ticks > MAX_TICKS) {
              setSession({
                key,
                run: { text: POLL_EXHAUSTED_TEXT, running: false },
              });
              stop();
              return;
            }
            setSession({ key, run: { text, running: true } });
          })
          .catch((e) => {
            if (genRef.current !== gen) return;
            setSession({
              key,
              run: { text: errMessage(e, "查询进度失败"), running: false },
            });
            stop();
          });
      }, POLL_INTERVAL_MS);
    },
    [stop],
  );

  const run = useCallback(
    async (
      key: string,
      start: () => Promise<ActionStarted>,
      probe: (id: number) => Promise<ActionProbeResult>,
      /** 失败时行里显示的兜底话（各行动作不同：「提交失败」/「归档失败」） */
      fallback = "提交失败",
    ) => {
      stop();
      const gen = genRef.current;
      setSession({ key, run: { text: "正在提交…", running: true } });
      try {
        const res = await start();
        if (genRef.current !== gen) return;
        if (res.sessionId != null) {
          setSession({
            key,
            run: { text: res.text || "已提交，正在执行…", running: true },
          });
          poll(key, res.sessionId, probe, gen);
        } else {
          setSession({
            key,
            run: {
              text: res.text || (res.done ? "已完成" : "已提交"),
              running: false,
            },
          });
        }
      } catch (e) {
        if (genRef.current !== gen) return;
        setSession({
          key,
          run: { text: errMessage(e, fallback), running: false },
        });
      }
    },
    [poll, stop],
  );

  /** 取某一行的运行态（key 不同就返回 null：别人的进度不该长在我这一行） */
  const statusOf = useCallback(
    (key: string): ActionRun | null =>
      session?.key === key ? session.run : null,
    [session],
  );

  return { run, statusOf };
}

/**
 * 两个能力单独抽成类型：分组组件（CourtActionsGroup）需要从父级接过
 * 「同一个会话槽位」而不是自己再开一个 --- 否则 OA 与法院两边可以同时跑，
 * 就违背了「同一时间只跑一件」。
 */
export type ActionRunner = ReturnType<typeof useActionSession>["run"];
export type ActionStatusOf = ReturnType<typeof useActionSession>["statusOf"];
