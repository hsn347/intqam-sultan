import React, { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Package, Check, X, Search, ChevronDown, ChevronUp, ChevronLeft, ChevronRight, Clock, Loader2 } from 'lucide-react'
import toast from 'react-hot-toast'
import clsx from 'clsx'
import { useCastles, useUserWallet, useUpdateSubscriptionCastles } from '../../hooks/useCastles'
import { fetchPackagesCatalog, getLocalizedPkgName } from '../../lib/botApi'
import type { Castle, PackageTaskCatalogItem, UserSubscriptionSlot } from '../../types'

function getCastleDisplayName(c: Castle): string {
  const lord = c.castle_info?.lord_name
  if (lord && !['لورد الإمبراطورية', 'القلعة الملكية', 'قلعة جديدة', 'غير معروف', 'قلعة'].includes(lord)) {
    return lord
  }
  return c.email?.split('@')[0] || c.castle_info?.castle_name || c.id.slice(0, 8)
}

interface PackageCastlesModalProps {
  sub: UserSubscriptionSlot
  allCastles: Castle[]
  initialCastleIds: string[]
  saving: boolean
  onClose: () => void
  onConfirm: (castleIds: string[]) => Promise<void>
}

export function PackageCastlesModal({
  sub,
  allCastles,
  initialCastleIds,
  saving,
  onClose,
  onConfirm,
}: PackageCastlesModalProps) {
  const { t, i18n } = useTranslation()
  const [selectedIds, setSelectedIds] = useState<string[]>(initialCastleIds)
  const [searchQuery, setSearchQuery] = useState('')

  useEffect(() => {
    setSelectedIds(initialCastleIds)
    setSearchQuery('')
  }, [sub.id, initialCastleIds])

  const eligibleCastles = useMemo(
    () => allCastles.filter(c => String(c.bot_status?.state || '') !== 'rejected'),
    [allCastles]
  )

  const filteredCastles = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return eligibleCastles
    return eligibleCastles.filter(c => {
      const lord = (c.castle_info?.lord_name || '').toLowerCase()
      const name = (c.castle_info?.castle_name || '').toLowerCase()
      const email = (c.email || '').toLowerCase()
      const sId = String(c.castle_info?.server_id || '')
      return lord.includes(q) || name.includes(q) || email.includes(q) || sId.includes(q)
    })
  }, [eligibleCastles, searchQuery])

  const isFull = selectedIds.length >= sub.max_castles

  const handleToggle = (id: string) => {
    setSelectedIds(prev => {
      if (prev.includes(id)) return prev.filter(x => x !== id)
      if (prev.length >= sub.max_castles) return prev
      return [...prev, id]
    })
  }

  const handleClearFiltered = () => {
    const filteredSet = new Set(filteredCastles.map(c => c.id))
    setSelectedIds(prev => prev.filter(id => !filteredSet.has(id)))
  }

  const handleFillAvailable = () => {
    setSelectedIds(prev => {
      const next = [...prev]
      for (const c of filteredCastles) {
        if (next.length >= sub.max_castles) break
        if (!next.includes(c.id)) next.push(c.id)
      }
      return next
    })
  }

  const pkgTitle = getLocalizedPkgName(sub, i18n.language)

  return createPortal(
    <div
      className="z-[9999] fixed inset-0 flex justify-center items-end sm:items-center p-0 sm:p-4 overflow-y-auto"
      onClick={onClose}
    >
      <div className="fixed inset-0 bg-black/75 pointer-events-auto modal-backdrop" />
      <div
        className="z-10 relative flex flex-col bg-white dark:bg-[#0c1310] shadow-2xl my-auto sm:border border-slate-200 dark:border-white/10 border-t sm:rounded-2xl rounded-t-3xl w-full sm:max-w-2xl max-h-[88vh] sm:max-h-[82vh] overflow-hidden text-slate-900 dark:text-gray-100 pointer-events-auto interval-modal-panel"
        onClick={e => e.stopPropagation()}
      >
        <div className="sm:hidden bg-gray-400 dark:bg-gray-700 mx-auto my-2.5 rounded-full w-12 h-1.5 shrink-0 interval-modal-handle" />
        <div className="w-full h-1.5 shrink-0" style={{ backgroundColor: sub.package_color }} />

        {/* Header */}
        <div className="flex justify-between items-center bg-slate-50 dark:bg-black/20 px-5 py-3.5 border-slate-200 dark:border-white/10 border-b shrink-0 interval-modal-header">
          <div className="flex items-center gap-2.5 min-w-0">
            <div
              className="flex justify-center items-center rounded-xl w-9 h-9 text-white shrink-0"
              style={{ backgroundColor: sub.package_color }}
            >
              <Package size={18} />
            </div>
            <div className="min-w-0">
              <h3 className="font-bold text-slate-900 dark:text-white text-base truncate">
                {t('packages.selectCastlesForPkg', { pkg: pkgTitle })}
              </h3>
              <p className="text-slate-500 dark:text-gray-400 text-xs">
                {t('packages.selectedSlotsRatio', { selected: selectedIds.length, max: sub.max_castles })}
                {isFull ? ` • ${t('packages.slotsFull')}` : ''}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex justify-center items-center bg-slate-200/70 dark:bg-white/10 rounded-xl w-8 h-8 text-slate-600 dark:text-gray-300 cursor-pointer shrink-0 interval-modal-close"
          >
            <X size={16} />
          </button>
        </div>

        {/* Search & Quick Actions */}
        <div className="space-y-2.5 bg-slate-50/60 dark:bg-black/15 p-3.5 border-slate-200/70 dark:border-white/5 border-b shrink-0 interval-modal-toolbar">
          <div className="relative flex items-center">
            <Search size={15} className="absolute text-gray-400 pointer-events-none start-3" />
            <input
              type="text"
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
              placeholder={t('settings.searchCastlesPlaceholder')}
              className="bg-white dark:bg-black/40 py-2 ps-9 pe-8 border border-slate-300 dark:border-white/10 rounded-xl focus:outline-none focus:ring-1 focus:ring-primary-500 w-full text-slate-900 dark:text-white placeholder:text-gray-400 text-xs interval-modal-search"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                className="absolute text-gray-400 cursor-pointer end-2.5"
              >
                <X size={14} />
              </button>
            )}
          </div>

          <div className="flex justify-between items-center pt-0.5 text-xs">
            <span className="text-[11px] text-slate-500 dark:text-gray-400">
              {t('packages.multiAllowedHint')}
            </span>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                disabled={isFull}
                onClick={handleFillAvailable}
                className="bg-primary-500/15 disabled:opacity-40 px-2.5 py-1 border border-primary-500/30 rounded-lg font-semibold text-primary-700 dark:text-primary-300 text-xs cursor-pointer disabled:cursor-not-allowed"
              >
                {t('settings.selectAll')}
              </button>
              <button
                type="button"
                onClick={handleClearFiltered}
                className="bg-slate-200/70 dark:bg-white/5 px-2.5 py-1 border border-slate-300 dark:border-white/10 rounded-lg font-medium text-slate-600 dark:text-gray-400 text-xs cursor-pointer"
              >
                {t('settings.deselectAll')}
              </button>
            </div>
          </div>
        </div>

        {/* Castles 2-Column Checklist */}
        <div className="flex-1 p-3 sm:p-4 overflow-y-auto overscroll-contain">
          {filteredCastles.length === 0 ? (
            <div className="py-12 text-gray-400 text-xs text-center">
              {t('settings.noMatchingCastles')}
            </div>
          ) : (
            <div className="gap-2.5 grid grid-cols-1 sm:grid-cols-2">
              {filteredCastles.map(c => {
                const isChecked = selectedIds.includes(c.id)
                const disabled = !isChecked && isFull
                const cName = getCastleDisplayName(c)
                const otherPkgs = (c.packages || []).filter(p => p.subscription_id !== sub.id)

                return (
                  <button
                    key={c.id}
                    type="button"
                    disabled={disabled}
                    onClick={() => handleToggle(c.id)}
                    className={clsx(
                      'flex flex-col gap-1.5 p-3 rounded-2xl text-start select-none cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed interval-modal-item',
                      isChecked
                        ? 'is-checked bg-primary-500/12 border-2 border-primary-500/60'
                        : 'bg-slate-50 dark:bg-white/5 border border-slate-200 dark:border-white/10'
                    )}
                  >
                    <div className="flex items-center gap-2.5 w-full min-w-0">
                      <div
                        className={clsx(
                          'flex justify-center items-center rounded-md w-5 h-5 shrink-0 interval-modal-checkbox',
                          isChecked
                            ? 'is-checked bg-primary-600 text-white'
                            : 'border-2 border-slate-400 dark:border-gray-600 bg-transparent'
                        )}
                      >
                        {isChecked && <Check size={13} strokeWidth={3} />}
                      </div>

                      <div className="flex justify-center items-center bg-primary-700 rounded-xl w-8 h-8 font-bold text-white text-xs shrink-0 interval-modal-avatar">
                        {cName[0].toUpperCase()}
                      </div>

                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <span className="font-bold text-slate-900 dark:text-white text-xs truncate">
                            {cName}
                          </span>
                          {c.castle_info?.server_id ? (
                            <span className="bg-primary-500/15 px-1.5 py-0.5 rounded font-mono font-semibold text-[10px] text-primary-700 dark:text-primary-300">
                              s{c.castle_info.server_id}
                            </span>
                          ) : null}
                        </div>
                        <p className="font-mono text-[11px] text-slate-500 dark:text-gray-400 truncate">
                          {c.email}
                        </p>
                      </div>
                    </div>

                    {otherPkgs.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1 ps-7">
                        {otherPkgs.map(op => (
                          <span
                            key={op.subscription_id}
                            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-semibold border"
                            style={{
                              backgroundColor: `${op.color}14`,
                              borderColor: `${op.color}40`,
                              color: op.color,
                            }}
                          >
                            <span className="w-1.5 h-1.5 rounded-full" style={{ backgroundColor: op.color }} />
                            <span>{getLocalizedPkgName(op, i18n.language)}</span>
                          </span>
                        ))}
                      </div>
                    )}
                  </button>
                )
              })}
            </div>
          )}
        </div>

        {/* Sticky Footer */}
        <div className="bg-white dark:bg-[#0c1310] p-3.5 sm:p-4 border-slate-200 dark:border-white/10 border-t shrink-0 interval-modal-footer">
          <button
            type="button"
            disabled={saving}
            onClick={() => onConfirm(selectedIds)}
            className="flex justify-center items-center gap-2 py-2.5 rounded-xl w-full font-bold text-sm cursor-pointer disabled:opacity-50 btn-primary"
          >
            {saving ? <Loader2 size={16} className="animate-spin" /> : <Check size={17} />}
            <span>
              {saving
                ? t('common.saving')
                : `${t('settings.confirm')} (${selectedIds.length}/${sub.max_castles})`}
            </span>
          </button>
        </div>
      </div>
    </div>,
    document.body
  )
}

export function PackagesWalletSection({ userId, isAdmin = false }: { userId?: string; isAdmin?: boolean }) {
  const { t, i18n } = useTranslation()
  const lang = (i18n.language || 'ar').slice(0, 2)
  const uid = userId || ''

  const { data: wallet = [], isLoading: walletLoading } = useUserWallet(uid, Boolean(uid))
  const { data: castlesData, isLoading: castlesLoading } = useCastles(uid)
  const updateSubCastles = useUpdateSubscriptionCastles(uid)

  const { data: catalog } = useQuery({
    queryKey: ['packages_catalog'],
    queryFn: fetchPackagesCatalog,
    staleTime: 300_000,
    enabled: wallet.length > 0,
  })

  const [activeSubId, setActiveSubId] = useState<number | null>(null)
  const [expandedTasksSubId, setExpandedTasksSubId] = useState<number | null>(null)
  const [removingKey, setRemovingKey] = useState<string | null>(null)

  const castles: Castle[] = useMemo(
    () => (castlesData?.pages ? castlesData.pages.flatMap((p: { items?: Castle[] }) => p.items || []) : []),
    [castlesData]
  )

  const activeWallet = useMemo(() => wallet.filter(w => w.is_valid), [wallet])

  const taskLabelsByKey = useMemo(() => {
    const map: Record<string, string> = {}
    for (const item of (catalog?.tasks || []) as PackageTaskCatalogItem[]) {
      map[item.key] = lang === 'en' ? item.label_en : lang === 'tr' ? item.label_tr : item.label_ar
    }
    return map
  }, [catalog, lang])

  // خريطة القلاع المرتبطة بكل اشتراك (sub.id -> Castle[])
  const castlesBySubId = useMemo(() => {
    const map = new Map<number, Castle[]>()
    for (const c of castles) {
      for (const sid of c.subscription_ids || []) {
        const list = map.get(sid)
        if (list) list.push(c)
        else map.set(sid, [c])
      }
    }
    return map
  }, [castles])

  // المشرف بدون محفظة شخصية لا يحتاج هذا القسم
  if (isAdmin && !walletLoading && activeWallet.length === 0) return null

  const activeModalSub = activeWallet.find(s => s.id === activeSubId) || null

  const handleConfirmModal = async (subId: number, castleIds: string[]) => {
    try {
      await updateSubCastles.mutateAsync({ subId, castleIds })
      toast.success(t('packages.updatedSuccess'))
      setActiveSubId(null)
    } catch (err: any) {
      toast.error(err?.message || t('common.error'))
    }
  }

  const handleRemoveCastle = async (sub: UserSubscriptionSlot, castleId: string) => {
    const current = (castlesBySubId.get(sub.id) || []).map(c => c.id)
    const next = current.filter(id => id !== castleId)
    const key = `${sub.id}:${castleId}`
    setRemovingKey(key)
    try {
      await updateSubCastles.mutateAsync({ subId: sub.id, castleIds: next })
      toast.success(t('packages.removedFromPackage'))
    } catch (err: any) {
      toast.error(err?.message || t('common.error'))
    } finally {
      setRemovingKey(null)
    }
  }

  return (
    <div id="packages" className="space-y-4 sm:space-y-5 p-4 sm:p-6 settings-intervals-card glass-card scroll-mt-20">
      {/* Header */}
      <div className="flex flex-wrap justify-between items-center gap-2">
        <div className="flex items-center gap-2.5">
          <div className="flex justify-center items-center bg-emerald-600 border border-emerald-500/40 rounded-lg w-7 h-7 text-white shrink-0">
            <Package size={15} />
          </div>
          <div>
            <h2 className="font-semibold text-white settings-section-title">
              {t('packages.settingsTitle')}
            </h2>
            <p className="text-gray-400 text-xs settings-hint-text">
              {t('packages.settingsDesc')}
            </p>
          </div>
        </div>
      </div>

      {walletLoading || castlesLoading ? (
        <div className="flex justify-center items-center py-8 text-gray-400 text-xs">
          <Loader2 size={16} className="me-2 animate-spin text-primary-500" />
          <span>{t('common.loading')}</span>
        </div>
      ) : activeWallet.length === 0 ? (
        <div className="py-6 text-gray-500 text-xs text-center">
          {t('packages.noActiveWallet')}
        </div>
      ) : (
        <div className="space-y-3.5">
          {activeWallet.map(sub => {
            const assigned = castlesBySubId.get(sub.id) || []
            const usedCount = assigned.length
            const pct = sub.max_castles > 0 ? Math.min(100, Math.round((usedCount / sub.max_castles) * 100)) : 0
            const showTasks = expandedTasksSubId === sub.id

            const isRtl = i18n.dir() === 'rtl'

            return (
              <div
                key={sub.id}
                role="button"
                tabIndex={0}
                onClick={() => setActiveSubId(sub.id)}
                onKeyDown={e => {
                  if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
                    e.preventDefault()
                    setActiveSubId(sub.id)
                  }
                }}
                className="group pkg-wallet-card settings-interval-group space-y-3 bg-black/30 hover:bg-white/[0.04] p-3.5 sm:p-4 border border-white/10 hover:border-primary-400/50 rounded-2xl overflow-hidden cursor-pointer transition-all duration-150 hover:shadow-md active:scale-[0.995] focus:outline-none focus:ring-2 focus:ring-primary-500/40"
              >
                {/* Top Row: Package Info + Select Castles CTA */}
                <div className="flex flex-wrap justify-between items-center gap-2.5">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <span
                      className="w-3 h-3 rounded-full shrink-0"
                      style={{ backgroundColor: sub.package_color }}
                    />
                    <span className="font-bold text-white text-sm truncate settings-section-title">
                      {getLocalizedPkgName(sub, i18n.language)}
                    </span>
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg text-[11px] font-bold bg-emerald-500/12 border border-emerald-500/25 text-emerald-600 dark:text-emerald-300">
                      <Clock size={11} />
                      <span>{sub.days_remaining} {t('common.days')}</span>
                    </span>
                  </div>

                  <button
                    type="button"
                    onClick={e => {
                      e.stopPropagation()
                      setActiveSubId(sub.id)
                    }}
                    className="flex items-center gap-1.5 bg-primary-500/15 group-hover:bg-primary-500/25 px-3 py-1.5 border border-primary-500/40 group-hover:border-primary-400/60 rounded-xl font-bold text-primary-600 dark:text-primary-300 text-xs cursor-pointer transition-colors settings-interval-select-btn"
                  >
                    <span>🏰</span>
                    <span>{t('settings.selectCastlesBtn')}</span>
                    <span className="bg-primary-400 px-1.5 py-0.5 rounded-full font-mono text-[10px] text-gray-900 leading-none settings-interval-count-pill">
                      {usedCount}/{sub.max_castles}
                    </span>
                    {isRtl ? (
                      <ChevronLeft size={14} className="opacity-75 group-hover:-translate-x-0.5 transition-transform" />
                    ) : (
                      <ChevronRight size={14} className="opacity-75 group-hover:translate-x-0.5 transition-transform" />
                    )}
                  </button>
                </div>

                {/* Slim Slots Progress Bar */}
                <div className="w-full h-1.5 rounded-full bg-white/10 overflow-hidden">
                  <div
                    className="h-full rounded-full transition-all duration-200"
                    style={{ width: `${pct}%`, backgroundColor: sub.package_color }}
                  />
                </div>

                {/* Collapsible Tasks Preview */}
                <div>
                  <button
                    type="button"
                    onClick={e => {
                      e.stopPropagation()
                      setExpandedTasksSubId(showTasks ? null : sub.id)
                    }}
                    className="inline-flex items-center gap-1 py-0.5 text-[11px] font-semibold text-gray-400 hover:text-gray-200 cursor-pointer"
                  >
                    <span>
                      {showTasks
                        ? t('packages.hideTasks', { count: sub.allowed_tasks.length })
                        : t('packages.showTasks', { count: sub.allowed_tasks.length })}
                    </span>
                    {showTasks ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
                  </button>

                  {showTasks && (
                    <div
                      onClick={e => e.stopPropagation()}
                      className="flex flex-wrap gap-1.5 mt-2 cursor-default"
                    >
                      {sub.allowed_tasks.map(tk => (
                        <span
                          key={tk}
                          className="px-2 py-0.5 rounded-md text-[10px] font-medium bg-white/5 border border-white/10 text-gray-300"
                        >
                          {taskLabelsByKey[tk] || tk}
                        </span>
                      ))}
                    </div>
                  )}
                </div>

                {/* Assigned Castles Chips */}
                <div>
                  {assigned.length === 0 ? (
                    <div className="flex justify-center items-center gap-2 group-hover:bg-primary-500/5 p-3 border border-white/15 group-hover:border-primary-400/70 border-dashed rounded-xl text-gray-400 text-xs text-center transition-colors settings-interval-empty-drop">
                      <span>🏰</span>
                      <span>{t('packages.noCastlesAssigned')} — {t('settings.clickToAssign')}</span>
                    </div>
                  ) : (
                    <div className="flex flex-wrap gap-2 pt-0.5">
                      {assigned.map(c => {
                        const cName = getCastleDisplayName(c)
                        const isRem = removingKey === `${sub.id}:${c.id}`
                        return (
                          <div
                            key={c.id}
                            className="flex items-center gap-2 bg-white/5 px-2.5 py-1 border border-white/10 rounded-xl text-xs settings-interval-chip"
                          >
                            <span
                              className="rounded-full w-2 h-2 shrink-0"
                              style={{ backgroundColor: sub.package_color }}
                            />
                            <span className="max-w-[140px] font-semibold text-gray-100 truncate">
                              {cName}
                            </span>
                            {c.castle_info?.server_id ? (
                              <span className="font-mono text-[10px] text-gray-400">
                                s{c.castle_info.server_id}
                              </span>
                            ) : null}
                            <button
                              type="button"
                              disabled={isRem}
                              onClick={e => {
                                e.stopPropagation()
                                handleRemoveCastle(sub, c.id)
                              }}
                              className="p-0.5 rounded text-gray-400 hover:text-rose-400 cursor-pointer disabled:opacity-40 settings-interval-chip-remove"
                              title={t('settings.removeCastleFromGroup')}
                            >
                              {isRem ? <Loader2 size={11} className="animate-spin" /> : <X size={12} />}
                            </button>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {activeModalSub && (
        <PackageCastlesModal
          sub={activeModalSub}
          allCastles={castles}
          initialCastleIds={(castlesBySubId.get(activeModalSub.id) || []).map(c => c.id)}
          saving={updateSubCastles.isPending}
          onClose={() => setActiveSubId(null)}
          onConfirm={ids => handleConfirmModal(activeModalSub.id, ids)}
        />
      )}
    </div>
  )
}
