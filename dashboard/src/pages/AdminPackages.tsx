import React, { useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Package, Plus, Edit, Trash2, Check, X, Sparkles, Users, ShieldCheck } from 'lucide-react'
import toast from 'react-hot-toast'
import { AdminLayout } from '../components/layout/AdminLayout'
import {
  fetchPackages,
  fetchPackagesCatalog,
  createAdminPackage,
  updateAdminPackage,
  deleteAdminPackage,
  getLocalizedPkgName,
} from '../lib/botApi'
import type { PackageDefinition, PackageTabDef, PackageTaskCatalogItem } from '../types'

const COLOR_PRESETS = ['#10b981', '#3b82f6', '#f59e0b', '#8b5cf6', '#ec4899', '#ef4444']

function PackageEditorModal({
  pkg,
  tabs,
  tasks,
  onClose,
  onSaved,
}: {
  pkg: PackageDefinition | null
  tabs: PackageTabDef[]
  tasks: PackageTaskCatalogItem[]
  onClose: () => void
  onSaved: () => void
}) {
  const { t, i18n } = useTranslation()
  const lang = (i18n.language || 'ar').slice(0, 2)
  const isEdit = Boolean(pkg)

  const [nameAr, setNameAr] = useState(pkg?.name_ar || '')
  const [nameEn, setNameEn] = useState(pkg?.name_en || '')
  const [nameTr, setNameTr] = useState(pkg?.name_tr || '')
  const [descAr, setDescAr] = useState(pkg?.desc_ar || '')
  const [color, setColor] = useState(pkg?.color || '#10b981')
  const [isTrialDefault, setIsTrialDefault] = useState(Boolean(pkg?.is_trial_default))
  const [isActive, setIsActive] = useState(pkg ? pkg.is_active : true)
  const [selected, setSelected] = useState<Set<string>>(() => new Set(pkg?.allowed_tasks || []))
  const [activeTab, setActiveTab] = useState<string>(tabs[0]?.id || 'gather')
  const [saving, setSaving] = useState(false)

  const tasksByTab = useMemo(() => {
    const map: Record<string, PackageTaskCatalogItem[]> = {}
    for (const item of tasks) {
      if (!map[item.tab]) map[item.tab] = []
      map[item.tab].push(item)
    }
    return map
  }, [tasks])

  const getTabLabel = (tab: PackageTabDef) =>
    lang === 'en' ? tab.label_en : lang === 'tr' ? tab.label_tr : tab.label_ar

  const getTaskLabel = (item: PackageTaskCatalogItem) =>
    lang === 'en' ? item.label_en : lang === 'tr' ? item.label_tr : item.label_ar

  const toggleTask = (key: string) => {
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const selectTabAll = (tabId: string, on: boolean) => {
    const list = tasksByTab[tabId] || []
    setSelected(prev => {
      const next = new Set(prev)
      for (const item of list) {
        if (on) next.add(item.key)
        else next.delete(item.key)
      }
      return next
    })
  }

  const selectAllTasks = (on: boolean) => {
    setSelected(on ? new Set(tasks.map(x => x.key)) : new Set())
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!nameAr.trim()) {
      toast.error(t('admin.packages.nameArRequired'))
      return
    }
    setSaving(true)
    try {
      const payload = {
        name_ar: nameAr.trim(),
        name_en: nameEn.trim() || nameAr.trim(),
        name_tr: nameTr.trim() || nameAr.trim(),
        desc_ar: descAr.trim(),
        color,
        allowed_tasks: Array.from(selected),
        is_trial_default: isTrialDefault,
        is_active: isActive,
      }
      if (isEdit && pkg) {
        await updateAdminPackage(pkg.id, payload)
      } else {
        await createAdminPackage(payload)
      }
      toast.success(t('admin.packages.saveSuccess'))
      onSaved()
      onClose()
    } catch (err: any) {
      toast.error(err?.message || t('common.error'))
    } finally {
      setSaving(false)
    }
  }

  const currentTabTasks = tasksByTab[activeTab] || []
  const currentTabAllSelected = currentTabTasks.length > 0 && currentTabTasks.every(x => selected.has(x.key))

  return createPortal(
    <div className="fixed inset-0 z-[100] flex items-center justify-center p-3 sm:p-4 overflow-y-auto" onClick={onClose}>
      <div className="fixed inset-0 bg-black/70" />
      <form
        onSubmit={handleSubmit}
        onClick={e => e.stopPropagation()}
        className="relative z-10 w-full max-w-2xl bg-white dark:bg-[#0c1410] border border-slate-200 dark:border-white/10 rounded-2xl shadow-2xl overflow-hidden text-slate-900 dark:text-gray-100 my-auto"
      >
        <div className="h-1.5 w-full" style={{ backgroundColor: color }} />
        <div className="p-4 sm:p-5 space-y-4 max-h-[88vh] overflow-y-auto">
          {/* Header */}
          <div className="flex items-center justify-between gap-2 pb-3 border-b border-slate-200 dark:border-white/10">
            <div className="flex items-center gap-2.5">
              <div
                className="w-9 h-9 rounded-xl flex items-center justify-center text-white font-bold shrink-0"
                style={{ backgroundColor: color }}
              >
                <Package size={18} />
              </div>
              <div>
                <h3 className="font-bold text-base">
                  {isEdit ? t('admin.packages.editTitle') : t('admin.packages.createTitle')}
                </h3>
                <p className="text-xs text-slate-500 dark:text-gray-400">
                  {t('admin.packages.selectedCount', { count: selected.size, total: tasks.length })}
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="w-8 h-8 rounded-full bg-slate-100 dark:bg-white/5 flex items-center justify-center text-slate-500 cursor-pointer"
            >
              <X size={16} />
            </button>
          </div>

          {/* Names (AR / EN / TR) */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <div>
              <label className="block text-[11px] font-bold text-slate-600 dark:text-gray-400 mb-1">
                {t('admin.packages.nameAr')} *
              </label>
              <input
                type="text"
                value={nameAr}
                onChange={e => setNameAr(e.target.value)}
                required
                className="w-full px-3 py-2 rounded-xl text-sm bg-slate-50 dark:bg-white/5 border border-slate-200 dark:border-white/10 focus:outline-none focus:border-emerald-500"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold text-slate-600 dark:text-gray-400 mb-1">
                {t('admin.packages.nameEn')}
              </label>
              <input
                type="text"
                value={nameEn}
                onChange={e => setNameEn(e.target.value)}
                className="w-full px-3 py-2 rounded-xl text-sm bg-slate-50 dark:bg-white/5 border border-slate-200 dark:border-white/10 focus:outline-none focus:border-emerald-500"
              />
            </div>
            <div>
              <label className="block text-[11px] font-bold text-slate-600 dark:text-gray-400 mb-1">
                {t('admin.packages.nameTr')}
              </label>
              <input
                type="text"
                value={nameTr}
                onChange={e => setNameTr(e.target.value)}
                className="w-full px-3 py-2 rounded-xl text-sm bg-slate-50 dark:bg-white/5 border border-slate-200 dark:border-white/10 focus:outline-none focus:border-emerald-500"
              />
            </div>
          </div>

          {/* Description + Color + Flags */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
            <div>
              <label className="block text-[11px] font-bold text-slate-600 dark:text-gray-400 mb-1">
                {t('admin.packages.description')}
              </label>
              <input
                type="text"
                value={descAr}
                onChange={e => setDescAr(e.target.value)}
                className="w-full px-3 py-2 rounded-xl text-sm bg-slate-50 dark:bg-white/5 border border-slate-200 dark:border-white/10 focus:outline-none focus:border-emerald-500"
              />
            </div>
            <div className="flex flex-wrap items-center gap-3 pt-1">
              <div className="flex items-center gap-1.5">
                {COLOR_PRESETS.map(c => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setColor(c)}
                    className={`w-6 h-6 rounded-full cursor-pointer flex items-center justify-center ${
                      color === c ? 'ring-2 ring-offset-2 ring-slate-400 dark:ring-white dark:ring-offset-[#0c1410]' : ''
                    }`}
                    style={{ backgroundColor: c }}
                  >
                    {color === c && <Check size={12} className="text-white" />}
                  </button>
                ))}
              </div>
              <label className="flex items-center gap-1.5 text-xs font-semibold cursor-pointer">
                <input
                  type="checkbox"
                  checked={isTrialDefault}
                  onChange={e => setIsTrialDefault(e.target.checked)}
                  className="rounded accent-amber-500"
                />
                <span>{t('admin.packages.trialDefault')}</span>
              </label>
              <label className="flex items-center gap-1.5 text-xs font-semibold cursor-pointer">
                <input
                  type="checkbox"
                  checked={isActive}
                  onChange={e => setIsActive(e.target.checked)}
                  className="rounded accent-emerald-500"
                />
                <span>{t('admin.packages.active')}</span>
              </label>
            </div>
          </div>

          {/* Task Permissions by 7 Tabs */}
          <div className="border border-slate-200 dark:border-white/10 rounded-xl p-3 space-y-3 bg-slate-50/70 dark:bg-white/[0.02]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-bold text-slate-700 dark:text-gray-200">
                {t('admin.packages.allowedTasksTitle')}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => selectAllTasks(true)}
                  className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 cursor-pointer"
                >
                  {t('admin.packages.selectAll')}
                </button>
                <button
                  type="button"
                  onClick={() => selectAllTasks(false)}
                  className="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-slate-200/80 dark:bg-white/10 text-slate-600 dark:text-gray-300 cursor-pointer"
                >
                  {t('admin.packages.clearAll')}
                </button>
              </div>
            </div>

            {/* Tab Strip */}
            <div className="flex items-center gap-1.5 overflow-x-auto pb-1">
              {tabs.map(tab => {
                const list = tasksByTab[tab.id] || []
                const cnt = list.filter(x => selected.has(x.key)).length
                const isAct = activeTab === tab.id
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveTab(tab.id)}
                    className={`shrink-0 px-2.5 py-1.5 rounded-lg text-xs font-semibold cursor-pointer border ${
                      isAct
                        ? 'bg-emerald-600 text-white border-emerald-600'
                        : 'bg-white dark:bg-white/5 text-slate-600 dark:text-gray-300 border-slate-200 dark:border-white/10'
                    }`}
                  >
                    {getTabLabel(tab)} ({cnt}/{list.length})
                  </button>
                )
              })}
            </div>

            {/* Active Tab Tasks */}
            <div className="flex items-center justify-between">
              <span className="text-[11px] text-slate-500 dark:text-gray-400">
                {t('admin.packages.autoTasksNote')}
              </span>
              <button
                type="button"
                onClick={() => selectTabAll(activeTab, !currentTabAllSelected)}
                className="text-[11px] font-bold text-emerald-600 dark:text-emerald-400 cursor-pointer"
              >
                {currentTabAllSelected ? t('admin.packages.clearTab') : t('admin.packages.selectTab')}
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {currentTabTasks.map(item => {
                const on = selected.has(item.key)
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => toggleTask(item.key)}
                    className={`flex items-center justify-between gap-2 px-3 py-2 rounded-xl border text-start cursor-pointer ${
                      on
                        ? 'bg-emerald-50 dark:bg-emerald-500/15 border-emerald-400/70 dark:border-emerald-500/40 text-emerald-900 dark:text-emerald-200'
                        : 'bg-white dark:bg-white/[0.03] border-slate-200 dark:border-white/10 text-slate-700 dark:text-gray-300'
                    }`}
                  >
                    <span className="text-xs font-semibold truncate">{getTaskLabel(item)}</span>
                    <span
                      className={`w-5 h-5 rounded-md flex items-center justify-center shrink-0 ${
                        on ? 'bg-emerald-600 text-white' : 'bg-slate-200 dark:bg-white/10 text-transparent'
                      }`}
                    >
                      <Check size={12} />
                    </span>
                  </button>
                )
              })}
            </div>
          </div>

          {/* Footer */}
          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-200 dark:border-white/10">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 rounded-xl text-xs font-bold bg-slate-100 dark:bg-white/5 text-slate-600 dark:text-gray-300 cursor-pointer"
            >
              {t('common.cancel')}
            </button>
            <button
              type="submit"
              disabled={saving}
              className="px-5 py-2 rounded-xl text-xs font-bold bg-emerald-600 text-white cursor-pointer disabled:opacity-50"
            >
              {saving ? t('common.saving') : t('common.save')}
            </button>
          </div>
        </div>
      </form>
    </div>,
    document.body
  )
}

export function AdminPackagesPage() {
  const { t, i18n } = useTranslation()
  const qc = useQueryClient()
  const [editing, setEditing] = useState<PackageDefinition | null | undefined>(undefined)

  const { data: packages = [], isLoading } = useQuery({
    queryKey: ['admin_packages'],
    queryFn: () => fetchPackages(true),
    staleTime: 15_000,
  })

  const { data: catalog } = useQuery({
    queryKey: ['packages_catalog'],
    queryFn: fetchPackagesCatalog,
    staleTime: 300_000,
  })

  const tabs = catalog?.tabs || []
  const tasks = catalog?.tasks || []
  const totalTasksCount = tasks.length || 29

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['admin_packages'] })
    qc.invalidateQueries({ queryKey: ['packages'] })
  }

  const handleDelete = async (pkg: PackageDefinition) => {
    if (!window.confirm(t('admin.packages.confirmDelete', { name: getLocalizedPkgName(pkg, i18n.language) }))) {
      return
    }
    try {
      await deleteAdminPackage(pkg.id)
      toast.success(t('admin.packages.deleteSuccess'))
      refresh()
    } catch (err: any) {
      toast.error(err?.message || t('common.error'))
    }
  }

  return (
    <AdminLayout title={t('admin.packages.pageTitle')}>
      <div className="space-y-5">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-black text-slate-900 dark:text-white flex items-center gap-2">
              <Package size={22} className="text-emerald-500" />
              <span>{t('admin.packages.pageTitle')}</span>
            </h1>
            <p className="text-xs text-slate-500 dark:text-gray-400 mt-0.5">
              {t('admin.packages.pageSubtitle')}
            </p>
          </div>

          <button
            type="button"
            onClick={() => setEditing(null)}
            className="flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 text-white text-xs font-bold shadow-xs cursor-pointer"
          >
            <Plus size={15} />
            <span>{t('admin.packages.addPackage')}</span>
          </button>
        </div>

        {/* Packages Grid */}
        {isLoading ? (
          <div className="py-16 text-center text-sm text-slate-500">{t('common.loading')}</div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {packages.map(pkg => (
              <div
                key={pkg.id}
                className={`bg-white dark:bg-[#0c1410] rounded-2xl border overflow-hidden shadow-xs flex flex-col justify-between ${
                  pkg.is_active
                    ? 'border-slate-200 dark:border-white/10'
                    : 'border-slate-200/60 dark:border-white/5 opacity-65'
                }`}
              >
                <div>
                  <div className="h-1.5 w-full" style={{ backgroundColor: pkg.color || '#10b981' }} />
                  <div className="p-4 space-y-3">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2 flex-wrap">
                          <h2 className="font-bold text-base text-slate-900 dark:text-white truncate">
                            {getLocalizedPkgName(pkg, i18n.language)}
                          </h2>
                          {pkg.is_trial_default && (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/15 text-amber-600 dark:text-amber-300 border border-amber-500/30">
                              <Sparkles size={10} />
                              {t('admin.packages.trialBadge')}
                            </span>
                          )}
                          {!pkg.is_active && (
                            <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-200 dark:bg-white/10 text-slate-600 dark:text-gray-400">
                              {t('admin.packages.inactive')}
                            </span>
                          )}
                        </div>
                        {pkg.desc_ar && (
                          <p className="text-xs text-slate-500 dark:text-gray-400 mt-1 line-clamp-2">{pkg.desc_ar}</p>
                        )}
                      </div>
                    </div>

                    <div className="flex items-center gap-3 text-xs text-slate-600 dark:text-gray-300">
                      <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-white/5 font-semibold">
                        <ShieldCheck size={13} style={{ color: pkg.color }} />
                        {pkg.allowed_tasks.length}/{totalTasksCount} {t('admin.packages.tasksUnit')}
                      </span>
                      <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-100 dark:bg-white/5 font-semibold">
                        <Users size={13} className="text-slate-400" />
                        {pkg.active_subs_count ?? 0} {t('admin.packages.activeSubsUnit')}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="px-4 py-2.5 bg-slate-50 dark:bg-white/[0.02] border-t border-slate-100 dark:border-white/5 flex items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => setEditing(pkg)}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 cursor-pointer"
                  >
                    <Edit size={13} />
                    <span>{t('admin.packages.editBtn')}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => handleDelete(pkg)}
                    className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-bold text-rose-600 dark:text-rose-400 bg-rose-500/10 cursor-pointer"
                  >
                    <Trash2 size={13} />
                    <span>{t('common.delete')}</span>
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {editing !== undefined && (
        <PackageEditorModal
          pkg={editing}
          tabs={tabs}
          tasks={tasks}
          onClose={() => setEditing(undefined)}
          onSaved={refresh}
        />
      )}
    </AdminLayout>
  )
}
