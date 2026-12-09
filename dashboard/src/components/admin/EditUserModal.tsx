import React, { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  X, Calendar, Layers, SlidersHorizontal, Plus, Minus, RotateCcw,
  Infinity as InfinityIcon, Check, UserCheck, Clock, ShieldCheck,
  PauseCircle, Ban, CheckCheck,
} from 'lucide-react'
import toast from 'react-hot-toast'
import {
  updateAdminSubscription,
  approveAdminUser,
  fetchTasksCatalog,
} from '../../lib/botApi'
import type { User, TaskTabDef, TaskCatalogItem } from '../../types'

export type EditUserModalTab = 'subscription' | 'tasks'
type AccountAccessState = 'active' | 'suspended' | 'banned'

const LIFETIME_ISO = '2099-12-31T23:59:59.000Z'
const QUOTA_PRESETS = [1, 3, 5, 10, 20, 50]
const DURATION_ADDS = [
  { days: 1, key: 'admin.modals.addDay' },
  { days: 7, key: 'admin.modals.addWeek' },
  { days: 30, key: 'admin.modals.addMonth' },
]

function formatYMD(d: Date | null): string {
  if (!d || isNaN(d.getTime())) return ''
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function formatDisplayDate(d: Date | null): string {
  if (!d || isNaN(d.getTime())) return '—'
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}/${m}/${day}`
}

export function EditUserModal({
  user,
  initialTab = 'subscription',
  onClose,
}: {
  user: User
  initialTab?: EditUserModalTab
  onClose: () => void
}) {
  const { t, i18n } = useTranslation()
  const lang = (i18n.language || 'ar').slice(0, 2)
  const qc = useQueryClient()

  const [activeTab, setActiveTab] = useState<EditUserModalTab>(initialTab)
  const [saving, setSaving] = useState(false)

  // ── Subscription & Account State ──
  const isPendingApproval = user.subscription?.status === 'pending_approval'
  const [castles, setCastles] = useState<number>(() =>
    isPendingApproval ? 10 : Math.max(0, Number(user.subscription?.max_castles_allowed ?? 1))
  )

  const initialExp = useMemo(() => {
    const now = new Date()
    const raw = user.subscription?.expires_at ? new Date(user.subscription.expires_at) : null
    if (raw && !isNaN(raw.getTime()) && raw.getTime() > now.getTime()) return raw
    return isPendingApproval ? new Date(now.getTime() + 3 * 86400000) : now
  }, [user.uid, user.subscription?.expires_at, isPendingApproval])

  const [targetDate, setTargetDate] = useState<Date>(initialExp)
  const [directDaysInput, setDirectDaysInput] = useState<string>('')

  const [accessState, setAccessState] = useState<AccountAccessState>(() => {
    if (user.is_banned) return 'banned'
    if (user.subscription?.status === 'suspended') return 'suspended'
    return 'active'
  })
  const [banReason, setBanReason] = useState<string>(user.banned_reason || '')

  // ── Allowed Tasks State ──
  const { data: catalog, isLoading: catalogLoading } = useQuery({
    queryKey: ['tasks_catalog'],
    queryFn: fetchTasksCatalog,
    staleTime: 300_000,
  })

  const tabs: TaskTabDef[] = catalog?.tabs || []
  const tasks: TaskCatalogItem[] = catalog?.tasks || []
  const standardKeys = useMemo(() => tasks.filter(x => !x.exclusive).map(x => x.key), [tasks])
  const totalTasks = tasks.length || 30
  const standardTotal = standardKeys.length || 29

  const [selectedTasks, setSelectedTasks] = useState<Set<string> | null>(() => {
    if (user.allowed_tasks === null || user.allowed_tasks === undefined) return null
    return new Set(user.allowed_tasks)
  })
  const [activeCategory, setActiveCategory] = useState<string>('gather')

  useEffect(() => {
    if (tabs.length > 0 && !tabs.some(tb => tb.id === activeCategory)) {
      setActiveCategory(tabs[0].id)
    }
  }, [tabs, activeCategory])

  // Close on Escape
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !saving) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [saving, onClose])

  const effectiveSelected = useMemo(() => {
    if (selectedTasks === null) return new Set(standardKeys)
    return selectedTasks
  }, [selectedTasks, standardKeys])

  const selectedCount = selectedTasks === null ? standardTotal : selectedTasks.size
  const hasExclusiveSelected = useMemo(
    () => tasks.some(x => x.exclusive && effectiveSelected.has(x.key)),
    [tasks, effectiveSelected]
  )
  const isAllTasksSelected = selectedTasks === null || (standardKeys.length > 0 && standardKeys.every(k => effectiveSelected.has(k)))

  const tasksByCategory = useMemo(() => {
    const map: Record<string, TaskCatalogItem[]> = {}
    for (const item of tasks) {
      if (!map[item.tab]) map[item.tab] = []
      map[item.tab].push(item)
    }
    return map
  }, [tasks])

  const nowMs = Date.now()
  const isLifetime = targetDate.getFullYear() >= 2090
  const isExpiredNow = !isLifetime && targetDate.getTime() <= nowMs
  const daysRemaining = isLifetime
    ? 999999
    : (isExpiredNow ? 0 : Math.ceil((targetDate.getTime() - nowMs) / 86400000))

  const getTabLabel = (tb: TaskTabDef) =>
    lang === 'en' ? tb.label_en : lang === 'tr' ? tb.label_tr : tb.label_ar

  const getTaskLabel = (item: TaskCatalogItem) =>
    lang === 'en' ? item.label_en : lang === 'tr' ? item.label_tr : item.label_ar

  // ── Duration Actions ──
  const addDays = (numDays: number) => {
    setDirectDaysInput('')
    setTargetDate(prev => {
      const now = Date.now()
      const base = prev.getFullYear() >= 2090 ? now : Math.max(prev.getTime(), now)
      return new Date(base + numDays * 86400000)
    })
  }

  const handleSetDirectDays = (raw: string) => {
    setDirectDaysInput(raw)
    const parsed = parseInt(raw, 10)
    if (!isNaN(parsed) && parsed >= 0 && parsed <= 36500) {
      const now = Date.now()
      setTargetDate(parsed === 0 ? new Date(now) : new Date(now + parsed * 86400000))
    }
  }

  const handleSetLifetime = () => {
    setDirectDaysInput('')
    setTargetDate(new Date(LIFETIME_ISO))
  }

  const handleResetExpiry = () => {
    setDirectDaysInput('0')
    setTargetDate(new Date())
  }

  // ── Tasks Toggle Actions ──
  const toggleSingleTask = (key: string) => {
    setSelectedTasks(prev => {
      const base = prev === null ? new Set(standardKeys) : new Set(prev)
      if (base.has(key)) base.delete(key)
      else base.add(key)
      return base
    })
  }

  const setCategoryAll = (tabId: string, enable: boolean) => {
    const list = tasksByCategory[tabId] || []
    setSelectedTasks(prev => {
      const base = prev === null ? new Set(standardKeys) : new Set(prev)
      for (const item of list) {
        if (enable) {
          // الفتح الجماعي للقسم يشمل المهام القياسية فقط؛ المهام الحصرية تُمنح يدوياً صراحة
          if (!item.exclusive) base.add(item.key)
        } else {
          base.delete(item.key)
        }
      }
      return base
    })
  }

  const invalidateAll = () => {
    qc.invalidateQueries({ queryKey: ['admin_users'] })
    qc.invalidateQueries({ queryKey: ['admin_stats'] })
    qc.invalidateQueries({ queryKey: ['admin_users_castles'] })
    qc.invalidateQueries({ queryKey: ['castles', user.uid] })
    qc.invalidateQueries({ queryKey: ['castles'] })
  }

  const handleDirectApprove = async () => {
    setSaving(true)
    try {
      await approveAdminUser(user.uid, 3, 10)
      invalidateAll()
      toast.success(t('admin.quickApproveSuccess', { name: user.username || user.email }))
      onClose()
    } catch {
      toast.error(t('common.error'))
    } finally {
      setSaving(false)
    }
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      const isBan = accessState === 'banned'
      const isSusp = accessState === 'suspended'
      const expNow = !isLifetime && targetDate.getTime() <= Date.now()
      const finalStatus = isSusp ? 'suspended' : (expNow ? 'expired' : 'active')
      const finalExpIso = isLifetime ? LIFETIME_ISO : targetDate.toISOString()

      const allowedPayload: string[] | null = selectedTasks === null
        ? null
        : Array.from(effectiveSelected)

      await updateAdminSubscription(user.uid, {
        subscription_status: finalStatus,
        expires_at: finalExpIso,
        max_castles_allowed: Math.max(0, castles),
        allowed_tasks: allowedPayload,
        is_banned: isBan,
        banned_reason: isBan ? banReason.trim() : '',
      })

      invalidateAll()
      toast.success(t('admin.modals.saveSuccess'))
      onClose()
    } catch (err: any) {
      toast.error(err?.message || t('admin.modals.saveError'))
    } finally {
      setSaving(false)
    }
  }

  const currentCatTasks = tasksByCategory[activeCategory] || []
  const currentCatSelectedCount = currentCatTasks.filter(x => effectiveSelected.has(x.key)).length
  const currentCatHasAny = currentCatSelectedCount > 0

  return createPortal(
    <div
      className="z-[100] fixed inset-0 flex justify-center items-center p-2.5 sm:p-4 overflow-hidden"
      onClick={() => !saving && onClose()}
    >
      <div className="fixed inset-0 bg-black/65 dark:bg-black/80" />

      <div
        className="z-10 relative flex flex-col bg-white dark:bg-[#0c1410] shadow-2xl border border-slate-200 dark:border-white/10 rounded-2xl w-full max-w-lg max-h-[90dvh] overflow-hidden text-slate-900 dark:text-gray-100 admin-modal"
        onClick={e => e.stopPropagation()}
      >
        {/* Top Accent Line */}
        <div className={`w-full h-1 shrink-0 ${
          accessState === 'banned'
            ? 'bg-rose-500'
            : accessState === 'suspended'
              ? 'bg-amber-500'
              : 'bg-emerald-500'
        }`} />

        {/* Header */}
        <div className="flex justify-between items-center gap-2.5 px-3.5 sm:px-5 py-2.5 sm:py-3.5 border-slate-200 dark:border-white/8 border-b shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex justify-center items-center bg-emerald-100 dark:bg-emerald-950/70 border border-emerald-200 dark:border-emerald-500/30 rounded-xl w-8 h-8 sm:w-10 sm:h-10 font-black text-emerald-800 dark:text-emerald-400 text-xs sm:text-sm shrink-0">
              {(user.username || user.email)?.[0]?.toUpperCase()}
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <h3 className="font-bold text-slate-900 dark:text-white text-sm sm:text-base truncate">
                  {user.username || t('admin.modals.editUserTitle')}
                </h3>
                {accessState === 'banned' && (
                  <span className="py-0.5 text-[10px] badge badge-red shrink-0">{t('dashboard.bannedBadge')}</span>
                )}
                {accessState === 'suspended' && (
                  <span className="py-0.5 text-[10px] badge badge-yellow shrink-0">{t('admin.table.suspended')}</span>
                )}
              </div>
              <p className="font-mono text-slate-500 dark:text-gray-400 text-[11px] sm:text-xs truncate select-all">
                {user.email}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => !saving && onClose()}
            className="flex justify-center items-center bg-slate-100 dark:bg-white/5 hover:bg-slate-200 dark:hover:bg-white/10 rounded-full w-8 h-8 text-slate-500 dark:text-gray-400 cursor-pointer shrink-0"
            aria-label={t('common.close')}
          >
            <X size={16} />
          </button>
        </div>

        {/* Pending Approval Quick Banner */}
        {isPendingApproval && (
          <div className="flex justify-between items-center gap-2 bg-amber-50 dark:bg-amber-500/10 mx-3.5 sm:mx-5 mt-2.5 p-2 border border-amber-200 dark:border-amber-500/30 rounded-xl shrink-0">
            <div className="flex items-center gap-1.5 min-w-0">
              <Clock className="text-amber-600 dark:text-amber-400 shrink-0" size={14} />
              <span className="font-semibold text-amber-800 dark:text-amber-300 text-[11px] sm:text-xs truncate">
                {t('admin.modalPendingNotice')}
              </span>
            </div>
            <button
              type="button"
              onClick={handleDirectApprove}
              disabled={saving}
              className="flex items-center gap-1 bg-emerald-600 px-2.5 py-1.5 rounded-lg font-bold text-white text-[11px] sm:text-xs cursor-pointer shrink-0 disabled:opacity-50"
            >
              <UserCheck size={13} />
              <span>{t('admin.modalActivateBtn')}</span>
            </button>
          </div>
        )}

        {/* Two-Tab Navigation */}
        <div className="flex gap-1 bg-slate-100/80 dark:bg-white/[0.03] mx-3.5 sm:mx-5 mt-2.5 p-1 border border-slate-200/80 dark:border-white/8 rounded-xl shrink-0">
          <button
            type="button"
            onClick={() => setActiveTab('subscription')}
            className={`flex-1 flex items-center justify-center gap-1.5 py-2 px-2.5 rounded-lg text-xs font-bold cursor-pointer ${
              activeTab === 'subscription'
                ? 'bg-white dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-300 shadow-xs border border-slate-200/80 dark:border-emerald-500/30'
                : 'text-slate-600 dark:text-gray-400 border border-transparent'
            }`}
          >
            <Calendar size={14} />
            <span className="truncate">{t('admin.modals.tabSubscription')}</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab('tasks')}
            className={`flex-1 flex items-center justify-center gap-1.5 py-2 px-2.5 rounded-lg text-xs font-bold cursor-pointer ${
              activeTab === 'tasks'
                ? 'bg-white dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-300 shadow-xs border border-slate-200/80 dark:border-emerald-500/30'
                : 'text-slate-600 dark:text-gray-400 border border-transparent'
            }`}
          >
            <SlidersHorizontal size={14} />
            <span className="truncate">{t('admin.modals.tabTasks')}</span>
            <span className={`font-mono text-[10px] px-1.5 py-0.2 rounded-md shrink-0 ${
              isAllTasksSelected
                ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                : 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
            }`}>
              {selectedCount}/{totalTasks}
            </span>
          </button>
        </div>

        {/* Scrollable Tab Body */}
        <div className="flex-1 space-y-3 sm:space-y-4 px-3.5 sm:px-5 py-3 sm:py-4 overflow-y-auto overscroll-contain">
          {activeTab === 'subscription' ? (
            <>
              {/* 1. Castles Quota */}
              <div className="space-y-2.5 bg-slate-50/90 dark:bg-white/[0.025] p-3 sm:p-3.5 border border-slate-200/80 dark:border-white/8 rounded-xl">
                <div className="flex flex-wrap justify-between items-center gap-1.5 text-xs">
                  <div className="flex items-center gap-1.5 font-bold text-slate-700 dark:text-gray-200">
                    <Layers size={14} className="text-primary-600 dark:text-primary-400" />
                    <span>{t('admin.modals.allowedQuota')}</span>
                  </div>
                  <div className="flex items-center gap-1.5 font-mono text-[11px] text-slate-500 dark:text-slate-400">
                    <span>{t('admin.modals.actualExisting', { count: user.subscription?.current_castles_count ?? 0 })}</span>
                    {(user.subscription?.running_castles_count ?? 0) > 0 && (
                      <span className="bg-emerald-500/15 px-1.5 py-0.5 rounded font-sans font-bold text-[10px] text-emerald-700 dark:text-emerald-300">
                        {t('admin.table.runningCount', { count: user.subscription?.running_castles_count ?? 0 })}
                      </span>
                    )}
                  </div>
                </div>

                {/* Stepper */}
                <div className="flex justify-center items-center gap-3">
                  <button
                    type="button"
                    onClick={() => setCastles(v => Math.max(0, v - 1))}
                    disabled={castles <= 0}
                    className="flex justify-center items-center bg-primary-100 dark:bg-primary-500/15 disabled:opacity-30 rounded-full w-9 h-9 text-primary-800 dark:text-primary-300 active:scale-95 cursor-pointer"
                  >
                    <Minus size={16} />
                  </button>
                  <input
                    type="number"
                    min={0}
                    max={5000}
                    value={castles}
                    onFocus={e => e.currentTarget.select()}
                    onChange={e => {
                      const n = parseInt(e.target.value, 10)
                      setCastles(isNaN(n) ? 0 : Math.max(0, Math.min(5000, n)))
                    }}
                    className="bg-white dark:bg-black/30 py-1 border border-slate-200 dark:border-white/10 rounded-xl w-24 font-mono font-black text-primary-700 dark:text-primary-300 text-lg sm:text-xl text-center focus:outline-none focus:border-primary-500"
                    dir="ltr"
                  />
                  <button
                    type="button"
                    onClick={() => setCastles(v => Math.min(5000, v + 1))}
                    className="flex justify-center items-center bg-primary-100 dark:bg-primary-500/15 rounded-full w-9 h-9 text-primary-800 dark:text-primary-300 active:scale-95 cursor-pointer"
                  >
                    <Plus size={16} />
                  </button>
                </div>

                {/* Quota Preset Chips — 1 clean row of 6 */}
                <div className="gap-1.5 grid grid-cols-6">
                  {QUOTA_PRESETS.map(n => (
                    <button
                      key={n}
                      type="button"
                      onClick={() => setCastles(n)}
                      className={`py-1.5 rounded-lg font-mono font-bold text-xs text-center active:scale-95 cursor-pointer ${
                        castles === n
                          ? 'bg-primary-600 text-white shadow-xs'
                          : 'bg-white dark:bg-white/5 text-slate-700 dark:text-gray-300 border border-slate-200 dark:border-white/10'
                      }`}
                    >
                      {n}
                    </button>
                  ))}
                </div>
              </div>

              {/* 2. Subscription Duration Editor */}
              <div className="space-y-2.5 bg-slate-50/90 dark:bg-white/[0.025] p-3 sm:p-3.5 border border-slate-200/80 dark:border-white/8 rounded-xl">
                <div className="flex justify-between items-center text-xs">
                  <div className="flex items-center gap-1.5 font-bold text-slate-700 dark:text-gray-200">
                    <Calendar size={14} className="text-emerald-600 dark:text-emerald-400" />
                    <span>{t('admin.modals.subDuration')}</span>
                  </div>
                  <span className={`font-bold text-xs ${
                    isLifetime
                      ? 'text-emerald-600 dark:text-emerald-400'
                      : isExpiredNow
                        ? 'text-rose-600 dark:text-rose-400'
                        : 'text-emerald-700 dark:text-emerald-300'
                  }`}>
                    {isLifetime
                      ? t('admin.table.lifetime')
                      : isExpiredNow
                        ? t('admin.modals.expiredNow')
                        : `${daysRemaining} ${t('common.days')}`}
                  </span>
                </div>

                {/* Live Summary Banner */}
                <div className={`flex items-center justify-between gap-2 px-3 py-2 rounded-xl border text-xs ${
                  isLifetime
                    ? 'bg-emerald-50/90 dark:bg-emerald-950/30 border-emerald-300 dark:border-emerald-500/35'
                    : isExpiredNow
                      ? 'bg-rose-50/90 dark:bg-rose-950/25 border-rose-200 dark:border-rose-500/30'
                      : 'bg-emerald-50/70 dark:bg-emerald-950/20 border-emerald-200 dark:border-emerald-500/30'
                }`}>
                  <span className="font-semibold text-slate-600 dark:text-slate-300">
                    {t('admin.modals.expiryDate')}
                  </span>
                  <span className="font-mono font-bold text-slate-900 dark:text-white text-sm" dir="ltr">
                    {isLifetime ? t('admin.table.unlimited') : formatDisplayDate(targetDate)}
                  </span>
                </div>

                {/* Direct Days Input + Date Picker (always 2 compact columns) */}
                <div className="gap-2 grid grid-cols-2">
                  <div className="space-y-1 min-w-0">
                    <label className="block font-semibold text-[11px] text-slate-500 dark:text-gray-400 truncate">
                      {t('admin.modals.setDaysFromNow')}
                    </label>
                    <input
                      type="number"
                      min={0}
                      max={36500}
                      value={directDaysInput}
                      onChange={e => handleSetDirectDays(e.target.value)}
                      placeholder={isLifetime ? '∞' : String(daysRemaining)}
                      dir="ltr"
                      className="bg-white dark:bg-black/35 px-2.5 h-9 border border-slate-200 dark:border-white/15 rounded-xl w-full font-mono font-bold text-slate-900 dark:text-white text-sm sm:text-xs focus:outline-none focus:border-emerald-500"
                    />
                  </div>

                  <div className="space-y-1 min-w-0">
                    <label className="block font-semibold text-[11px] text-slate-500 dark:text-gray-400 truncate">
                      {t('admin.modals.pickExactDate')}
                    </label>
                    <input
                      type="date"
                      value={isLifetime ? '' : formatYMD(targetDate)}
                      onChange={e => {
                        setDirectDaysInput('')
                        const [y, m, d] = e.target.value.split('-').map(Number)
                        if (y && m && d) {
                          setTargetDate(new Date(y, m - 1, d, 23, 59, 59))
                        }
                      }}
                      className="bg-white dark:bg-black/35 px-2 h-9 border border-slate-200 dark:border-white/15 rounded-xl w-full font-mono font-bold text-slate-900 dark:text-white text-xs cursor-pointer focus:outline-none focus:border-emerald-500 [color-scheme:light] dark:[color-scheme:dark]"
                    />
                  </div>
                </div>

                {/* Quick Add Duration Buttons — 2 balanced rows on mobile, single row on desktop */}
                <div className="space-y-1.5 sm:space-y-0 sm:flex sm:flex-wrap sm:gap-1.5">
                  <div className="gap-1.5 grid grid-cols-3 sm:contents">
                    {DURATION_ADDS.map(opt => (
                      <button
                        key={opt.days}
                        type="button"
                        onClick={() => addDays(opt.days)}
                        className="flex justify-center items-center bg-emerald-600/10 hover:bg-emerald-600/20 dark:bg-emerald-500/15 dark:hover:bg-emerald-500/25 px-2 sm:px-2.5 py-2 sm:py-1.5 border border-emerald-500/25 rounded-lg font-bold text-emerald-700 dark:text-emerald-300 text-xs whitespace-nowrap active:scale-95 cursor-pointer"
                      >
                        <span>{t(opt.key)}</span>
                      </button>
                    ))}
                  </div>

                  <div className="gap-1.5 grid grid-cols-2 sm:contents">
                    <button
                      type="button"
                      onClick={handleSetLifetime}
                      className={`flex justify-center items-center gap-1 px-2.5 py-2 sm:py-1.5 rounded-lg font-bold text-xs border whitespace-nowrap active:scale-95 cursor-pointer ${
                        isLifetime
                          ? 'bg-emerald-600 text-white border-emerald-600'
                          : 'bg-sky-500/10 hover:bg-sky-500/20 text-sky-700 dark:text-sky-300 border-sky-500/25'
                      }`}
                    >
                      <InfinityIcon size={13} />
                      <span>{t('admin.table.lifetimeShort')}</span>
                    </button>

                    <button
                      type="button"
                      onClick={handleResetExpiry}
                      className="flex justify-center items-center gap-1 bg-rose-500/10 hover:bg-rose-500/20 px-2.5 py-2 sm:py-1.5 border border-rose-500/25 rounded-lg font-bold text-rose-700 dark:text-rose-300 text-xs whitespace-nowrap active:scale-95 cursor-pointer"
                    >
                      <RotateCcw size={12} />
                      <span>{t('admin.modals.reset')}</span>
                    </button>
                  </div>
                </div>
              </div>

              {/* 3. Account Access State (Active / Suspended / Banned) */}
              <div className="space-y-2 bg-slate-50/90 dark:bg-white/[0.025] p-3 sm:p-3.5 border border-slate-200/80 dark:border-white/8 rounded-xl">
                <div className="font-bold text-slate-700 dark:text-gray-200 text-xs">
                  {t('admin.modals.accountStatus')}
                </div>

                <div className="gap-1.5 grid grid-cols-3">
                  <button
                    type="button"
                    onClick={() => setAccessState('active')}
                    className={`flex items-center justify-center gap-1 py-2 px-1.5 rounded-xl text-xs font-bold border cursor-pointer ${
                      accessState === 'active'
                        ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs'
                        : 'bg-white dark:bg-white/5 text-slate-600 dark:text-gray-300 border-slate-200 dark:border-white/10'
                    }`}
                  >
                    <ShieldCheck size={14} className="shrink-0" />
                    <span className="truncate">{t('admin.table.active')}</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setAccessState('suspended')}
                    className={`flex items-center justify-center gap-1 py-2 px-1.5 rounded-xl text-xs font-bold border cursor-pointer ${
                      accessState === 'suspended'
                        ? 'bg-amber-500 text-white border-amber-500 shadow-xs'
                        : 'bg-white dark:bg-white/5 text-slate-600 dark:text-gray-300 border-slate-200 dark:border-white/10'
                    }`}
                  >
                    <PauseCircle size={14} className="shrink-0" />
                    <span className="truncate">{t('admin.table.suspended')}</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => setAccessState('banned')}
                    className={`flex items-center justify-center gap-1 py-2 px-1.5 rounded-xl text-xs font-bold border cursor-pointer ${
                      accessState === 'banned'
                        ? 'bg-rose-600 text-white border-rose-600 shadow-xs'
                        : 'bg-white dark:bg-white/5 text-slate-600 dark:text-gray-300 border-slate-200 dark:border-white/10'
                    }`}
                  >
                    <Ban size={14} className="shrink-0" />
                    <span className="truncate">{t('dashboard.bannedBadge')}</span>
                  </button>
                </div>

                {accessState === 'banned' && (
                  <input
                    type="text"
                    value={banReason}
                    onChange={e => setBanReason(e.target.value)}
                    placeholder={t('admin.modals.banReasonPlaceholder')}
                    className="bg-white dark:bg-black/35 px-3 py-2 border border-rose-300 dark:border-rose-500/35 rounded-xl w-full text-slate-900 dark:text-white text-sm sm:text-xs focus:outline-none focus:border-rose-500"
                  />
                )}
              </div>
            </>
          ) : (
            /* Tab 2: Allowed Tasks (29 tasks across 7 tabs) */
            <div className="space-y-2.5 sm:space-y-3">
              {/* Top Global Controls — single clean compact row */}
              <div className="flex justify-between items-center gap-2 bg-slate-50 dark:bg-white/[0.03] px-2.5 sm:px-3 py-2 border border-slate-200/80 dark:border-white/8 rounded-xl">
                <span className={`px-2 py-0.5 rounded-md font-bold text-[11px] sm:text-xs truncate ${
                  isAllTasksSelected
                    ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                    : 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                }`}>
                  {isAllTasksSelected && !hasExclusiveSelected
                    ? t('admin.modals.allTasksOpen', { total: standardTotal })
                    : t('admin.modals.tasksSelectedCount', {
                        count: selectedCount,
                        total: hasExclusiveSelected ? totalTasks : standardTotal,
                      })}
                </span>

                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => setSelectedTasks(new Set(standardKeys))}
                    className="flex items-center gap-1 bg-emerald-600/10 hover:bg-emerald-600/20 px-2 py-1 border border-emerald-500/25 rounded-lg font-bold text-emerald-700 dark:text-emerald-300 text-[11px] whitespace-nowrap cursor-pointer"
                  >
                    <CheckCheck size={12} />
                    <span>{t('admin.modals.selectAllTasks')}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setSelectedTasks(new Set())}
                    className="bg-slate-200/70 hover:bg-slate-200 dark:bg-white/10 dark:hover:bg-white/15 px-2 py-1 rounded-lg font-bold text-slate-700 dark:text-gray-300 text-[11px] whitespace-nowrap cursor-pointer"
                  >
                    {t('admin.modals.clearAllTasks')}
                  </button>
                </div>
              </div>

              {catalogLoading ? (
                <div className="py-10 text-slate-400 text-xs text-center">{t('common.loading')}</div>
              ) : (
                <>
                  {/* 7 Category Tabs — single horizontal scrollable strip on mobile, wrapped on desktop */}
                  <div className="flex sm:flex-wrap gap-1.5 -mx-3.5 sm:mx-0 px-3.5 sm:px-0 pb-1 sm:pb-0 overflow-x-auto sm:overflow-visible [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
                    {tabs.map(tb => {
                      const list = tasksByCategory[tb.id] || []
                      const cnt = list.filter(x => effectiveSelected.has(x.key)).length
                      const isCurrent = activeCategory === tb.id
                      return (
                        <button
                          key={tb.id}
                          type="button"
                          onClick={() => setActiveCategory(tb.id)}
                          className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-semibold border whitespace-nowrap shrink-0 cursor-pointer ${
                            isCurrent
                              ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs'
                              : 'bg-white dark:bg-white/5 text-slate-700 dark:text-gray-300 border-slate-200 dark:border-white/10'
                          }`}
                        >
                          <span>{getTabLabel(tb)}</span>
                          <span className={`font-mono text-[10px] px-1 rounded ${
                            isCurrent
                              ? 'bg-white/20 text-white'
                              : cnt === list.length
                                ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                                : cnt === 0
                                  ? 'bg-rose-500/15 text-rose-700 dark:text-rose-300'
                                  : 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                          }`}>
                            {cnt}/{list.length}
                          </span>
                        </button>
                      )
                    })}
                  </div>

                  {/* Active Category Tasks Grid */}
                  <div className="space-y-2 bg-slate-50/80 dark:bg-white/[0.02] p-2.5 sm:p-3 border border-slate-200/80 dark:border-white/8 rounded-xl">
                    <div className="flex justify-between items-center gap-2 pb-2 border-slate-200/70 dark:border-white/8 border-b">
                      <span className="font-bold text-slate-800 dark:text-white text-xs truncate">
                        {tabs.find(tb => tb.id === activeCategory)
                          ? getTabLabel(tabs.find(tb => tb.id === activeCategory)!)
                          : ''}
                        <span className="ms-1.5 font-mono text-slate-400">
                          ({currentCatSelectedCount}/{currentCatTasks.length})
                        </span>
                      </span>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={currentCatHasAny}
                        onClick={() => setCategoryAll(activeCategory, !currentCatHasAny)}
                        title={currentCatHasAny ? t('admin.modals.deselectCategory') : t('admin.modals.selectCategory')}
                        className="flex items-center gap-2 cursor-pointer select-none shrink-0"
                      >
                        <span className={`text-[11px] font-bold ${
                          currentCatHasAny
                            ? 'text-emerald-700 dark:text-emerald-400'
                            : 'text-slate-400 dark:text-gray-500'
                        }`}>
                          {currentCatHasAny ? t('common.enabled') : t('common.disabled')}
                        </span>
                        <span
                          dir="ltr"
                          className={`relative inline-flex items-center w-9 h-5 rounded-full transition-colors ${
                            currentCatHasAny
                              ? 'bg-emerald-600'
                              : 'bg-slate-300 dark:bg-white/15'
                          }`}
                        >
                          <span
                            className={`inline-block w-3.5 h-3.5 rounded-full bg-white shadow-xs transition-transform ${
                              currentCatHasAny ? 'translate-x-[19px]' : 'translate-x-[3px]'
                            }`}
                          />
                        </span>
                      </button>
                    </div>

                    <div className="gap-1.5 sm:gap-2 grid grid-cols-1 sm:grid-cols-2">
                      {currentCatTasks.map(item => {
                        const checked = effectiveSelected.has(item.key)
                        return (
                          <button
                            key={item.key}
                            type="button"
                            onClick={() => toggleSingleTask(item.key)}
                            className={`flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl border text-start text-xs font-semibold cursor-pointer ${
                              checked
                                ? 'bg-emerald-500/10 border-emerald-500/40 text-slate-900 dark:text-white'
                                : 'bg-white dark:bg-black/25 border-slate-200 dark:border-white/10 text-slate-500 dark:text-gray-400'
                            }`}
                          >
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="truncate">{getTaskLabel(item)}</span>
                              {item.exclusive && (
                                <span className="bg-amber-500/15 px-1.5 py-0.5 border border-amber-500/35 rounded font-bold text-[10px] text-amber-700 dark:text-amber-300 shrink-0">
                                  {t('admin.modals.exclusiveTaskBadge')}
                                </span>
                              )}
                            </div>
                            <span className={`w-5 h-5 rounded-md flex items-center justify-center shrink-0 border ${
                              checked
                                ? 'bg-emerald-600 border-emerald-600 text-white'
                                : 'bg-transparent border-slate-300 dark:border-white/20'
                            }`}>
                              {checked && <Check size={12} strokeWidth={3} />}
                            </span>
                          </button>
                        )
                      })}
                    </div>
                  </div>
                </>
              )}
            </div>
          )}
        </div>

        {/* Unified Save Footer */}
        <div className="flex gap-2.5 bg-slate-50/70 dark:bg-white/[0.02] px-3.5 sm:px-5 py-2.5 sm:py-3 border-slate-200 dark:border-white/8 border-t shrink-0">
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            className="flex-1 bg-white dark:bg-white/5 py-2.5 border border-slate-200 dark:border-white/10 rounded-xl font-semibold text-slate-700 dark:text-gray-300 text-sm cursor-pointer disabled:opacity-50"
          >
            {t('common.cancel')}
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="flex flex-1 justify-center items-center gap-1.5 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 shadow-xs py-2.5 rounded-xl font-bold text-white text-sm active:scale-[0.99] cursor-pointer"
          >
            {saving ? t('common.loading') : t('admin.modals.saveChanges')}
          </button>
        </div>
      </div>
    </div>,
    document.body
  )
}
