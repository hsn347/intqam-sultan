import { useState, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  fetchCastles, fetchCastle, createCastle, updateCastle,
  updateCastleCredentials, toggleCastleActive, deleteCastle,
  startBot, stopBot, stopUserBots, getWsBaseUrl, getWsAuthQuery,
  fetchUserSubscriptionsWallet, fetchAdminUserSubscriptions, updateCastleSubscriptionsApi, updateSubscriptionCastlesApi,
} from '../lib/botApi'
import { useAuth } from './useAuth'
import type { Castle, BotState, CastleConfig } from '../types'
import { DEFAULT_CASTLE_CONFIG } from '../types'

export const defaultBotConfig = DEFAULT_CASTLE_CONFIG

// ─── Deep merge castle config with defaults ────────────────
export function mergeCastleConfig(fcConfig: Record<string, unknown>): CastleConfig {
  const def = DEFAULT_CASTLE_CONFIG
  const fc = fcConfig || {}

  const mergeMM = (fmm: Record<string, unknown>) => {
    const rawExp = ((fmm?.explore_ruins as Record<string, unknown>) || {})
    const VALID_EXPLORE_TIMES = [900, 3600, 14400, 28800]
    const rawTime = Number(rawExp.explore_time)
    const cleanTime = VALID_EXPLORE_TIMES.includes(rawTime) ? rawTime : 14400

    const rawTe = (fmm?.treasure_escort as Record<string, unknown>) || {}
    const rawGsb = (fmm?.gather_speed_buff as Record<string, unknown>) || {}
    const rawDh = (fmm?.daily_hunt as Record<string, unknown>) || {}
    const rawDg = (fmm?.daily_gather as Record<string, unknown>) || {}
    const rawRh = (fmm?.resource_help as Record<string, unknown>) || {}
    const rawHm = (fmm?.hunt_monsters as Record<string, unknown>) || {}
    const rawGr = (fmm?.gather_resources as Record<string, unknown>) || {}

    const ruinsFormation = Number(rawExp.formation ?? fmm?.formation_id ?? 1) || 1

    return {
      enabled: Boolean(fmm?.enabled ?? false),
      max_duration_minutes: Number(fmm?.max_duration_minutes) || 20,
      gather_speed_buff: { enabled: Boolean(rawGsb.enabled ?? false) },
      treasure_escort: { enabled: Boolean(rawTe.enabled ?? false) },
      daily_hunt: { enabled: Boolean(rawDh.enabled ?? false) },
      daily_gather: { enabled: Boolean(rawDg.enabled ?? false) },
      explore_ruins: {
        enabled: Boolean(rawExp.enabled ?? false),
        explore_time: cleanTime,
        formation: ruinsFormation,
      },
      resource_help: {
        enabled: Boolean(rawRh.enabled ?? false),
        target_x: rawRh.target_x != null && Number(rawRh.target_x) > 0 ? Number(rawRh.target_x) : null,
        target_y: rawRh.target_y != null && Number(rawRh.target_y) > 0 ? Number(rawRh.target_y) : null,
        resources: typeof rawRh.resources === 'string' && rawRh.resources.trim() ? rawRh.resources : 'food,wood,iron',
      },
      hunt_monsters: {
        enabled: Boolean(rawHm.enabled ?? false),
        monster_type: (rawHm.monster_type === 'nebula' ? 'nebula' : 'normal') as 'normal' | 'nebula',
        monster_level: Number(rawHm.monster_level ?? 0) || 0,
      },
      gather_resources: {
        enabled: Boolean(rawGr.enabled ?? false),
        resource: typeof rawGr.resource === 'string' && rawGr.resource.trim() ? rawGr.resource : 'wood',
        level: Number(rawGr.level ?? 0) || 0,
      },
    }
  }

  const mergeTrain = (ft: Record<string, unknown>) => ({
    ...def.train,
    ...(ft || {}),
    levels: { ...def.train.levels, ...((ft?.levels as Record<string, unknown>) || {}) },
  })

  const mergePrestige = (fp: Record<string, unknown>) => {
    const rawSub = (fp?.subtasks as Record<string, unknown>) || {}
    const trainVal = typeof rawSub.train === 'boolean' ? rawSub.train : def.prestige.subtasks.train
    return {
      ...def.prestige,
      ...(fp || {}),
      subtasks: {
        ...def.prestige.subtasks,
        ...rawSub,
        fortress: trainVal,
      },
    }
  }

  return {
    ...def,
    ...(fc as Partial<CastleConfig>),
    city_harvest:       { ...def.city_harvest,       ...((fc.city_harvest       as Record<string, unknown>) || {}) },
    research:           { ...def.research,           ...((fc.research           as Record<string, unknown>) || {}) },
    alliance:           { ...def.alliance,           ...((fc.alliance           as Record<string, unknown>) || {}) },
    port:               { ...def.port,               ...((fc.port               as Record<string, unknown>) || {}) },
    train:              mergeTrain((fc.train          as Record<string, unknown>) || {}),
    pet:                { ...(def.pet || { enabled: false, target_pet: 1256 }), ...((fc.pet as Record<string, unknown>) || {}) },
    territory_expansion:{ ...def.territory_expansion,...((fc.territory_expansion as Record<string, unknown>) || {}) },
    torch_chest:        { ...(def.torch_chest || { enabled: false }), ...((fc.torch_chest as Record<string, unknown>) || {}) },
    open_torch_chest:   { ...(def.open_torch_chest || { enabled: false }), ...((fc.open_torch_chest as Record<string, unknown>) || {}) },
    hero_consign:       { ...(def.hero_consign || { enabled: false }), ...((fc.hero_consign as Record<string, unknown>) || {}) },
    shield:             { ...def.shield,             ...((fc.shield             as Record<string, unknown>) || {}) },
    flower:             { ...(def.flower || { enabled: false, allow_gold: false }), ...((fc.flower as Record<string, unknown>) || {}) },
    wonder_merchant:    { ...(def.wonder_merchant || { enabled: false }), ...((fc.wonder_merchant as Record<string, unknown>) || {}) },
    material_synthesis: { ...(def.material_synthesis || { enabled: false }), ...((fc.material_synthesis as Record<string, unknown>) || {}) },
    cure_wounded:       { ...(def.cure_wounded || { enabled: false, mode: 'daily' }), ...((fc.cure_wounded as Record<string, unknown>) || {}) },
    forge_equipment:    { ...(def.forge_equipment || { enabled: false, category: 'weapon' }), ...((fc.forge_equipment as Record<string, unknown>) || {}) },
    daily_train:        { ...(def.daily_train || { enabled: false }), ...((fc.daily_train as Record<string, unknown>) || {}) },
    daily_quest:        { ...(def.daily_quest || { enabled: true }), ...((fc.daily_quest as Record<string, unknown>) || {}) },
    mail_rewards:       { ...(def.mail_rewards || { enabled: true }), ...((fc.mail_rewards as Record<string, unknown>) || {}) },
    arena:              { ...(def.arena || { enabled: false, mode: 'daily', arena_type: 'kingdom', auto_claim_rewards: true }), ...((fc.arena as Record<string, unknown>) || {}) },
    hero_trial:         { ...(def.hero_trial || { enabled: false }), ...((fc.hero_trial as Record<string, unknown>) || {}) },
    command_hall:       { ...(def.command_hall || { enabled: false, mode: 'daily', max_rounds: 1, allow_marches: true, allow_snipe: true, allow_rescue: true, allow_dialogue: true, allow_army_group: true, auto_claim_rewards: true, auto_upgrade_hall: true }), ...((fc.command_hall as Record<string, unknown>) || {}) },
    stamina: {
      ...def.stamina,
      ...((fc.stamina as Record<string, unknown>) || {}),
      enabled: typeof (fc.stamina as Record<string, unknown>)?.enabled === 'boolean'
        ? Boolean((fc.stamina as Record<string, unknown>)?.enabled)
        : (def.stamina?.enabled ?? false),
      gold_buy_enabled: typeof (fc.stamina as Record<string, unknown>)?.gold_buy_enabled === 'boolean'
        ? Boolean((fc.stamina as Record<string, unknown>)?.gold_buy_enabled)
        : (def.stamina?.gold_buy_enabled ?? false),
      gold_trigger_stamina: typeof (fc.stamina as Record<string, unknown>)?.gold_trigger_stamina === 'number'
        ? Number((fc.stamina as Record<string, unknown>)?.gold_trigger_stamina)
        : (def.stamina?.gold_trigger_stamina ?? 50),
      gold_buy_stamina_amount: typeof (fc.stamina as Record<string, unknown>)?.gold_buy_stamina_amount === 'number'
        ? Number((fc.stamina as Record<string, unknown>)?.gold_buy_stamina_amount)
        : (def.stamina?.gold_buy_stamina_amount ?? 50),
    },
    skills:             { ...def.skills,             ...((fc.skills             as Record<string, unknown>) || {}), target_skills: (fc.skills as Record<string, unknown>)?.target_skills as string[] || def.skills.target_skills },
    hero_draw:          { ...def.hero_draw,          ...((fc.hero_draw          as Record<string, unknown>) || {}) },
    treasure_pavilion:  { ...def.treasure_pavilion,  ...((fc.treasure_pavilion  as Record<string, unknown>) || {}) },
    blacksmith_forge:   { ...def.blacksmith_forge,   ...((fc.blacksmith_forge   as Record<string, unknown>) || {}) },
    imperial_mausoleum: { ...def.imperial_mausoleum, ...((fc.imperial_mausoleum as Record<string, unknown>) || {}) },
    alliance_treasure:  { ...def.alliance_treasure,  ...((fc.alliance_treasure  as Record<string, unknown>) || {}) },
    daily_luxury_gift:  { ...def.daily_luxury_gift,  ...((fc.daily_luxury_gift  as Record<string, unknown>) || {}) },
    vip_gift:           { ...def.vip_gift,           ...((fc.vip_gift           as Record<string, unknown>) || {}) },
    tactics_hall:       { ...def.tactics_hall,       ...((fc.tactics_hall       as Record<string, unknown>) || {}) },
    watermill:          { ...def.watermill,          ...((fc.watermill          as Record<string, unknown>) || {}), resources: (fc.watermill as Record<string, unknown>)?.resources as string[] || def.watermill.resources },
    fountain:           { ...def.fountain,           ...((fc.fountain           as Record<string, unknown>) || {}), resources: (fc.fountain as Record<string, unknown>)?.resources as string[] || def.fountain.resources },
    material_workshop:  {
      ...(def.material_workshop || { enabled: false, selected_materials: [200101, 200201, 200301, 200401, 200501, 200601] }),
      ...((fc.material_workshop as Record<string, unknown>) || {}),
      selected_materials: Array.isArray((fc.material_workshop as Record<string, unknown>)?.selected_materials)
        ? ((fc.material_workshop as Record<string, unknown>).selected_materials as number[])
        : (def.material_workshop?.selected_materials || [200101, 200201, 200301, 200401, 200501, 200601]),
    },
    caravan:            { ...def.caravan,            ...((fc.caravan            as Record<string, unknown>) || {}) },
    port_delegate:      { ...def.port_delegate,      ...((fc.port_delegate      as Record<string, unknown>) || {}) },
    savings_bank:       { ...def.savings_bank,       ...((fc.savings_bank       as Record<string, unknown>) || {}), days: [1, 7, 15, 30].includes((fc.savings_bank as { days?: number })?.days as number) ? ((fc.savings_bank as { days?: number }).days as number) : 7 },
    warrior_exchange:   { ...(def.warrior_exchange || { enabled: false, count: 15 }), ...((fc.warrior_exchange as Record<string, unknown>) || {}), count: Math.min(15, Math.max(1, Number((fc.warrior_exchange as { count?: number })?.count) || 15)) },
    gather_boost:       { ...(def.gather_boost || { enabled: false }), ...((fc.gather_boost as Record<string, unknown>) || {}) },
    building:           { ...def.building,           ...((fc.building           as Record<string, unknown>) || {}) },
    prestige:           mergePrestige((fc.prestige    as Record<string, unknown>) || {}),
    troy_treasure:      { ...(def.troy_treasure || { enabled: false }), ...((fc.troy_treasure as Record<string, unknown>) || {}) },
    march_manager:      mergeMM((fc.march_manager     as Record<string, unknown>) || {}),

  } as CastleConfig
}

// ─── Persistent Local Storage Cache for Castles (Instant 0ms App Launch, Non-Blocking Write) ──
const CASTLES_CACHE_PREFIX = 'ibra_castles_cache_'
const _castlesCacheMem = new Map<string, { items: Castle[]; timestamp?: number }>()
const _pendingSaveTimers = new Map<string, ReturnType<typeof setTimeout>>()

function _readCastlesCacheEntry(userId: string): { items: Castle[]; timestamp?: number } | null {
  if (typeof window === 'undefined' || !userId) return null
  const mem = _castlesCacheMem.get(userId)
  if (mem) return mem
  try {
    const raw = localStorage.getItem(`${CASTLES_CACHE_PREFIX}${userId}`)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (parsed && Array.isArray(parsed.items)) {
      const entry = {
        items: parsed.items as Castle[],
        timestamp: typeof parsed.timestamp === 'number' ? parsed.timestamp : undefined,
      }
      _castlesCacheMem.set(userId, entry)
      return entry
    }
  } catch {
    // ignore
  }
  return null
}

export function getCachedCastles(userId: string) {
  const entry = _readCastlesCacheEntry(userId)
  if (entry && entry.items.length > 0) {
    return {
      pages: [{ items: entry.items }],
      pageParams: [null],
    }
  }
  return undefined
}

export function getCachedCastlesTimestamp(userId: string): number | undefined {
  return _readCastlesCacheEntry(userId)?.timestamp
}

export function saveCachedCastles(userId: string, items: Castle[]) {
  if (typeof window === 'undefined' || !userId || !items) return
  // 🛡️ حماية الكاش: لا نمسح الكاش المحلي إذا وردت مصفوفة فارغة مؤقتاً
  if (items.length === 0) {
    const existing = _readCastlesCacheEntry(userId)
    if (existing && existing.items.length > 0) return
  }

  const now = Date.now()
  _castlesCacheMem.set(userId, { items, timestamp: now })

  // تأجيل JSON.stringify + localStorage.setItem خارج إطار الرسم لمنع تجميد الواجهة
  const prevTimer = _pendingSaveTimers.get(userId)
  if (prevTimer) clearTimeout(prevTimer)

  const writeToStorage = () => {
    _pendingSaveTimers.delete(userId)
    const latest = _castlesCacheMem.get(userId)
    if (!latest) return
    try {
      localStorage.setItem(
        `${CASTLES_CACHE_PREFIX}${userId}`,
        JSON.stringify({ items: latest.items, timestamp: latest.timestamp })
      )
    } catch {
      // ignore
    }
  }

  const ric = (window as unknown as { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => number }).requestIdleCallback
  if (typeof ric === 'function') {
    const timer = setTimeout(() => {
      ric(writeToStorage, { timeout: 1000 })
    }, 60)
    _pendingSaveTimers.set(userId, timer)
  } else {
    _pendingSaveTimers.set(userId, setTimeout(writeToStorage, 80))
  }
}

// ─── Castles list (SQLite REST API مع التخزين المحلي الفوري والتحديث اللحظي) ──
export function useCastles(userId: string) {
  return useQuery({
    queryKey: ['castles', userId],
    queryFn: async () => {
      const items = await fetchCastles(userId)
      const formatted = items.map(c => ({
        ...c,
        config: mergeCastleConfig((c.config as unknown as Record<string, unknown>) || {}),
      }))
      saveCachedCastles(userId, formatted)
      return {
        pages: [{ items: formatted }],
        pageParams: [null],
      }
    },
    initialData: () => getCachedCastles(userId),
    initialDataUpdatedAt: () => getCachedCastlesTimestamp(userId),
    staleTime: 10_000,
    gcTime: 1000 * 60 * 60 * 24,
    refetchInterval: 15_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    enabled: !!userId,
  })
}

// ─── Single castle (static) ────────────────────────────────
export function useCastle(userId: string, castleId: string) {
  return useQuery({
    queryKey: ['castle', userId, castleId],
    queryFn: async () => {
      const c = await fetchCastle(castleId)
      return {
        ...c,
        config: mergeCastleConfig((c.config as unknown as Record<string, unknown>) || {}),
      }
    },
    initialData: () => {
      const cached = getCachedCastles(userId)
      const found = cached?.pages?.[0]?.items?.find((c: Castle) => c.id === castleId)
      return found ? found : undefined
    },
    staleTime: 60_000,
    gcTime: 1000 * 60 * 60 * 24,
    refetchOnWindowFocus: false,
    enabled: !!userId && !!castleId,
  })
}

// ─── Bot status real-time (stub compatibility) ─────────────
export function useBotStatusLive(
  _userId: string,
  _castleId: string,
  _onUpdate: (state: string) => void
) {
  return {
    subscribe: () => () => {},
  }
}

// ─── Real process status via WebSocket ────────────────────
type RealStatus = 'running' | 'starting' | 'idle' | 'disconnected' | 'reconnecting' | 'waiting' | 'offline' | 'deploying' | 'error' | 'sealed' | 'pending' | 'rejected'

export interface RealBotStatusResult {
  status: RealStatus
  next_run_time?: string | null
  status_message?: string | null
  is_sealed?: boolean
  seal_type?: number | null
  seal_reason?: string | null
}

const OFFLINE_REAL_STATUS: RealBotStatusResult = {
  status: 'offline',
  next_run_time: null,
  status_message: null,
  is_sealed: false,
  seal_type: null,
  seal_reason: null,
}

export function useRealBotStatus(castleId: string, enabled: boolean = true): RealBotStatusResult {
  const qc = useQueryClient()
  const [state, setState] = useState<RealBotStatusResult>(OFFLINE_REAL_STATUS)

  useEffect(() => {
    if (!enabled || !castleId) {
      setState(prev => (prev === OFFLINE_REAL_STATUS ? prev : OFFLINE_REAL_STATUS))
      return
    }

    const WS_BASE = getWsBaseUrl()
    let ws: WebSocket | null = null
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    let destroyed = false
    let prevStatus: RealStatus | null = null

    function updateState(patch: Partial<RealBotStatusResult>) {
      setState(prev => {
        const nextStatus = patch.status ?? prev.status
        const nextRun = patch.next_run_time !== undefined ? patch.next_run_time : prev.next_run_time
        const nextMsg = patch.status_message !== undefined ? patch.status_message : prev.status_message
        const nextSealed = patch.is_sealed !== undefined ? patch.is_sealed : prev.is_sealed
        const nextSealType = patch.seal_type !== undefined ? patch.seal_type : prev.seal_type
        const nextSealReason = patch.seal_reason !== undefined ? patch.seal_reason : prev.seal_reason
        if (
          prev.status === nextStatus &&
          prev.next_run_time === nextRun &&
          prev.status_message === nextMsg &&
          prev.is_sealed === nextSealed &&
          prev.seal_type === nextSealType &&
          prev.seal_reason === nextSealReason
        ) {
          return prev
        }
        return {
          status: nextStatus,
          next_run_time: nextRun,
          status_message: nextMsg,
          is_sealed: nextSealed,
          seal_type: nextSealType,
          seal_reason: nextSealReason,
        }
      })
    }

    function notifyStatusTransition(nextSt: RealStatus) {
      if ((nextSt === 'pending' || nextSt === 'rejected') && prevStatus && prevStatus !== nextSt) {
        void qc.invalidateQueries({ queryKey: ['castles'] })
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new Event('ibra:refresh-profile'))
        }
      }
      prevStatus = nextSt
    }

    function connect() {
      if (destroyed) return
      void (async () => {
        try {
          const authQuery = await getWsAuthQuery()
          if (destroyed) return
          ws = new WebSocket(`${WS_BASE}/ws/status/${castleId}${authQuery}`)

          ws.onmessage = (e) => {
            const raw = e.data?.trim()
            if (!raw) return
            if (raw.startsWith('{')) {
              try {
                const parsed = JSON.parse(raw)
                const patch: Partial<RealBotStatusResult> = {}
                if (parsed.status) {
                  patch.status = parsed.status as RealStatus
                  notifyStatusTransition(parsed.status as RealStatus)
                }
                if (parsed.next_run_time !== undefined) patch.next_run_time = parsed.next_run_time
                if (parsed.status_message !== undefined) patch.status_message = parsed.status_message
                if (parsed.is_sealed !== undefined) patch.is_sealed = Boolean(parsed.is_sealed)
                if (parsed.seal_type !== undefined) patch.seal_type = parsed.seal_type
                if (parsed.seal_reason !== undefined) patch.seal_reason = parsed.seal_reason
                updateState(patch)
              } catch {
                // fallback
              }
            } else {
              const st = raw as RealStatus
              notifyStatusTransition(st)
              updateState({ status: st })
            }
          }

          ws.onclose = (ev) => {
            if (!destroyed) {
              updateState({ status: 'offline' })
              reconnectTimer = setTimeout(connect, ev.code === 1008 ? 15000 : 3000)
            }
          }

          ws.onerror = () => {
            ws?.close()
          }
        } catch {
          updateState({ status: 'offline' })
          if (!destroyed) reconnectTimer = setTimeout(connect, 3000)
        }
      })()
    }

    connect()

    return () => {
      destroyed = true
      if (reconnectTimer) clearTimeout(reconnectTimer)
      ws?.close()
    }
  }, [castleId, enabled, qc])

  return state
}

// ─── Real-time status for all user castles via a single WebSocket ──────────
export function useUserBotStatuses(userId: string, enabled: boolean = true) {
  const [statuses, setStatuses] = useState<Record<string, RealStatus>>({})

  useEffect(() => {
    if (!enabled || !userId) return

    const WS_BASE = getWsBaseUrl()
    let ws: WebSocket | null = null
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    let destroyed = false

    function connect() {
      if (destroyed) return
      void (async () => {
        try {
          const authQuery = await getWsAuthQuery()
          if (destroyed) return
          ws = new WebSocket(`${WS_BASE}/ws/user-status/${userId}${authQuery}`)

        ws.onmessage = (e) => {
          try {
            const data = JSON.parse(e.data)
            if (data && typeof data === 'object') {
              setStatuses(data)
            }
          } catch {
            // ignore
          }
        }

        ws.onclose = (ev) => {
          if (!destroyed) {
            reconnectTimer = setTimeout(connect, ev.code === 1008 ? 15000 : 4000)
          }
        }

        ws.onerror = () => {
          ws?.close()
        }
        } catch {
          if (!destroyed) reconnectTimer = setTimeout(connect, 4000)
        }
      })()
    }

    connect()

    return () => {
      destroyed = true
      if (reconnectTimer) clearTimeout(reconnectTimer)
      ws?.close()
    }
  }, [userId, enabled])

  return { statuses }
}

// ─── Update bot state ──────────────────────────────────────
export function useUpdateBotState(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ castleId, state }: { castleId: string; state: BotState }) => {
      if (state === 'idle') {
        await stopBot(castleId)
      }
    },
    onMutate: async ({ castleId, state }) => {
      await qc.cancelQueries({ queryKey: ['castles', userId] })
      const prevData = qc.getQueryData<any>(['castles', userId])
      if (prevData?.pages) {
        qc.setQueryData(['castles', userId], {
          ...prevData,
          pages: prevData.pages.map((page: any) => ({
            ...page,
            items: (page.items || []).map((c: Castle) =>
              c.id === castleId
                ? {
                    ...c,
                    bot_status: {
                      ...c.bot_status,
                      state: state === 'idle' ? 'idle' : state,
                      conn_state: state === 'idle' ? 'idle' : c.bot_status?.conn_state,
                      conn_message: state === 'idle' ? 'تم إيقاف البوت' : c.bot_status?.conn_message,
                    }
                  }
                : c
            )
          }))
        })
      }
      return { prevData }
    },
    onError: (_err, _vars, context) => {
      if (context?.prevData) {
        qc.setQueryData(['castles', userId], context.prevData)
      }
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ['castles', userId] }),
  })
}

// ─── Bot Control (تشغيل/إيقاف البوت عبر API السريع) ────────
export function useBotControl(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({
      castle,
      state,
    }: {
      castle: Castle
      state: 'running' | 'idle'
    }) => {
      if (state === 'running') {
        await startBot({
          castle_id:    castle.id,
          user_id:      userId,
          email:        castle.email,
          password:     (castle as Castle & { password?: string }).password,
          loop_interval: castle.loop_interval || 40,
        })
      } else {
        await stopBot(castle.id)
      }
    },
    onMutate: async ({ castle, state }) => {
      await qc.cancelQueries({ queryKey: ['castles', userId] })
      const prevData = qc.getQueryData<any>(['castles', userId])
      if (prevData?.pages) {
        const nextData = {
          ...prevData,
          pages: prevData.pages.map((page: any) => ({
            ...page,
            items: (page.items || []).map((c: Castle) =>
              c.id === castle.id
                ? {
                    ...c,
                    bot_status: {
                      ...c.bot_status,
                      state: state === 'running' ? 'starting' : 'idle',
                      conn_state: state === 'running' ? 'starting' : 'idle',
                      conn_message: state === 'running' ? 'جاري بدء التشغيل...' : 'تم إيقاف البوت',
                    }
                  }
                : c
            )
          }))
        }
        qc.setQueryData(['castles', userId], nextData)
        if (nextData.pages[0]?.items) {
          saveCachedCastles(userId, nextData.pages[0].items)
        }
      }
      return { prevData }
    },
    onError: (_err, _vars, context) => {
      if (context?.prevData) {
        qc.setQueryData(['castles', userId], context.prevData)
      }
    },
    onSettled: (_data, _err, vars) => {
      qc.invalidateQueries({ queryKey: ['castles', userId] })
      if (vars?.castle?.id) {
        qc.invalidateQueries({ queryKey: ['castle', userId, vars.castle.id] })
      }
    },
  })
}

// ─── Batch Stop All Bots (طلب موحد وسريع) ──────────────────
export function useStopUserBots(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async () => {
      await stopUserBots(userId)
    },
    onMutate: async () => {
      await qc.cancelQueries({ queryKey: ['castles', userId] })
      const prevData = qc.getQueryData<any>(['castles', userId])
      if (prevData?.pages) {
        qc.setQueryData(['castles', userId], {
          ...prevData,
          pages: prevData.pages.map((page: any) => ({
            ...page,
            items: (page.items || []).map((c: Castle) => ({
              ...c,
              bot_status: {
                ...c.bot_status,
                state: 'idle',
                conn_state: 'idle',
                conn_message: 'تم إيقاف البوت بواسطة المستخدم',
              },
            })),
          })),
        })
      }
      return { prevData }
    },
    onError: (_err, _vars, context) => {
      if (context?.prevData) {
        qc.setQueryData(['castles', userId], context.prevData)
      }
    },
    onSettled: () => {
      setTimeout(() => {
        qc.invalidateQueries({ queryKey: ['castles', userId] })
      }, 1500)
    },
  })
}

// ─── Update castle config ──────────────────────────────────
export function useUpdateCastleConfig(userId: string, castleId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (config: Partial<CastleConfig>) => {
      // إرسال كافة إعدادات المهام المحددة دون استبعاد أي مهمة
      const cleanCfg: Record<string, any> = {}
      for (const [key, val] of Object.entries(config || {})) {
        if (val !== undefined) {
          cleanCfg[key] = val
        }
      }
      const res = await updateCastle(castleId, {
        config: cleanCfg,
      })
      return res.castle
    },
    onSuccess: (updatedCastle) => {
      // دمج آمن يحمي حقول الباقات (allowed_tasks / packages / subscription_ids) من المسح إذا لم ترد في رد جزئي
      const mergePreservingPackages = (prev: Castle | undefined, next: Castle | undefined): Castle => {
        const merged = {
          ...(prev || {}),
          ...(next || {}),
          config: mergeCastleConfig(((next?.config || prev?.config) as unknown as Record<string, unknown>) || {}),
        } as Castle
        if (next && next.allowed_tasks === undefined && prev && prev.allowed_tasks !== undefined) {
          merged.allowed_tasks = prev.allowed_tasks
          merged.packages = prev.packages
          merged.subscription_ids = prev.subscription_ids
        }
        return merged
      }

      // 1. تحديث مباشر لكاش القلعة الفردية المتزامنة مع useCastle(userId, castleId)
      if (updatedCastle) {
        const prevSingle = qc.getQueryData<Castle>(['castle', userId, castleId])
        const formatted = mergePreservingPackages(prevSingle, updatedCastle)
        qc.setQueryData(['castle', userId, castleId], formatted)
        qc.setQueryData(['castle', castleId], formatted)
      } else {
        qc.invalidateQueries({ queryKey: ['castle', userId, castleId] })
        qc.invalidateQueries({ queryKey: ['castle', castleId] })
      }

      // 2. تحديث مباشر للقلعة داخل قائمة كاش القلاع دون طلب الشبكة (القضاء على عاصفة الـ Invalidation)
      qc.setQueryData<any>(['castles', userId], (old: any) => {
        if (!old) return old
        if (old.pages) {
          const updatedPages = old.pages.map((page: any) => ({
            ...page,
            items: (page.items || []).map((c: Castle) =>
              c.id === castleId ? mergePreservingPackages(c, updatedCastle) : c
            ),
          }))
          const allItems = updatedPages.flatMap((p: any) => p.items)
          saveCachedCastles(userId, allItems)
          return { ...old, pages: updatedPages }
        }
        if (Array.isArray(old)) {
          const updatedArr = old.map((c: Castle) =>
            c.id === castleId ? mergePreservingPackages(c, updatedCastle) : c
          )
          saveCachedCastles(userId, updatedArr)
          return updatedArr
        }
        return old
      })
    },
  })
}

// ─── Batch update castle configs ────────────────────────────
export function useBatchUpdateCastleConfigs(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ castleIds, config }: { castleIds: string[]; config: Partial<CastleConfig> }) => {
      const cleanCfg: Record<string, any> = {}
      for (const [key, val] of Object.entries(config || {})) {
        if (val !== undefined) {
          cleanCfg[key] = val
        }
      }
      await Promise.all(
        castleIds.map(cid =>
          updateCastle(cid, {
            config: cleanCfg,
          })
        )
      )
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['castles', userId] })
    },
  })
}

// ─── User package wallet ───────────────────────────────────
export function useUserWallet(userId: string, enabled = true) {
  const { user } = useAuth()
  // المشرف الذي يعرض مستخدماً آخر يجلب محفظة ذلك المستخدم (لا محفظته الشخصية)
  const viewingOther = Boolean(userId && user?.uid && user.uid !== userId)
  return useQuery({
    queryKey: ['user_wallet', userId],
    queryFn: () => (viewingOther ? fetchAdminUserSubscriptions(userId) : fetchUserSubscriptionsWallet()),
    staleTime: 15_000,
    enabled: Boolean(userId) && Boolean(user?.uid) && enabled,
  })
}

// ─── Assign / switch / detach multi-packages on a castle ───
export function useUpdateCastleSubscriptions(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({
      castleId,
      subscriptionIds,
      requestedPackageIds,
    }: {
      castleId: string
      subscriptionIds: number[]
      requestedPackageIds?: string[]
    }) => {
      return await updateCastleSubscriptionsApi(castleId, subscriptionIds, requestedPackageIds)
    },
    onSuccess: (_data, vars) => {
      qc.invalidateQueries({ queryKey: ['castles', userId] })
      qc.invalidateQueries({ queryKey: ['castle', userId, vars.castleId] })
      qc.invalidateQueries({ queryKey: ['user_wallet', userId] })
    },
  })
}

// ─── Bulk assign/update all castles for one subscription ───
export function useUpdateSubscriptionCastles(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ subId, castleIds }: { subId: number; castleIds: string[] }) => {
      return await updateSubscriptionCastlesApi(subId, castleIds)
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['castles', userId] })
      qc.invalidateQueries({ queryKey: ['user_wallet', userId] })
    },
  })
}

// ─── Add new castle ───────────────────────────────────────
export function useAddCastle(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({
      email,
      password,
      subscription_ids,
      requested_package_ids,
    }: {
      email: string
      password: string
      subscription_ids?: number[]
      requested_package_ids?: string[]
    }) => {
      const res = await createCastle({
        email: email.trim(),
        password: password.trim(),
        config: DEFAULT_CASTLE_CONFIG as unknown as Record<string, unknown>,
        subscription_ids,
        requested_package_ids,
      })
      return { id: res.castle.id, isPending: !res.castle.is_active }
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['castles', userId] })
      qc.invalidateQueries({ queryKey: ['user_wallet', userId] })
      qc.invalidateQueries({ queryKey: ['user', userId] })
      qc.invalidateQueries({ queryKey: ['admin_users'] })
      qc.invalidateQueries({ queryKey: ['admin_stats'] })
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new Event('ibra:refresh-profile'))
      }
    },
  })
}

// ─── Update castle credentials ─────────────────────────────
export function useUpdateCastleCredentials(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ castleId, email, password }: { castleId: string; email: string; password?: string }) => {
      await updateCastleCredentials(castleId, {
        email: email.trim(),
        password: password?.trim(),
      })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['castles', userId] })
    },
  })
}

// ─── Toggle castle active ──────────────────────────────────
export function useToggleCastleActive(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ castleId, isActive }: { castleId: string; isActive: boolean }) => {
      await toggleCastleActive(castleId, isActive)
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['castles', userId] })
    },
  })
}

// ─── Delete castle ─────────────────────────────────────────
export function useDeleteCastle(userId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ castleId }: { castleId: string; wasActive?: boolean }) => {
      await deleteCastle(castleId)
    },
    onSuccess: (_, { castleId }) => {
      qc.setQueryData(['castles', userId], (old: any) => {
        if (!old?.pages) return old
        const nextPages = old.pages.map((page: any) => ({
          ...page,
          items: (page.items || []).filter((c: Castle) => c.id !== castleId),
        }))
        const flatItems = nextPages.flatMap((p: any) => p.items)
        saveCachedCastles(userId, flatItems)
        return {
          ...old,
          pages: nextPages,
        }
      })
      qc.invalidateQueries({ queryKey: ['castles', userId] })
      qc.invalidateQueries({ queryKey: ['user_wallet', userId] })
      qc.invalidateQueries({ queryKey: ['user', userId] })
      qc.invalidateQueries({ queryKey: ['admin_users'] })
      qc.invalidateQueries({ queryKey: ['admin_stats'] })
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new Event('ibra:refresh-profile'))
      }
    },
  })
}
