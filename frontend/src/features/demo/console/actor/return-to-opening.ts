/**
 * 回到**开场首页**（第一幕之前那张封面页 `intro.html`）。
 *
 * 两个入口共用这一条路：胶囊最右边那颗 ↻（`useActor.restart`）与地址栏 `?demoAct=0`。
 * 以前 ↻ 是「原地 `resetCountdown()` + `resetDemoShowState()`」——停在原页、表还在走，
 * 而按钮写着「回到第一幕之前」、幕次导航上那颗叫「首页」，于是台上按了之后会以为没生效。
 *
 * ## 三步，顺序有讲究
 *
 * 1. `resetTimer()` 而**不是**「从现在重新计 4:55」：镜头回到封面时表必须是**未开始**的
 *    04:55，否则观众看到封面上挂着一块已经在走的表。
 * 2. 复位演示库里的「演到哪一步」：清种子包草稿、清已读、清彩排真上传的残留包、
 *    **清彩排真提交的法院短信**（行 + 它建的「收到法院短信」案件日志 + 落盘文书）。
 *    同一个 `reset_show_state`，幂等、毫秒级、**不删识别任务**——「自动分段」照样命中复用。
 *    不把短信一起清掉，按 ↺ 重来一遍时短信历史里还躺着上一场的「待人工处理」记录。
 * 3. 整页跳回静态封面：那一页在 `public/` 下，router 不认识它，只能 `location.assign`。
 *
 * 第 2 步给 2.5 秒上限：后端不在也要能回封面，绝不为了复位把主持人吊在半路。
 * （不是 1.2 秒了：现在还要逐条撤短信的排队/重试调度再删行，比只清草稿慢一档；
 *  超时也不怕——开场页「进入演示」还会再调一次同一个接口。）
 */

import { resetDemoShowState } from '../demo-api'
import { resetTimer } from '../demo-mode'
import { HEAD_CHAPTER } from './acts'

export async function returnToOpening(): Promise<void> {
  resetTimer()
  try {
    await Promise.race([resetDemoShowState(), new Promise((done) => window.setTimeout(done, 2500))])
  } finally {
    window.location.assign(HEAD_CHAPTER.path)
  }
}
