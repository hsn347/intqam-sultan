import React, { useState, useEffect, useMemo } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import {
  Search, Shield, Trash2, Edit, Ban, CheckCircle, Clock, X,
  Layers, AlertTriangle, Users, Infinity as InfinityIcon,
  UserCheck, CheckCheck, RefreshCw, MoreHorizontal, SlidersHorizontal,
  ArrowUpDown,
} from 'lucide-react'
import { AdminLayout } from '../components/layout/AdminLayout'
import { EditUserModal, type EditUserModalTab } from '../components/admin/EditUserModal'
import {
  useAllUsers, useBanUser, useDeleteUser,
  useApproveCastle, useRejectCastle,
} from '../hooks/useUsers'
import { useCastles, useDeleteCastle } from '../hooks/useCastles'
import { useQueryClient } from '@tanstack/react-query'
import { approveAdminUser, approveAllPendingAdminUsers } from '../lib/botApi'
import { Navigate, useLocation } from 'react-router-dom'
import { useAuth } from '../hooks/useAuth'
import { AdminLiveProcessesView } from './AdminLiveProcesses'
import type { User, Castle } from '../types'
import toast from 'react-hot-toast'

const STANDARD_CATALOG_TASKS = 29
const TOTAL_CATALOG_TASKS = 30

export const isSuperAdminUser = (u?: Partial<User> | null) => {
  if (!u) return false
  const email = (u.email || '').toLowerCase().trim()
  return email === 'ibraboths@gmail.com'
}

const formatDate = (d: Date | null) => {
  if (!d || isNaN(d.getTime())) return '—'
  return `${d.getFullYear()}/${String(d.getMonth() + 1).padStart(2, '0')}/${String(d.getDate()).padStart(2, '0')}`
}

type ExpirySubFilter = 'all_soon' | 'today' | 'tomorrow' | 'days3' | 'days7'
type AdminUserFilter = 'all' | 'active' | 'expiring' | 'pending' | 'expired' | 'banned'
type AdminSortBy = 'expiry' | 'newest' | 'castles'
type UserMeta = ReturnType<typeof getUserStatusMeta>

function getUserStatusMeta(u: User) {
  const expDate = u.subscription?.expires_at ? new Date(u.subscription.expires_at) : null
  const hasValidExp = Boolean(expDate && !isNaN(expDate.getTime()))
  const isLifetime = hasValidExp && expDate!.getFullYear() >= 2090
  const isPending = u.subscription?.status === 'pending_approval'
  const isBanned = Boolean(u.is_banned)
  const isSuspended = u.subscription?.status === 'suspended'
  const isExpired = !isPending && !isLifetime && (!hasValidExp || expDate!.getTime() <= Date.now())

  let statusKey: 'banned' | 'suspended' | 'pending' | 'expired' | 'active' = 'active'
  if (isBanned) statusKey = 'banned'
  else if (isSuspended) statusKey = 'suspended'
  else if (isPending) statusKey = 'pending'
  else if (isExpired) statusKey = 'expired'

  let dayDiff: number | null = null
  if (hasValidExp && !isLifetime) {
    const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
    dayDiff = Math.round((startOfDay(expDate!) - startOfDay(new Date())) / 86400000)
  }

  let expiryBucket: Exclude<ExpirySubFilter, 'all_soon'> | null = null
  if (dayDiff !== null && statusKey === 'active') {
    if (dayDiff === 0) expiryBucket = 'today'
    else if (dayDiff === 1) expiryBucket = 'tomorrow'
    else if (dayDiff >= 2 && dayDiff <= 3) expiryBucket = 'days3'
    else if (dayDiff >= 4 && dayDiff <= 7) expiryBucket = 'days7'
  }

  const currentCastles = Number(u.subscription?.current_castles_count ?? 0)
  const maxCastles = Number(u.subscription?.max_castles_allowed ?? 0)
  const pendingCastles = Number(u.subscription?.pending_castles_count ?? 0)
  const runningCastles = Number(u.subscription?.running_castles_count ?? 0)
  const hasExclusiveTask = Array.isArray(u.allowed_tasks) && u.allowed_tasks.includes('palace_rally_speedup')
  const allowedTasksCount = u.allowed_tasks === null || u.allowed_tasks === undefined
    ? STANDARD_CATALOG_TASKS
    : (typeof u.allowed_tasks_count === 'number' ? u.allowed_tasks_count : u.allowed_tasks.length)
  const effectiveTasksDenominator = hasExclusiveTask ? TOTAL_CATALOG_TASKS : STANDARD_CATALOG_TASKS
  const isAllTasks = u.allowed_tasks === null || u.allowed_tasks === undefined || allowedTasksCount >= effectiveTasksDenominator

  return {
    expDate: hasValidExp ? expDate : null,
    isLifetime,
    isPending,
    isBanned,
    isSuspended,
    isExpired,
    dayDiff,
    expiryBucket,
    statusKey,
    currentCastles,
    maxCastles,
    pendingCastles,
    runningCastles,
    allowedTasksCount,
    effectiveTasksDenominator,
    hasExclusiveTask,
    isAllTasks,
  }
}

function UserStatusBadge({
  meta,
  compact = false,
  t,
}: {
  meta: UserMeta
  compact?: boolean
  t: (k: string, opts?: any) => string
}) {
  const sz = compact ? 'text-[10px] py-0.5' : ''
  const iconSz = compact ? 10 : 11
  if (meta.statusKey === 'banned') {
    return <span className={`badge badge-red ${sz}`}>{t('dashboard.bannedBadge')}</span>
  }
  if (meta.statusKey === 'suspended') {
    return <span className={`badge badge-yellow ${sz}`}>{t('admin.table.suspended')}</span>
  }
  if (meta.statusKey === 'pending') {
    return (
      <span className={`flex items-center gap-1 font-bold badge badge-yellow ${sz}`}>
        <Clock size={iconSz} /> {t('admin.pendingApproval')}
      </span>
    )
  }
  if (meta.isLifetime) {
    return (
      <span className={`flex items-center gap-1 badge badge-green ${sz}`}>
        <InfinityIcon size={iconSz} /> {t('admin.table.lifetimeShort')}
      </span>
    )
  }
  if (meta.statusKey === 'expired') {
    return <span className={`badge badge-red ${sz}`}>{t('dashboard.expiredBadge')}</span>
  }
  return <span className={`badge badge-green ${sz}`}>{t('admin.table.active')}</span>
}

function getExpiryInfo(meta: UserMeta, t: (k: string, opts?: any) => string): { text: string; cls: string } | null {
  if (meta.isLifetime) {
    return { text: t('admin.table.unlimited'), cls: 'text-emerald-600 dark:text-emerald-400' }
  }
  const d = meta.dayDiff
  if (d === null) return null
  if (d < 0) return { text: t('admin.expiry.expiredAgo', { count: -d }), cls: 'text-slate-500 dark:text-slate-400' }
  if (meta.isExpired) return { text: t('admin.expiry.expiredToday'), cls: 'text-rose-600 dark:text-rose-400 font-bold' }
  if (d === 0) return { text: t('admin.expiry.inToday'), cls: 'text-rose-600 dark:text-rose-400 font-bold' }
  if (d === 1) return { text: t('admin.expiry.inTomorrow'), cls: 'text-orange-600 dark:text-orange-400 font-bold' }
  if (d <= 3) return { text: `${d} ${t('common.days')}`, cls: 'text-amber-600 dark:text-amber-400 font-semibold' }
  if (d <= 7) return { text: `${d} ${t('common.days')}`, cls: 'text-yellow-600 dark:text-yellow-400 font-semibold' }
  if (d > 60) return { text: `~${Math.round(d / 30)} ${t('admin.table.months')}`, cls: 'text-slate-500 dark:text-slate-400' }
  return { text: `${d} ${t('common.days')}`, cls: 'text-slate-500 dark:text-slate-400' }
}

function ExpiryLabel({
  meta,
  t,
  className = '',
  wrap = false,
}: {
  meta: UserMeta
  t: (k: string, opts?: any) => string
  className?: string
  wrap?: boolean
}) {
  const info = getExpiryInfo(meta, t)
  if (!info) return null
  return <span className={`${className} ${info.cls}`}>{wrap ? `(${info.text})` : info.text}</span>
}

// ─── Confirm Delete Dialog ──────────────────────────────────────────
function ConfirmDialog({
  title, message, email, onConfirm, onCancel, loading = false,
}: {
  title: string; message: string; email?: string
  onConfirm: () => void; onCancel: () => void; loading?: boolean
}) {
  const { t } = useTranslation()
  return createPortal(
    <div className="z-[100] fixed inset-0 flex justify-center items-center p-3 sm:p-4 overflow-y-auto" onClick={() => !loading && onCancel()}>
      <div className="fixed inset-0 bg-black/65 dark:bg-black/80" />
      <div
        className="z-10 relative bg-white dark:bg-[#0c1410] shadow-2xl border border-gray-200 dark:border-white/10 rounded-2xl w-full max-w-xs sm:max-w-sm overflow-hidden text-gray-900 dark:text-gray-100 admin-modal"
        onClick={e => e.stopPropagation()}
      >
        <div className="bg-red-500 w-full h-1" />
        <div className="space-y-4 p-4 sm:p-6">
          <div className="flex flex-col items-center gap-2.5 text-center">
            <div className="flex justify-center items-center bg-red-500/10 border border-red-500/20 rounded-2xl w-12 h-12">
              <AlertTriangle size={24} className="text-red-500 dark:text-red-400" />
            </div>
            <div>
              <h3 className="font-bold text-gray-900 dark:text-white text-base">{title}</h3>
              <p className="mt-1 text-gray-500 dark:text-gray-400 text-xs leading-relaxed">{message}</p>
            </div>
          </div>

          {email && (
            <div className="bg-gray-50 dark:bg-white/[0.03] px-3 py-2 border border-gray-200 dark:border-white/8 rounded-xl text-center">
              <span className="block font-mono text-gray-700 dark:text-gray-300 text-xs truncate select-all">{email}</span>
            </div>
          )}

          <div className="flex gap-2 pt-1">
            <button
              type="button"
              onClick={onCancel}
              disabled={loading}
              className="flex-1 py-2.5 border border-gray-200 dark:border-white/10 rounded-xl font-semibold text-gray-700 dark:text-gray-300 text-sm cursor-pointer"
            >
              {t('common.cancel')}
            </button>
            <button
              type="button"
              onClick={onConfirm}
              disabled={loading}
              className="flex flex-1 justify-center items-center gap-1.5 bg-red-600 disabled:opacity-50 shadow-sm py-2.5 rounded-xl font-bold text-white text-sm active:scale-[0.98] cursor-pointer"
            >
              {loading ? (
                <><div className="border-2 border-white/30 border-t-white rounded-full w-3.5 h-3.5 animate-spin" />{t('admin.modals.deleting')}</>
              ) : (
                <><Trash2 size={13} />{t('admin.modals.deletePermanent')}</>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>,
    document.body
  )
}

// ─── User Castles Modal ─────────────────────────────────────────────
function UserCastlesModal({ user, onClose }: { user: User; onClose: () => void }) {
  const { t } = useTranslation()
  const { data, isLoading, refetch } = useCastles(user.uid)
  useEffect(() => {
    void refetch()
  }, [user.uid, refetch])
  const castlesList: Castle[] = data?.pages.flatMap(p => p.items) ?? []
  const approveCastle = useApproveCastle()
  const rejectCastle = useRejectCastle()
  const deleteCastle = useDeleteCastle(user.uid)
  const pending = castlesList.filter((c: Castle) => !c.is_active || c.bot_status?.state === 'pending')
  const active = castlesList.filter((c: Castle) => c.is_active && c.bot_status?.state !== 'pending')

  return createPortal(
    <div className="z-[100] fixed inset-0 flex justify-center items-center p-3 sm:p-4 overflow-y-auto" onClick={onClose}>
      <div className="fixed inset-0 bg-black/65 dark:bg-black/75" />
      <div
        className="z-10 relative flex flex-col bg-white dark:bg-[#0c1410] shadow-2xl my-auto border border-gray-200 dark:border-white/10 rounded-2xl w-full max-w-lg max-h-[88vh] overflow-hidden text-gray-900 dark:text-gray-100 admin-modal"
        onClick={e => e.stopPropagation()}
      >
        <div className="bg-primary-500 w-full h-1 shrink-0" />

        <div className="flex justify-between items-center px-4 sm:px-5 py-3.5 sm:py-4 border-gray-200 dark:border-white/8 border-b shrink-0">
          <div className="flex items-center gap-3 min-w-0">
            <div className="flex justify-center items-center bg-primary-500/10 border border-primary-500/20 rounded-xl w-9 h-9 text-lg shrink-0">🏰</div>
            <div className="min-w-0">
              <h3 className="font-bold text-gray-900 dark:text-white text-sm truncate">
                {user.username ? t('admin.modals.castlesTitle', { name: user.username }) : t('admin.modals.castlesTitleGeneric')}
              </h3>
              <p className="font-mono text-[11px] text-gray-500 dark:text-gray-400 truncate select-all">{user.email}</p>
            </div>
          </div>
          <button onClick={onClose} className="flex justify-center items-center bg-gray-100 dark:bg-white/5 rounded-full w-8 h-8 text-gray-500 dark:text-gray-400 cursor-pointer shrink-0">
            <X size={15} />
          </button>
        </div>

        <div className="flex bg-gray-50 dark:bg-black/20 border-gray-200 dark:border-white/8 border-b shrink-0">
          {[
            { label: t('admin.modals.quotaLimit'), value: user.subscription?.max_castles_allowed ?? 1, color: 'text-primary-600 dark:text-primary-400' },
            { label: t('admin.modals.activeCastles'), value: active.length, color: 'text-emerald-600 dark:text-emerald-400' },
            { label: t('admin.modals.waitingCastles'), value: pending.length, color: pending.length > 0 ? 'text-amber-600 dark:text-yellow-400' : 'text-gray-400' },
          ].map((s, i) => (
            <div key={i} className="flex-1 py-2.5 sm:py-3 border-gray-200 dark:border-white/8 border-l first:border-l-0 text-center">
              <div className={`font-bold font-mono text-base sm:text-lg ${s.color}`}>{s.value}</div>
              <div className="mt-0.5 text-[10px] text-gray-500 dark:text-gray-400">{s.label}</div>
            </div>
          ))}
        </div>

        <div className="flex-1 space-y-4 p-3.5 sm:p-5 overflow-y-auto">
          {isLoading ? (
            <div className="py-10 text-gray-500 dark:text-gray-400 text-sm text-center">{t('common.loading')}</div>
          ) : castlesList.length === 0 ? (
            <div className="py-10 text-gray-500 dark:text-gray-400 text-sm text-center">{t('admin.modals.noCastlesFound')}</div>
          ) : (
            <>
              {pending.length > 0 && (
                <div className="space-y-2">
                  <div className="flex items-center gap-2 font-bold text-amber-600 dark:text-yellow-400 text-xs">
                    <Clock size={13} /><span>{t('admin.modals.pendingApprovalCount', { count: pending.length })}</span>
                  </div>
                  {pending.map(c => (
                    <div key={c.id} className="flex justify-between items-center gap-2.5 bg-amber-50 dark:bg-yellow-500/5 p-3 border border-amber-200 dark:border-yellow-500/20 rounded-xl">
                      <div className="min-w-0">
                        <div className="font-semibold text-gray-900 dark:text-white text-sm truncate">{c.castle_info?.castle_name || c.castle_info?.lord_name || t('admin.modals.castleFallback')}</div>
                        <div className="font-mono text-[11px] text-gray-500 dark:text-gray-400 truncate">{c.email}</div>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <button disabled={approveCastle.isPending}
                          onClick={() => approveCastle.mutate({ userId: user.uid, castleId: c.id }, { onSuccess: () => toast.success(t('admin.modals.approveSuccess')), onError: () => toast.error(t('common.error')) })}
                          className="flex items-center gap-1 bg-emerald-600 shadow-xs px-2.5 sm:px-3 py-1.5 rounded-lg font-bold text-white text-xs active:scale-95 cursor-pointer">
                          <CheckCircle size={12} />{t('admin.modals.acceptBtn')}
                        </button>
                        <button disabled={rejectCastle.isPending}
                          onClick={() => { if (!confirm(t('admin.modals.confirmReject', { email: c.email }))) return; rejectCastle.mutate({ userId: user.uid, castleId: c.id }, { onSuccess: () => toast.success(t('admin.modals.rejectSuccess')), onError: () => toast.error(t('common.error')) }) }}
                          className="flex justify-center items-center bg-red-50 dark:bg-red-500/10 border border-red-200 dark:border-transparent rounded-lg w-8 h-8 text-red-600 dark:text-red-400 active:scale-95 cursor-pointer">
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
              {active.length > 0 && (
                <div className="space-y-2">
                  <div className="flex items-center gap-2 font-bold text-emerald-600 dark:text-emerald-400 text-xs">
                    <span className="inline-block bg-emerald-500 rounded-full w-1.5 h-1.5" />
                    <span>{t('admin.modals.activeCastlesCount', { count: active.length })}</span>
                  </div>
                  {active.map(c => {
                    const isCastleRunning =
                      c.bot_status?.state === 'running' ||
                      c.bot_status?.conn_state === 'connected' ||
                      c.bot_status?.conn_state === 'waiting'
                    return (
                      <div key={c.id} className="flex justify-between items-center gap-2.5 bg-gray-50 dark:bg-white/[0.02] p-3 border border-gray-200 dark:border-white/8 rounded-xl">
                        <div className="min-w-0">
                          <div className="font-medium text-gray-900 dark:text-white text-sm truncate">{c.castle_info?.castle_name || c.castle_info?.lord_name || t('admin.modals.castleFallback')}</div>
                          <div className="font-mono text-[11px] text-gray-500 dark:text-gray-400 truncate">{c.email}</div>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <span className={`py-0.5 text-[10px] badge ${isCastleRunning ? 'badge-green font-bold' : 'badge-gray'}`}>
                            {isCastleRunning ? t('admin.table.runningBadge') : t('admin.modals.activeBadge')}
                          </span>
                          <button
                            onClick={() => { if (!confirm(t('admin.modals.confirmDeleteCastle', { email: c.email }))) return; deleteCastle.mutate({ castleId: c.id, wasActive: true }, { onSuccess: () => toast.success(t('admin.modals.deleteCastleSuccess')), onError: () => toast.error(t('common.error')) }) }}
                            className="flex justify-center items-center rounded-lg w-7 h-7 text-gray-400 hover:text-rose-500 cursor-pointer"
                          >
                            <Trash2 size={13} />
                          </button>
                        </div>
                      </div>
                    )
                  })}
                </div>
              )}
            </>
          )}
        </div>

        <div className="px-4 sm:px-5 py-3 border-gray-200 dark:border-white/8 border-t shrink-0">
          <button onClick={onClose} className="py-2.5 border border-gray-200 dark:border-white/10 rounded-xl w-full font-semibold text-gray-700 dark:text-gray-300 text-sm cursor-pointer">{t('common.close')}</button>
        </div>
      </div>
    </div>,
    document.body
  )
}

// ─── Secondary Actions Menu (Ban / Delete only — primary actions are direct buttons) ───
function UserSecondaryMenu({
  user,
  isBanned,
  onClose,
  onBan,
  onDelete,
}: {
  user: User
  isBanned: boolean
  onClose: () => void
  onBan: () => void
  onDelete: () => void
}) {
  const { t } = useTranslation()
  const itemCls =
    'flex items-center gap-2.5 px-3 py-2.5 rounded-xl w-full font-semibold text-sm text-start cursor-pointer active:scale-[0.99]'

  return createPortal(
    <div className="z-[100] fixed inset-0 flex justify-center items-end sm:items-center p-3 sm:p-4" onClick={onClose}>
      <div className="fixed inset-0 bg-black/60 dark:bg-black/75" />
      <div
        className="z-10 relative bg-white dark:bg-[#0c1410] shadow-2xl p-2 border border-gray-200 dark:border-white/10 rounded-2xl w-full max-w-xs text-gray-900 dark:text-gray-100"
        onClick={e => e.stopPropagation()}
      >
        <div className="px-3 py-2 border-gray-200 dark:border-white/8 border-b">
          <div className="font-bold text-sm truncate">{user.username || '—'}</div>
          <div className="font-mono text-slate-500 dark:text-slate-400 text-xs truncate">{user.email}</div>
        </div>
        <div className="space-y-0.5 pt-1.5">
          <button
            type="button"
            onClick={onBan}
            className={`${itemCls} ${isBanned ? 'text-emerald-700 dark:text-emerald-400' : 'text-amber-700 dark:text-yellow-400'}`}
          >
            {isBanned ? <CheckCircle size={15} /> : <Ban size={15} />}
            <span>{isBanned ? t('admin.unbanUser') : t('admin.banUser')}</span>
          </button>
          <button type="button" onClick={onDelete} className={`${itemCls} text-rose-600 dark:text-rose-400`}>
            <Trash2 size={15} />
            <span>{t('admin.deleteUser')}</span>
          </button>
        </div>
      </div>
    </div>,
    document.body
  )
}

// ─── Main Admin Users Page ──────────────────────────────────────────
export function AdminPage() {
  const { t } = useTranslation()
  const { firebaseUser, user, isAdmin, isSuperAdmin, loading: authLoading } = useAuth()
  const location = useLocation()
  const isLiveTab = location.pathname.startsWith('/admin/live-processes')

  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<AdminUserFilter>('all')
  const [expirySubFilter, setExpirySubFilter] = useState<ExpirySubFilter>('all_soon')
  const [sortBy, setSortBy] = useState<AdminSortBy>('expiry')

  const [editTarget, setEditTarget] = useState<{ uid: string; tab: EditUserModalTab } | null>(null)
  const [manageCastlesUid, setManageCastlesUid] = useState<string | null>(null)
  const [secondaryMenuUid, setSecondaryMenuUid] = useState<string | null>(null)
  const [confirmDeleteUser, setConfirmDeleteUser] = useState<User | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [approvingAll, setApprovingAll] = useState(false)

  const qc = useQueryClient()
  const { data: users = [], isLoading, isRefetching, refetch: refetchUsers } = useAllUsers()
  const banUser = useBanUser()
  const deleteUser = useDeleteUser()

  const adminEmail = (firebaseUser?.email || user?.email || '').trim().toLowerCase()

  const { enrichedUsers, counts, expirySubCounts } = useMemo(() => {
    const clientUsers = users.filter(
      u => !isSuperAdminUser(u) && u.role !== 'admin' && u.email?.toLowerCase().trim() !== adminEmail
    )
    const c = { all: 0, active: 0, expiring: 0, pending: 0, expired: 0, banned: 0 }
    const sub = { all_soon: 0, today: 0, tomorrow: 0, days3: 0, days7: 0 }
    const enriched = clientUsers.map(u => {
      const meta = getUserStatusMeta(u)
      c.all += 1
      if (meta.statusKey === 'banned' || meta.statusKey === 'suspended') c.banned += 1
      else if (meta.statusKey === 'pending') c.pending += 1
      else if (meta.statusKey === 'expired') c.expired += 1
      else {
        c.active += 1
        if (meta.expiryBucket) {
          c.expiring += 1
          sub.all_soon += 1
          sub[meta.expiryBucket] += 1
        }
      }
      return { user: u, meta }
    })
    return { enrichedUsers: enriched, counts: c, expirySubCounts: sub }
  }, [users, adminEmail])

  const searchClean = search.trim().toLowerCase()

  const filteredEntries = useMemo(() => {
    const matchesFilter = (meta: UserMeta) => {
      switch (statusFilter) {
        case 'all': return true
        case 'active': return meta.statusKey === 'active'
        case 'expiring':
          if (!meta.expiryBucket) return false
          return expirySubFilter === 'all_soon' ? true : meta.expiryBucket === expirySubFilter
        case 'pending': return meta.statusKey === 'pending'
        case 'expired': return meta.statusKey === 'expired'
        case 'banned': return meta.statusKey === 'banned' || meta.statusKey === 'suspended'
      }
    }

    const sortTier = (m: UserMeta) => {
      if (m.isPending) return 0
      if (m.statusKey === 'banned' || m.statusKey === 'suspended' || m.dayDiff === null) return 3
      return m.dayDiff >= 0 ? 1 : 2
    }

    return enrichedUsers
      .filter(({ user: u, meta }) => {
        if (!matchesFilter(meta)) return false
        if (!searchClean) return true
        return (
          (u.email || '').toLowerCase().includes(searchClean) ||
          (u.username || '').toLowerCase().includes(searchClean) ||
          (u.phone || '').toLowerCase().includes(searchClean) ||
          (u.uid || '').toLowerCase().includes(searchClean)
        )
      })
      .sort((a, b) => {
        if (sortBy === 'newest') {
          const ca = a.user.created_at ? new Date(a.user.created_at).getTime() : 0
          const cb = b.user.created_at ? new Date(b.user.created_at).getTime() : 0
          return cb - ca
        }
        if (sortBy === 'castles') {
          if (a.meta.runningCastles !== b.meta.runningCastles) return b.meta.runningCastles - a.meta.runningCastles
          if (a.meta.currentCastles !== b.meta.currentCastles) return b.meta.currentCastles - a.meta.currentCastles
          return b.meta.maxCastles - a.meta.maxCastles
        }
        // Default: expiry priority (pending -> expiring soonest -> expired latest -> rest)
        const ta = sortTier(a.meta)
        const tb = sortTier(b.meta)
        if (ta !== tb) return ta - tb
        const ea = a.meta.expDate?.getTime() ?? 0
        const eb = b.meta.expDate?.getTime() ?? 0
        if (ta === 1 && ea !== eb) return ea - eb
        if (ta === 2 && ea !== eb) return eb - ea
        if (a.meta.runningCastles !== b.meta.runningCastles) return b.meta.runningCastles - a.meta.runningCastles
        return b.meta.currentCastles - a.meta.currentCastles
      })
  }, [enrichedUsers, statusFilter, expirySubFilter, searchClean, sortBy])

  if (authLoading) {
    return (
      <div className="flex justify-center items-center bg-gray-50 dark:bg-[#060a08] min-h-screen text-emerald-500">
        <div className="flex flex-col items-center gap-3">
          <div className="border-2 border-emerald-500/30 border-t-emerald-500 rounded-full w-8 h-8 animate-spin" />
          <span className="font-mono text-xs">{t('admin.checkingAuth')}</span>
        </div>
      </div>
    )
  }

  if ((!firebaseUser && !user) || !isAdmin) {
    return <Navigate to="/login" replace />
  }

  const openEditUser = (u: User, tab: EditUserModalTab = 'subscription') => {
    setEditTarget({ uid: u.uid, tab })
  }

  const handleQuickApprove = async (u: User) => {
    if (!confirm(t('admin.quickApproveConfirm', { name: u.username || u.email }))) return
    try {
      await approveAdminUser(u.uid, 3, 10)
      qc.invalidateQueries({ queryKey: ['admin_users'] })
      qc.invalidateQueries({ queryKey: ['admin_stats'] })
      qc.invalidateQueries({ queryKey: ['admin_users_castles'] })
      qc.invalidateQueries({ queryKey: ['castles', u.uid] })
      qc.invalidateQueries({ queryKey: ['castles'] })
      toast.success(t('admin.quickApproveSuccess', { name: u.username || u.email }))
    } catch {
      toast.error(t('common.error'))
    }
  }

  const handleApproveAllPending = async () => {
    if (counts.pending === 0) return
    if (!confirm(t('admin.approveAllConfirm', { count: counts.pending }))) return
    setApprovingAll(true)
    try {
      const res = await approveAllPendingAdminUsers(3, 10)
      qc.invalidateQueries({ queryKey: ['admin_users'] })
      qc.invalidateQueries({ queryKey: ['admin_stats'] })
      qc.invalidateQueries({ queryKey: ['admin_users_castles'] })
      qc.invalidateQueries({ queryKey: ['castles'] })
      toast.success(t('admin.approveAllSuccess', { count: res.approved_count ?? counts.pending }))
    } catch (err: any) {
      toast.error(err?.message || t('common.error'))
    } finally {
      setApprovingAll(false)
    }
  }

  const handleBan = (u: User) => {
    if (isSuperAdminUser(u) || u.email?.toLowerCase().trim() === adminEmail) {
      toast.error(t('admin.cannotBanAdmin'))
      return
    }
    if (!confirm(u.is_banned ? t('admin.unbanConfirm') : t('admin.banConfirm'))) return
    banUser.mutate(
      { uid: u.uid, ban: !u.is_banned },
      { onSuccess: () => toast.success(t('common.success')), onError: () => toast.error(t('common.error')) }
    )
  }

  const handleDelete = (u: User) => {
    if (isSuperAdminUser(u) || u.email?.toLowerCase().trim() === adminEmail) {
      toast.error(t('admin.cannotDeleteAdmin'))
      return
    }
    setConfirmDeleteUser(u)
  }

  const doDelete = () => {
    if (!confirmDeleteUser) return
    setDeleting(true)
    deleteUser.mutate(confirmDeleteUser.uid, {
      onSuccess: () => {
        toast.success(t('admin.deleteUserSuccess'))
        setConfirmDeleteUser(null)
        setDeleting(false)
      },
      onError: () => {
        toast.error(t('admin.deleteUserError'))
        setDeleting(false)
      },
    })
  }

  const liveEditUser = editTarget ? users.find(u => u.uid === editTarget.uid) ?? null : null
  const liveCastlesUser = manageCastlesUid ? users.find(u => u.uid === manageCastlesUid) ?? null : null
  const liveMenuUser = secondaryMenuUid ? users.find(u => u.uid === secondaryMenuUid) ?? null : null

  const filterTabs: { id: AdminUserFilter; label: string; count: number }[] = [
    { id: 'all', label: t('admin.filters.all'), count: counts.all },
    { id: 'active', label: t('admin.filters.active'), count: counts.active },
    { id: 'expiring', label: t('admin.filters.expiringSoon'), count: counts.expiring },
    { id: 'pending', label: t('admin.filters.pending'), count: counts.pending },
    { id: 'expired', label: t('admin.filters.expired'), count: counts.expired },
    { id: 'banned', label: t('admin.filters.banned'), count: counts.banned },
  ]

  return (
    <AdminLayout title={isLiveTab ? t('admin.live.title') : t('admin.title')}>
      {/* ── Users Management View ── */}
      <div style={{ display: isLiveTab ? 'none' : 'block' }}>
        <div className="space-y-4">
          {/* Header */}
          <div className="flex justify-between items-center gap-3">
            <div>
              <div className="flex items-center gap-2.5">
                <h1 className="flex items-center gap-2 font-black text-gray-900 dark:text-white text-xl sm:text-2xl">
                  <Shield size={22} className="text-emerald-600 dark:text-emerald-400" />
                  <span>{t('admin.title')}</span>
                </h1>
                <span className="bg-emerald-500/10 px-2 py-0.5 border border-emerald-500/20 rounded-md font-mono font-semibold text-[11px] text-emerald-600 dark:text-emerald-400">
                  {t('admin.usersCountBadge', { count: counts.all })}
                </span>
              </div>
              <p className="mt-0.5 text-slate-500 dark:text-slate-400 text-xs">
                {t('admin.subtitle')}
              </p>
            </div>

            <button
              type="button"
              onClick={() => void refetchUsers()}
              disabled={isRefetching}
              title={t('admin.refreshData')}
              className="flex items-center gap-1.5 bg-white dark:bg-white/5 disabled:opacity-60 shadow-xs px-3 py-2 border border-slate-200/80 dark:border-white/10 rounded-xl font-semibold text-slate-700 dark:text-slate-200 text-xs active:scale-95 cursor-pointer shrink-0"
            >
              <RefreshCw size={14} className={isRefetching ? 'animate-spin text-emerald-500' : 'text-slate-500 dark:text-slate-400'} />
              <span className="hidden sm:inline">{t('admin.refreshData')}</span>
            </button>
          </div>

          {/* Unified Filter & Summary Bar */}
          <div className="space-y-2 bg-white dark:bg-[#0c1410] shadow-xs p-2.5 sm:p-3.5 border border-slate-200/80 dark:border-white/8 rounded-2xl">
            <div className="flex sm:flex-wrap items-center gap-1.5 -mx-2.5 sm:mx-0 px-2.5 sm:px-0 overflow-x-auto sm:overflow-visible [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              {filterTabs.map(f => {
                const isSelected = statusFilter === f.id
                const numCls = isSelected
                  ? 'bg-white/20 text-white'
                  : f.id === 'expiring' && f.count > 0
                    ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                    : f.id === 'pending' && f.count > 0
                      ? 'bg-amber-500/20 text-amber-800 dark:text-amber-300'
                      : f.id === 'banned' && f.count > 0
                        ? 'bg-rose-500/15 text-rose-700 dark:text-rose-300'
                        : 'bg-slate-100 dark:bg-white/10 text-slate-600 dark:text-slate-300'

                return (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => {
                      setStatusFilter(f.id)
                      if (f.id !== 'expiring') setExpirySubFilter('all_soon')
                    }}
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

            {/* Contextual Expiry Sub-Filter (only when Expiring Soon is selected) */}
            {statusFilter === 'expiring' && (
              <div className="flex sm:flex-wrap items-center gap-1.5 -mx-2.5 sm:mx-0 px-2.5 sm:px-0 pt-2 border-slate-200/70 dark:border-white/8 border-t overflow-x-auto sm:overflow-visible [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
                {(
                  [
                    { id: 'all_soon', label: t('admin.filters.allExpiring'), count: expirySubCounts.all_soon },
                    { id: 'today', label: t('admin.expiry.today'), count: expirySubCounts.today },
                    { id: 'tomorrow', label: t('admin.expiry.tomorrow'), count: expirySubCounts.tomorrow },
                    { id: 'days3', label: t('admin.expiry.d2to3'), count: expirySubCounts.days3 },
                    { id: 'days7', label: t('admin.expiry.d4to7'), count: expirySubCounts.days7 },
                  ] as { id: ExpirySubFilter; label: string; count: number }[]
                ).map(sf => (
                  <button
                    key={sf.id}
                    type="button"
                    onClick={() => setExpirySubFilter(sf.id)}
                    className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-bold border whitespace-nowrap shrink-0 cursor-pointer ${
                      expirySubFilter === sf.id
                        ? 'bg-amber-500 text-white border-amber-500'
                        : 'bg-amber-500/[0.06] text-amber-800 dark:text-amber-300 border-amber-500/25'
                    }`}
                  >
                    <span>{sf.label}</span>
                    <span className="font-mono opacity-85">({sf.count})</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Users Card Container */}
          <div className="admin-table-container bg-white dark:bg-[#0c1410] shadow-xs border border-slate-200/80 dark:border-white/8 rounded-2xl overflow-hidden admin-card">
            {/* Toolbar: Count + Search + Sort + Approve All */}
            <div className="flex sm:flex-row flex-col justify-between sm:items-center gap-2 bg-slate-50/50 dark:bg-white/[0.01] px-3 sm:px-5 py-2.5 sm:py-3.5 border-slate-200/80 dark:border-white/8 border-b">
              <div className="hidden sm:flex items-center gap-2">
                <Users size={17} className="text-emerald-600 dark:text-emerald-400" />
                <h2 className="font-bold text-slate-900 dark:text-white text-sm sm:text-base">
                  {t('admin.users')}
                </h2>
                <span className="bg-slate-200/70 dark:bg-white/10 px-2 py-0.5 rounded-full font-mono font-bold text-slate-700 dark:text-slate-300 text-xs">
                  {filteredEntries.length}
                </span>
              </div>

              <div className="flex sm:flex-row flex-col sm:items-center gap-2 w-full sm:w-auto">
                {/* Search + Sort side-by-side on mobile */}
                <div className="flex items-center gap-1.5 sm:gap-2 w-full sm:w-auto">
                  <div className="relative flex-1 sm:flex-none sm:w-64 min-w-0">
                    <Search size={14} className="top-1/2 z-10 absolute text-slate-400 -translate-y-1/2 pointer-events-none start-2.5 sm:start-3" />
                    <input
                      id="admin-search"
                      name="admin_users_filter"
                      type="text"
                      dir="auto"
                      autoComplete="off"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      value={search}
                      onChange={e => setSearch(e.target.value)}
                      placeholder={t('admin.searchUsers')}
                      className="shadow-xs py-1.5 sm:py-2 rounded-xl outline-none w-full h-9 sm:min-h-[38px] text-xs sm:text-sm admin-search-input"
                      style={{ paddingInlineStart: '2rem', paddingInlineEnd: '2rem' }}
                    />
                    {search && (
                      <button
                        type="button"
                        onClick={() => setSearch('')}
                        className="top-1/2 z-10 absolute flex justify-center items-center w-7 h-7 text-slate-400 -translate-y-1/2 cursor-pointer end-1"
                        aria-label={t('accounts.clearSearch')}
                      >
                        <X size={13} />
                      </button>
                    )}
                  </div>

                  {/* Sort Select */}
                  <div className="relative flex items-center shrink-0">
                    <ArrowUpDown size={12} className="absolute text-slate-400 pointer-events-none start-2.5" />
                    <select
                      value={sortBy}
                      onChange={e => setSortBy(e.target.value as AdminSortBy)}
                      aria-label={t('admin.sort.label')}
                      className="bg-white dark:bg-white/5 ps-7 pe-2.5 border border-slate-200/80 dark:border-white/10 rounded-xl h-9 sm:h-[38px] font-semibold text-slate-700 dark:text-slate-200 text-xs cursor-pointer focus:outline-none focus:border-emerald-500"
                    >
                      <option value="expiry" className="bg-white dark:bg-[#0c1410]">{t('admin.sort.expiry')}</option>
                      <option value="newest" className="bg-white dark:bg-[#0c1410]">{t('admin.sort.newest')}</option>
                      <option value="castles" className="bg-white dark:bg-[#0c1410]">{t('admin.sort.castles')}</option>
                    </select>
                  </div>
                </div>

                {/* Approve All Pending */}
                {counts.pending > 0 && (
                  <button
                    type="button"
                    id="admin-approve-all-pending"
                    onClick={handleApproveAllPending}
                    disabled={approvingAll}
                    className="flex justify-center items-center gap-1.5 bg-emerald-600 disabled:opacity-50 shadow-xs px-3 py-2 rounded-xl font-bold text-white text-xs cursor-pointer shrink-0"
                  >
                    <CheckCheck size={15} className={approvingAll ? 'animate-spin' : ''} />
                    <span>{approvingAll ? t('admin.approvingAll') : t('admin.approveAllBtn', { count: counts.pending })}</span>
                  </button>
                )}
              </div>
            </div>

            {isLoading ? (
              <div className="py-16 text-slate-400 text-center">{t('common.loading')}</div>
            ) : (
              <>
                {/* ── Desktop 6-Column Table (md: and up) ── */}
                <div className="hidden md:block overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="admin-table-head bg-slate-50/75 dark:bg-white/[0.01] border-slate-200/80 dark:border-white/8 border-b font-semibold text-slate-500 dark:text-slate-400 text-xs">
                        <th className="px-5 py-3 text-start">{t('admin.table.user')}</th>
                        <th className="px-3 py-3 text-center">{t('admin.table.castles')}</th>
                        <th className="px-3 py-3 text-center">{t('admin.table.tasks')}</th>
                        <th className="px-3 py-3 text-start">{t('admin.table.subscriptionEnd')}</th>
                        <th className="px-3 py-3 text-start">{t('admin.table.status')}</th>
                        <th className="px-5 py-3 text-end">{t('admin.table.actions')}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 dark:divide-white/5">
                      {filteredEntries.map(({ user: u, meta }) => (
                        <tr
                          key={u.uid}
                          onClick={() => openEditUser(u, 'subscription')}
                          className="admin-table-row hover:bg-slate-50/80 dark:hover:bg-white/[0.02] cursor-pointer"
                        >
                          {/* 1. User */}
                          <td className="px-5 py-3">
                            <div className="flex items-center gap-3">
                              <div className="flex flex-shrink-0 justify-center items-center bg-emerald-100/80 dark:bg-emerald-900/60 border border-emerald-200 dark:border-emerald-700/30 rounded-xl w-9 h-9 font-black text-emerald-800 dark:text-emerald-400 text-xs">
                                {(u.username || u.email)?.[0]?.toUpperCase()}
                              </div>
                              <div className="min-w-0">
                                <div className="font-bold text-slate-900 dark:text-white truncate">
                                  {u.username || '—'}
                                </div>
                                <div className="font-mono text-slate-500 dark:text-slate-400 text-xs truncate">
                                  {u.email}
                                </div>
                              </div>
                            </div>
                          </td>

                          {/* 2. Castles */}
                          <td className="px-3 py-3 text-center">
                            <div className="flex flex-col items-center gap-1">
                              <div className="font-mono text-sm">
                                <span className={`font-black ${
                                  meta.isBanned
                                    ? 'text-red-500'
                                    : meta.statusKey === 'active'
                                      ? 'text-emerald-600 dark:text-emerald-400'
                                      : 'text-amber-600 dark:text-amber-400'
                                }`}>
                                  {meta.currentCastles}
                                </span>
                                <span className="font-normal text-slate-400"> / {meta.maxCastles}</span>
                              </div>
                              {meta.runningCastles > 0 && (
                                <span className="flex items-center gap-1 bg-emerald-500/10 px-1.5 py-0.5 border border-emerald-500/25 rounded font-bold text-[10px] text-emerald-600 dark:text-emerald-400">
                                  <span className="bg-emerald-500 rounded-full w-1.5 h-1.5" />
                                  <span>{t('admin.table.runningCount', { count: meta.runningCastles })}</span>
                                </span>
                              )}
                              {!meta.isBanned && meta.pendingCastles > 0 && (
                                <button
                                  type="button"
                                  onClick={e => { e.stopPropagation(); setManageCastlesUid(u.uid) }}
                                  className="flex items-center gap-1 text-[10px] cursor-pointer badge badge-yellow"
                                >
                                  <Clock size={10} />
                                  <span>{t('admin.table.waitingCount', { count: meta.pendingCastles })}</span>
                                </button>
                              )}
                            </div>
                          </td>

                          {/* 3. Allowed Tasks Pill (1-click opens Tasks tab) */}
                          <td className="px-3 py-3 text-center">
                            <button
                              type="button"
                              onClick={e => { e.stopPropagation(); openEditUser(u, 'tasks') }}
                              title={t('admin.table.editTasksTooltip')}
                              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg font-mono font-bold text-xs border cursor-pointer ${
                                meta.isAllTasks
                                  ? 'bg-emerald-500/10 hover:bg-emerald-500/20 border-emerald-500/25 text-emerald-700 dark:text-emerald-300'
                                  : 'bg-amber-500/10 hover:bg-amber-500/20 border-amber-500/30 text-amber-700 dark:text-amber-300'
                              }`}
                            >
                              <SlidersHorizontal size={11} />
                              <span>{meta.allowedTasksCount}/{meta.effectiveTasksDenominator}</span>
                              {meta.hasExclusiveTask && (
                                <span className="text-[10px]" title={t('admin.modals.exclusiveTaskBadge')}>🏰</span>
                              )}
                            </button>
                          </td>

                          {/* 4. Subscription End */}
                          <td className="px-3 py-3 text-xs">
                            {meta.expDate ? (
                              <div>
                                <div className={`font-semibold font-mono ${
                                  meta.isLifetime
                                    ? 'text-emerald-700 dark:text-emerald-400'
                                    : meta.isExpired
                                      ? 'text-rose-600 dark:text-red-400'
                                      : 'text-slate-900 dark:text-gray-200'
                                }`} dir="ltr">
                                  {meta.isLifetime ? t('admin.table.lifetime') : formatDate(meta.expDate)}
                                </div>
                                <div className="mt-0.5 text-[11px]">
                                  <ExpiryLabel meta={meta} t={t} />
                                </div>
                              </div>
                            ) : <span className="text-slate-400">—</span>}
                          </td>

                          {/* 5. Status */}
                          <td className="px-3 py-3">
                            <UserStatusBadge meta={meta} t={t} />
                          </td>

                          {/* 6. Direct Clear Actions */}
                          <td className="px-5 py-3">
                            <div className="flex justify-end items-center gap-1.5" onClick={e => e.stopPropagation()}>
                              {meta.isPending && (
                                <button
                                  type="button"
                                  onClick={() => handleQuickApprove(u)}
                                  className="flex items-center gap-1 bg-emerald-600 hover:bg-emerald-700 shadow-xs px-2.5 py-1.5 rounded-lg font-bold text-white text-xs cursor-pointer"
                                >
                                  <UserCheck size={13} />
                                  <span>{t('admin.quickApproveBtn')}</span>
                                </button>
                              )}

                              <button
                                type="button"
                                onClick={() => openEditUser(u, 'subscription')}
                                className="flex items-center gap-1 bg-slate-100 hover:bg-slate-200/80 dark:bg-white/[0.06] dark:hover:bg-white/10 px-2.5 py-1.5 border border-slate-200/80 dark:border-white/10 rounded-lg font-semibold text-slate-700 dark:text-slate-200 text-xs cursor-pointer"
                              >
                                <Edit size={13} />
                                <span>{t('admin.actions.edit')}</span>
                              </button>

                              <button
                                type="button"
                                onClick={() => setManageCastlesUid(u.uid)}
                                className="relative flex items-center gap-1 bg-slate-100 hover:bg-slate-200/80 dark:bg-white/[0.06] dark:hover:bg-white/10 px-2.5 py-1.5 border border-slate-200/80 dark:border-white/10 rounded-lg font-semibold text-slate-700 dark:text-slate-200 text-xs cursor-pointer"
                              >
                                <Layers size={13} />
                                <span>{t('admin.castles')}</span>
                                {!meta.isBanned && meta.pendingCastles > 0 && (
                                  <span className="bg-amber-500 px-1 rounded-full font-black text-[9px] text-white">
                                    {meta.pendingCastles}
                                  </span>
                                )}
                              </button>

                              <button
                                type="button"
                                onClick={() => setSecondaryMenuUid(u.uid)}
                                className="p-1.5 hover:bg-slate-100 dark:hover:bg-white/10 rounded-lg text-slate-500 dark:text-gray-400 cursor-pointer"
                                title={t('admin.expiry.more')}
                                aria-label={t('admin.expiry.more')}
                              >
                                <MoreHorizontal size={16} />
                              </button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* ── Mobile Clean User Cards (md:hidden) ── */}
                <div className="md:hidden block space-y-2.5 bg-slate-50/50 dark:bg-black/10 p-3">
                  {filteredEntries.map(({ user: u, meta }) => (
                    <div
                      key={u.uid}
                      onClick={() => openEditUser(u, 'subscription')}
                      className="space-y-3 bg-white dark:bg-white/[0.025] shadow-xs p-3.5 border border-slate-200/90 dark:border-white/8 rounded-2xl cursor-pointer admin-user-card"
                    >
                      {/* Top: User + Status */}
                      <div className="flex justify-between items-start gap-2">
                        <div className="flex items-center gap-2.5 min-w-0">
                          <div className="flex justify-center items-center bg-emerald-100/90 dark:bg-emerald-950/70 border border-emerald-200 dark:border-emerald-500/30 rounded-xl w-9 h-9 font-black text-emerald-800 dark:text-emerald-400 text-xs shrink-0">
                            {(u.username || u.email)?.[0]?.toUpperCase()}
                          </div>
                          <div className="min-w-0">
                            <div className="font-bold text-slate-900 dark:text-white text-sm truncate">{u.username || '—'}</div>
                            <div className="font-mono text-slate-500 dark:text-slate-400 text-xs truncate select-all">{u.email}</div>
                          </div>
                        </div>
                        <UserStatusBadge meta={meta} compact t={t} />
                      </div>

                      {/* 3-Metric Strip: Castles | Tasks | Subscription */}
                      <div className="gap-2 grid grid-cols-3 bg-slate-50 dark:bg-black/30 p-2.5 border border-slate-100 dark:border-white/5 rounded-xl text-xs">
                        <div className="min-w-0">
                          <div className="text-[10px] text-slate-500 dark:text-slate-400">{t('admin.table.castles')}</div>
                          <div className="font-mono font-bold text-xs">
                            <span className={meta.statusKey === 'active' ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}>
                              {meta.currentCastles}
                            </span>
                            <span className="text-slate-400">/{meta.maxCastles}</span>
                          </div>
                        </div>

                        <button
                          type="button"
                          onClick={e => { e.stopPropagation(); openEditUser(u, 'tasks') }}
                          className="min-w-0 text-start cursor-pointer"
                        >
                          <div className="text-[10px] text-slate-500 dark:text-slate-400">{t('admin.table.tasks')}</div>
                          <div className={`font-mono font-bold text-xs ${
                            meta.isAllTasks ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'
                          }`}>
                            {meta.allowedTasksCount}/{meta.effectiveTasksDenominator}{meta.hasExclusiveTask ? ' 🏰' : ''}
                          </div>
                        </button>

                        <div className="min-w-0">
                          <div className="text-[10px] text-slate-500 dark:text-slate-400">{t('admin.mobile.subscription')}</div>
                          <div className="font-mono font-bold text-[11px] truncate" dir="ltr">
                            {meta.expDate ? (
                              <span className={meta.isExpired ? 'text-rose-600 dark:text-rose-400' : 'text-emerald-700 dark:text-emerald-300'}>
                                {meta.isLifetime ? t('admin.table.lifetimeShort') : formatDate(meta.expDate)}
                              </span>
                            ) : <span className="text-slate-400">—</span>}
                          </div>
                        </div>
                      </div>

                      {meta.isPending && (
                        <button
                          type="button"
                          onClick={e => { e.stopPropagation(); handleQuickApprove(u) }}
                          className="flex justify-center items-center gap-1.5 bg-emerald-600 px-3 py-2 rounded-xl w-full font-bold text-white text-xs cursor-pointer"
                        >
                          <UserCheck size={14} />
                          <span>{t('admin.quickApproveBtn')}</span>
                        </button>
                      )}

                      {/* Direct Action Row */}
                      <div className="flex items-center gap-1.5" onClick={e => e.stopPropagation()}>
                        <button
                          type="button"
                          onClick={() => openEditUser(u, 'subscription')}
                          className="flex flex-1 justify-center items-center gap-1 bg-slate-100 dark:bg-white/5 py-2 border border-slate-200/80 dark:border-white/10 rounded-xl font-bold text-slate-800 dark:text-slate-200 text-xs cursor-pointer"
                        >
                          <Edit size={13} />
                          <span>{t('admin.actions.edit')}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => openEditUser(u, 'tasks')}
                          className="flex flex-1 justify-center items-center gap-1 bg-emerald-50 dark:bg-emerald-500/10 py-2 border border-emerald-200 dark:border-emerald-500/25 rounded-xl font-bold text-emerald-700 dark:text-emerald-300 text-xs cursor-pointer"
                        >
                          <SlidersHorizontal size={13} />
                          <span>{t('admin.table.tasks')}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => setManageCastlesUid(u.uid)}
                          className="flex flex-1 justify-center items-center gap-1 bg-slate-100 dark:bg-white/5 py-2 border border-slate-200/80 dark:border-white/10 rounded-xl font-bold text-slate-800 dark:text-slate-200 text-xs cursor-pointer"
                        >
                          <Layers size={13} />
                          <span>{t('admin.castles')}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => setSecondaryMenuUid(u.uid)}
                          className="flex justify-center items-center bg-slate-100 dark:bg-white/5 px-2.5 py-2 border border-slate-200/80 dark:border-white/10 rounded-xl text-slate-600 dark:text-slate-300 cursor-pointer"
                          aria-label={t('admin.expiry.more')}
                        >
                          <MoreHorizontal size={15} />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>

                {filteredEntries.length === 0 && (
                  <div className="flex flex-col items-center gap-2.5 py-16 text-slate-400 text-center">
                    <span>{t('admin.table.noSearchResults')}</span>
                    {(searchClean || statusFilter !== 'all') && (
                      <button
                        type="button"
                        onClick={() => {
                          setSearch('')
                          setStatusFilter('all')
                          setExpirySubFilter('all_soon')
                        }}
                        className="bg-emerald-500/10 px-3 py-1.5 border border-emerald-500/25 rounded-lg font-semibold text-emerald-600 dark:text-emerald-400 text-xs cursor-pointer"
                      >
                        {searchClean ? t('accounts.clearSearch') : t('admin.filters.all')}
                      </button>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>

      {/* ── Live Processes Tab View ── */}
      {isSuperAdmin && isLiveTab && <AdminLiveProcessesView isActive={true} />}

      {/* ── Modals ── */}
      {liveEditUser && editTarget && (
        <EditUserModal
          key={`${liveEditUser.uid}-${editTarget.tab}`}
          user={liveEditUser}
          initialTab={editTarget.tab}
          onClose={() => setEditTarget(null)}
        />
      )}

      {liveCastlesUser && (
        <UserCastlesModal
          user={liveCastlesUser}
          onClose={() => setManageCastlesUid(null)}
        />
      )}

      {liveMenuUser && (
        <UserSecondaryMenu
          user={liveMenuUser}
          isBanned={Boolean(liveMenuUser.is_banned)}
          onClose={() => setSecondaryMenuUid(null)}
          onBan={() => { const u = liveMenuUser; setSecondaryMenuUid(null); handleBan(u) }}
          onDelete={() => { const u = liveMenuUser; setSecondaryMenuUid(null); handleDelete(u) }}
        />
      )}

      {confirmDeleteUser && (
        <ConfirmDialog
          title={t('admin.modals.confirmDeleteTitle')}
          message={t('admin.modals.confirmDeleteMsg')}
          email={confirmDeleteUser.email}
          loading={deleting}
          onConfirm={doDelete}
          onCancel={() => setConfirmDeleteUser(null)}
        />
      )}
    </AdminLayout>
  )
}
