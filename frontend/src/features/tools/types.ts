import type { components } from '@/types/api-schema'

/** 快捷工具：要素式转换的文书模板项（GET /doc-convert/mbid-list 的行，生成物 MbidItem） */
export type ConvertTemplate = components['schemas']['MbidItem']
