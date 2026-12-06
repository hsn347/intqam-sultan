import { useState, useEffect, useMemo, useCallback, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import {
  History, Search, X, RefreshCw, Copy, UserPlus, UserCheck, CheckCheck,
  SlidersHorizontal, Ban, ShieldCheck, Clock, Trash2, PauseCircle,
  Bot, User as UserIcon,
} from 'lucide-react'
import toast from 'react-hot-toast'
import { AdminLayout } from '../components/layout/AdminLayout'
import { fetchSubscriptionLogs } from '../lib/botApi'
import type {
  SubscriptionAuditLogItem,
  SubscriptionLogCategory,
  SubscriptionLogsCounts,
} from '../types'

const PAGE_SIZE = 20

function parseTs(s?: string | null): number | null {
  if (!s) return null
  const ts = new Date(s).getTime()
  return Number.isNaN(ts) ? null : ts
}

function formatYMD(ts: number): string {
  const d = new Date(ts)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}/${p(d.getMonth() + 1)}/${p(d.getDate())}`
}

function formatDateTime(ts: number): string {
  const d = new Date(ts)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${formatYMD(ts)} ${p(d.getHours())}:${p(d.getMinutes())}`
}

function getDayKey(ts: number): string {
  const d = new Date(ts)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function isLifetimeIso(iso?: string | null): boolean {
  if (!iso) return false
  const ts = parseTs(iso)
  return ts !== null && new Date(ts).getFullYear() >= 2090
}

interface ActionVisual {
  icon: typeof History
  iconBoxCls: string
  badgeCls: string
  titleKey: string
}

function getActionVisual(item: SubscriptionAuditLogItem): ActionVisual {
  const det = item.details || {}
  switch (item.action) {
    case 'user_registered':
      return {
        icon: UserPlus,
        iconBoxCls: 'bg-indigo-500/10 text-indigo-600 dark:text-indigo-400 border-indigo-500/25',
        badgeCls: 'bg-indigo-500/10 text-indigo-700 dark:text-indigo-300 border-indigo-500/20',
        titleKey: 'admin.logs.actions.userRegistered',
      }
    case 'approve_user':
      return {
        icon: UserCheck,
        iconBoxCls: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/25',
        badgeCls: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/20',
        titleKey: 'admin.logs.actions.approveUser',
      }
    case 'approve_all_users':
      return {
        icon: CheckCheck,
        iconBoxCls: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/25',
        badgeCls: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/20',
        titleKey: 'admin.logs.actions.approveAllUsers',
      }
    case 'ban_user':
      return {
        icon: Ban,
        iconBoxCls: 'bg-rose-500/10 text-rose-600 dark:text-rose-400 border-rose-500/25',
        badgeCls: 'bg-rose-500/10 text-rose-700 dark:text-rose-300 border-rose-500/20',
        titleKey: 'admin.logs.actions.banUser',
      }
    case 'unban_user':
      return {
        icon: ShieldCheck,
        iconBoxCls: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/25',
        badgeCls: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/20',
        titleKey: 'admin.logs.actions.unbanUser',
      }
    case 'subscription_expired':
      return {
        icon: Clock,
        iconBoxCls: 'bg-orange-500/10 text-orange-600 dark:text-orange-400 border-orange-500/25',
        badgeCls: 'bg-orange-500/10 text-orange-700 dark:text-orange-300 border-orange-500/20',
        titleKey: 'admin.logs.actions.subscriptionExpired',
      }
    case 'delete_user':
      return {
        icon: Trash2,
        iconBoxCls: 'bg-rose-500/10 text-rose-600 dark:text-rose-400 border-rose-500/25',
        badgeCls: 'bg-rose-500/10 text-rose-700 dark:text-rose-300 border-rose-500/20',
        titleKey: 'admin.logs.actions.deleteUser',
      }
    default: {
      const becameSuspended = det.new_status === 'suspended' && det.old_status !== 'suspended'
      if (becameSuspended) {
        return {
          icon: PauseCircle,
          iconBoxCls: 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/25',
          badgeCls: 'bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-500/20',
          titleKey: 'admin.logs.actions.suspendSubscription',
        }
      }
      return {
        icon: SlidersHorizontal,
        iconBoxCls: 'bg-sky-500/10 text-sky-600 dark:text-sky-400 border-sky-500/25',
        badgeCls: 'bg-sky-500/10 text-sky-700 dark:text-sky-300 border-sky-500/20',
        titleKey: 'admin.logs.actions.updateSubscription',
      }
    }
  }
}

interface DiffChip {
  text: string
  tone: 'emerald' | 'sky' | 'amber' | 'rose' | 'neutral'
}

const CHIP_TONE_CLS: Record<DiffChip['tone'], string> = {
  emerald: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border-emerald-500/20',
  sky: 'bg-sky-500/10 text-sky-700 dark:text-sky-300 border-sky-500/20',
  amber: 'bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-500/20',
  rose: 'bg-rose-500/10 text-rose-700 dark:text-rose-300 border-rose-500/20',
  neutral: 'bg-slate-100 dark:bg-white/[0.06] text-slate-600 dark:text-slate-300 border-slate-200/80 dark:border-white/10',
}

function buildDiffChips(
  item: SubscriptionAuditLogItem,
  t: (k: string, opts?: any) => string,
): DiffChip[] {
  const det = item.details || {}
  const chips: DiffChip[] = []

  if (item.action === 'approve_user') {
    const days = Number(det.days ?? 3)
    const mc = Number(det.max_castles ?? 10)
    chips.push({ text: t('admin.logs.chips.trialDuration', { days }), tone: 'emerald' })
    chips.push({ text: t('admin.logs.chips.castlesQuota', { count: mc }), tone: 'sky' })
    return chips
  }

  if (item.action === 'approve_all_users') {
    const cnt = Number(det.approved_count ?? 0)
    const days = Number(det.days ?? 3)
    const mc = Number(det.max_castles ?? 10)
    chips.push({ text: t('admin.logs.chips.approvedUsersCount', { count: cnt }), tone: 'emerald' })
    chips.push({ text: t('admin.logs.chips.trialDuration', { days }), tone: 'sky' })
    chips.push({ text: t('admin.logs.chips.castlesQuota', { count: mc }), tone: 'neutral' })
    if (Array.isArray(det.approved_users_sample) && det.approved_users_sample.length > 0) {
      chips.push({
        text: det.approved_users_sample.slice(0, 4).join('، ') + (det.approved_users_sample.length > 4 ? '…' : ''),
        tone: 'neutral',
      })
    }
    return chips
  }

  if (item.action === 'user_registered') {
    chips.push({ text: t('admin.pendingApproval'), tone: 'amber' })
    if (item.target_tenant_domain) {
      chips.push({ text: item.target_tenant_domain, tone: 'neutral' })
    }
    return chips
  }

  if (item.action === 'ban_user') {
    const reason = String(det.reason || '').trim()
    if (reason) {
      chips.push({ text: t('admin.logs.chips.reason', { reason }), tone: 'rose' })
    }
    const stopped = Number(det.stopped_castles_count ?? 0)
    if (stopped > 0) {
      chips.push({ text: t('admin.logs.chips.stoppedCastles', { count: stopped }), tone: 'amber' })
    }
    return chips
  }

  if (item.action === 'unban_user') {
    const promoted = Array.isArray(det.promoted_castles) ? det.promoted_castles.length : 0
    if (promoted > 0) {
      chips.push({ text: t('admin.logs.chips.promotedCastles', { count: promoted }), tone: 'emerald' })
    }
    return chips
  }

  if (item.action === 'subscription_expired') {
    const expTs = parseTs(det.expired_at)
    if (expTs !== null) {
      chips.push({ text: t('admin.logs.chips.expiredAt', { date: formatYMD(expTs) }), tone: 'amber' })
    }
    const stopped = Number(det.stopped_castles_count ?? 0)
    if (stopped > 0) {
      chips.push({ text: t('admin.logs.chips.stoppedCastles', { count: stopped }), tone: 'rose' })
    }
    return chips
  }

  if (item.action === 'delete_user') {
    const deletedCastles = Number(det.deleted_castles_count ?? 0)
    if (deletedCastles > 0) {
      chips.push({ text: t('admin.logs.chips.deletedCastles', { count: deletedCastles }), tone: 'rose' })
    }
    return chips
  }

  // update_subscription — show exact before -> after diffs
  if (typeof det.old_max_castles === 'number' && typeof det.new_max_castles === 'number' && det.old_max_castles !== det.new_max_castles) {
    chips.push({
      text: t('admin.logs.chips.castlesDiff', { old: det.old_max_castles, next: det.new_max_castles }),
      tone: det.new_max_castles > det.old_max_castles ? 'emerald' : 'amber',
    })
  } else if (det.old_max_castles === undefined && typeof det.max_castles_allowed === 'number') {
    chips.push({ text: t('admin.logs.chips.castlesQuota', { count: det.max_castles_allowed }), tone: 'sky' })
  }

  if (det.expiry_changed || (det.old_expires_at === undefined && det.expires_at)) {
    const newIso = det.new_expires_at ?? det.expires_at
    if (isLifetimeIso(newIso)) {
      chips.push({ text: t('admin.logs.chips.durationLifetime'), tone: 'emerald' })
    } else {
      const newTs = parseTs(newIso)
      const delta = typeof det.days_delta === 'number' ? det.days_delta : null
      if (delta !== null && delta !== 0) {
        const sign = delta > 0 ? `+${delta}` : String(delta)
        chips.push({
          text: newTs !== null
            ? t('admin.logs.chips.durationDeltaDate', { delta: sign, date: formatYMD(newTs) })
            : t('admin.logs.chips.durationDelta', { delta: sign }),
          tone: delta > 0 ? 'emerald' : 'amber',
        })
      } else if (newTs !== null) {
        chips.push({ text: t('admin.logs.chips.durationUntil', { date: formatYMD(newTs) }), tone: 'sky' })
      }
    }
  } else if (typeof det.days === 'number' && det.days > 0) {
    chips.push({ text: t('admin.logs.chips.durationDelta', { delta: `+${det.days}` }), tone: 'emerald' })
  }

  if (det.allowed_tasks_updated) {
    const oldCnt = typeof det.old_allowed_tasks_count === 'number' ? det.old_allowed_tasks_count : null
    const newCnt = typeof det.new_allowed_tasks_count === 'number'
      ? det.new_allowed_tasks_count
      : (typeof det.allowed_tasks_count === 'number' ? det.allowed_tasks_count : 29)
    if (oldCnt !== null && oldCnt !== newCnt) {
      chips.push({
        text: t('admin.logs.chips.tasksDiff', { old: oldCnt, next: newCnt }),
        tone: newCnt >= 29 ? 'emerald' : 'amber',
      })
    } else {
      chips.push({
        text: newCnt >= 29
          ? t('admin.logs.chips.tasksAllOpen')
          : t('admin.logs.chips.tasksCount', { count: newCnt }),
        tone: newCnt >= 29 ? 'emerald' : 'amber',
      })
    }
  }

  if (det.old_status && det.new_status && det.old_status !== det.new_status) {
    if (det.new_status === 'suspended') {
      chips.push({ text: t('admin.logs.chips.statusSuspended'), tone: 'amber' })
    } else if (det.old_status === 'suspended' && det.new_status === 'approved') {
      chips.push({ text: t('admin.logs.chips.statusReactivated'), tone: 'emerald' })
    }
  } else if (det.subscription_status === 'suspended' && !det.old_status) {
    chips.push({ text: t('admin.logs.chips.statusSuspended'), tone: 'amber' })
  }

  const promoted = Array.isArray(det.promoted_castles) ? det.promoted_castles.length : 0
  const demoted = Array.isArray(det.demoted_castles) ? det.demoted_castles.length : 0
  if (promoted > 0) chips.push({ text: t('admin.logs.chips.promotedCastles', { count: promoted }), tone: 'emerald' })
  if (demoted > 0) chips.push({ text: t('admin.logs.chips.demotedCastles', { count: demoted }), tone: 'amber' })

  return chips
}

export function AdminSubscriptionLogsPage() {
  const { t } = useTranslation()

  const [category, setCategory] = useState<SubscriptionLogCategory>('all')
  const [searchInput, setSearchInput] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')

  const [items, setItems] = useState<SubscriptionAuditLogItem[]>([])
  const [counts, setCounts] = useState<SubscriptionLogsCounts>({
    all: 0, approve: 0, update: 0, ban: 0, expired: 0, register: 0, delete: 0,
  })
  const [hasMore, setHasMore] = useState(false)
  const [nextBeforeId, setNextBeforeId] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const sentinelRef = useRef<HTMLDivElement | null>(null)
  const loadingMoreRef = useRef(false)
  const reqSeqRef = useRef(0)

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(searchInput.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [searchInput])

  const loadFirstPage = useCallback(
    async (opts?: { isRefresh?: boolean }) => {
      const seq = ++reqSeqRef.current
      loadingMoreRef.current = false
      setLoadingMore(false)
      if (opts?.isRefresh) setRefreshing(true)
      else setLoading(true)
      setErrorMsg(null)
      try {
        const res = await fetchSubscriptionLogs({
          limit: PAGE_SIZE,
          category,
          search: debouncedSearch,
        })
        if (seq !== reqSeqRef.current) return
        setItems(res.logs)
        if (res.counts) setCounts(res.counts)
        setHasMore(res.has_more)
        setNextBeforeId(res.next_before_id)
      } catch (err: any) {
        if (seq !== reqSeqRef.current) return
        setErrorMsg(err?.message || t('common.error'))
      } finally {
        if (seq === reqSeqRef.current) {
          setLoading(false)
          setRefreshing(false)
        }
      }
    },
    [category, debouncedSearch, t],
  )

  useEffect(() => {
    void loadFirstPage()
  }, [loadFirstPage])

  const handleLoadMore = useCallback(async () => {
    if (!hasMore || !nextBeforeId || loadingMoreRef.current) return
    const seq = reqSeqRef.current
    loadingMoreRef.current = true
    setLoadingMore(true)
    try {
      const res = await fetchSubscriptionLogs({
        limit: PAGE_SIZE,
        beforeId: nextBeforeId,
        category,
        search: debouncedSearch,
      })
      if (seq !== reqSeqRef.current) return
      setItems(prev => {
        const seen = new Set(prev.map(x => x.id))
        const fresh = res.logs.filter(x => !seen.has(x.id))
        return [...prev, ...fresh]
      })
      if (res.counts) setCounts(res.counts)
      setHasMore(res.has_more)
      setNextBeforeId(res.next_before_id)
    } catch (err: any) {
      if (seq === reqSeqRef.current) {
        toast.error(err?.message || t('common.error'))
      }
    } finally {
      if (seq === reqSeqRef.current) {
        loadingMoreRef.current = false
        setLoadingMore(false)
      }
    }
  }, [hasMore, nextBeforeId, category, debouncedSearch, t])

  // تحميل تلقائي عند التمرير للأسفل (Infinite Scroll via IntersectionObserver)
  useEffect(() => {
    const el = sentinelRef.current
    if (!el || !hasMore || loading) return
    const observer = new IntersectionObserver(
      entries => {
        if (entries[0]?.isIntersecting) {
          void handleLoadMore()
        }
      },
      { rootMargin: '240px 0px' },
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [hasMore, loading, handleLoadMore])

  const formatAgo = useCallback(
    (ts: number): string => {
      const minutes = Math.max(0, Math.floor((Date.now() - ts) / 60000))
      if (minutes < 1) return t('admin.bannedCastles.justNow')
      if (minutes < 60) return t('admin.bannedCastles.minutesAgo', { count: minutes })
      const hours = Math.floor(minutes / 60)
      if (hours < 24) return t('admin.bannedCastles.hoursAgo', { count: hours })
      return t('admin.bannedCastles.daysAgo', { count: Math.floor(hours / 24) })
    },
    [t],
  )

  const dayGroups = useMemo(() => {
    const todayKey = getDayKey(Date.now())
    const yesterdayKey = getDayKey(Date.now() - 86400000)
    const groups: { key: string; label: string; items: SubscriptionAuditLogItem[] }[] = []
    const byKey = new Map<string, { key: string; label: string; items: SubscriptionAuditLogItem[] }>()

    for (const item of items) {
      const ts = parseTs(item.created_at)
      const key = ts !== null ? getDayKey(ts) : 'unknown'
      let group = byKey.get(key)
      if (!group) {
        let label = '—'
        if (key === todayKey) label = t('admin.logs.today')
        else if (key === yesterdayKey) label = t('admin.logs.yesterday')
        else if (ts !== null) label = formatYMD(ts)
        group = { key, label, items: [] }
        byKey.set(key, group)
        groups.push(group)
      }
      group.items.push(item)
    }
    return groups
  }, [items, t])

  const copyEmail = async (email: string) => {
    try {
      await navigator.clipboard.writeText(email)
      toast.success(t('admin.bannedCastles.copied'))
    } catch {
      toast.error(t('common.error'))
    }
  }

  const filterChips: { id: SubscriptionLogCategory; label: string; count: number }[] = [
    { id: 'all', label: t('admin.logs.filters.all'), count: counts.all },
    { id: 'approve', label: t('admin.logs.filters.approve'), count: counts.approve },
    { id: 'update', label: t('admin.logs.filters.update'), count: counts.update },
    { id: 'ban', label: t('admin.logs.filters.ban'), count: counts.ban },
    { id: 'expired', label: t('admin.logs.filters.expired'), count: counts.expired },
    { id: 'register', label: t('admin.logs.filters.register'), count: counts.register },
    { id: 'delete', label: t('admin.logs.filters.delete'), count: counts.delete },
  ]

  return (
    <AdminLayout title={t('admin.logs.title')}>
      <div className="space-y-4">
        {/* Header */}
        <div className="flex justify-between items-center gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2.5">
              <h1 className="flex items-center gap-2 font-black text-slate-900 dark:text-white text-xl sm:text-2xl truncate">
                <History size={22} className="text-emerald-600 dark:text-emerald-400 shrink-0" />
                <span className="truncate">{t('admin.logs.title')}</span>
              </h1>
              <span className="bg-emerald-500/10 px-2 py-0.5 border border-emerald-500/20 rounded-md font-mono font-semibold text-[11px] text-emerald-600 dark:text-emerald-400 shrink-0">
                {counts.all}
              </span>
            </div>
            <p className="mt-0.5 text-slate-500 dark:text-slate-400 text-xs">
              {t('admin.logs.subtitle')}
            </p>
          </div>

          <button
            type="button"
            onClick={() => void loadFirstPage({ isRefresh: true })}
            disabled={refreshing || loading}
            title={t('admin.refreshData')}
            className="flex items-center gap-1.5 bg-white dark:bg-white/5 disabled:opacity-60 shadow-xs px-3 py-2 border border-slate-200/80 dark:border-white/10 rounded-xl font-semibold text-slate-700 dark:text-slate-200 text-xs active:scale-95 cursor-pointer shrink-0"
          >
            <RefreshCw size={14} className={refreshing ? 'animate-spin text-emerald-500' : 'text-slate-500 dark:text-slate-400'} />
            <span className="hidden sm:inline">{t('admin.refreshData')}</span>
          </button>
        </div>

        {/* Mobile-First Unified Filter Strip + Search */}
        <div className="space-y-2.5 bg-white dark:bg-[#0c1410] shadow-xs p-2.5 sm:p-3.5 border border-slate-200/80 dark:border-white/8 rounded-2xl">
          <div className="flex sm:flex-wrap items-center gap-1.5 -mx-2.5 sm:mx-0 px-2.5 sm:px-0 overflow-x-auto sm:overflow-visible [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            {filterChips.map(f => {
              const isSelected = category === f.id
              const numCls = isSelected
                ? 'bg-white/20 text-white'
                : f.id === 'ban' && f.count > 0
                  ? 'bg-rose-500/15 text-rose-700 dark:text-rose-300'
                  : f.id === 'expired' && f.count > 0
                    ? 'bg-orange-500/15 text-orange-700 dark:text-orange-300'
                    : 'bg-slate-100 dark:bg-white/10 text-slate-600 dark:text-slate-300'

              return (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => setCategory(f.id)}
                  className={`flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 rounded-xl text-xs font-bold border whitespace-nowrap shrink-0 cursor-pointer ${
                    isSelected
                      ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs'
                      : 'bg-slate-50 dark:bg-white/[0.03] text-slate-700 dark:text-slate-300 border-slate-200/80 dark:border-white/10 hover:bg-slate-100 dark:hover:bg-white/[0.06]'
                  } ${f.count === 0 && !isSelected ? 'opacity-60' : ''}`}
                >
                  <span>{f.label}</span>
                  <span className={`font-mono text-[11px] px-1.5 py-0.2 rounded-md ${numCls}`}>
                    {f.count}
                  </span>
                </button>
              )
            })}
          </div>

          <div className="relative w-full sm:max-w-sm">
            <Search size={14} className="top-1/2 z-10 absolute text-slate-400 -translate-y-1/2 pointer-events-none start-3" />
            <input
              type="text"
              dir="auto"
              autoComplete="off"
              spellCheck={false}
              value={searchInput}
              onChange={e => setSearchInput(e.target.value)}
              placeholder={t('admin.logs.searchPlaceholder')}
              className="admin-search-input shadow-xs py-1.5 rounded-xl outline-none w-full h-9 text-sm sm:text-xs"
              style={{ paddingInlineStart: '2.1rem', paddingInlineEnd: '2.1rem' }}
            />
            {searchInput && (
              <button
                type="button"
                onClick={() => setSearchInput('')}
                className="top-1/2 z-10 absolute flex justify-center items-center w-7 h-7 text-slate-400 -translate-y-1/2 cursor-pointer end-1.5"
                aria-label={t('accounts.clearSearch')}
              >
                <X size={13} />
              </button>
            )}
          </div>
        </div>

        {/* Error State */}
        {errorMsg && (
          <div className="bg-rose-50 dark:bg-rose-500/10 p-3.5 border border-rose-200 dark:border-rose-500/25 rounded-2xl text-rose-700 dark:text-rose-300 text-xs font-semibold text-center">
            {errorMsg}
          </div>
        )}

        {/* Day-Grouped Timeline */}
        {loading ? (
          <div className="bg-white dark:bg-[#0c1410] py-16 border border-slate-200/80 dark:border-white/8 rounded-2xl text-slate-400 text-sm text-center">
            {t('common.loading')}
          </div>
        ) : dayGroups.length === 0 ? (
          <div className="flex flex-col items-center gap-2.5 bg-white dark:bg-[#0c1410] py-16 border border-slate-200/80 dark:border-white/8 rounded-2xl text-slate-400 text-center">
            <History size={32} className="opacity-40" />
            <span className="text-sm">{t('admin.logs.empty')}</span>
            {(category !== 'all' || debouncedSearch) && (
              <button
                type="button"
                onClick={() => {
                  setCategory('all')
                  setSearchInput('')
                }}
                className="bg-emerald-500/10 px-3 py-1.5 border border-emerald-500/25 rounded-lg font-semibold text-emerald-600 dark:text-emerald-400 text-xs cursor-pointer"
              >
                {t('admin.logs.resetFilters')}
              </button>
            )}
          </div>
        ) : (
          <div className="space-y-5">
            {dayGroups.map(group => (
              <section key={group.key} className="space-y-2">
                {/* Day Header */}
                <div className="flex items-center gap-2 px-1">
                  <span className="bg-slate-200/80 dark:bg-white/10 px-2.5 py-0.5 rounded-full font-bold text-slate-700 dark:text-slate-300 text-xs">
                    {group.label}
                  </span>
                  <span className="font-mono text-[11px] text-slate-400">
                    ({group.items.length})
                  </span>
                  <div className="flex-1 bg-slate-200/70 dark:bg-white/8 h-px" />
                </div>

                {/* Day Events */}
                <div className="space-y-2">
                  {group.items.map(item => {
                    const visual = getActionVisual(item)
                    const IconComp = visual.icon
                    const chips = buildDiffChips(item, t)
                    const ts = parseTs(item.created_at)
                    const isBulk = item.target_uid === '*'
                    const isSystemActor = !item.actor_email || item.actor_email === 'system' || item.actor_uid === 'system'

                    return (
                      <div
                        key={item.id}
                        className="flex items-start gap-3 bg-white dark:bg-[#0c1410] shadow-xs p-3 sm:p-3.5 border border-slate-200/80 dark:border-white/8 rounded-2xl"
                      >
                        {/* Event Icon */}
                        <div className={`flex justify-center items-center w-9 h-9 rounded-xl border shrink-0 mt-0.5 ${visual.iconBoxCls}`}>
                          <IconComp size={16} />
                        </div>

                        {/* Content */}
                        <div className="flex-1 space-y-1.5 min-w-0">
                          {/* Row 1: Action title + Timestamp */}
                          <div className="flex flex-wrap justify-between items-center gap-1.5">
                            <span className={`inline-flex items-center px-2 py-0.5 rounded-md border font-bold text-xs ${visual.badgeCls}`}>
                              {t(visual.titleKey)}
                            </span>

                            {ts !== null && (
                              <div className="flex items-center gap-1.5 text-[11px] text-slate-400 shrink-0">
                                <span className="font-semibold text-slate-500 dark:text-slate-400">
                                  {formatAgo(ts)}
                                </span>
                                <span className="hidden sm:inline opacity-50">•</span>
                                <span className="hidden sm:inline font-mono text-[10px]" dir="ltr">
                                  {formatDateTime(ts)}
                                </span>
                              </div>
                            )}
                          </div>

                          {/* Row 2: Target User Identity */}
                          {!isBulk && (
                            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 min-w-0 text-xs">
                              <span className="font-bold text-slate-900 dark:text-white truncate">
                                {item.target_username || item.target_email || item.target_uid}
                              </span>
                              {item.target_email && (
                                <span className="inline-flex items-center gap-1 min-w-0">
                                  <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400 truncate select-all" dir="ltr">
                                    {item.target_email}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => void copyEmail(item.target_email)}
                                    className="p-0.5 rounded text-slate-400 hover:text-emerald-600 dark:hover:text-emerald-400 cursor-pointer shrink-0"
                                    title={t('admin.bannedCastles.copyEmail')}
                                    aria-label={t('admin.bannedCastles.copyEmail')}
                                  >
                                    <Copy size={11} />
                                  </button>
                                </span>
                              )}
                            </div>
                          )}

                          {/* Row 3: Before -> After Diff Chips */}
                          {chips.length > 0 && (
                            <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                              {chips.map((c, idx) => (
                                <span
                                  key={idx}
                                  className={`inline-flex items-center px-2 py-0.5 rounded-lg border font-semibold text-[11px] ${CHIP_TONE_CLS[c.tone]}`}
                                >
                                  {c.text}
                                </span>
                              ))}
                            </div>
                          )}

                          {/* Row 4: Actor + Mobile Exact Timestamp */}
                          <div className="flex flex-wrap justify-between items-center gap-2 pt-0.5 text-[10px] text-slate-400 dark:text-slate-500">
                            <span className="inline-flex items-center gap-1 truncate">
                              {isSystemActor ? <Bot size={11} /> : <UserIcon size={11} />}
                              <span>
                                {isSystemActor
                                  ? t('admin.logs.actorSystem')
                                  : item.action === 'user_registered'
                                    ? t('admin.logs.actorSelf')
                                    : t('admin.logs.actorAdmin', { actor: item.actor_email })}
                              </span>
                            </span>
                            {ts !== null && (
                              <span className="sm:hidden font-mono" dir="ltr">
                                {formatDateTime(ts)}
                              </span>
                            )}
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              </section>
            ))}

            {/* Infinite Scroll Sentinel */}
            {hasMore && (
              <div ref={sentinelRef} className="flex justify-center items-center py-3 min-h-[44px]">
                {loadingMore ? (
                  <div className="flex items-center gap-2 text-slate-500 dark:text-slate-400 text-xs font-semibold">
                    <div className="border-2 border-emerald-500/30 border-t-emerald-500 rounded-full w-4 h-4 animate-spin" />
                    <span>{t('common.loading')}</span>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => void handleLoadMore()}
                    className="text-slate-400 hover:text-emerald-600 dark:hover:text-emerald-400 text-xs font-semibold cursor-pointer"
                  >
                    {t('admin.logs.loadMore')}
                  </button>
                )}
              </div>
            )}

            <p className="text-[11px] text-slate-400 dark:text-slate-500 text-center">
              {t('admin.logs.retentionNote')}
            </p>
          </div>
        )}
      </div>
    </AdminLayout>
  )
}
