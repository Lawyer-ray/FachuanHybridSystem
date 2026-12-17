#!/usr/bin/env node
/**
 * 护栏通电自检（Guardrail Wiring Check）
 *
 * 解决的问题（见 docs/harness/pitfalls.md PIT-001 / PIT-005）：
 *   写了一个检查脚本，但从没挂进 CI / pre-commit / Makefile。
 *   它存在、能跑、看起来是护栏，实际上从不执行 —— 「没人执行的护栏等于没有护栏，
 *   而且还多一份维护税」。
 *
 * 判据：scripts/ 下的每个检查脚本，以及 docs/harness/tools/ 下的检查脚本
 * （该目录不入库，本地存在时才扫），必须在至少一条「必经链」上被引用：
 *   - .github/workflows/*.yml        （CI）
 *   - Makefile                        （本地一键）
 *   - backend/.pre-commit-config.yaml （提交前）
 *   - scripts/ci-local.sh             （本地 CI）
 *   - package.json 的 scripts         （前端/根）
 *
 * 不在必经链上的脚本必须显式登记到 ALLOWED_UNWIRED，并写明理由（一次性工具、
 * 只能手动跑的诊断脚本、依赖真实凭据等）。这样「有人跑」与「故意不跑」是
 * 两件被显式区分的事，而不是一片混沌。
 *
 * 退出码：0 = 全部通电或已豁免；1 = 发现未通电且未豁免的脚本。
 *
 * 用法：
 *   node scripts/check-guardrails-wired.mjs
 *   node scripts/check-guardrails-wired.mjs --json     # 机器可读
 *   node scripts/check-guardrails-wired.mjs --list     # 只列当前视图
 */

import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

/**
 * 必经链清单。key 是给人看的名字，value 是相对 repoRoot 的文件/目录。
 * 目录会递归读取其中所有 .yml / .yaml。
 */
const CHAIN_SOURCES = {
  "GitHub Actions": ".github/workflows",
  Makefile: "Makefile",
  "pre-commit": "backend/.pre-commit-config.yaml",
  "本地 CI": "scripts/ci-local.sh",
  "package.json": ["package.json", "frontend/package.json"],
};

/**
 * 检查脚本的识别规则：文件名以 check- / verify- / assert- / audit- / eval- / bench- 开头，
 * 或位于 scripts/ 且扩展名为 .mjs/.py/.sh 且名字含 guard/scan/canary。
 * 纯粹的一次性工具（如 issue-license-code）不算检查脚本。
 *
 * 为什么把 eval_ / bench_ 也认作检查脚本：它们同样「有断言、会失败退出、看起来像护栏」
 * （``eval_baseline.py`` 等），漏识别等于把它们从分母里删掉——自检照样打印「未通电 0」，
 * 而实际是「根本没扫到」。宁可让它们进豁免表被显式解释，也不要隐形。
 *
 * 同理把 canary 并进第二子句（而不是靠 eval_ 前缀兜）：``attachment_vision_canary.py``
 * 既无上述前缀、名字里也无 guard/scan，旧规则下它一直被漏扫。判据是「外形像护栏」
 * （有断言、失败退出非 0）而不是它恰好长在哪条命名习惯上。
 */
const isCheckScript = (name) => {
  if (!/\.(mjs|js|py|sh)$/.test(name)) return false;
  return (
    /^(check|verify|assert|audit|eval|bench)[-_]/.test(name) ||
    /(^|[-_])(guard|scan|canary)([-_.]|$)/.test(name)
  );
};

/**
 * 显式豁免：这些脚本故意不挂进必经链。每条都必须写理由，
 * 否则半年后没人知道它为什么在这儿。
 */
const ALLOWED_UNWIRED = new Map([
  // 示例格式（当前无条目，新增时照此写）：
  // ["scripts/check-foo.mjs", "依赖真实生产凭据，只能在发版机上手工跑"],
  [
    "scripts/verify_onlyoffice_plugin_e2e.py",
    "端到端验收：需要有真跑的 ONLYOFFICE Document Server 容器（OrbStack/Docker）+ 已下载的 chromium + playwright-core。CI 容器里没有 DS，也没有 100MB 浏览器；" +
      "它验的是「插件内核 API 在 9.4 上到底存不存在」与「批注是否真的落进 comments.xml」——这两件事单测/mock 一律验不出来（本次就靠它抓到 AddComment 的 Time 必须是毫秒，传 ISO 会导致整份文档保存失败）。" +
      "它不是「没人跑」：同一套语义的后端护栏（test_canvas_ack / test_write_service / test_write_multi）在 CI 里跑；本脚本在改动插件桥、DS 版本或保存链路时手工跑一次，输出贴进验收报告。",
  ],
  [
    "scripts/verify_onlyoffice_scenario.py",
    "端到端验收：同上，且要开两个浏览器页同开同一份文档（验 DS 协同是否收敛到同一份产物）。CI 无 DS、无浏览器；" +
      "「同一 document key 才算协同」这条只有真开两页才能证伪。本脚本在改动 document key 计算 / 协同相关配置时手工跑一次。",
  ],
  [
    "scripts/verify_dsh_mcp.py",
    "端到端验收：需本机 node runtime + dsh home 里装好的 @deepseek-ai/dsh-mcp-client + 真启 dsh 子进程（冷启动数秒），CI 容器不具备且耗时远超单测。" +
      "它不是「没人跑」——依赖它的静态护栏 tests/ci/unit/agent/test_dsh_verify_assertion_sources.py 在 CI 里跑（守护脚本的断言来源不被生产静默）。" +
      "本脚本在接入 dsh 工具面变更时手工跑一次，输出贴进验收报告。",
  ],
  [
    "scripts/verify_per_agent_model.py",
    "端到端验收：需真启 Django（:8002）+ 真连律所网关（内网 :4000，要绕代理）+ 三个 agent 各跑一轮真实对话，CI 容器不具备这些依赖。" +
      "它不是「没人跑」——依赖它的静态护栏 tests/ci/unit/agent/test_per_agent_model_regression.py 在 CI 里跑（守护「每栏模型」「每栏一个 done」「整轮一个 aux 席位」「工具按栏归位」不被静默改坏）。" +
      "本脚本在改动多答编排 / 模型解析时手工跑一次，输出贴进验收报告。",
  ],
  [
    "scripts/verify_approval_gate.py",
    "端到端验收：需真启共享 MCP（:8011）+ Django（:8002）+ 真实库与迁移，CI 容器不具备这些依赖。" +
      "它不是「没人跑」——同一套语义的静态护栏 test_tool_approval_gate.py（拦截/台账/isError 形状/先判后调）、" +
      "test_approval_gate_foundation.py（去重/归因/驳回理由/补批）、test_multi_interleave.py（总线只订阅一次）在 CI 里跑。" +
      "本脚本在改动审批闸门 / 台账 / 等待上限时手工跑一次，输出贴进验收报告。",
  ],
  [
    "scripts/verify_agent_lanes.py",
    "端到端验收：要真连律所网关（内网 :4000，需绕代理）+ 真启共享 MCP（:8011）+ 四个后端各跑真实对话（pi 子进程 / dsh 常驻 / openai-agents / antigravity 的 120MB Go 二进制），CI 容器不具备。" +
      "它验的是**只有真跑才知道**的三件事：思考是否真的开（判据是 thinking 帧 + 思考 token）、联网搜索是否可用（判据是真出现 web_search 且 tool_result 不报错）、四栏是否各答各的（done 每栏一条 + run_id 唯一）。" +
      "它不是「没人跑」——四个后端的单测（test_pi_backend / test_dsh_backend / test_openai_agents_backend / test_antigravity_backend）在 CI 里跑，守翻译与闸门；本脚本在接入/改动任何 agent 后端或多答编排时手工跑一次，输出贴进验收报告。",
  ],
  [
    "scripts/verify_key_scheduling.py",
    "端到端验收：需真启 Django + 真连律所网关（内网 :4000，要绕代理）跑完整多答轮次，CI 容器不具备。" +
      "它不是「没人跑」——依赖它的静态护栏 tests/ci/unit/agent/test_key_scheduler.py（分配器语义）与 test_round_key_allocation.py（编排层分栏）在 CI 里跑。" +
      "本脚本在改动 key 分配 / 网关并发相关代码时手工跑一次，验证「三栏各用一把不同 key」在真实链路成立（含子进程后端）。",
  ],
  [
    "scripts/eval_baseline.py",
    "手动实验脚本：它只产出报告（默认写 /tmp/eval_baseline.md），`main()` 恒 return 0，**没有任何断言或失败退出**——挂进 CI 等于一个永远绿的假门禁。" +
      "即便把数字变成阈值也不能当门禁：报告里 7 页 golden 全部 `gold_known: false`（MinerU 原始输出、未经人工校对，见 `tests/ci/fixtures/pdf_splitting/golden_pages/README.md`），" +
      "脚本自述「只能用来比同一份 golden 上两次改动的涨跌，不能读作准确率」——REF≠正确，拿它判红绿就是在判一个假基准。" +
      "它不是「没人跑」——`eval_metrics`（CER / cell F1）由 `tests/ci/unit/pdf_splitting/test_eval_metrics.py`、`markdown_builder` 由 `test_markdown_builder.py` 在 CI 里守；" +
      "但那份 `golden_pages` 快照本身**没有任何测试读**（实测全仓只有它自己的 README 提到），所以它只能手工跑。" +
      "本脚本在改动取字 / 表格 / `markdown_builder` 渲染后手工跑一次，把报告里「归一化前/后两个 CER 一起看」的结论贴进验收报告。",
  ],
  [
    "scripts/eval_table_split.py",
    "手动实验脚本：与 eval_baseline 同病——只产报告（默认 /tmp/table_split_experiment.md），`main()` 恒 return 0，阈值 sweep（0/3/6/12/20/30/80/999 八个取值）是**实验而不是判据**，没有可判红的断言。" +
      "而且它的 Q3（576 全卷定位精度分布）依赖 `backend/apiSystem/media/pdf_splitting/jobs/10e4546c-.../analysis/pages.json` 这份媒体产物，**本 checkout 里就不存在**，CI 更没有 media → 只能 `--skip-corpus` 跑一半。" +
      "它不是「没人跑」——拆格 / 定位语义（行数门槛、稀疏表例外、中等表只拆行不拆格）由 `tests/ci/unit/pdf_splitting/test_markdown_builder.py` 在 CI 里守；" +
      "但那是**单阈值**下的行为断言，而「阈值扫 0→999 时 CER 是否一字不差（变了就是拆块路径回写了正文）」这种跨阈值的实验判断只有本脚本做（实测 `_split_table_into_cells` / `_TABLE_SPLIT_MAX_ROWS` 在测试里零直接引用）。" +
      "本脚本在动 `_TABLE_SPLIT_MAX_ROWS` 或 `_split_table_into_cells` 时手工跑一次，把八个阈值的 CER 是否“一字不差”贴进验收报告。",
  ],
  [
    "scripts/attachment_vision_canary.py",
    "验收 canary 而不是 CI 门禁：它要断言的是「模型真的从像素里读出了本轮新生成的随机数」，而这条链路的每一层都需要真实依赖。" +
      "即使是最低的 L1（`--level=blocks`，进程内直调 MCP 工具）**也要真库**——先用 `Lawyer.objects.filter` 找律师、再 `AgentSession.objects.create` 建会话、`AgentAttachment.objects.create` 建探针附件（`scripts/attachment_vision_canary.py:409-445`）；" +
      "CI 里那个库是 pytest 当场用 fixture 建的、跑完就拆，裸脚本拿不到；L2（`--level=model`）还要真 vision 网关（`VISION_LLM_BASE_URL/API_KEY/MODEL`）与律师账号，缺任何一项直接以退出码 2 跳过（`main()` 末尾）。" +
      "它不是「没人跑」——同一套「图里有没有 image block」的语义由附件相关单测在 CI 里守；本脚本在改动 `read_agent_attachment` / 附件存取 / `models.json` 的 `input: [\"text\",\"image\"]` 声明，或怀疑「用户传了图模型说图里没东西」时手工跑一次，输出贴进验收报告。",
  ],
  [
    "scripts/verify_key_broker_load.py",
    "压测/端到端验收：要跑 300 并发这一档就必然把共享 CI 机打满（压测数字在抖动的小机器上还不可信），且要真 Redis（跨进程原子租约）+ 真启 Broker（uvicorn :8012）；" +
      "--target broker 那一半还需要真网关与真实 Key，CI 容器没有凭据（它只能跑 --target self-test，自带 in-process 假上游）。" +
      "它验的是**只有真跑才知道**的三件事：N 并发下 429 到底占多少（按容量换算的上界 vs 实测，差额来自 15s 有界排队）、P50/P95/P99 的真实形状、以及「峰值 active_total 是否越过 total_capacity」——超发不报错，只表现为网关偶发 429 被换 Key 重试吃掉，现场极难复现。" +
      "它不是「没人跑」——同一套语义的静态护栏 tests/ci/unit/core/llm/test_redis_lease_and_broker.py（原子租约/幂等释放/满载背压 429/status 零明文）、test_key_pool_rate_limit.py（429 冷却口径）、test_key_pool_policy.py（失败分类）在 CI 里跑；" +
      "本脚本在改动 broker.py / key_pool.py / redis_lease.py 的并发上限或排队逻辑时手工跑一次，把峰值/容量与 P99 贴进验收报告。",
  ],
]);

function readIfExists(relPath) {
  const abs = path.join(repoRoot, relPath);
  try {
    return readFileSync(abs, "utf8");
  } catch {
    return null;
  }
}

/** 递归收集目录下所有 yml/yaml 文本 */
function readYamlDir(relDir) {
  const abs = path.join(repoRoot, relDir);
  const out = [];
  let entries;
  try {
    entries = readdirSync(abs);
  } catch {
    return "";
  }
  for (const name of entries) {
    const rel = path.join(relDir, name);
    const full = path.join(repoRoot, rel);
    let st;
    try {
      st = statSync(full);
    } catch {
      continue;
    }
    if (st.isDirectory()) {
      out.push(readYamlDir(rel));
    } else if (/\.ya?ml$/.test(name)) {
      const text = readIfExists(rel);
      if (text) out.push(text);
    }
  }
  return out.join("\n");
}

/** 收集所有必经链的文本内容 */
function collectChainText() {
  const chunks = [];
  for (const [label, target] of Object.entries(CHAIN_SOURCES)) {
    const targets = Array.isArray(target) ? target : [target];
    for (const rel of targets) {
      const abs = path.join(repoRoot, rel);
      let st;
      try {
        st = statSync(abs);
      } catch {
        continue;
      }
      if (st.isDirectory()) {
        chunks.push(readYamlDir(rel));
      } else {
        const text = readIfExists(rel);
        if (text) chunks.push(text);
      }
    }
  }
  return chunks.join("\n");
}

/** 列 scripts/ 顶层的检查脚本（不含 fixtures/__pycache__） */
function listCheckScripts() {
  const abs = path.join(repoRoot, "scripts");
  let entries;
  try {
    entries = readdirSync(abs);
  } catch {
    return [];
  }
  return entries
    .filter((name) => {
      const full = path.join(abs, name);
      try {
        if (!statSync(full).isFile()) return false;
      } catch {
        return false;
      }
      return isCheckScript(name);
    })
    .sort()
    .map((name) => `scripts/${name}`);
}

/**
 * 列 docs/harness/tools/ 下的检查脚本。
 * docs/harness 2026-12-17 起是私有子模块 FachuanDocs（目录不存在时返回空：公开
 * clone / CI / 未植桩 worktree 属正常；2026-12-09 审计 H-02 落地 check-known-reds.py 时
 * 正是因为没人扫这个目录，挂链在后续重做同一提交时被静默丢掉过）。
 */
function listHarnessToolScripts() {
  const relDir = "docs/harness/tools";
  const abs = path.join(repoRoot, relDir);
  let entries;
  try {
    entries = readdirSync(abs);
  } catch {
    return [];
  }
  return entries
    .filter((name) => {
      const full = path.join(abs, name);
      try {
        if (!statSync(full).isFile()) return false;
      } catch {
        return false;
      }
      return isCheckScript(name);
    })
    .sort()
    .map((name) => `${relDir}/${name}`);
}

/**
 * 判断脚本是否在链文本中被引用。
 * 同时接受三种写法：完整相对路径、文件名、去掉扩展名的名字
 * （因为 package.json 里常写 `node scripts/check-foo.mjs`，
 *   Makefile 里常写 `./scripts/check-foo.sh`）。
 */
function isReferenced(rel, chainText) {
  const base = path.basename(rel);
  const stem = base.replace(/\.(mjs|js|py|sh)$/, "");
  const needles = [rel, base, stem];
  return needles.some((needle) => chainText.includes(needle));
}

function main() {
  const argv = process.argv.slice(2);
  const asJson = argv.includes("--json");
  const listOnly = argv.includes("--list");

  const chainText = collectChainText();
  const harnessTools = listHarnessToolScripts();
  const scripts = [...listCheckScripts(), ...harnessTools];

  const wired = [];
  const unwired = [];
  const exempted = [];

  for (const rel of scripts) {
    if (isReferenced(rel, chainText)) {
      wired.push(rel);
    } else if (ALLOWED_UNWIRED.has(rel)) {
      exempted.push({ script: rel, reason: ALLOWED_UNWIRED.get(rel) });
    } else {
      unwired.push(rel);
    }
  }

  if (asJson) {
    process.stdout.write(
      `${JSON.stringify({ wired, unwired, exempted, total: scripts.length }, null, 2)}\n`,
    );
    process.exit(unwired.length === 0 ? 0 : 1);
  }

  console.log("护栏通电自检（PIT-001 / PIT-005）");
  console.log(
    `扫描检查脚本：${scripts.length} 个（scripts/ + docs/harness/tools/ 存在的 ${harnessTools.length} 个）`,
  );
  console.log(`  已挂进必经链：${wired.length}`);
  console.log(`  显式豁免：${exempted.length}`);
  console.log(`  未通电：${unwired.length}`);
  console.log("");

  if (listOnly) {
    for (const rel of wired) console.log(`  [wired]    ${rel}`);
    for (const { script, reason } of exempted) console.log(`  [exempted] ${script} — ${reason}`);
    for (const rel of unwired) console.log(`  [UNWIRED]  ${rel}`);
    process.exit(unwired.length === 0 ? 0 : 1);
  }

  if (exempted.length > 0) {
    console.log("显式豁免：");
    for (const { script, reason } of exempted) console.log(`  - ${script}：${reason}`);
    console.log("");
  }

  if (unwired.length > 0) {
    console.error("以下检查脚本未挂进任何必经链：");
    for (const rel of unwired) console.error(`  - ${rel}`);
    console.error("");
    console.error("两种修法（二选一）：");
    console.error("  1) 挂进 CI / Makefile / pre-commit / ci-local.sh / package.json 的脚本链；");
    console.error(
      "  2) 如果它确实只能手工跑，在 scripts/check-guardrails-wired.mjs 的 ALLOWED_UNWIRED 里登记并写明理由。",
    );
    console.error("");
    console.error("背景：docs/harness/pitfalls.md PIT-005 —— 没人执行的护栏等于没有护栏。");
    process.exit(1);
  }

  console.log("全部检查脚本均已通电或已显式豁免。");
}

main();
