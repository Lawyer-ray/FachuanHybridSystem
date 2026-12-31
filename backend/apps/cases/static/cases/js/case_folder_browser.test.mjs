import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)

/** 在 node 里加载 classic script：拦截 alpine:init 注册的 Alpine.data 工厂。 */
let factory = null
const listeners = {}
globalThis.document = {
  addEventListener(name, cb) {
    listeners[name] = cb
  },
  querySelector() {
    return null
  },
}
globalThis.Alpine = {
  data(_name, fn) {
    factory = fn
  },
}
require('./case_folder_browser.js')
assert.ok(typeof listeners['alpine:init'] === 'function', 'alpine:init listener registered')
listeners['alpine:init']()
assert.ok(typeof factory === 'function', 'caseFolderBrowser factory registered')

function makeComponent() {
  const comp = factory(7)
  comp.getCsrfToken = () => 'test-token'
  comp.showMessage = () => {}
  return comp
}

test('bindManualPath：单引号 + 前后空格 -> 传给 selectFolderPath 的路径无引号', async () => {
  const comp = makeComponent()
  const got = []
  comp.selectFolderPath = async (p) => {
    got.push(p)
  }
  comp.manualPath = "  '/Users/alice/新工作/示例案'  "
  await comp.bindManualPath()
  assert.deepEqual(got, ['/Users/alice/新工作/示例案'])
  assert.equal(comp.manualPath, '/Users/alice/新工作/示例案')
  assert.equal(comp.error, null)
})

test('bindManualPath：双引号 / 反引号 / 中文成对引号均可剥离', async () => {
  for (const raw of [
    '"/Users/alice/新工作/示例案"',
    '`/Users/alice/新工作/示例案`',
    '‘/Users/alice/新工作/示例案’',
    '“/Users/alice/新工作/示例案”',
    '「/Users/alice/新工作/示例案」',
    '『/Users/alice/新工作/示例案』',
    '＂/Users/alice/新工作/示例案＂',
  ]) {
    const comp = makeComponent()
    const got = []
    comp.selectFolderPath = async (p) => {
      got.push(p)
    }
    comp.manualPath = raw
    await comp.bindManualPath()
    assert.deepEqual(got, ['/Users/alice/新工作/示例案'], `raw=${raw}`)
  }
})

test('bindManualPath：嵌套引号与引号内空格 -> 反复剥离', async () => {
  const comp = makeComponent()
  const got = []
  comp.selectFolderPath = async (p) => {
    got.push(p)
  }
  comp.manualPath = '  \' "/tmp/alice/docs" \'  '
  await comp.bindManualPath()
  assert.deepEqual(got, ['/tmp/alice/docs'])
})

test('bindManualPath：纯空白 / 仅引号 -> 报错且不发请求', async () => {
  for (const raw of ['   ', "''", '""']) {
    const comp = makeComponent()
    let called = false
    comp.selectFolderPath = async () => {
      called = true
    }
    comp.manualPath = raw
    await comp.bindManualPath()
    assert.equal(called, false, `raw=${raw}`)
    assert.equal(comp.error, '请输入文件夹路径')
  }
})

test('bindManualPath：中间引号与未闭合引号原样保留（走原校验）', async () => {
  for (const raw of ["/tmp/alice/'docs'", "'/tmp/alice/docs"]) {
    const comp = makeComponent()
    const got = []
    comp.selectFolderPath = async (p) => {
      got.push(p)
    }
    comp.manualPath = raw
    await comp.bindManualPath()
    assert.deepEqual(got, [raw])
  }
})

test('selectFolderPath：直接传入带引号路径 -> POST body 为干净路径', async () => {
  const comp = makeComponent()
  let body = null
  globalThis.fetch = async (_url, init) => {
    body = JSON.parse(init.body)
    return { ok: true, json: async () => ({ folder_path: body.folder_path }) }
  }
  await comp.selectFolderPath("  '/Users/alice/新工作/示例案'  ")
  assert.deepEqual(body, { folder_path: '/Users/alice/新工作/示例案' })
})

test('selectFolderPath：中文引号包裹的路径同样清理后再提交', async () => {
  const comp = makeComponent()
  let body = null
  globalThis.fetch = async (_url, init) => {
    body = JSON.parse(init.body)
    return { ok: true, json: async () => ({ folder_path: body.folder_path }) }
  }
  await comp.selectFolderPath('“/Users/alice/新工作/示例案”')
  assert.deepEqual(body, { folder_path: '/Users/alice/新工作/示例案' })
})

test('selectFolderPath：空路径（仅引号）-> 报错且不发请求', async () => {
  const comp = makeComponent()
  let called = false
  globalThis.fetch = async () => {
    called = true
    return { ok: true, json: async () => ({}) }
  }
  await comp.selectFolderPath("''")
  assert.equal(called, false)
  assert.equal(comp.error, '请输入文件夹路径')
})
