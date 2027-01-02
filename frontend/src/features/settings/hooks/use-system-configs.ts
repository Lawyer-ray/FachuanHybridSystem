/**
 * 系统配置（SystemConfig）TanStack Query 与变更 hooks。
 *
 * 仅在管理员视角启用查询（enabled），避免普通律师打开设置页时触发无意义的 403 请求。
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { errMessage } from '@/lib/errors'
import {
  clearSystemConfigCache,
  createSystemConfig,
  deleteSystemConfig,
  fetchSystemConfigs,
  initDefaultSystemConfigs,
  patchSystemConfig,
} from '../api'
import { settingsKeys } from '../constants'
import { replaceSystemConfigInList } from '../domain'
import type {
  SystemConfigCreatePayload,
  SystemConfigListResponse,
  SystemConfigPatchPayload,
} from '../types'

export function useSystemConfigs(enabled: boolean) {
  return useQuery({
    queryKey: settingsKeys.systemConfigs,
    queryFn: fetchSystemConfigs,
    enabled,
    staleTime: 30_000,
    retry: false,
  })
}

export function usePatchSystemConfig() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ key, payload }: { key: string; payload: SystemConfigPatchPayload }) =>
      patchSystemConfig(key, payload),
    onSuccess: (updated) => {
      // 同分类原地回写 PATCH 返回值，省掉一次全表 GET + 全量敏感项解密脱敏；
      // 若分类变更、本地缓存为空或目标键不在缓存内，则回退 invalidate 由后端重排。
      let patchedInPlace = false
      queryClient.setQueryData<SystemConfigListResponse>(settingsKeys.systemConfigs, (prev) => {
        if (!prev) return prev
        const next = replaceSystemConfigInList(prev, updated)
        if (!next) return prev
        patchedInPlace = true
        return next
      })
      if (!patchedInPlace) {
        void queryClient.invalidateQueries({ queryKey: settingsKeys.systemConfigs })
      }
      toast.success(`已保存 ${updated.key}`)
    },
    onError: (err) => toast.error(errMessage(err, '保存配置失败')),
  })
}

export function useCreateSystemConfig() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (payload: SystemConfigCreatePayload) => createSystemConfig(payload),
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: settingsKeys.systemConfigs })
      toast.success(`已创建配置项 ${created.key}`)
    },
    onError: (err) => toast.error(errMessage(err, '创建配置项失败')),
  })
}

export function useDeleteSystemConfig() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (key: string) => deleteSystemConfig(key),
    onSuccess: (_res, key) => {
      void queryClient.invalidateQueries({ queryKey: settingsKeys.systemConfigs })
      toast.success(`已删除配置项 ${key}`)
    },
    onError: (err) => toast.error(errMessage(err, '删除配置项失败')),
  })
}

export function useInitDefaultSystemConfigs() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: initDefaultSystemConfigs,
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: settingsKeys.systemConfigs })
      if (res.created_count > 0) {
        toast.success(`已初始化 ${res.created_count} 个缺失的默认配置项`)
      } else {
        toast.info('所有默认配置项均已存在')
      }
    },
    onError: (err) => toast.error(errMessage(err, '初始化默认配置失败')),
  })
}

export function useClearSystemConfigCache() {
  return useMutation({
    mutationFn: clearSystemConfigCache,
    onSuccess: (res) => {
      toast.success(`已清除配置缓存（共 ${res.cleared_count} 项）`)
    },
    onError: (err) => toast.error(errMessage(err, '清除配置缓存失败')),
  })
}
