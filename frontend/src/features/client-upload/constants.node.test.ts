/**
 * client-upload 对客口径常量的跨层契约测试（node 环境）。
 *
 * 页面上「单个文件 ≤ xxMB，压缩包 ≤ xxMB」是客户对系统能力的唯一预期来源，真实校验
 * 却在服务端 `upload_policy.py`（前端无法 import Python 常量，见 constants.ts 注释）。
 * 这里直接解析服务端两个上限，把「文案数字 == 后端上限」钉住——此前 50/200 对 1GB
 * 的静默漂移没有任何用例能发现。
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

import { MAX_ARCHIVE_MB, MAX_SINGLE_FILE_MB } from './constants'

const POLICY = resolve(__dirname, '../../../../backend/apps/message_hub/services/upload_policy.py')

/** 从服务端源码取 `NAME = <整数乘法表达式>` 的字节值（如 1024 * 1024 * 1024） */
function serverCapBytes(name: string): number {
  const source = readFileSync(POLICY, 'utf8')
  const expression = new RegExp(`^${name}\\s*=\\s*([0-9\\s*]+)$`, 'm').exec(source)?.[1]
  if (!expression) {
    throw new Error(`${name} 未在 ${POLICY} 中找到纯数字赋值`)
  }
  return expression
    .split('*')
    .reduce((product, factor) => product * Number(factor.trim()), 1)
}

const ONE_MB = 1024 * 1024

describe('客户上传页文案数字与服务端上限同口径', () => {
  it('单文件上限：MAX_SINGLE_FILE_MB 等于 MANUAL_UPLOAD_MAX_SIZE_BYTES', () => {
    expect(MAX_SINGLE_FILE_MB * ONE_MB).toBe(serverCapBytes('MANUAL_UPLOAD_MAX_SIZE_BYTES'))
  })

  it('压缩包上限：MAX_ARCHIVE_MB 等于 MANUAL_UPLOAD_ARCHIVE_MAX_SIZE_BYTES', () => {
    expect(MAX_ARCHIVE_MB * ONE_MB).toBe(serverCapBytes('MANUAL_UPLOAD_ARCHIVE_MAX_SIZE_BYTES'))
  })
})
