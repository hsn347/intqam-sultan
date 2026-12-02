import React, { useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Package, Check, X, Plus, ChevronDown, ArrowUpRight, Clock } from 'lucide-react'
import toast from 'react-hot-toast'
import { useUserWallet, useUpdateCastleSubscriptions } from '../../hooks/useCastles'
import { fetchPackages, fetchPackagesCatalog, getLocalizedPkgName } from '../../lib/botApi'
import type { Castle, PackageTaskCatalogItem, UserSubscriptionSlot } from '../../types'

interface CastlePackagesPickerProps {
  castle: Castle
  userId: string
  triggerVariant?: 'badges' | 'pendingBtn'
  hasActiveWallet?: boolean
}

function CastlePackagesPickerModal({
  castle,
  userId,
  onClose,
}: {
  castle: Castle
  userId: string
  onClose: () => void
}) {
  const { t, i18n } = useTranslation()
  const lang = (i18n.language || 'ar').slice(0, 2)
  const navigate = useNavigate()
  const { data: wallet = [] } = useUserWallet(userId, Boolean(userId))
  const updateSubs = useUpdateCastleSubscriptions(userId)

  const { data: publicPackages = [] } = useQuery({
    queryKey: ['packages_public'],
    queryFn: () => fetchPackages(false),
    staleTime: 120_000,
    enabled: true,
  })

  const { data: catalog } = useQuery({
    queryKey: ['packages_catalog'],
    queryFn: fetchPackagesCatalog,
    staleTime: 300_000,
    enabled: true,
  })

  const taskLabelsByKey = useMemo(() => {
    const map: Record<string, string> = {}
    for (const item of (catalog?.tasks || []) as PackageTaskCatalogItem[]) {
      map[item.key] = lang === 'en' ? item.label_en : lang === 'tr' ? item.label_tr : item.label_ar
    }
    return map
  }, [catalog, lang])

  const currentIds = useMemo(
    () => new Set<number>(castle.subscription_ids || []),
    [castle.subscription_ids]
  )
  const [draftIds, setDraftIds] = useState<number[]>(() => Array.from(castle.subscription_ids || []))
  const [draftReqPkgIds, setDraftReqPkgIds] = useState<string[]>(() => Array.from(castle.requested_package_ids || []))

  const activeWallet = useMemo(
    () => wallet.filter((s: UserSubscriptionSlot) => s.is_valid),
    [wallet]
  )

  // الباقات التي يمكن للمستخدم حجزها مسبقاً (لا يملك لها مقعداً متاحاً أو ليست ضمن باقاته النشطة المختارة)
  const selectableWalletPkgIds = useMemo(() => {
    const set = new Set<string>()
    for (const s of activeWallet) {
      if (currentIds.has(s.id) || s.free_castles > 0 || draftIds.includes(s.id)) {
        set.add(s.package_id)
      }
    }
    return set
  }, [activeWallet, currentIds, draftIds])

  const reservablePackages = useMemo(
    () => publicPackages.filter(p => !selectableWalletPkgIds.has(p.id)),
    [publicPackages, selectableWalletPkgIds]
  )

  const toggleSub = (sub: UserSubscriptionSlot) => {
    setDraftIds(prev => {
      if (prev.includes(sub.id)) {
        return prev.filter(id => id !== sub.id)
      }
      const samePkgOther = activeWallet.find(w => w.package_id === sub.package_id && prev.includes(w.id))
      const base = samePkgOther ? prev.filter(id => id !== samePkgOther.id) : prev
      return [...base, sub.id]
    })
    setDraftReqPkgIds(prev => prev.filter(pid => pid !== sub.package_id))
  }

  const toggleReqPkg = (pkgId: string) => {
    setDraftReqPkgIds(prev =>
      prev.includes(pkgId) ? prev.filter(id => id !== pkgId) : [...prev, pkgId]
    )
  }

  const handleSave = async () => {
    try {
      await updateSubs.mutateAsync({
        castleId: castle.id,
        subscriptionIds: draftIds,
        requestedPackageIds: draftReqPkgIds,
      })
      toast.success(t('packages.updatedSuccess'))
      onClose()
    } catch (err: any) {
      toast.error(err?.message || t('common.error'))
    }
  }

  const goToSettingsPackages = () => {
    onClose()
    navigate('/settings#packages')
  }

  const hasAnySelection = draftIds.length > 0 || draftReqPkgIds.length > 0

  return createPortal(
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center p-3 sm:p-4"
      onClick={e => {
        e.stopPropagation()
        onClose()
      }}
    >
      <div className="fixed inset-0 bg-black/70" />
      <div
        onClick={e => e.stopPropagation()}
        className="relative z-10 w-full max-w-md bg-white dark:bg-[#0c1410] border border-slate-200 dark:border-white/10 rounded-2xl shadow-2xl overflow-hidden text-slate-900 dark:text-gray-100"
      >
        <div className="h-1 w-full bg-emerald-500" />
        <div className="p-4 space-y-3.5">
          <div className="flex items-center justify-between gap-2 pb-2.5 border-b border-slate-200 dark:border-white/10">
            <div className="min-w-0">
              <h3 className="font-bold text-sm flex items-center gap-1.5">
                <Package size={16} className="text-emerald-500" />
                <span>{t('packages.manageCastlePackages')}</span>
              </h3>
              <p className="text-[11px] text-slate-500 dark:text-gray-400 truncate mt-0.5">
                {t('packages.multiSelectHint')}
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="w-7 h-7 rounded-full bg-slate-100 dark:bg-white/5 flex items-center justify-center text-slate-500 cursor-pointer"
            >
              <X size={15} />
            </button>
          </div>

          <div className="space-y-3 max-h-80 overflow-y-auto">
            {/* Section 1: Active Wallet Packages */}
            {activeWallet.length > 0 && (
              <div className="space-y-2">
                {activeWallet.map(sub => {
                  const isChecked = draftIds.includes(sub.id)
                  const alreadyOnThis = currentIds.has(sub.id)
                  const noFreeSlot = !alreadyOnThis && sub.free_castles <= 0
                  const pct = sub.max_castles > 0 ? Math.min(100, Math.round((sub.used_castles / sub.max_castles) * 100)) : 0
                  const previewNames = (sub.allowed_tasks || [])
                    .slice(0, 4)
                    .map(k => taskLabelsByKey[k])
                    .filter(Boolean)

                  return (
                    <button
                      key={sub.id}
                      type="button"
                      disabled={noFreeSlot}
                      onClick={() => toggleSub(sub)}
                      className={`w-full flex flex-col gap-1.5 px-3 py-2.5 rounded-xl border text-start cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${
                        isChecked
                          ? 'bg-emerald-500/10 border-emerald-500/50'
                          : 'bg-slate-50 dark:bg-white/[0.03] border-slate-200 dark:border-white/10'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 w-full">
                        <div className="flex items-center gap-2 min-w-0">
                          <span
                            className="w-2.5 h-2.5 rounded-full shrink-0"
                            style={{ backgroundColor: sub.package_color }}
                          />
                          <span className="text-xs font-bold truncate">
                            {getLocalizedPkgName(sub, i18n.language)}
                          </span>
                        </div>
                        <span
                          className={`w-5 h-5 rounded-md flex items-center justify-center shrink-0 ${
                            isChecked
                              ? 'bg-emerald-600 text-white'
                              : 'bg-slate-200 dark:bg-white/10 text-transparent'
                          }`}
                        >
                          <Check size={12} />
                        </span>
                      </div>

                      <div className="flex items-center gap-2 text-[11px] text-slate-500 dark:text-gray-400">
                        <span className="font-mono font-semibold">
                          {t('packages.slotsShort', {
                            used: sub.used_castles,
                            max: sub.max_castles,
                          })}
                        </span>
                        <span>•</span>
                        <span>
                          {sub.days_remaining} {t('common.days')}
                        </span>
                        <span>•</span>
                        <span>
                          {sub.allowed_tasks.length} {t('admin.packages.tasksUnit')}
                        </span>
                      </div>

                      <div className="w-full h-1 rounded-full bg-slate-200 dark:bg-white/10 overflow-hidden">
                        <div
                          className="h-full rounded-full"
                          style={{ width: `${pct}%`, backgroundColor: sub.package_color }}
                        />
                      </div>

                      {previewNames.length > 0 && (
                        <p className="text-[10px] text-slate-500 dark:text-gray-400 truncate w-full">
                          {previewNames.join(' · ')}
                          {sub.allowed_tasks.length > previewNames.length ? ` +${sub.allowed_tasks.length - previewNames.length}` : ''}
                        </p>
                      )}
                    </button>
                  )
                })}
              </div>
            )}

            {/* Section 2: Pre-select / Reserve Packages Not Yet Available */}
            {reservablePackages.length > 0 && (
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2 pt-1">
                  <span className="text-[11px] font-bold text-slate-600 dark:text-gray-300 flex items-center gap-1.5">
                    <Clock size={12} className="text-slate-400" />
                    <span>{t('packages.reserveSectionTitle')}</span>
                  </span>
                </div>
                <p className="text-[11px] text-slate-500 dark:text-gray-400 leading-relaxed">
                  {t('packages.reserveSectionHint')}
                </p>

                <div className="space-y-1.5">
                  {reservablePackages.map(pkg => {
                    const isChecked = draftReqPkgIds.includes(pkg.id)
                    const previewNames = (pkg.allowed_tasks || [])
                      .slice(0, 4)
                      .map(k => taskLabelsByKey[k])
                      .filter(Boolean)

                    return (
                      <button
                        key={pkg.id}
                        type="button"
                        onClick={() => toggleReqPkg(pkg.id)}
                        className={`w-full flex flex-col gap-1 px-3 py-2 rounded-xl border border-dashed text-start cursor-pointer transition-colors ${
                          isChecked
                            ? 'bg-slate-100/90 dark:bg-white/[0.08] border-slate-400/70 dark:border-white/30'
                            : 'bg-transparent border-slate-200/90 dark:border-white/10 hover:bg-slate-50 dark:hover:bg-white/[0.03]'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2 w-full">
                          <div className="flex items-center gap-2 min-w-0">
                            <span
                              className="w-2.5 h-2.5 rounded-full shrink-0 opacity-80"
                              style={{ backgroundColor: pkg.color }}
                            />
                            <span className="text-xs font-semibold truncate">
                              {getLocalizedPkgName(pkg, i18n.language)}
                            </span>
                            <span className="text-[10px] text-slate-400 dark:text-gray-500 shrink-0">
                              · {pkg.allowed_tasks.length} {t('admin.packages.tasksUnit')}
                            </span>
                          </div>
                          <span
                            className={`w-5 h-5 rounded-md flex items-center justify-center shrink-0 ${
                              isChecked
                                ? 'bg-slate-700 dark:bg-white/25 text-white'
                                : 'bg-slate-200/70 dark:bg-white/10 text-transparent'
                            }`}
                          >
                            <Check size={12} />
                          </span>
                        </div>

                        {previewNames.length > 0 && (
                          <p className="text-[10px] text-slate-400 dark:text-gray-500 truncate w-full">
                            {previewNames.join(' · ')}
                            {pkg.allowed_tasks.length > previewNames.length ? ` +${pkg.allowed_tasks.length - previewNames.length}` : ''}
                          </p>
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}

            {activeWallet.length === 0 && reservablePackages.length === 0 && (
              <div className="py-6 text-center text-xs text-slate-500 dark:text-gray-400">
                {t('packages.noActiveWallet')}
              </div>
            )}
          </div>

          {/* Quick Link to Bulk Distribution in Settings (when user has active wallet) */}
          {activeWallet.length > 0 && (
            <button
              type="button"
              onClick={goToSettingsPackages}
              className="w-full flex items-center justify-center gap-1.5 py-1.5 rounded-xl text-[11px] font-bold bg-slate-100 dark:bg-white/5 hover:bg-slate-200/70 dark:hover:bg-white/10 text-primary-700 dark:text-primary-300 cursor-pointer"
            >
              <span>{t('packages.manageAllInSettings')}</span>
              <ArrowUpRight size={13} />
            </button>
          )}

          <div className="flex items-center justify-between gap-2 pt-2 border-t border-slate-200 dark:border-white/10">
            {hasAnySelection ? (
              <button
                type="button"
                onClick={() => {
                  setDraftIds([])
                  setDraftReqPkgIds([])
                }}
                className="text-[11px] font-bold text-rose-500 cursor-pointer"
              >
                {t('packages.detachAll')}
              </button>
            ) : (
              <span className="text-[11px] text-amber-600 dark:text-amber-400">
                {t('packages.noneSelectedNote')}
              </span>
            )}

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                className="px-3.5 py-1.5 rounded-xl text-xs font-bold bg-slate-100 dark:bg-white/5 text-slate-600 dark:text-gray-300 cursor-pointer"
              >
                {t('common.cancel')}
              </button>
              <button
                type="button"
                disabled={updateSubs.isPending}
                onClick={handleSave}
                className="px-4 py-1.5 rounded-xl text-xs font-bold bg-emerald-600 text-white cursor-pointer disabled:opacity-50"
              >
                {updateSubs.isPending ? t('common.saving') : t('common.save')}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>,
    document.body
  )
}

function CastlePackagesPickerAdminFallback(props: CastlePackagesPickerProps) {
  const { data: wallet = [] } = useUserWallet(props.userId, Boolean(props.userId))
  const hasWallet = wallet.some((s: UserSubscriptionSlot) => s.is_valid)
  return <CastlePackagesPickerTrigger {...props} hasActiveWallet={hasWallet} />
}

function CastlePackagesPickerTrigger({
  castle,
  userId,
  triggerVariant = 'badges',
  hasActiveWallet,
}: CastlePackagesPickerProps) {
  const { t, i18n } = useTranslation()
  const [open, setOpen] = useState(false)

  // لا نعرض المبدّل إذا كانت القلعة تابعة لمشرف (allowed_tasks === null) ولا توجد محفظة
  if (castle.allowed_tasks === null && !hasActiveWallet) return null

  const openModal = (e: React.MouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    setOpen(true)
  }

  const attached = castle.packages || []
  const requested = castle.requested_packages || []

  return (
    <span
      onClick={e => e.stopPropagation()}
      className={triggerVariant === 'pendingBtn' ? 'flex sm:flex-initial flex-1' : 'inline-flex'}
    >
      {triggerVariant === 'pendingBtn' ? (
        <button
          type="button"
          onClick={openModal}
          className={
            requested.length > 0
              ? 'flex sm:flex-initial flex-1 justify-center items-center gap-1.5 bg-slate-100 dark:bg-white/[0.06] hover:bg-slate-200/80 dark:hover:bg-white/10 px-3 py-2 sm:py-1.5 border border-dashed border-slate-300 dark:border-white/25 rounded-xl sm:rounded-lg font-semibold text-slate-700 dark:text-gray-200 text-xs cursor-pointer'
              : 'flex sm:flex-initial flex-1 justify-center items-center gap-1.5 bg-amber-500/15 hover:bg-amber-500/25 px-3 py-2 sm:py-1.5 border border-amber-500/40 rounded-xl sm:rounded-lg font-bold text-amber-700 dark:text-amber-300 text-xs cursor-pointer'
          }
        >
          {requested.length > 0 ? (
            <>
              <span
                className="w-2 h-2 rounded-full shrink-0"
                style={{ backgroundColor: requested[0].color }}
              />
              <span className="truncate max-w-[140px]">
                {t('packages.requestedPrefix')} {getLocalizedPkgName(requested[0], i18n.language)}
                {requested.length > 1 ? ` +${requested.length - 1}` : ''}
              </span>
            </>
          ) : (
            <>
              <Package size={13} />
              <span>{t('packages.assignBtn')}</span>
            </>
          )}
        </button>
      ) : (
        <button
          type="button"
          onClick={openModal}
          className="inline-flex flex-wrap items-center gap-1 rounded-lg px-1 py-0.5 hover:bg-black/5 dark:hover:bg-white/10 transition-colors cursor-pointer"
          title={t('packages.manageCastlePackages')}
        >
          {attached.length > 0 || requested.length > 0 ? (
            <>
              {attached.map(p => (
                <span
                  key={p.subscription_id}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-bold border"
                  style={{
                    backgroundColor: `${p.color}18`,
                    borderColor: `${p.color}55`,
                    color: p.color,
                  }}
                >
                  <Package size={11} />
                  <span>{getLocalizedPkgName(p, i18n.language)}</span>
                </span>
              ))}
              {requested.map(p => (
                <span
                  key={`req-${p.package_id}`}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium border border-dashed border-slate-300 dark:border-white/20 bg-slate-100/70 dark:bg-white/[0.04] text-slate-600 dark:text-gray-300"
                >
                  <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ backgroundColor: p.color }} />
                  <span className="opacity-75">{t('packages.requestedPrefix')}</span>
                  <span>{getLocalizedPkgName(p, i18n.language)}</span>
                </span>
              ))}
              <ChevronDown size={13} className="text-gray-400 shrink-0" />
            </>
          ) : (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-bold bg-amber-500/15 text-amber-700 dark:text-amber-300 border border-dashed border-amber-500/50">
              <Plus size={11} />
              <span>{t('packages.assignBtn')}</span>
              <ChevronDown size={11} />
            </span>
          )}
        </button>
      )}

      {open && (
        <CastlePackagesPickerModal
          castle={castle}
          userId={userId}
          onClose={() => setOpen(false)}
        />
      )}
    </span>
  )
}

function CastlePackagesPickerInner(props: CastlePackagesPickerProps) {
  if (props.hasActiveWallet === undefined && props.castle.allowed_tasks === null) {
    return <CastlePackagesPickerAdminFallback {...props} />
  }
  return <CastlePackagesPickerTrigger {...props} />
}

export const CastlePackagesPicker = React.memo(CastlePackagesPickerInner)
