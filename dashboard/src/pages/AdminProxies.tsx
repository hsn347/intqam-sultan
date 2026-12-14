import React, { useState, useEffect } from 'react'
import { AdminLayout } from '../components/layout/AdminLayout'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import {
  ShieldCheck, Globe, RefreshCw, Zap, CheckCircle2,
  XCircle, Server, ChevronDown, ChevronUp,
  ArrowRightLeft, Check, Sparkles, Ban, RotateCcw, Download, Shuffle, AlertTriangle
} from 'lucide-react'
import { clsx } from 'clsx'
import {
  getAdminProxies,
  testAdminProxy,
  syncAdminProxies,
  toggleAdminNetworkMode,
  type NetworkMode,
} from '../lib/botApi'
import toast from 'react-hot-toast'
import { ProxyLookupPanel, ProxyMoveModal, ProxyRebalanceModal, type MoveTarget } from '../components/admin/ProxyManualTools'
import { WebshareAccountsPanel } from '../components/admin/WebshareAccountsPanel'

// حفظ نتائج الفحص وحالة البطاقات الموسعة في الذاكرة لمنع فقدانها عند التنقل بين صفحات لوحة التحكم
const _persistedTestResults: Record<string, { ok: boolean; ping?: number; msg: string }> = {}
const _persistedExpandedIps: Set<string> = new Set()

export function AdminProxiesPage() {
  const { t, i18n } = useTranslation()
  const [testingIp, setTestingIp] = useState<string | null>(null)
  const [testResults, setTestResults] = useState<Record<string, { ok: boolean; ping?: number; msg: string }>>(() => ({ ..._persistedTestResults }))
  const [expandedIps, setExpandedIps] = useState<Set<string>>(() => new Set(_persistedExpandedIps))
  const [selectedIps, setSelectedIps] = useState<Set<string>>(() => new Set())
  const [moveTarget, setMoveTarget] = useState<MoveTarget | null>(null)
  const [showRebalanceModal, setShowRebalanceModal] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const qc = useQueryClient()

  // Toggle Modal State
  const [showConfirmModal, setShowConfirmModal] = useState(false)
  const [targetMode, setTargetMode] = useState<NetworkMode | null>(null)
  const [isToggling, setIsToggling] = useState(false)
  const [localModeOverride, setLocalModeOverride] = useState<NetworkMode | null>(null)

  const {
    data,
    isLoading: loading,
    isFetching: refreshing,
    isError,
    refetch,
  } = useQuery({
    queryKey: ['admin', 'proxies'],
    queryFn: getAdminProxies,
    retry: 1,
    staleTime: 60_000,
    gcTime: 1000 * 60 * 60,
  })

  useEffect(() => {
    if (isError) {
      toast.error(t('admin.proxies.fetchError'))
    }
  }, [isError, t])

  const proxies = data?.proxies_list || []
  const drainedCount = data?.drained_count ?? proxies.filter(p => p.is_drained).length
  const activeProxiesCount = data?.active_proxies_count ?? (proxies.length - drainedCount)
  const totalCastles = data?.total_bound_castles || 0
  const totalUsers = data?.total_bound_users || 0
  const residentialCount = data?.residential_count || 0
  const freeCount = data?.free_count || 0
  const weakConflictsTotal = data?.weak_kingdom_conflicts_total || 0
  const serverIp = data?.server_ip || ''

  const toggleSelectIp = (ip: string) => {
    setSelectedIps(prev => {
      const next = new Set(prev)
      if (next.has(ip)) next.delete(ip)
      else next.add(ip)
      return next
    })
  }

  const activeSelectedIps = proxies
    .filter(p => !p.is_drained && selectedIps.has(p.ip))
    .map(p => p.ip)
  const selectedCastlesCount = proxies
    .filter(p => !p.is_drained && selectedIps.has(p.ip))
    .reduce((sum, p) => sum + (p.assigned_castles?.length || 0), 0)
  const batchWouldDrainAll = activeSelectedIps.length >= activeProxiesCount

  const rawFetchedMode = (data?.network_mode || (data?.enabled ? 'residential' : 'direct')) as NetworkMode
  const fetchedMode: NetworkMode = rawFetchedMode === 'socks5' ? 'residential' : rawFetchedMode
  const networkMode: NetworkMode = localModeOverride ?? fetchedMode

  const isResidentialMode = networkMode === 'residential' || networkMode === 'socks5'
  const isFreeMode = networkMode === 'free'

  const getModeLabel = (mode: NetworkMode) => {
    if (mode === 'residential' || mode === 'socks5') return t('admin.proxies.modes.residential')
    if (mode === 'free') return t('admin.proxies.modes.free')
    return serverIp ? t('admin.proxies.modes.directWithIp', { ip: serverIp }) : t('admin.proxies.modes.direct')
  }

  const handleTestProxy = async (proxyUrl: string, ip: string) => {
    setTestingIp(ip)
    try {
      const result = await testAdminProxy(proxyUrl)
      _persistedTestResults[ip] = result
      setTestResults(prev => ({ ...prev, [ip]: result }))
      if (result.ok) {
        toast.success(t('admin.proxies.card.testSuccessToast', { ip, ping: result.ping ?? 0 }))
      } else {
        toast.error(t('admin.proxies.card.testFailToast', { msg: result.msg }))
      }
    } catch {
      const failRes = { ok: false, msg: t('admin.proxies.card.testFailMsg') }
      _persistedTestResults[ip] = failRes
      setTestResults(prev => ({ ...prev, [ip]: failRes }))
      toast.error(t('admin.proxies.card.testErrorToast'))
    } finally {
      setTestingIp(null)
    }
  }

  const handleConfirmToggle = async () => {
    if (!targetMode) return
    setIsToggling(true)
    try {
      const res = await toggleAdminNetworkMode(targetMode)
      setLocalModeOverride(targetMode)
      setShowConfirmModal(false)
      toast.success(res.message || t('admin.proxies.modal.toggleSuccess'))
      await refetch()
      setLocalModeOverride(null)
    } catch (err: any) {
      toast.error(err?.message || t('admin.proxies.modal.toggleError'))
    } finally {
      setIsToggling(false)
    }
  }

  const handleSyncWebshare = async () => {
    setSyncing(true)
    try {
      const res = await syncAdminProxies(true)
      const added = res.added_ips?.length || 0
      const removed = res.removed_ips?.length || 0

      if (removed > 0) {
        for (const oldIp of res.removed_ips) {
          delete _persistedTestResults[oldIp]
        }
        setTestResults(prev => {
          const next = { ...prev }
          for (const oldIp of res.removed_ips) delete next[oldIp]
          return next
        })
        setSelectedIps(prev => {
          const next = new Set(prev)
          for (const oldIp of res.removed_ips) next.delete(oldIp)
          return next
        })
      }

      if (added > 0 && res.held_new_as_drained) {
        toast.success(
          removed > 0
            ? t('admin.proxies.sync.successAddedStandby', { added, removed })
            : t('admin.proxies.sync.successAddedStandbyOnly', { added }),
          { duration: 5500 }
        )
      } else if (added > 0 && res.active_pool_guard_triggered) {
        toast.success(t('admin.proxies.sync.successAddedActiveGuard', { added }), { duration: 5500 })
      } else if (added > 0) {
        toast.success(t('admin.proxies.sync.successAddedActive', { added }))
      } else if (removed > 0) {
        toast.success(t('admin.proxies.sync.successRemovedOnly', { removed }))
      } else if ((res.other_pool_added_count || 0) > 0 || (res.other_pool_removed_count || 0) > 0) {
        toast.success(t('admin.proxies.sync.successOtherPool'))
      } else {
        toast.success(t('admin.proxies.sync.noChanges'))
      }

      if (res.orphaned_migrated > 0) {
        toast(t('admin.proxies.sync.orphanedMigrated', { count: res.orphaned_migrated }), { icon: '⚠️', duration: 6000 })
      }
      if ((res.running_count || 0) > 0) {
        toast(t('admin.proxies.manage.runningNotice', { count: res.running_count }), { icon: '⚠️', duration: 6000 })
      }

      await qc.invalidateQueries({ queryKey: ['admin'] })
    } catch (err: any) {
      toast.error(err?.message || t('admin.proxies.sync.error'))
    } finally {
      setSyncing(false)
    }
  }

  const toggleExpand = (ip: string) => {
    setExpandedIps(prev => {
      const next = new Set(prev)
      if (next.has(ip)) {
        next.delete(ip)
        _persistedExpandedIps.delete(ip)
      } else {
        next.add(ip)
        _persistedExpandedIps.add(ip)
      }
      return next
    })
  }

  return (
    <AdminLayout title={t('admin.proxies.pageTitle')}>
      <div className="space-y-4 mx-auto px-2 sm:px-4 py-4 max-w-7xl" dir={i18n.dir()}>
        {/* Header */}
        <div className="flex sm:flex-row flex-col justify-between sm:items-center gap-3 bg-white dark:bg-[#0c140f] shadow-xs p-4 sm:p-5 border border-slate-200/80 dark:border-emerald-500/20 rounded-2xl">
          <div className="flex items-center gap-3">
            <div className={clsx(
              "p-2.5 border rounded-xl transition-colors shrink-0",
              isResidentialMode
                ? "bg-emerald-500/10 border-emerald-500/20 text-emerald-600 dark:text-emerald-400"
                : isFreeMode
                ? "bg-sky-500/10 border-sky-500/20 text-sky-600 dark:text-sky-400"
                : "bg-amber-500/10 border-amber-500/20 text-amber-600 dark:text-amber-400"
            )}>
              {isResidentialMode ? (
                <Sparkles size={22} />
              ) : isFreeMode ? (
                <ShieldCheck size={22} />
              ) : (
                <Server size={22} />
              )}
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="font-bold text-slate-900 dark:text-white text-lg sm:text-xl">
                  {t('admin.proxies.headerTitle')}
                </h1>
                <span className={clsx(
                  "px-2 py-0.5 border rounded-md font-mono font-bold text-[11px]",
                  isResidentialMode
                    ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/20"
                    : isFreeMode
                    ? "bg-sky-500/10 text-sky-600 dark:text-sky-400 border-sky-500/20"
                    : "bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/20"
                )}>
                  {getModeLabel(networkMode)}
                </span>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center self-end sm:self-auto gap-2">
            {/* 3-way Mode Switcher */}
            <div className="flex items-center gap-1 bg-slate-100 dark:bg-white/5 p-1 border border-slate-200/80 dark:border-white/10 rounded-xl text-xs">
              {/* Option 1: Static Residential (Paid) */}
              <button
                onClick={() => {
                  if (!isResidentialMode) {
                    setTargetMode('residential')
                    setShowConfirmModal(true)
                  }
                }}
                className={clsx(
                  "flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-bold cursor-pointer",
                  isResidentialMode
                    ? "bg-white dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-300 shadow-xs border border-slate-200/60 dark:border-emerald-500/30"
                    : "text-slate-600 dark:text-slate-400"
                )}
                title={t('admin.proxies.tooltips.residentialBtn')}
              >
                <Sparkles size={13} className="text-emerald-500" />
                <span>{t('admin.proxies.modes.residentialBtn')}</span>
              </button>

              {/* Option 2: Free Tier (Backup) */}
              <button
                onClick={() => {
                  if (!isFreeMode) {
                    setTargetMode('free')
                    setShowConfirmModal(true)
                  }
                }}
                className={clsx(
                  "flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-bold cursor-pointer",
                  isFreeMode
                    ? "bg-white dark:bg-sky-500/20 text-sky-700 dark:text-sky-300 shadow-xs border border-slate-200/60 dark:border-sky-500/30"
                    : "text-slate-600 dark:text-slate-400"
                )}
                title={t('admin.proxies.tooltips.freeBtn')}
              >
                <ShieldCheck size={13} className="text-sky-500" />
                <span>{t('admin.proxies.modes.freeBtn')}</span>
              </button>

              {/* Option 3: Direct Server IP */}
              <button
                onClick={() => {
                  if (networkMode !== 'direct') {
                    setTargetMode('direct')
                    setShowConfirmModal(true)
                  }
                }}
                className={clsx(
                  "flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-bold cursor-pointer",
                  networkMode === 'direct'
                    ? "bg-white dark:bg-amber-500/20 text-amber-700 dark:text-amber-300 shadow-xs border border-slate-200/60 dark:border-amber-500/30"
                    : "text-slate-600 dark:text-slate-400"
                )}
                title={t('admin.proxies.tooltips.directBtn')}
              >
                <Globe size={13} className="text-amber-500" />
                <span>{t('admin.proxies.modes.directBtn')}</span>
              </button>
            </div>

            <button
              type="button"
              onClick={() => setShowRebalanceModal(true)}
              disabled={activeProxiesCount < 2}
              title={t('admin.proxies.rebalance.tooltip')}
              className="flex items-center gap-1.5 bg-amber-500/10 disabled:opacity-50 shadow-xs px-3 py-2 border border-amber-500/30 rounded-xl font-bold text-amber-700 dark:text-amber-300 text-xs cursor-pointer disabled:cursor-not-allowed"
            >
              <Shuffle size={13} />
              <span>{t('admin.proxies.rebalance.btn')}</span>
              {weakConflictsTotal > 0 && (
                <span className="bg-amber-500/20 px-1.5 rounded-md font-mono text-[10px]">
                  {weakConflictsTotal}
                </span>
              )}
            </button>

            <button
              type="button"
              onClick={handleSyncWebshare}
              disabled={syncing}
              title={t('admin.proxies.sync.tooltip')}
              className="flex items-center gap-1.5 bg-emerald-500/10 disabled:opacity-55 shadow-xs px-3 py-2 border border-emerald-500/30 rounded-xl font-bold text-emerald-700 dark:text-emerald-300 text-xs cursor-pointer disabled:cursor-not-allowed"
            >
              {syncing ? (
                <RefreshCw size={13} className="animate-spin text-emerald-500" />
              ) : (
                <Download size={13} />
              )}
              <span>{syncing ? t('admin.proxies.sync.syncing') : t('admin.proxies.sync.btn')}</span>
            </button>

            <button
              onClick={() => refetch()}
              disabled={refreshing}
              className="flex items-center gap-1.5 bg-slate-100 dark:bg-white/5 shadow-xs px-3 py-2 border border-slate-200 dark:border-white/10 rounded-xl font-semibold text-slate-700 dark:text-slate-200 text-xs cursor-pointer"
            >
              <RefreshCw size={13} className={refreshing ? 'animate-spin text-emerald-500' : ''} />
              <span>{t('admin.proxies.refresh')}</span>
            </button>
          </div>
        </div>

        {/* Top Summary Cards */}
        <div className="gap-3 grid grid-cols-2 sm:grid-cols-4">
          <div className="bg-white dark:bg-[#0c140f] shadow-xs p-4 border border-slate-200/80 dark:border-white/10 rounded-xl">
            <div className="font-medium text-slate-500 dark:text-slate-400 text-xs">{t('admin.proxies.stats.activeIps')}</div>
            <div className="flex flex-wrap items-baseline gap-2 mt-1">
              <span className="font-mono font-bold text-slate-900 dark:text-white text-xl">{activeProxiesCount}</span>
              {drainedCount > 0 && (
                <span className="bg-rose-500/10 px-1.5 py-0.5 border border-rose-500/20 rounded font-bold text-[10px] text-rose-600 dark:text-rose-400">
                  {t('admin.proxies.manage.drainedCountBadge', { count: drainedCount })}
                </span>
              )}
              <span className="text-[11px] text-slate-400">
                {t('admin.proxies.stats.ipsBreakdown', { residential: residentialCount, free: freeCount })}
              </span>
            </div>
          </div>

          <div className="bg-white dark:bg-[#0c140f] shadow-xs p-4 border border-slate-200/80 dark:border-white/10 rounded-xl">
            <div className="font-medium text-slate-500 dark:text-slate-400 text-xs">{t('admin.proxies.stats.boundCastles')}</div>
            <div className="mt-1 font-mono font-bold text-slate-900 dark:text-white text-xl">{totalCastles}</div>
          </div>

          <div className="bg-white dark:bg-[#0c140f] shadow-xs p-4 border border-slate-200/80 dark:border-white/10 rounded-xl">
            <div className="font-medium text-slate-500 dark:text-slate-400 text-xs">{t('admin.proxies.stats.users')}</div>
            <div className="mt-1 font-mono font-bold text-slate-900 dark:text-white text-xl">{totalUsers}</div>
          </div>

          <div className="bg-white dark:bg-[#0c140f] shadow-xs p-4 border border-slate-200/80 dark:border-white/10 rounded-xl">
            <div className="font-medium text-slate-500 dark:text-slate-400 text-xs">{t('admin.proxies.stats.currentMode')}</div>
            <div className={clsx(
              "mt-1 font-bold text-sm truncate",
              isResidentialMode
                ? "text-emerald-600 dark:text-emerald-400"
                : isFreeMode
                ? "text-sky-600 dark:text-sky-400"
                : "text-amber-600 dark:text-amber-400"
            )}>
              {isResidentialMode
                ? t('admin.proxies.modes.residentialShort')
                : isFreeMode
                ? t('admin.proxies.modes.freeShort')
                : t('admin.proxies.modes.directShort')}
            </div>
          </div>
        </div>

        {/* Notices */}
        {isResidentialMode && (
          <div className="flex items-center gap-2 bg-emerald-500/10 p-3.5 border border-emerald-500/20 rounded-xl font-medium text-emerald-700 dark:text-emerald-300 text-xs">
            <Sparkles size={16} className="text-emerald-500 shrink-0" />
            <span>{t('admin.proxies.notices.residential')}</span>
          </div>
        )}

        {isFreeMode && (
          <div className="flex items-center gap-2 bg-sky-500/10 p-3.5 border border-sky-500/20 rounded-xl font-medium text-sky-700 dark:text-sky-300 text-xs">
            <ShieldCheck size={16} className="text-sky-500 shrink-0" />
            <span>{t('admin.proxies.notices.free')}</span>
          </div>
        )}

        {networkMode === 'direct' && (
          <div className="flex items-center gap-2 bg-amber-500/10 p-3.5 border border-amber-500/20 rounded-xl font-medium text-amber-700 dark:text-amber-300 text-xs">
            <Globe size={16} className="text-amber-500 shrink-0" />
            <span>{t('admin.proxies.notices.direct')}</span>
          </div>
        )}

        {/* إدارة حسابات Webshare وتبديل المزود */}
        <WebshareAccountsPanel
          onSwitched={() => qc.invalidateQueries({ queryKey: ['admin'] })}
        />

        {/* Manual tools: بحث + نقل قلعة/مستخدم + إزالة ارتباط */}
        <ProxyLookupPanel
          onMove={setMoveTarget}
          onChanged={() => qc.invalidateQueries({ queryKey: ['admin'] })}
        />

        {moveTarget && (
          <ProxyMoveModal
            target={moveTarget}
            proxies={proxies}
            testResults={testResults}
            onClose={() => setMoveTarget(null)}
            onDone={() => {
              setSelectedIps(new Set())
              qc.invalidateQueries({ queryKey: ['admin'] })
            }}
          />
        )}

        {showRebalanceModal && (
          <ProxyRebalanceModal
            onClose={() => setShowRebalanceModal(false)}
            onDone={() => qc.invalidateQueries({ queryKey: ['admin'] })}
          />
        )}

        {/* Confirmation Modal */}
        {showConfirmModal && (
          <div className="z-50 fixed inset-0 flex justify-center items-center bg-black/65 p-4">
            <div className="space-y-4 bg-white dark:bg-[#0c140f] shadow-2xl p-5 border border-slate-200 dark:border-emerald-500/30 rounded-2xl w-full max-w-md" dir={i18n.dir()}>
              <div className="flex items-center gap-3">
                <div className={clsx(
                  "p-2.5 border rounded-xl shrink-0",
                  (targetMode === 'residential' || targetMode === 'socks5')
                    ? "bg-emerald-500/10 border-emerald-500/20 text-emerald-600"
                    : targetMode === 'free'
                    ? "bg-sky-500/10 border-sky-500/20 text-sky-600"
                    : "bg-amber-500/10 border-amber-500/20 text-amber-600"
                )}>
                  <ArrowRightLeft size={20} />
                </div>
                <div>
                  <h3 className="font-bold text-slate-900 dark:text-white text-base">
                    {t('admin.proxies.modal.title')}
                  </h3>
                  <p className="mt-0.5 text-slate-500 dark:text-slate-400 text-xs">
                    {t('admin.proxies.modal.switchingTo')}{' '}
                    <span className="font-bold text-slate-800 dark:text-white">
                      {targetMode ? getModeLabel(targetMode) : ''}
                    </span>
                  </p>
                </div>
              </div>

              <div className="bg-slate-50 dark:bg-white/5 p-3 border border-slate-200/60 dark:border-white/5 rounded-xl text-slate-600 dark:text-slate-300 text-xs leading-relaxed">
                {(targetMode === 'residential' || targetMode === 'socks5')
                  ? t('admin.proxies.modal.residentialDesc', { count: residentialCount })
                  : targetMode === 'free'
                  ? t('admin.proxies.modal.freeDesc', { count: freeCount })
                  : t('admin.proxies.modal.directDesc')}
              </div>

              <div className="flex justify-end items-center gap-2 pt-2">
                <button
                  onClick={() => setShowConfirmModal(false)}
                  disabled={isToggling}
                  className="px-4 py-2 rounded-xl font-bold text-slate-600 dark:text-slate-400 text-xs cursor-pointer"
                >
                  {t('admin.proxies.modal.cancel')}
                </button>
                <button
                  onClick={handleConfirmToggle}
                  disabled={isToggling}
                  className="flex items-center gap-1.5 bg-emerald-600 disabled:opacity-50 shadow-xs px-4 py-2 rounded-xl font-bold text-white text-xs cursor-pointer"
                >
                  {isToggling ? <RefreshCw size={13} className="animate-spin" /> : <Check size={14} />}
                  <span>{t('admin.proxies.modal.confirm')}</span>
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Loading Indicator */}
        {loading && (
          <div className="flex flex-col justify-center items-center gap-3 py-16 text-emerald-500">
            <div className="border-2 border-emerald-500/30 border-t-emerald-500 rounded-full w-8 h-8 animate-spin" />
            <span className="font-medium text-xs">{t('admin.proxies.loading')}</span>
          </div>
        )}

        {/* Batch Drain Bar (visible only when >=1 active proxy is selected) */}
        {!loading && activeSelectedIps.length > 0 && (
          <div className="flex sm:flex-row flex-col justify-between sm:items-center gap-2 bg-rose-500/10 p-3 border border-rose-500/25 rounded-2xl">
            <div className="flex flex-wrap items-center gap-2 text-rose-700 dark:text-rose-300 text-xs font-bold">
              <Ban size={15} className="shrink-0" />
              <span>
                {t('admin.proxies.manage.batchSelected', {
                  proxies: activeSelectedIps.length,
                  castles: selectedCastlesCount,
                })}
              </span>
              {batchWouldDrainAll && (
                <span className="font-medium text-[11px] text-amber-700 dark:text-amber-300">
                  — {t('admin.proxies.manage.mustKeepOne')}
                </span>
              )}
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={() => setSelectedIps(new Set())}
                className="px-3 py-1.5 rounded-xl font-semibold text-slate-600 dark:text-slate-300 text-xs cursor-pointer"
              >
                {t('admin.proxies.manage.clearSelection')}
              </button>
              <button
                type="button"
                disabled={batchWouldDrainAll}
                onClick={() =>
                  setMoveTarget({
                    kind: 'drain',
                    ips: activeSelectedIps,
                    count: selectedCastlesCount,
                  })
                }
                className="flex items-center gap-1.5 bg-rose-600 disabled:opacity-50 shadow-xs px-3.5 py-1.5 rounded-xl font-bold text-white text-xs cursor-pointer disabled:cursor-not-allowed"
              >
                <Ban size={13} />
                <span>{t('admin.proxies.manage.drainSelectedBtn')}</span>
              </button>
            </div>
          </div>
        )}

        {/* Proxy Cards Grid */}
        {!loading && (
          <div className="gap-3.5 grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3">
            {proxies.map((p) => {
              const test = testResults[p.ip]
              const isTesting = testingIp === p.ip
              const isExpanded = expandedIps.has(p.ip)
              const count = p.assigned_castles?.length || 0
              const isDrained = Boolean(p.is_drained)
              const isSelected = !isDrained && selectedIps.has(p.ip)
              const isResidentialCard = p.type === 'residential' || (!p.type && isResidentialMode)
              const overlaps = p.weak_kingdom_overlaps || []
              const hasSharedSubnet = Boolean(p.shared_subnet24)
              const densityBarClass = count > 25 ? 'bg-rose-500' : count > 15 ? 'bg-amber-500' : 'bg-emerald-500'
              const densityTextClass = count > 25
                ? 'text-rose-600 dark:text-rose-400'
                : count > 15
                ? 'text-amber-600 dark:text-amber-400'
                : 'text-emerald-600 dark:text-emerald-400'

              return (
                <div
                  key={p.ip}
                  className={clsx(
                    "flex flex-col justify-between shadow-xs p-4 sm:p-5 border rounded-2xl",
                    isDrained
                      ? "bg-slate-50/80 dark:bg-[#110c0e] border-rose-500/35 opacity-85"
                      : isSelected
                      ? "bg-white dark:bg-[#0a110d] border-rose-500/50 ring-1 ring-rose-500/25"
                      : "bg-white dark:bg-[#0a110d] border-slate-200/80 dark:border-white/10"
                  )}
                >
                  <div>
                    {/* Top IP Header */}
                    <div className="flex justify-between items-center gap-2 mb-2">
                      <div className="flex items-center gap-2 font-mono font-bold text-slate-900 dark:text-white text-sm truncate">
                        {!isDrained && (
                          <input
                            type="checkbox"
                            checked={isSelected}
                            onChange={() => toggleSelectIp(p.ip)}
                            aria-label={t('admin.proxies.manage.selectForDrain', { ip: p.ip })}
                            className="rounded w-4 h-4 accent-rose-600 cursor-pointer shrink-0"
                          />
                        )}
                        <span className="truncate">🌐 {p.ip}</span>
                        <span className="font-normal text-slate-400 text-xs">:{p.port}</span>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        {isDrained ? (
                          <span className="bg-rose-500/15 px-1.5 py-0.5 border border-rose-500/30 rounded font-bold text-[10px] text-rose-700 dark:text-rose-300">
                            {t('admin.proxies.manage.drainedBadge')}
                          </span>
                        ) : (
                          <span className={clsx(
                            "px-1.5 py-0.5 border rounded font-bold text-[10px]",
                            isResidentialCard
                              ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/20"
                              : "bg-sky-500/10 text-sky-600 dark:text-sky-400 border-sky-500/20"
                          )}>
                            {isResidentialCard ? t('admin.proxies.card.residentialBadge') : t('admin.proxies.card.freeBadge')}
                          </span>
                        )}
                        <span className="bg-slate-100 dark:bg-white/5 px-2 py-0.5 border border-slate-200/60 dark:border-white/10 rounded-md text-slate-600 dark:text-slate-300 text-xs">
                          {p.country}
                        </span>
                      </div>
                    </div>

                    {/* ASN / Provider Details */}
                    {p.asn && (
                      <div className="flex justify-between items-center gap-1 mb-3 text-[11px] text-slate-500 dark:text-slate-400 truncate">
                        <span className="font-medium truncate">{p.asn}</span>
                        {p.city && <span className="text-slate-400 shrink-0">({p.city})</span>}
                      </div>
                    )}

                    {/* Health indicators: shown ONLY when a real risk exists (weak-kingdom overlap or shared /24) */}
                    {(overlaps.length > 0 || hasSharedSubnet) && (
                      <div className="flex flex-wrap items-center gap-1.5 mb-2.5 text-[11px]">
                        {overlaps.length > 0 && (
                          <div className="flex flex-wrap items-center gap-1 bg-amber-500/10 px-2 py-1 border border-amber-500/25 rounded-lg text-amber-700 dark:text-amber-300">
                            <AlertTriangle size={12} className="shrink-0" />
                            <span className="font-semibold">{t('admin.proxies.card.weakOverlapLabel')}:</span>
                            {overlaps.slice(0, 2).map(ov => (
                              <span key={ov.kingdom} className="bg-amber-500/15 px-1 rounded font-mono font-bold text-[10px]" dir="ltr">
                                K{ov.kingdom} ×{ov.count}
                              </span>
                            ))}
                            {overlaps.length > 2 && <span className="font-mono text-[10px]">+{overlaps.length - 2}</span>}
                          </div>
                        )}
                        {hasSharedSubnet && (
                          <span
                            title={t('admin.proxies.card.sharedSubnetTooltip', { peers: (p.subnet24_peers || []).join(', ') })}
                            className="flex items-center gap-1 bg-rose-500/10 px-2 py-1 border border-rose-500/25 rounded-lg font-semibold text-rose-700 dark:text-rose-300"
                          >
                            <AlertTriangle size={11} className="shrink-0" />
                            <span>{t('admin.proxies.card.sharedSubnetBadge')}</span>
                          </span>
                        )}
                      </div>
                    )}

                    {/* Castles count badge & density-colored progress bar */}
                    <div className="bg-slate-50 dark:bg-white/5 mb-3 p-3 border border-slate-200/60 dark:border-white/5 rounded-xl">
                      <div className="flex justify-between items-center mb-1.5 text-xs">
                        <span className="font-medium text-slate-500 dark:text-slate-400">{t('admin.proxies.card.castlesLabel')}</span>
                        <span className={`font-mono font-bold ${densityTextClass}`}>
                          {count}
                        </span>
                      </div>
                      <div className="bg-slate-200 dark:bg-white/10 rounded-full w-full h-1.5 overflow-hidden">
                        <div
                          className={`${densityBarClass} rounded-full h-full transition-all`}
                          style={{ width: `${Math.min(100, (count / 35) * 100)}%` }}
                        />
                      </div>
                    </div>

                    {/* Test Result Indicator */}
                    {test && (
                      <div
                        className={`p-2.5 rounded-xl text-xs mb-3 flex items-center gap-2 ${
                          test.ok
                            ? 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/20'
                            : 'bg-rose-500/10 text-rose-600 dark:text-rose-400 border border-rose-500/20'
                        }`}
                      >
                        {test.ok ? <CheckCircle2 size={15} className="shrink-0" /> : <XCircle size={15} className="shrink-0" />}
                        <span className="truncate">
                          {test.ok ? t('admin.proxies.card.testOkMsg') : test.msg} {test.ping ? `(${test.ping}ms)` : ''}
                        </span>
                      </div>
                    )}

                    {/* Expandable Castles List */}
                    {count > 0 && (
                      <div className="mb-3">
                        <button
                          onClick={() => toggleExpand(p.ip)}
                          className="flex justify-between items-center py-1 w-full text-slate-500 dark:text-slate-400 text-xs cursor-pointer"
                        >
                          <span>{t('admin.proxies.card.castlesCount', { count })}</span>
                          {isExpanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                        </button>
                        {isExpanded && (
                          <div className="space-y-1 bg-slate-50 dark:bg-black/20 mt-1.5 p-2 border border-slate-200/50 dark:border-white/5 rounded-xl max-h-36 overflow-y-auto font-mono text-[11px] text-slate-600 dark:text-slate-300">
                            {p.assigned_castles.map((em, i) => (
                              <div key={i} className="flex justify-between items-center gap-2 py-0.5 border-slate-200/30 dark:border-white/5 border-b last:border-none">
                                <span className="truncate">• {em}</span>
                                {p.index !== undefined && (
                                  <button
                                    type="button"
                                    onClick={() => setMoveTarget({ kind: 'castle', email: em, label: em, currentIndex: p.index ?? null })}
                                    className="p-1 rounded-md text-slate-400 cursor-pointer shrink-0"
                                    title={t('admin.proxies.manage.moveCastle')}
                                    aria-label={t('admin.proxies.manage.moveCastle')}
                                  >
                                    <ArrowRightLeft size={12} />
                                  </button>
                                )}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>

                  {/* Card Action Button: Test IP */}
                  <button
                    onClick={() => handleTestProxy(p.full_url, p.ip)}
                    disabled={isTesting}
                    className="flex justify-center items-center gap-1.5 bg-emerald-500/10 disabled:opacity-50 shadow-xs py-2 border border-emerald-500/30 rounded-xl w-full font-bold text-emerald-600 dark:text-emerald-400 text-xs active:scale-98 cursor-pointer"
                  >
                    {isTesting ? (
                      <>
                        <RefreshCw size={13} className="text-emerald-500 animate-spin" />
                        <span>{t('admin.proxies.card.testing')}</span>
                      </>
                    ) : (
                      <>
                        <Zap size={13} />
                        <span>{t('admin.proxies.card.testBtn')}</span>
                      </>
                    )}
                  </button>

                  {isDrained ? (
                    <button
                      type="button"
                      onClick={() => setMoveTarget({ kind: 'restore', ip: p.ip })}
                      className="flex justify-center items-center gap-1.5 bg-emerald-600 shadow-xs mt-2 py-2 rounded-xl w-full font-bold text-white text-xs cursor-pointer"
                    >
                      <RotateCcw size={13} />
                      <span>{t('admin.proxies.manage.restoreBtn')}</span>
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={activeProxiesCount <= 1}
                      onClick={() => setMoveTarget({ kind: 'drain', ips: [p.ip], count })}
                      title={activeProxiesCount <= 1 ? t('admin.proxies.manage.mustKeepOne') : undefined}
                      className="flex justify-center items-center gap-1.5 bg-amber-500/10 disabled:opacity-45 shadow-xs mt-2 py-2 border border-amber-500/30 rounded-xl w-full font-bold text-amber-700 dark:text-amber-400 text-xs cursor-pointer disabled:cursor-not-allowed"
                    >
                      <Ban size={13} />
                      <span>{t('admin.proxies.manage.drainBtn')}</span>
                    </button>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>
    </AdminLayout>
  )
}
export default AdminProxiesPage
