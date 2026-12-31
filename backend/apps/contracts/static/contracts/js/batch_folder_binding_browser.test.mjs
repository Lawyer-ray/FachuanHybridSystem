import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)

// classic script 通过 window.contractBatchFolderSelectorApp 暴露工厂
globalThis.window = globalThis
globalThis.document = {
  querySelector() {
    return null
  },
  cookie: '',
}
require('./batch_folder_binding_browser.js')
assert.ok(typeof globalThis.contractBatchFolderSelectorApp === 'function', 'selector factory registered')

function makeComponent(card) {
  const comp = globalThis.contractBatchFolderSelectorApp()
  comp.pendingCard = card
  return comp
}

test('bindManualPath：单引号 + 前后空格 -> pendingCard.root_path 无引号', async () => {
  const card = { root_path: '' }
  const comp = makeComponent(card)
  comp.manualPath = "  '/Users/alice/新工作/示例根目录'  "
  await comp.bindManualPath()
  assert.equal(card.root_path, '/Users/alice/新工作/示例根目录')
  assert.equal(comp.showBrowser, false)
})

test('bindManualPath：双引号 / 反引号 / 中文成对引号均可剥离', async () => {
  for (const raw of [
    '"/Users/alice/新工作/示例根目录"',
    '`/Users/alice/新工作/示例根目录`',
    '‘/Users/alice/新工作/示例根目录’',
    '“/Users/alice/新工作/示例根目录”',
    '「/Users/alice/新工作/示例根目录」',
    '『/Users/alice/新工作/示例根目录』',
    '＂/Users/alice/新工作/示例根目录＂',
  ]) {
    const card = { root_path: '' }
    const comp = makeComponent(card)
    comp.manualPath = raw
    await comp.bindManualPath()
    assert.equal(card.root_path, '/Users/alice/新工作/示例根目录', `raw=${raw}`)
  }
})

test('bindManualPath：嵌套引号与引号内空格 -> 反复剥离', async () => {
  const card = { root_path: '' }
  const comp = makeComponent(card)
  comp.manualPath = '  \' "/tmp/alice/docs" \'  '
  await comp.bindManualPath()
  assert.equal(card.root_path, '/tmp/alice/docs')
})

test('bindManualPath：纯空白 / 仅引号 -> 报错且不改动 pendingCard', async () => {
  for (const raw of ['   ', "''", '""']) {
    const card = { root_path: '/tmp/alice/original' }
    const comp = makeComponent(card)
    comp.manualPath = raw
    await comp.bindManualPath()
    assert.equal(comp.error, '请输入文件夹路径')
    assert.equal(card.root_path, '/tmp/alice/original')
    assert.equal(comp.showBrowser, false)
  }
})

test('bindManualPath：中间引号与未闭合引号原样保留', async () => {
  for (const raw of ["/tmp/alice/'docs'", "'/tmp/alice/docs"]) {
    const card = { root_path: '' }
    const comp = makeComponent(card)
    comp.manualPath = raw
    await comp.bindManualPath()
    assert.equal(card.root_path, raw)
  }
})

test('selectFolderPath：直接传入带引号路径 -> pendingCard.root_path 为干净值', async () => {
  const card = { root_path: '' }
  const comp = makeComponent(card)
  await comp.selectFolderPath("  “/Users/alice/新工作/示例根目录”  ")
  assert.equal(card.root_path, '/Users/alice/新工作/示例根目录')
})

test('selectFolderPath：仅引号 -> 报错且不改动 pendingCard', async () => {
  const card = { root_path: '/tmp/alice/original' }
  const comp = makeComponent(card)
  await comp.selectFolderPath('""')
  assert.equal(comp.error, '请输入文件夹路径')
  assert.equal(card.root_path, '/tmp/alice/original')
})
