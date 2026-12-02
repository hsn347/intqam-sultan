import React, { useState, useMemo, useEffect, useCallback, useDeferredValue, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Search, Square, Plus, Clock, SlidersHorizontal, Users, ShieldAlert, AlertTriangle, CheckCheck, Loader2, Crown, Package } from 'lucide-react'
import { clsx } from 'clsx'
import { Layout } from '../components/layout/Layout'
import { CastleCard } from '../components/accounts/CastleCard'
import { TaskTabContent } from '../components/accounts/TaskTabContent'
import { AddCastleModal } from '../components/accounts/AddCastleModal'
import { EditCastleModal } from '../components/accounts/EditCastleModal'
import { ConfirmStopModal } from '../components/accounts/ConfirmStopModal'
import { ConfirmDeleteCastleModal } from '../components/accounts/ConfirmDeleteCastleModal'
import { PackageCastlesModal } from '../components/settings/PackagesWalletSection'
import { useAuth } from '../hooks/useAuth'
import {
  useCastles,
  useStopUserBots,
  useDeleteCastle,
  useBatchUpdateCastleConfigs,
  useUserWallet,
  useUpdateSubscriptionCastles,
} from '../hooks/useCastles'
import { getLocalizedPkgName } from '../lib/botApi'
import { Castle, CastleConfig } from '../types'
import toast from 'react-hot-toast'

export function AccountsPage() {
  const { t, i18n } = useTranslation()
  const { user } = useAuth()
  const uid = user?.uid ?? ''
  const { data: wallet = [] } = useUserWallet(uid, Boolean(uid))
  const activeWallet = useMemo(() => wallet.filter(w => w.is_valid), [wallet])
  const hasActiveWallet = activeWallet.length > 0

  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search)
  const [addModalOpen, setAddModalOpen] = useState(false)
  const [editingCastle, setEditingCastle] = useState<Castle | null>(null)
  const [deletingTarget, setDeletingTarget] = useState<{ id: string; wasActive?: boolean } | null>(null)
  const [showBatchSettings, setShowBatchSettings] = useState(false)
  const [showTargetAndTemplate, setShowTargetAndTemplate] = useState(false)
  const [showStopAllModal, setShowStopAllModal] = useState(false)
  const [expandedCastleId, setExpandedCastleId] = useState<string | null>(null)
  const [packageFilter, setPackageFilter] = useState<'all' | 'unassigned' | number>('all')
  const [assignModalSubId, setAssignModalSubId] = useState<number | null>(null)

  const { data, isLoading } = useCastles(uid)
  const stopAllBots      = useStopUserBots(uid)     // إيقاف موحد لكافة القلاع بطلب واحد
  const deleteCastle     = useDeleteCastle(uid)
  const batchUpdate      = useBatchUpdateCastleConfigs(uid)
  const updateSubCastles = useUpdateSubscriptionCastles(uid)

  const [selectedBatchIds, setSelectedBatchIds] = useState<string[]>([])
  const [batchTemplateCastleId, setBatchTemplateCastleId] = useState<string>('')
  const [hasInitializedBatch, setHasInitializedBatch] = useState(false)

  const allCastles = useMemo(
    () => data?.pages.flatMap(p => p.items) ?? [],
    [data]
  )

  // Filter castles by search query (using deferredSearch for 60fps responsive typing)
  const filtered = useMemo(() => {
    const q = deferredSearch.trim().toLowerCase()
    if (!q) return allCastles
    return allCastles.filter(c => {
      const emailPrefix = (c.email || '').split('@')[0].toLowerCase()
      return (
        c.castle_info.lord_name.toLowerCase().includes(q) ||
        emailPrefix.includes(q) ||
        c.email.toLowerCase().includes(q) ||
        c.castle_info.alliance_name?.toLowerCase().includes(q) ||
        c.castle_id.toLowerCase().includes(q)
      )
    })
  }, [allCastles, deferredSearch])

  // Partition into needs-package / legacy reg-queue / active (unfiltered for counts + filtered for view)
  const isCastleNeedingPackage = useCallback((c: Castle) => {
    const st = String(c.bot_status?.state || '')
    const cst = String(c.bot_status?.conn_state || '')
    if (st === 'rejected' || st === 'error' || cst === 'error' || st === 'sealed' || cst === 'sealed') return false
    return c.allowed_tasks !== null && (c.packages || []).length === 0
  }, [])

  const unassignedAllCount = useMemo(
    () => allCastles.filter(isCastleNeedingPackage).length,
    [allCastles, isCastleNeedingPackage]
  )

  useEffect(() => {
    if (typeof packageFilter === 'number' && !activeWallet.some(w => w.id === packageFilter)) {
      setPackageFilter('all')
    }
  }, [activeWallet, packageFilter])

  const selectedWalletSub = useMemo(
    () => (typeof packageFilter === 'number' ? activeWallet.find(w => w.id === packageFilter) || null : null),
    [activeWallet, packageFilter]
  )

  const castlesBySubId = useMemo(() => {
    const map = new Map<number, string[]>()
    for (const c of allCastles) {
      for (const sid of c.subscription_ids || []) {
        const list = map.get(sid)
        if (list) list.push(c.id)
        else map.set(sid, [c.id])
      }
    }
    return map
  }, [allCastles])

  const assignModalSub = useMemo(
    () => (assignModalSubId !== null ? activeWallet.find(w => w.id === assignModalSubId) || null : null),
    [activeWallet, assignModalSubId]
  )

  const packageFiltered = useMemo(() => {
    if (packageFilter === 'all') return filtered
    if (packageFilter === 'unassigned') return filtered.filter(isCastleNeedingPackage)
    return filtered.filter(c => (c.subscription_ids || []).includes(packageFilter))
  }, [filtered, packageFilter, isCastleNeedingPackage])

  const needsPackageCastles = useMemo(
    () => packageFiltered.filter(isCastleNeedingPackage),
    [packageFiltered, isCastleNeedingPackage]
  )

  const pendingCastles = useMemo(() =>
    packageFiltered.filter(c => !isCastleNeedingPackage(c) && (!c.is_active || c.bot_status.state === 'pending') && c.bot_status.state !== 'error' && c.bot_status.conn_state !== 'error' && c.bot_status.state !== 'sealed' && c.bot_status.conn_state !== 'sealed'),
    [packageFiltered, isCastleNeedingPackage]
  )

  const activeCastles = useMemo(() =>
    filtered.filter(c => (c.is_active && c.bot_status.state !== 'pending') || c.bot_status.state === 'error' || c.bot_status.conn_state === 'error' || c.bot_status.state === 'sealed' || c.bot_status.conn_state === 'sealed'),
    [filtered]
  )

  const readyCastles = useMemo(() =>
    packageFiltered.filter(c => !isCastleNeedingPackage(c) && ((c.is_active && c.bot_status.state !== 'pending') || c.bot_status.state === 'error' || c.bot_status.conn_state === 'error' || c.bot_status.state === 'sealed' || c.bot_status.conn_state === 'sealed')),
    [packageFiltered, isCastleNeedingPackage]
  )

  // فحص هل الحساب يعمل بالفعل (سواء في جولة نشطة أو بانتظار الدورة التالية أو إعادة الاتصال)
  const isCastleRunning = (c: Castle): boolean => {
    const s = c.bot_status?.state
    const cs = c.bot_status?.conn_state
    if (s === 'error' || cs === 'error' || s === 'sealed' || cs === 'sealed') return false
    return s === 'running' || s === 'waiting' || cs === 'connected' || cs === 'waiting' || cs === 'reconnecting'
  }

  const runningCastles = useMemo(() => activeCastles.filter(isCastleRunning), [activeCastles])
  const idleCastles = useMemo(() => activeCastles.filter(c => !isCastleRunning(c)), [activeCastles])

  const runningCount = runningCastles.length
  const idleCount = idleCastles.length

  const isSuperAdmin = user?.role === 'admin' || user?.email?.trim().toLowerCase() === 'ibraboths@gmail.com'
  const isPendingApproval = !isSuperAdmin && user?.subscription?.status === 'pending_approval'
  const isBanned = !isSuperAdmin && Boolean(user?.is_banned)
  const isExpired = !isSuperAdmin && !isPendingApproval && (
    user?.subscription?.status === 'expired' ||
    (user?.subscription?.expires_at ? new Date(user.subscription.expires_at).getTime() < Date.now() : false)
  )


  const handleStopAll = () => {
    setShowStopAllModal(true)
  }

  const handleConfirmStopAll = () => {
    stopAllBots.mutate(undefined, {
      onSuccess: () => {
        toast.success(t('accounts.commandSentStop'))
        setShowStopAllModal(false)
      },
      onError: () => {
        toast.error(t('common.error'))
        setShowStopAllModal(false)
      },
    })
  }

  const handleToggleExpand = useCallback((castleId?: string) => {
    if (castleId) {
      setExpandedCastleId(prev => prev === castleId ? null : castleId)
    }
  }, [])

  const handleDelete = useCallback((id: string, wasActive?: boolean) => {
    setDeletingTarget({ id, wasActive })
  }, [])

  const handleConfirmDelete = () => {
    if (!deletingTarget) return
    deleteCastle.mutate({ castleId: deletingTarget.id, wasActive: deletingTarget.wasActive }, {
      onSuccess: () => {
        toast.success(t('accounts.deleteSuccess'))
        if (expandedCastleId === deletingTarget.id) {
          setExpandedCastleId(null)
        }
        setDeletingTarget(null)
      },
      onError: () => {
        toast.error(t('common.error'))
        setDeletingTarget(null)
      },
    })
  }

  // مزامنة الحسابات النشطة وتعيين أول قلعة كقالب افتراضي تلقائياً مع أول تحميل
  useEffect(() => {
    if (!hasInitializedBatch && activeCastles.length > 0) {
      setSelectedBatchIds(activeCastles.map(c => c.id))
      setBatchTemplateCastleId(activeCastles[0].id)
      setHasInitializedBatch(true)
    }
  }, [activeCastles, hasInitializedBatch])

  // القلعة المعتمدة كقالب للإعدادات الجماعية
  const templateCastle = useMemo(() => {
    if (activeCastles.length === 0) return null
    return activeCastles.find(c => c.id === batchTemplateCastleId) || activeCastles[0]
  }, [activeCastles, batchTemplateCastleId])

  const templateCastleName = useMemo(() => {
    if (!templateCastle) return ''
    const prefix = (templateCastle.email || '').split('@')[0] || t('common.castle', 'قلعة')
    return (templateCastle.castle_info?.lord_name && !['لورد الإمبراطورية', 'القلعة الملكية', 'قلعة جديدة', 'غير معروف', 'قلعة'].includes(templateCastle.castle_info.lord_name))
      ? templateCastle.castle_info.lord_name
      : prefix
  }, [templateCastle])

  const activeCastlesRef = useRef(activeCastles)
  activeCastlesRef.current = activeCastles

  const handleToggleBatchSettings = useCallback(() => {
    setShowBatchSettings(prev => !prev)
  }, [])

  const handleSetAsBatchTemplate = useCallback((castleId: string) => {
    setBatchTemplateCastleId(castleId)
    setShowBatchSettings(true)
    const target = activeCastlesRef.current.find(c => c.id === castleId)
    const name = (target?.castle_info?.lord_name && !['لورد الإمبراطورية', 'القلعة الملكية', 'قلعة جديدة', 'غير معروف', 'قلعة'].includes(target.castle_info.lord_name))
      ? target.castle_info.lord_name
      : (target?.email || '').split('@')[0] || t('common.castle', 'قلعة')
    toast.success(t('accounts.templateLoadedToast', { name }))
  }, [t])

  const handleApplyAllTemplateSettings = async () => {
    if (!templateCastle) return
    if (selectedBatchIds.length === 0) {
      toast.error(t('accounts.selectAtLeastOneBatch'))
      return
    }
    try {
      await batchUpdate.mutateAsync({
        castleIds: selectedBatchIds,
        config: templateCastle.config,
      })
      toast.success(t('accounts.applyAllSuccess', { count: selectedBatchIds.length }))
    } catch {
      toast.error(t('common.error'))
    }
  }

  const handleSelectAllBatch = () => {
    if (selectedBatchIds.length === activeCastles.length) {
      setSelectedBatchIds([])
    } else {
      setSelectedBatchIds(activeCastles.map(c => c.id))
    }
  }

  const handleToggleBatchCastle = (castleId: string) => {
    setSelectedBatchIds(prev =>
      prev.includes(castleId) ? prev.filter(id => id !== castleId) : [...prev, castleId]
    )
  }

  const handleBatchSave = async (changedSections: Partial<CastleConfig>) => {
    if (selectedBatchIds.length === 0) {
      toast.error(t('accounts.selectAtLeastOneBatch'))
      throw new Error('No castles selected')
    }
    await batchUpdate.mutateAsync({
      castleIds: selectedBatchIds,
      config: changedSections,
    })
    // تبقى الحسابات المستهدفة هي جميع الحسابات النشطة بشكل افتراضي
    setSelectedBatchIds(activeCastles.map(c => c.id))
  }

  const handleConfirmPackageAssign = async (subId: number, castleIds: string[]) => {
    try {
      await updateSubCastles.mutateAsync({ subId, castleIds })
      toast.success(t('packages.updatedSuccess'))
      setAssignModalSubId(null)
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || err?.message || t('common.error'))
    }
  }

  return (
    <Layout title={t('accounts.title')}>
      <div className="space-y-3 sm:space-y-4">
        {/* Royal Command Header */}
        <div className="flex sm:flex-row flex-col sm:justify-between sm:items-center gap-2.5 sm:gap-3 p-3 sm:p-4 royal-header-card">
          <div className="flex flex-wrap justify-between items-center gap-2 min-w-0">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="flex justify-center items-center bg-amber-500/12 border border-amber-500/30 rounded-xl w-8 sm:w-9 h-8 sm:h-9 text-amber-500 dark:text-amber-400 shrink-0">
                <Crown size={17} />
              </div>
              <div className="min-w-0">
                <h1 className="font-bold text-white text-base sm:text-xl leading-tight brand-title">{t('accounts.title')}</h1>
                <p className="hidden sm:block text-gray-500 dark:text-gray-400 text-xs truncate">
                  {t('accounts.royalControlSubtitle', 'إدارة وتشغيل القلاع والمهام التلقائية')}
                </p>
              </div>
            </div>

            {/* Live Colored Summary Pills */}
            <div className="flex flex-wrap items-center gap-1.5 font-bold text-[11px]">
              <span className="inline-flex items-center gap-1.5 bg-emerald-500/15 px-2 sm:px-2.5 py-0.5 sm:py-1 border border-emerald-500/30 rounded-full tabular-nums text-emerald-700 dark:text-emerald-300">
                <span className="bg-emerald-500 rounded-full w-1.5 h-1.5" />
                {runningCount} {t('accounts.runningLabel', 'نشطة')}
              </span>
              <span className="inline-flex items-center gap-1.5 bg-slate-500/10 px-2 sm:px-2.5 py-0.5 sm:py-1 border border-slate-500/25 rounded-full tabular-nums text-slate-700 dark:text-gray-300">
                <span className="bg-slate-400 rounded-full w-1.5 h-1.5" />
                {idleCount} {t('accounts.idleLabel', 'متوقفة')}
              </span>
              <span className="hidden sm:inline-flex items-center gap-1 bg-primary-500/15 px-2.5 py-1 border border-primary-500/30 rounded-full tabular-nums text-primary-700 dark:text-primary-300">
                {activeCastles.length} {t('accounts.accountUnit')}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2 w-full sm:w-auto shrink-0">
            <button
              onClick={() => setAddModalOpen(true)}
              className="flex sm:flex-initial flex-1 justify-center items-center gap-2 px-3.5 sm:px-4 py-2 rounded-xl font-bold text-xs sm:text-sm active:scale-[0.98] btn-primary"
              id="add-account-btn"
            >
              <Plus size={15} />
              <span>{t('accounts.addAccount')}</span>
            </button>

            <button
              onClick={handleStopAll}
              disabled={stopAllBots.isPending || runningCount === 0}
              className={clsx(
                'flex sm:flex-initial flex-1 justify-center items-center gap-1.5 px-3 py-2 rounded-xl font-semibold text-xs sm:text-sm active:scale-[0.98]',
                stopAllBots.isPending
                  ? 'btn-stopping-all bg-slate-100 dark:bg-gray-800 border border-slate-300 dark:border-gray-700 text-slate-700 dark:text-gray-400 cursor-not-allowed'
                  : 'btn-secondary disabled:opacity-50'
              )}
            >
              {stopAllBots.isPending ? (
                <>
                  <Loader2 size={13} className="text-slate-500 dark:text-gray-300 animate-spin" />
                  <span>{t('status.stopping', 'جاري الإيقاف...')}</span>
                </>
              ) : (
                <>
                  <Square size={13} />
                  <span>{t('accounts.stopAll')}</span>
                </>
              )}
            </button>

            {activeCastles.length > 0 && (
              <button
                type="button"
                onClick={handleToggleBatchSettings}
                aria-expanded={showBatchSettings}
                title={t('accounts.batchSettings')}
                aria-label={t('accounts.batchSettings')}
                className={clsx(
                  'flex justify-center items-center gap-1.5 px-2.5 sm:px-3 py-2 border rounded-xl font-semibold text-xs sm:text-sm transition-colors active:scale-[0.98] cursor-pointer shrink-0',
                  showBatchSettings
                    ? 'bg-primary-500/15 border-primary-500/45 text-primary-700 dark:text-primary-200'
                    : 'btn-secondary'
                )}
              >
                <SlidersHorizontal size={14} />
                <span className="hidden sm:inline">{t('accounts.batchSettings')}</span>
              </button>
            )}
          </div>
        </div>

        {/* Banner if banned or expired */}
        {isBanned && (
          <div className="flex items-center gap-3.5 bg-rose-500/15 p-3.5 sm:p-4 border border-rose-500/40 rounded-2xl text-rose-950 dark:text-rose-100 account-banner-banned">
            <div className="flex justify-center items-center bg-rose-500/20 border border-rose-500/40 rounded-xl w-9 h-9 text-rose-400 banner-icon-box shrink-0">
              <ShieldAlert size={20} />
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-bold text-rose-950 dark:text-rose-100 text-sm banner-title">{t('dashboard.bannedTitle')}</span>
                <span className="py-0.5 text-[10px] badge badge-red">{t('dashboard.bannedBadge')}</span>
              </div>
              <p className="mt-0.5 text-rose-800 dark:text-rose-300/90 text-xs banner-desc">{t('accounts.bannedBanner')}</p>
            </div>
          </div>
        )}

        {!isBanned && isExpired && (
          <div className="flex items-center gap-3.5 bg-rose-500/15 p-3.5 sm:p-4 border border-rose-500/35 rounded-2xl text-rose-950 dark:text-rose-100 account-banner-expired">
            <div className="flex justify-center items-center bg-rose-500/20 border border-rose-500/40 rounded-xl w-9 h-9 text-rose-400 banner-icon-box shrink-0">
              <AlertTriangle size={20} />
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-bold text-rose-950 dark:text-rose-100 text-sm banner-title">{t('dashboard.expiredTitle')}</span>
                <span className="py-0.5 text-[10px] badge badge-red">{t('status.expired')}</span>
              </div>
              <p className="mt-0.5 text-rose-800 dark:text-rose-300/90 text-xs banner-desc">{t('accounts.expiredBanner')}</p>
            </div>
          </div>
        )}

        {/* Unified Package Filter Command Bar + Search Hub */}
        <div className="space-y-2.5 p-2.5 sm:p-3.5 glass-card">
          {activeWallet.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setPackageFilter('all')}
                className={clsx(
                  'inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 border rounded-xl font-semibold text-xs whitespace-nowrap transition-colors cursor-pointer',
                  packageFilter === 'all'
                    ? 'bg-primary-500/15 border-primary-500/45 text-primary-700 dark:text-primary-200'
                    : 'bg-gray-50/90 hover:bg-gray-100 dark:bg-white/[0.035] dark:hover:bg-white/[0.07] border-gray-200/80 dark:border-white/10 text-gray-700 dark:text-gray-300'
                )}
              >
                <span>{t('packages.allTab')}</span>
                <span className="opacity-80 font-mono text-[11px] tabular-nums">{allCastles.length}</span>
              </button>

              {unassignedAllCount > 0 && (
                <button
                  type="button"
                  onClick={() => setPackageFilter('unassigned')}
                  className={clsx(
                    'inline-flex items-center gap-1.5 px-2.5 sm:px-3 py-1.5 border rounded-xl font-semibold text-xs whitespace-nowrap transition-colors cursor-pointer',
                    packageFilter === 'unassigned'
                      ? 'bg-amber-500/15 border-amber-500/45 text-amber-800 dark:text-amber-200'
                      : 'bg-amber-500/[0.06] hover:bg-amber-500/12 border-amber-500/25 text-amber-700 dark:text-amber-300'
                  )}
                >
                  <span className="bg-amber-500 rounded-full w-1.5 h-1.5 shrink-0" />
                  <span>{t('packages.unassignedTab')}</span>
                  <span className="font-mono text-[11px] tabular-nums">{unassignedAllCount}</span>
                </button>
              )}

              {activeWallet.map(sub => {
                const isSelected = packageFilter === sub.id
                return (
                  <button
                    key={sub.id}
                    type="button"
                    onClick={() => setPackageFilter(isSelected ? 'all' : sub.id)}
                    className={clsx(
                      'inline-flex items-center gap-1.5 sm:gap-2 max-w-full px-2.5 sm:px-3 py-1.5 border rounded-xl font-semibold text-xs whitespace-nowrap transition-colors cursor-pointer',
                      isSelected
                        ? 'bg-emerald-500/15 border-emerald-500/45 text-emerald-800 dark:text-emerald-200'
                        : 'bg-gray-50/90 hover:bg-gray-100 dark:bg-white/[0.035] dark:hover:bg-white/[0.07] border-gray-200/80 dark:border-white/10 text-gray-800 dark:text-gray-200'
                    )}
                  >
                    <span
                      className="rounded-full w-2 h-2 shrink-0"
                      style={{ backgroundColor: sub.package_color || '#10b981' }}
                    />
                    <span className="max-w-[150px] sm:max-w-none truncate">{getLocalizedPkgName(sub, i18n.language)}</span>
                    <span className="opacity-80 ps-1.5 border-gray-200 dark:border-white/10 border-s font-mono text-[11px] tabular-nums shrink-0">
                      {sub.used_castles}/{sub.max_castles}
                    </span>
                  </button>
                )
              })}
            </div>
          )}

          {selectedWalletSub && (
            <div className="flex flex-wrap justify-between items-center gap-2 bg-gray-50/80 dark:bg-white/[0.025] px-2.5 sm:px-3 py-1.5 border border-gray-200/75 dark:border-white/[0.08] rounded-xl text-xs">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <div className="bg-gray-200 dark:bg-white/10 rounded-full w-14 sm:w-24 h-1.5 overflow-hidden shrink-0">
                  <div
                    className="rounded-full h-full transition-all"
                    style={{
                      width: `${Math.min(100, selectedWalletSub.max_castles > 0 ? Math.round((selectedWalletSub.used_castles / selectedWalletSub.max_castles) * 100) : 0)}%`,
                      backgroundColor: selectedWalletSub.package_color || '#10b981',
                    }}
                  />
                </div>
                <span className="font-mono font-medium text-[11px] text-gray-700 dark:text-gray-200 tabular-nums whitespace-nowrap">
                  {t('packages.slotsRatio', { used: selectedWalletSub.used_castles, max: selectedWalletSub.max_castles })}
                </span>
                <span className="opacity-40 text-gray-400">•</span>
                <span
                  className={clsx(
                    'font-semibold text-[11px] tabular-nums whitespace-nowrap',
                    selectedWalletSub.days_remaining <= 5
                      ? 'text-amber-600 dark:text-amber-400'
                      : 'text-gray-500 dark:text-gray-400'
                  )}
                >
                  {t('packages.remainingDaysShort', { days: selectedWalletSub.days_remaining })}
                </span>
              </div>

              <button
                type="button"
                onClick={() => setAssignModalSubId(selectedWalletSub.id)}
                className="inline-flex items-center gap-1.5 bg-emerald-500/12 hover:bg-emerald-500/20 px-2.5 py-1 border border-emerald-500/30 rounded-lg font-bold text-[11px] text-emerald-700 dark:text-emerald-300 whitespace-nowrap transition-colors cursor-pointer shrink-0"
              >
                <Package size={12} />
                <span>{t('packages.distributeCastles')}</span>
              </button>
            </div>
          )}

          {/* Compact Inline Search */}
          <div className={clsx('relative flex items-center', activeWallet.length > 0 && 'pt-2 border-t border-gray-200/70 dark:border-white/[0.07]')}>
            <Search size={16} className="top-1/2 z-10 absolute text-gray-400 -translate-y-1/2 pointer-events-none start-3.5" />
            <input
              id="castle-search"
              type="text"
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder={t('accounts.searchPlaceholder')}
              className="!ps-10 w-full text-sm sm:text-base input-field"
              style={{ paddingInlineStart: '2.6rem' }}
            />
            {search && (
              <button
                onClick={() => setSearch('')}
                className="top-1/2 absolute bg-white/10 px-2 py-1 rounded-md text-gray-400 text-xs -translate-y-1/2 cursor-pointer end-3"
                title={t('accounts.clearSearch')}
              >
                ✕
              </button>
            )}
          </div>
        </div>

        {/* Collapsible Batch Settings Panel (Toggled from Header — Unmounted when closed) */}
        {showBatchSettings && activeCastles.length > 0 && (
          <div className="bg-primary-950/20 border border-primary-500/20 rounded-2xl w-full overflow-hidden batch-settings-card glass-card">
            <div className="flex justify-between items-center bg-primary-900/30 px-3.5 sm:px-5 py-2 sm:py-2.5 border-white/10 border-b">
              <div className="flex items-center gap-2.5 sm:gap-3">
                <div className="flex justify-center items-center bg-primary-500/20 border border-primary-500/30 rounded-lg w-7 sm:w-8 h-7 sm:h-8 text-primary-400 batch-icon-pod shrink-0">
                  <SlidersHorizontal size={15} />
                </div>
                <span className="font-bold text-white text-xs sm:text-sm batch-title">{t('accounts.batchSettings')}</span>
              </div>
              <button
                type="button"
                onClick={handleToggleBatchSettings}
                className="flex items-center gap-1.5 bg-primary-500/15 hover:bg-primary-500/25 px-2.5 sm:px-3 py-1 sm:py-1.5 border border-primary-500/30 rounded-lg font-semibold text-primary-400 text-xs cursor-pointer batch-toggle-pill shrink-0"
              >
                <span>{t('accounts.closeSettings')}</span>
                <span className="font-bold text-xs">▲</span>
              </button>
            </div>

            <div className="space-y-3 sm:space-y-4 bg-slate-50/70 dark:bg-black/20 p-3 sm:p-5 w-full batch-settings-body">
                {/* Collapsible Dropdown: Target Accounts & Template Copy (مكون منسدل يغلق ويكون مغلق افتراضياً) */}
                <div
                  className={clsx(
                    'border rounded-xl overflow-hidden batch-control-box',
                    showTargetAndTemplate
                      ? 'bg-white dark:bg-white/[0.04] border-primary-500/40'
                      : 'bg-white/80 dark:bg-white/[0.02] border-gray-200 dark:border-white/8'
                  )}
                >
                  {/* Collapsible Header */}
                  <div
                    onClick={() => setShowTargetAndTemplate(s => !s)}
                    className="flex justify-between items-center p-3 sm:p-3.5 cursor-pointer select-none"
                  >
                    <div className="flex items-center gap-2.5 min-w-0">
                      <div className="flex justify-center items-center bg-primary-500/20 border border-primary-500/30 rounded-lg w-7 h-7 text-primary-400 shrink-0">
                        <Users size={15} />
                      </div>
                      <div className="flex flex-wrap items-center gap-2 min-w-0">
                        <span className="font-semibold text-slate-800 dark:text-white text-xs sm:text-sm">
                          {t('accounts.targetAccountsAndTemplate', 'الحسابات المستهدفة وقالب الإعدادات')}
                        </span>
                        <span className="bg-primary-500/15 px-2 py-0.5 border border-primary-500/30 rounded-full font-medium text-[11px] text-primary-600 dark:text-primary-300">
                          {selectedBatchIds.length} {t('common.of', 'من')} {activeCastles.length} {t('accounts.accountUnit')}
                        </span>
                        {templateCastle && (
                          <span className="bg-amber-500/15 px-2 py-0.5 border border-amber-500/30 rounded-full max-w-[150px] sm:max-w-xs font-medium text-[11px] text-amber-700 dark:text-amber-300 truncate">
                            {t('accounts.template', 'قالب')}: {templateCastleName}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      <span className={clsx(
                        'flex justify-center items-center rounded-md w-6 h-6 text-xs',
                        showTargetAndTemplate ? 'bg-primary-500/20 text-primary-600 dark:text-primary-300 rotate-180' : 'text-gray-400'
                      )}>
                        ▼
                      </span>
                    </div>
                  </div>

                  {/* Collapsible Body */}
                  {showTargetAndTemplate && (
                    <div className="space-y-4 p-3 sm:p-4 pt-3 border-gray-200 dark:border-white/8 border-t">
                      {/* 1. الحسابات المستهدفة */}
                      <div className="space-y-2.5">
                        <div className="flex justify-between items-center">
                          <span className="font-semibold text-slate-700 dark:text-gray-300 text-xs">
                            {t('accounts.selectTargetAccounts', 'الحسابات المستهدفة بالتعديل')}:
                          </span>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              handleSelectAllBatch()
                            }}
                            className="font-medium text-primary-600 dark:text-primary-400 text-xs underline cursor-pointer batch-select-all"
                          >
                            {selectedBatchIds.length === activeCastles.length ? t('accounts.deselectAll') : t('accounts.selectAll')}
                          </button>
                        </div>

                        {/* Badges / Checkboxes for individual active castles */}
                        <div className="flex flex-wrap gap-2 pt-1 max-h-48 overflow-y-auto">
                          {activeCastles.map(c => {
                            const isSelected = selectedBatchIds.includes(c.id)
                            const prefix = (c.email || '').split('@')[0] || t('common.castle', 'قلعة')
                            const name = (c.castle_info?.lord_name && !['لورد الإمبراطورية', 'القلعة الملكية', 'قلعة جديدة', 'غير معروف', 'قلعة'].includes(c.castle_info.lord_name))
                              ? c.castle_info.lord_name
                              : prefix
                            return (
                              <button
                                key={c.id}
                                type="button"
                                onClick={() => handleToggleBatchCastle(c.id)}
                                className={clsx(
                                  'flex items-center gap-1.5 px-2.5 py-1 border rounded-lg font-medium text-[11px] cursor-pointer batch-castle-chip',
                                  isSelected
                                    ? 'chip-selected bg-primary-600/25 border-primary-500/60 text-slate-900 dark:text-white'
                                    : 'chip-unselected bg-white dark:bg-white/[0.02] border-gray-200 dark:border-white/10 text-slate-600 dark:text-gray-400'
                                )}
                              >
                                <span
                                  className={clsx(
                                    'flex justify-center items-center border rounded w-3.5 h-3.5 font-bold text-[10px] chip-checkbox',
                                    isSelected
                                      ? 'bg-primary-500 border-primary-400 text-white'
                                      : 'border-gray-400 dark:border-gray-600 bg-transparent text-transparent'
                                  )}
                                >
                                  ✓
                                </span>
                                <span className="font-semibold text-slate-800 dark:text-white chip-name">
                                  {name}
                                </span>
                              </button>
                            )
                          })}
                        </div>
                      </div>

                      {/* Divider */}
                      <div className="bg-gray-200 dark:bg-white/8 w-full h-px" />

                      {/* 2. قالب النسخ والأزرار السريعة */}
                      <div className="space-y-3">
                        <div className="flex sm:flex-row flex-col sm:justify-between sm:items-center gap-3">
                          <div className="flex flex-1 items-center gap-2">
                            <label className="text-slate-600 dark:text-gray-400 text-xs shrink-0">
                              {t('accounts.copyFromCastle')}:
                            </label>
                            <select
                              value={templateCastle?.id || ''}
                              onChange={(e) => setBatchTemplateCastleId(e.target.value)}
                              className="flex-1 !px-3 !py-1.5 rounded-lg text-xs sm:text-sm cursor-pointer input-field"
                            >
                              {activeCastles.map(c => {
                                const prefix = (c.email || '').split('@')[0] || t('common.castle', 'قلعة')
                                const name = (c.castle_info?.lord_name && !['لورد الإمبراطورية', 'القلعة الملكية', 'قلعة جديدة', 'غير معروف', 'قلعة'].includes(c.castle_info.lord_name))
                                  ? c.castle_info.lord_name
                                  : prefix
                                return (
                                  <option key={c.id} value={c.id}>
                                    {name} — ({c.email})
                                  </option>
                                )
                              })}
                            </select>
                          </div>

                          {templateCastle && (
                            <div className="flex items-center self-end sm:self-auto gap-2 shrink-0">
                              <button
                                type="button"
                                onClick={handleApplyAllTemplateSettings}
                                disabled={batchUpdate.isPending || selectedBatchIds.length === 0}
                                className="flex items-center gap-1.5 bg-primary-600 disabled:opacity-50 px-3 py-1.5 rounded-lg font-bold text-white text-xs active:scale-95 cursor-pointer"
                                title={t('accounts.applyAllFromTemplate')}
                              >
                                <CheckCheck size={14} />
                                <span>{t('accounts.applyAllFromTemplate')}</span>
                              </button>
                            </div>
                          )}
                        </div>
                      </div>
                    </div>
                  )}
                </div>

                {/* Task Settings: OPEN AUTOMATICALLY (مفتوحة تلقائياً) */}
                {templateCastle && (
                  <div className="w-full">
                    <TaskTabContent
                      castle={templateCastle}
                      userId={uid}
                      isBatchMode={true}
                      batchTargetCount={selectedBatchIds.length}
                      onBatchSave={handleBatchSave}
                    />
                  </div>
                )}
              </div>
          </div>
        )}

        {/* Castles list */}
        {isLoading && allCastles.length === 0 ? (
          <div className="py-20 text-gray-500 text-center">{t('common.loading')}</div>
        ) : allCastles.length === 0 ? (
          <div className="space-y-4 p-8 py-16 text-center glass-card">
            <span className="text-5xl">🏰</span>
            <h2 className="font-bold text-white text-lg">{t('accounts.noAccounts')}</h2>
            <p className="mx-auto max-w-sm text-gray-500 text-sm">
              {t('accounts.noAccountsDesc')}
            </p>
            <button
              onClick={() => setAddModalOpen(true)}
              className="inline-flex gap-2 btn-primary"
            >
              <Plus size={16} />
              <span>{t('accounts.addFirstCastle')}</span>
            </button>
          </div>
        ) : packageFilter === 'all' ? (
          <div className="space-y-6">
            {/* ─── Section 1: Castles Needing a Package (تحتاج باقة للتشغيل) ─── */}
            {needsPackageCastles.length > 0 && (
              <div className="space-y-3">
                <div className="flex items-center gap-2 font-semibold text-amber-500 dark:text-amber-400 text-sm">
                  <Package size={16} />
                  <span>{t('packages.needsPackageSection')} ({needsPackageCastles.length})</span>
                </div>
                <div className="space-y-3">
                  {needsPackageCastles.map((castle, idx) => (
                    <CastleCard
                      key={castle.id}
                      castle={castle}
                      userId={uid}
                      index={idx}
                      isPending
                      hasActiveWallet={hasActiveWallet}
                      isExpanded={expandedCastleId === castle.id}
                      onToggleExpand={handleToggleExpand}
                      onDelete={handleDelete}
                      onEdit={setEditingCastle}
                      isStopAllPending={stopAllBots.isPending}
                    />
                  ))}
                </div>
              </div>
            )}

            {/* ─── Section 2: Legacy Registration Queue (طابور التسجيل) ─── */}
            {pendingCastles.length > 0 && (
              <div className="space-y-3">
                <div className="flex items-center gap-2 font-semibold text-yellow-500 text-sm">
                  <Clock size={16} />
                  <span>{t('accounts.regQueue')} ({pendingCastles.length})</span>
                </div>
                <div className="space-y-3">
                  {pendingCastles.map((castle, idx) => (
                    <CastleCard
                      key={castle.id}
                      castle={castle}
                      userId={uid}
                      index={idx}
                      isPending
                      hasActiveWallet={hasActiveWallet}
                      isExpanded={expandedCastleId === castle.id}
                      onToggleExpand={handleToggleExpand}
                      onDelete={handleDelete}
                      onEdit={setEditingCastle}
                      isStopAllPending={stopAllBots.isPending}
                    />
                  ))}
                </div>
              </div>
            )}

            {/* ─── Section 3: Ready / Active Castles (نشط) ─── */}
            {readyCastles.length > 0 && (
              <div className="space-y-3">
                <div className="flex items-center gap-2 font-semibold text-emerald-500 text-sm">
                  <span className="bg-emerald-500 rounded-full w-2.5 h-2.5" />
                  <span>{t('accounts.active')} ({readyCastles.length})</span>
                </div>
                <div className="space-y-3">
                  {readyCastles.map((castle, idx) => (
                    <CastleCard
                      key={castle.id}
                      castle={castle}
                      userId={uid}
                      index={idx}
                      hasActiveWallet={hasActiveWallet}
                      isExpanded={expandedCastleId === castle.id}
                      onToggleExpand={handleToggleExpand}
                      onDelete={handleDelete}
                      onEdit={setEditingCastle}
                      onSetBatchTemplate={handleSetAsBatchTemplate}
                      isStopAllPending={stopAllBots.isPending}
                    />
                  ))}
                </div>
              </div>
            )}

            {filtered.length === 0 && search && (
              <div className="py-12 text-gray-500 text-center">
                {t('accounts.noMatchingAccounts', { query: search })}
              </div>
            )}
          </div>
        ) : packageFiltered.length > 0 ? (
          <div className="space-y-3">
            {packageFiltered.map((castle, idx) => {
              const st = castle.bot_status.state
              const cst = castle.bot_status.conn_state
              const isErrOrSealed = st === 'error' || cst === 'error' || st === 'sealed' || cst === 'sealed'
              const cardIsPending = isCastleNeedingPackage(castle) || ((!castle.is_active || st === 'pending') && !isErrOrSealed)
              return (
                <CastleCard
                  key={castle.id}
                  castle={castle}
                  userId={uid}
                  index={idx}
                  isPending={cardIsPending}
                  hasActiveWallet={hasActiveWallet}
                  isExpanded={expandedCastleId === castle.id}
                  onToggleExpand={handleToggleExpand}
                  onDelete={handleDelete}
                  onEdit={setEditingCastle}
                  onSetBatchTemplate={!cardIsPending ? handleSetAsBatchTemplate : undefined}
                  isStopAllPending={stopAllBots.isPending}
                />
              )
            })}
          </div>
        ) : search ? (
          <div className="py-12 text-gray-500 text-center">
            {t('accounts.noMatchingAccounts', { query: search })}
          </div>
        ) : (
          <div className="space-y-3 p-6 sm:p-8 text-center glass-card">
            <div className="flex justify-center">
              <span className="flex justify-center items-center bg-emerald-500/12 border border-emerald-500/25 rounded-xl w-11 h-11 text-emerald-600 dark:text-emerald-400">
                <Package size={20} />
              </span>
            </div>
            <p className="font-semibold text-gray-800 dark:text-gray-200 text-sm">
              {selectedWalletSub ? t('packages.emptyInPackage') : t('packages.emptyUnassigned')}
            </p>
            {selectedWalletSub ? (
              <button
                type="button"
                onClick={() => setAssignModalSubId(selectedWalletSub.id)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl font-bold text-xs sm:text-sm cursor-pointer btn-primary"
              >
                <Plus size={15} />
                <span>{t('packages.manageThisPackage')}</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={() => setPackageFilter('all')}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl font-semibold text-xs sm:text-sm cursor-pointer btn-secondary"
              >
                <span>{t('packages.allTab')}</span>
              </button>
            )}
          </div>
        )}

      </div>

      {/* Add Castle Modal */}
      {addModalOpen && (
        <AddCastleModal
          isOpen={addModalOpen}
          onClose={() => setAddModalOpen(false)}
          userId={uid}
        />
      )}

      {/* Edit Castle Credentials Modal */}
      {editingCastle && (
        <EditCastleModal
          isOpen={true}
          castle={editingCastle}
          onClose={() => setEditingCastle(null)}
          userId={uid}
        />
      )}

      {/* Confirm Stop All Modal */}
      {showStopAllModal && (
        <ConfirmStopModal
          isOpen={showStopAllModal}
          onClose={() => !stopAllBots.isPending && setShowStopAllModal(false)}
          onConfirm={handleConfirmStopAll}
          isAll={true}
          count={runningCount}
          isPending={stopAllBots.isPending}
        />
      )}

      {/* Confirm Delete Castle Modal */}
      {deletingTarget && (
        <ConfirmDeleteCastleModal
          isOpen={true}
          onClose={() => setDeletingTarget(null)}
          onConfirm={handleConfirmDelete}
          isPending={deleteCastle.isPending}
        />
      )}

      {/* Package Castles Assignment Modal (Direct on Accounts page) */}
      {assignModalSub && (
        <PackageCastlesModal
          sub={assignModalSub}
          allCastles={allCastles}
          initialCastleIds={castlesBySubId.get(assignModalSub.id) || []}
          saving={updateSubCastles.isPending}
          onClose={() => setAssignModalSubId(null)}
          onConfirm={(ids) => handleConfirmPackageAssign(assignModalSub.id, ids)}
        />
      )}
    </Layout>
  )
}
