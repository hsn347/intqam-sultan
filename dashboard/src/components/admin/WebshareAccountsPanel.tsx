import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound, Plus, CheckCircle2, Trash2, RefreshCw, X } from 'lucide-react'
import toast from 'react-hot-toast'
import {
  getWebshareAccounts,
  addWebshareAccount,
  deleteWebshareAccount,
  activateWebshareAccount,
} from '../../lib/botApi'

export function WebshareAccountsPanel({ onSwitched }: { onSwitched: () => void }) {
  const qc = useQueryClient()
  const [modalOpen, setModalOpen] = useState(false)
  const [name, setName] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [adding, setAdding] = useState(false)
  const [activatingId, setActivatingId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)

  const { data, isLoading } = useQuery({
    queryKey: ['admin', 'webshare-accounts'],
    queryFn: getWebshareAccounts,
  })

  const accounts = data?.accounts || []

  const closeModal = () => {
    if (adding) return
    setModalOpen(false)
    setName('')
    setApiKey('')
  }

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim() || !apiKey.trim()) {
      toast.error('يرجى إدخال اسم الحساب ومفتاح API Key')
      return
    }
    setAdding(true)
    try {
      await addWebshareAccount(name.trim(), apiKey.trim())
      toast.success('تمت إضافة حساب Webshare بنجاح')
      setName('')
      setApiKey('')
      setModalOpen(false)
      qc.invalidateQueries({ queryKey: ['admin', 'webshare-accounts'] })
    } catch (err: any) {
      toast.error(err?.message || 'فشل إضافة الحساب')
    } finally {
      setAdding(false)
    }
  }

  const handleActivate = async (id: string, accName: string) => {
    const confirmed = window.confirm(
      `هل تريد اعتماد حساب "${accName}"؟\n\nسيتم جلب بروكسيات الحساب الجديد وفك ربط جميع القلاع من الحساب السابق لتقوم تلقائياً بالربط على البروكسيات الجديدة في الدورة القادمة (بدون إيقاف القلاع الشغالة).`
    )
    if (!confirmed) return
    setActivatingId(id)
    try {
      const res = await activateWebshareAccount(id)
      toast.success(res.msg || 'تم اعتماد الحساب وفك الربط السابق بنجاح')
      qc.invalidateQueries({ queryKey: ['admin', 'webshare-accounts'] })
      onSwitched()
    } catch (err: any) {
      toast.error(err?.message || 'فشل اعتماد الحساب')
    } finally {
      setActivatingId(null)
    }
  }

  const handleDelete = async (id: string, accName: string) => {
    if (!window.confirm(`حذف حساب "${accName}"؟`)) return
    setDeletingId(id)
    try {
      await deleteWebshareAccount(id)
      toast.success('تم حذف الحساب')
      qc.invalidateQueries({ queryKey: ['admin', 'webshare-accounts'] })
    } catch (err: any) {
      toast.error(err?.message || 'فشل حذف الحساب')
    } finally {
      setDeletingId(null)
    }
  }

  return (
    <>
      <div className="space-y-3 bg-white dark:bg-[#0c140f] shadow-xs p-4 border border-slate-200/80 dark:border-white/10 rounded-2xl">
        <div className="flex flex-wrap justify-between items-center gap-2">
          <div className="flex items-center gap-2.5">
            <div className="bg-emerald-500/10 p-2 border border-emerald-500/20 rounded-xl text-emerald-600 dark:text-emerald-400 shrink-0">
              <KeyRound size={16} />
            </div>
            <div className="flex items-center gap-2">
              <h3 className="font-bold text-slate-900 dark:text-white text-sm">
                حسابات مزود Webshare
              </h3>
              <span className="bg-emerald-500/10 px-2 py-0.5 border border-emerald-500/20 rounded-full font-mono text-[11px] text-emerald-700 dark:text-emerald-400">
                {accounts.length}
              </span>
            </div>
          </div>

          <button
            type="button"
            onClick={() => setModalOpen(true)}
            className="inline-flex items-center gap-1.5 bg-emerald-600 hover:bg-emerald-700 shadow-xs px-3.5 py-2 rounded-xl font-bold text-white text-xs transition-colors cursor-pointer"
          >
            <Plus size={14} />
            إضافة حساب جديد
          </button>
        </div>

        {isLoading ? (
          <div className="py-2 text-slate-400 text-xs text-center">جاري تحميل الحسابات...</div>
        ) : (
          <div className="space-y-2">
            {accounts.map((acc) => (
              <div
                key={acc.id}
                className="flex flex-wrap justify-between items-center gap-2 bg-slate-50 dark:bg-white/5 p-3 border border-slate-200/60 dark:border-white/5 rounded-xl"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <CheckCircle2
                    size={16}
                    className={acc.is_active ? 'text-emerald-500 shrink-0' : 'text-slate-400 shrink-0'}
                  />
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-bold text-slate-900 dark:text-white text-xs truncate">
                        {acc.name}
                      </span>
                      {acc.is_active && (
                        <span className="bg-emerald-500/15 px-2 py-0.5 border border-emerald-500/25 rounded-full font-bold text-[10px] text-emerald-700 dark:text-emerald-400">
                          المعتمد حالياً
                        </span>
                      )}
                    </div>
                    <div className="font-mono text-[11px] text-slate-500 dark:text-slate-400" dir="ltr">
                      {acc.key_preview}
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  {!acc.is_active && (
                    <>
                      <button
                        type="button"
                        disabled={activatingId !== null}
                        onClick={() => handleActivate(acc.id, acc.name)}
                        className="inline-flex items-center gap-1.5 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 px-3 py-1.5 rounded-xl font-bold text-white text-xs transition-colors cursor-pointer"
                      >
                        <RefreshCw size={13} className={activatingId === acc.id ? 'animate-spin' : ''} />
                        {activatingId === acc.id ? 'جاري الاعتماد...' : 'اعتماد هذا الحساب'}
                      </button>
                      <button
                        type="button"
                        disabled={deletingId === acc.id}
                        onClick={() => handleDelete(acc.id, acc.name)}
                        className="hover:bg-rose-500/10 disabled:opacity-50 p-1.5 rounded-lg text-rose-500 cursor-pointer"
                        title="حذف الحساب"
                      >
                        <Trash2 size={14} />
                      </button>
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* النافذة المنبثقة لإضافة حساب Webshare جديد */}
      {modalOpen && (
        <div
          className="z-[100] fixed inset-0 flex justify-center items-center bg-black/65 p-4"
          onClick={closeModal}
        >
          <div
            className="space-y-4 bg-white dark:bg-[#0c140f] shadow-2xl p-5 border border-slate-200 dark:border-emerald-500/30 rounded-2xl w-full max-w-md max-h-[90vh] overflow-y-auto"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex justify-between items-start gap-3">
              <div className="flex items-center gap-3 min-w-0">
                <div className="bg-emerald-500/10 p-2.5 border border-emerald-500/20 rounded-xl text-emerald-600 dark:text-emerald-400 shrink-0">
                  <KeyRound size={18} />
                </div>
                <div className="min-w-0">
                  <h4 className="font-bold text-slate-900 dark:text-white text-base">
                    إضافة حساب Webshare جديد
                  </h4>
                  <p className="text-slate-500 dark:text-slate-400 text-xs">
                    أضف مفتاح API Key للتبديل بين حسابات المزود
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={closeModal}
                disabled={adding}
                className="p-1.5 rounded-lg text-slate-400 hover:text-slate-700 dark:hover:text-white cursor-pointer"
              >
                <X size={16} />
              </button>
            </div>

            <form onSubmit={handleAdd} className="space-y-3">
              <div className="space-y-1">
                <label className="block font-semibold text-slate-700 dark:text-slate-300 text-xs">
                  اسم الحساب
                </label>
                <input
                  type="text"
                  autoFocus
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="مثلاً: Webshare #2"
                  className="bg-slate-50 dark:bg-white/5 px-3 py-2 border border-slate-200/80 focus:border-emerald-500/60 dark:border-white/10 rounded-xl outline-none focus:ring-2 focus:ring-emerald-500/20 w-full text-slate-900 dark:text-white text-xs"
                />
              </div>

              <div className="space-y-1">
                <label className="block font-semibold text-slate-700 dark:text-slate-300 text-xs">
                  مفتاح API Key
                </label>
                <input
                  type="password"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder="ألصق مفتاح API Key من لوحة Webshare"
                  dir="ltr"
                  className="bg-slate-50 dark:bg-white/5 px-3 py-2 border border-slate-200/80 focus:border-emerald-500/60 dark:border-white/10 rounded-xl outline-none focus:ring-2 focus:ring-emerald-500/20 w-full font-mono text-slate-900 dark:text-white text-xs"
                />
              </div>

              <div className="flex justify-end items-center gap-2 pt-2">
                <button
                  type="button"
                  onClick={closeModal}
                  disabled={adding}
                  className="disabled:opacity-50 px-4 py-2 rounded-xl font-bold text-slate-600 dark:text-slate-400 text-xs cursor-pointer"
                >
                  إلغاء
                </button>
                <button
                  type="submit"
                  disabled={adding}
                  className="flex items-center gap-1.5 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 shadow-xs px-4 py-2 rounded-xl font-bold text-white text-xs transition-colors cursor-pointer"
                >
                  <Plus size={14} />
                  {adding ? 'جاري الحفظ...' : 'حفظ الحساب'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </>
  )
}