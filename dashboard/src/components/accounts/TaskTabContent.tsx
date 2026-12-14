import React, { useState, useEffect, useMemo, useRef } from 'react'
import { Plus, Minus, Trash2, Check, RotateCcw, Loader2, SlidersHorizontal, Edit3, Lock } from 'lucide-react'
import { clsx } from 'clsx'
import { Toggle } from '../ui/Toggle'
import { TaskTabs, TABS } from './TaskTabs'
import { useUpdateCastleConfig } from '../../hooks/useCastles'
import { updateCastle } from '../../lib/botApi'
import type { Castle, TaskTab, CastleConfig, StaminaConfig } from '../../types'
import { useTranslation } from 'react-i18next'
import toast from 'react-hot-toast'
import { localizeApiError } from '../../lib/localize'

/** مقارنة عميقة سريعة وخفيفة على الذاكرة دون تحويل الكائنات إلى سلاسل JSON */
export function fastDeepEqual(a: any, b: any): boolean {
  if (a === b) return true
  if (a == null || b == null) return false
  if (typeof a !== 'object' || typeof b !== 'object') return a === b

  const aIsArr = Array.isArray(a)
  const bIsArr = Array.isArray(b)
  if (aIsArr !== bIsArr) return false

  if (aIsArr) {
    if (a.length !== b.length) return false
    for (let i = 0; i < a.length; i++) {
      if (!fastDeepEqual(a[i], b[i])) return false
    }
    return true
  }

  const keysA = Object.keys(a)
  const keysB = Object.keys(b)
  if (keysA.length !== keysB.length) return false

  for (let i = 0; i < keysA.length; i++) {
    const key = keysA[i]
    if (!Object.prototype.hasOwnProperty.call(b, key)) return false
    if (!fastDeepEqual(a[key], b[key])) return false
  }
  return true
}

/** يحسب عدد الإعدادات الفردية المختلفة بين الإعداد الأصلي والمسودة بسرعة فائقة ودون استهلاك للذاكرة */
export function countConfigChanges(original: unknown, draft: unknown): number {
  if (original === draft) return 0
  if (original == null || draft == null) return 1
  if (typeof original !== 'object' || typeof draft !== 'object') {
    return original !== draft ? 1 : 0
  }
  if (Array.isArray(original) || Array.isArray(draft)) {
    return fastDeepEqual(original, draft) ? 0 : 1
  }
  let count = 0
  const origObj = original as Record<string, unknown>
  const draftObj = draft as Record<string, unknown>
  const allKeys = new Set([...Object.keys(origObj), ...Object.keys(draftObj)])
  for (const key of allKeys) {
    const oVal = origObj[key]
    const dVal = draftObj[key]
    if (oVal === dVal) continue
    if (
      typeof oVal === 'object' &&
      typeof dVal === 'object' &&
      oVal !== null &&
      dVal !== null &&
      !Array.isArray(oVal) &&
      !Array.isArray(dVal)
    ) {
      count += countConfigChanges(oVal, dVal)
    } else {
      if (!fastDeepEqual(oVal, dVal)) {
        count += 1
      }
    }
  }
  return count
}

// ─── Shared Helper Components ───────────────────────────────────────────────

/** محدد وزر رقمي مدمج وأنيق يدعم الكتابة المباشرة والأزرار */
function Stepper({
  value,
  min = 1,
  max = 99,
  step = 1,
  onChange,
  formatLabel,
  compact = false,
}: {
  value: number
  min?: number
  max?: number
  step?: number
  onChange: (v: number) => void
  formatLabel?: (v: number) => string | React.ReactNode
  compact?: boolean
}) {
  const [isFocused, setIsFocused] = useState(false)
  const [textValue, setTextValue] = useState(String(value))
  const [hasError, setHasError] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!isFocused) {
      setTextValue(String(value))
      setHasError(false)
    }
  }, [value, isFocused])

  const handleStep = (delta: number) => {
    const next = Math.min(max, Math.max(min, (Number(value) || 0) + delta * step))
    onChange(next)
    setTextValue(String(next))
    setHasError(false)
  }

  const commitValue = (valStr: string) => {
    const trimmed = valStr.trim()
    if (trimmed === '') {
      setTextValue(String(value))
      setHasError(false)
      return
    }
    const parsed = parseInt(trimmed, 10)
    if (isNaN(parsed)) {
      setTextValue(String(value))
      setHasError(false)
      return
    }
    const clamped = Math.min(max, Math.max(min, parsed))
    onChange(clamped)
    setTextValue(String(clamped))
    setHasError(false)
  }

  return (
    <div
      className={clsx(
        'inline-flex items-center rounded-xl overflow-hidden select-none task-stepper shrink-0',
        compact ? 'h-[22px] sm:h-6 rounded-lg sm:rounded-xl' : 'h-8',
        isFocused && (hasError ? 'border-rose-500 ring-1 ring-rose-500/40' : 'is-focused')
      )}
      style={{ direction: 'ltr' }}
    >
      {/* Minus button */}
      <button
        type="button"
        aria-label="-"
        disabled={value <= min}
        onClick={() => handleStep(-1)}
        className={clsx('flex justify-center items-center active:bg-primary-500/25 disabled:opacity-30 border-r h-full cursor-pointer disabled:cursor-not-allowed task-stepper-btn shrink-0', compact ? 'w-[22px] sm:w-6' : 'w-8')}
        title={`- (${min})`}
      >
        <Minus size={compact ? 11 : 15} strokeWidth={2.5} />
      </button>

      {/* Center Numeric Pod */}
      <div
        onClick={() => inputRef.current?.focus()}
        className={clsx(
          'relative flex justify-center items-center h-full cursor-text task-stepper-pod shrink-0',
          compact ? 'px-0.5 w-7 sm:w-8' : formatLabel ? 'px-2 w-[72px] sm:w-[76px]' : 'px-2 w-12 sm:w-[52px]'
        )}
        title={`(${min} - ${max})`}
      >
        <input
          ref={inputRef}
          type="text"
          size={2}
          inputMode="numeric"
          pattern="[0-9]*"
          value={isFocused ? textValue : (formatLabel ? '' : String(value))}
          placeholder=""
          onFocus={() => {
            setIsFocused(true)
            setTextValue(String(value))
            setHasError(false)
            setTimeout(() => inputRef.current?.select(), 10)
          }}
          onChange={(e) => {
            const clean = e.target.value.replace(/[^0-9]/g, '')
            setTextValue(clean)
            if (clean === '') {
              setHasError(false)
              return
            }
            const num = parseInt(clean, 10)
            if (!isNaN(num)) {
              if (num > max || num < min) {
                setHasError(true)
              } else {
                setHasError(false)
                onChange(num)
              }
            }
          }}
          onBlur={() => {
            setIsFocused(false)
            commitValue(textValue)
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.currentTarget.blur()
            } else if (e.key === 'Escape') {
              setTextValue(String(value))
              setIsFocused(false)
              setHasError(false)
              e.currentTarget.blur()
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              handleStep(e.shiftKey ? 5 : 1)
            } else if (e.key === 'ArrowDown') {
              e.preventDefault()
              handleStep(e.shiftKey ? -5 : -1)
            }
          }}
          style={{ width: '100%', minWidth: 0, border: 'none', background: 'transparent', boxShadow: 'none' }}
          className="bg-transparent selection:bg-primary-500/40 px-0 border-0 outline-none font-mono font-bold text-primary-400 sm:text-[13px] text-base text-center cursor-text task-stepper-input"
        />

        {/* Formatted label overlay when blurred */}
        {!isFocused && formatLabel && (
          <span className="absolute inset-0 flex justify-center items-center px-2 font-bold text-primary-400 text-xs whitespace-nowrap pointer-events-none task-stepper-label">
            {formatLabel(value)}
          </span>
        )}
      </div>

      {/* Plus button */}
      <button
        type="button"
        aria-label="+"
        disabled={value >= max}
        onClick={() => handleStep(1)}
        className={clsx('flex justify-center items-center active:bg-primary-500/25 disabled:opacity-30 border-l h-full cursor-pointer disabled:cursor-not-allowed task-stepper-btn shrink-0', compact ? 'w-[22px] sm:w-6' : 'w-8')}
        title={`+ (${max})`}
      >
        <Plus size={compact ? 11 : 15} strokeWidth={2.5} />
      </button>
    </div>
  )
}

/** بطاقة مورد قابلة للتحديد */
function ResCard({ img, label, selected, onClick, iconSize = 20 }: { img: string; label: string; selected: boolean; onClick: () => void; iconSize?: number }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={clsx('task-res-card', selected ? 'selected' : 'unselected')}
      style={{
        width: '100%',
        minHeight: '46px',
        padding: '5px 2px',
        borderRadius: '10px',
        border: selected ? '1.5px solid rgba(var(--theme-primary-rgb),0.6)' : '1px solid rgba(255,255,255,0.10)',
        background: selected ? 'rgba(var(--theme-primary-rgb),0.12)' : 'rgba(255,255,255,0.04)',
        display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: '3px',
        cursor: 'pointer',
        color: selected ? 'var(--theme-primary-light)' : '#9ca3af',
        fontSize: '11px', fontWeight: selected ? 600 : 500,
        fontFamily: 'inherit',
      }}
    >
      <img src={img} alt={label} style={{ width: `${iconSize}px`, height: `${iconSize}px`, objectFit: 'contain' }}
        onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
      />
      <span style={{ whiteSpace: 'nowrap', maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' }}>{label}</span>
    </button>
  )
}

// خريطة ربط معرّفات البطاقات بالأسماء الرسمية للمهام في صلاحيات المستخدم
const CARD_ID_TO_TASK_KEY: Record<string, string> = {
  combat_monsters: 'hunt_monsters_normal',
  combat_nebula: 'hunt_monsters_nebula',
  combat_ruins: 'explore_ruins',
  combat_treasure_escort: 'treasure_escort',
}

// ─── Task Accordion Context (قائمة منسدلة أحادية + صلاحيات مهام المستخدم O(1)) ──
interface TaskAccordionContextValue {
  expandedTaskId: string | null
  toggleTask: (id: string) => void
  allowedTasks: Set<string> | null
}

const TaskAccordionContext = React.createContext<TaskAccordionContextValue>({
  expandedTaskId: null,
  toggleTask: () => {},
  allowedTasks: null,
})

/** صف مهمة متوافق مع الجوال: التفعيل منفصل عن فتح الخيارات + شارة ملخص ذكية + قفل الاشتراك */
function TaskRow({
  id, img, emoji, label, desc, summary, summaryTone = 'default', enabled, onToggle, children, comingSoon = true, badge, alwaysOpen = false, openWithToggle = false,
}: {
  id?: string; img?: string; emoji?: string; label: string; desc?: React.ReactNode;
  summary?: React.ReactNode; summaryTone?: 'default' | 'accent' | 'warning';
  enabled: boolean; onToggle: (v: boolean) => void;
  children?: React.ReactNode; comingSoon?: boolean; badge?: React.ReactNode; alwaysOpen?: boolean; openWithToggle?: boolean;
}) {
  const { t } = useTranslation()
  const { expandedTaskId, toggleTask, allowedTasks } = React.useContext(TaskAccordionContext)
  const taskId = id || label
  const taskPermKey = id ? (CARD_ID_TO_TASK_KEY[id] || id) : ''
  const isTaskLocked = Boolean(!comingSoon && allowedTasks !== null && taskPermKey && !allowedTasks.has(taskPermKey))
  const isBlocked = comingSoon || isTaskLocked
  const hasOptions = Boolean(children)
  const isAccordion = hasOptions && !alwaysOpen && !openWithToggle
  const isOpen = hasOptions && !isBlocked && (alwaysOpen || (openWithToggle ? enabled : expandedTaskId === taskId))

  return (
    <div
      className={clsx(
        'task-row-card',
        enabled && !isBlocked ? 'enabled' : 'disabled',
        isBlocked && 'coming-soon',
        isOpen && 'task-row-expanded'
      )}
      style={{
        background: enabled && !isBlocked
          ? (isOpen ? 'rgba(var(--theme-primary-rgb),0.08)' : 'rgba(var(--theme-primary-rgb),0.05)')
          : (isOpen ? 'rgba(255,255,255,0.045)' : 'rgba(255,255,255,0.025)'),
        border: enabled && !isBlocked
          ? (isOpen ? '1.5px solid rgba(var(--theme-primary-rgb),0.32)' : '1px solid rgba(var(--theme-primary-rgb),0.18)')
          : (isOpen ? '1.5px solid rgba(255,255,255,0.14)' : '1px solid rgba(255,255,255,0.08)'),
        borderRadius: '12px',
        overflow: 'hidden',
        opacity: isTaskLocked ? 0.68 : 1,
      }}
    >
      <div
        onClick={() => {
          if (isBlocked) return
          // الصف ذو الخيارات القابلة للطي: النقر يفتحها/يطويها، والتفعيل بالمفتاح.
          // الصف بلا خيارات أو المرتبط بالتفعيل (alwaysOpen / openWithToggle): النقر يبدّل التفعيل
          if (isAccordion) {
            toggleTask(taskId)
            return
          }
          onToggle(!enabled)
        }}
        style={{
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          padding: '6px 11px', gap: '10px',
          minHeight: '42px',
          cursor: isBlocked ? 'not-allowed' : 'pointer',
          userSelect: 'none',
        }}
        className="active:bg-white/[0.04] task-row-header"
      >
        {/* الطرف الأيمن: أيقونة المهمة واسمها وشارة الملخص */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '9px', minWidth: 0, flex: 1 }}>
          {img ? (
            <img src={img} alt={label} style={{ width: '24px', height: '24px', objectFit: 'contain', flexShrink: 0 }}
              onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
            />
          ) : emoji ? (
            <span style={{ fontSize: '16px', flexShrink: 0 }}>{emoji}</span>
          ) : null}
          <div style={{ minWidth: 0, display: 'flex', flexDirection: 'column', gap: '3px' }}>
            <div style={{ minWidth: 0, display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
              <div className="task-row-label" style={{ color: isBlocked ? '#9ca3af' : '#f0fdf4', fontWeight: 600, fontSize: '12.5px' }}>
                {label}
              </div>
              {badge}
              {comingSoon && (
                <span
                  className="task-coming-soon-badge"
                  style={{
                    fontSize: '10px',
                    padding: '1.5px 6px',
                    borderRadius: '6px',
                    background: 'rgba(234, 179, 8, 0.14)',
                    border: '1px solid rgba(234, 179, 8, 0.25)',
                    color: '#fef08a',
                    fontWeight: 600,
                    userSelect: 'none',
                  }}
                >
                  {t('tasks.comingSoon', 'قريباً')}
                </span>
              )}
              {isTaskLocked && (
                <span
                  className="inline-flex items-center gap-1 bg-amber-500/15 px-1.5 py-0.5 border border-amber-500/30 rounded-md font-bold text-[10px] text-amber-600 dark:text-amber-300 select-none"
                >
                  <Lock size={10} />
                  <span>{t('tasks.lockedInSubscription')}</span>
                </span>
              )}
            </div>
            {desc && (
              <div className="text-[11px] text-gray-500 dark:text-gray-400 leading-snug">
                {desc}
              </div>
            )}
            {isAccordion && !isBlocked && summary && (
              <div
                className={clsx(
                  'text-[11px] truncate leading-snug',
                  summaryTone === 'warning'
                    ? 'text-amber-600 dark:text-amber-400'
                    : enabled
                    ? 'text-primary-600 dark:text-primary-300'
                    : 'text-gray-500 dark:text-gray-400'
                )}
              >
                {summary}
              </div>
            )}
          </div>
        </div>

        {/* الطرف الأيسر: زر الخيارات الملائم لإبهام الجوال + زر التفعيل Toggle */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexShrink: 0 }}>
          {isAccordion && !isBlocked && (
            <button
              type="button"
              aria-label="Toggle options"
              onClick={(e) => {
                e.stopPropagation()
                toggleTask(taskId)
              }}
              className={clsx(
                'flex justify-center items-center rounded-xl cursor-pointer task-accordion-arrow',
                isOpen
                  ? 'is-open bg-primary-500/25 text-primary-300 border border-primary-500/50'
                  : 'bg-white/[0.07] text-gray-300 border border-white/10'
              )}
              style={{
                width: '28px',
                height: '28px',
              }}
            >
              <svg
                xmlns="http://www.w3.org/2000/svg"
                viewBox="0 0 20 20"
                fill="currentColor"
                style={{
                  width: '15px',
                  height: '15px',
                  transform: isOpen ? 'rotate(180deg)' : 'rotate(0deg)',
                  transition: 'transform 0.15s ease',
                }}
              >
                <path
                  fillRule="evenodd"
                  d="M5.22 8.22a.75.75 0 0 1 1.06 0L10 11.94l3.72-3.72a.75.75 0 1 1 1.06 1.06l-4.25 4.25a.75.75 0 0 1-1.06 0L5.22 9.28a.75.75 0 0 1 0-1.06Z"
                  clipRule="evenodd"
                />
              </svg>
            </button>
          )}

          <div onClick={(e) => e.stopPropagation()} style={{ display: 'flex', alignItems: 'center' }}>
            <Toggle value={isTaskLocked ? false : enabled} onChange={onToggle} disabled={isBlocked} size="sm" />
          </div>
        </div>
      </div>

      {/* محتوى الخيارات: يظهر عند فتح القائمة أو بشكل دائم عندما alwaysOpen=true */}
      {hasOptions && !isBlocked && isOpen && (
        <div
          className="task-row-children"
          style={{
            padding: '0 10px 10px',
            borderTop: '1px solid rgba(255,255,255,0.06)',
          }}
        >
          <div style={{ paddingTop: '9px' }}>{children}</div>
        </div>
      )}
    </div>
  )
}

const MAX_FIXED_SOLDIERS = 50_000_000

/** حقل «عدد الجنود المحدد» مع قراءة خضراء للرقم (مليون / ألف) لتفادي الخطأ في كتابته */
function FixedSoldiersField({
  enabled,
  count,
  onChange,
}: {
  enabled: boolean
  count: number
  onChange: (enabled: boolean, count: number) => void
}) {
  const { t } = useTranslation()
  const [draft, setDraft] = useState(String(count))
  const [isFocused, setIsFocused] = useState(false)

  useEffect(() => {
    if (!isFocused) setDraft(String(count))
  }, [count, isFocused])

  const parsed = draft === '' ? 0 : parseInt(draft, 10)
  const valid = Number.isFinite(parsed) && parsed >= 1 && parsed <= MAX_FIXED_SOLDIERS

  const describe = (n: number) => {
    const millions = Math.floor(n / 1_000_000)
    const thousands = Math.floor((n % 1_000_000) / 1_000)
    const rest = n % 1_000
    const parts: string[] = []
    if (millions > 0) parts.push(`${millions.toLocaleString('en-US')} ${t('tasks.unitMillion', 'مليون')}`)
    if (thousands > 0) parts.push(`${thousands} ${t('tasks.unitThousand', 'ألف')}`)
    if (rest > 0) parts.push(String(rest))
    return parts.join(` ${t('tasks.unitAnd', 'و')} `)
  }

  return (
    <div className="flex flex-col gap-2 mt-1 pt-2 border-gray-200 dark:border-white/10 border-t">
      <div className="flex flex-wrap justify-between items-center gap-2.5">
        <SectionLabel text={t('tasks.fixedSoldiers', 'عدد الجنود المحدد')} noMargin />
        <Toggle value={enabled} onChange={v => onChange(v, valid ? parsed : count)} size="sm" />
      </div>
      {enabled && (
        <div className="flex flex-col gap-1.5">
          <div className="flex flex-wrap justify-between items-center gap-2.5">
            <span className="text-[11px] text-gray-500 dark:text-white/55">
              {t('tasks.fixedSoldiersHint', 'الهجوم بهذا العدد مهما كان مستوى الوحش')}
            </span>
            <input
              type="text"
              inputMode="numeric"
              pattern="[0-9]*"
              dir="ltr"
              value={isFocused ? draft : (valid ? parsed.toLocaleString('en-US') : draft)}
              onFocus={e => {
                setIsFocused(true)
                setDraft(String(count))
                setTimeout(() => e.target.select(), 10)
              }}
              onChange={e => {
                const clean = e.target.value.replace(/[^0-9]/g, '').slice(0, 9)
                setDraft(clean)
                const num = clean === '' ? 0 : parseInt(clean, 10)
                if (num >= 1 && num <= MAX_FIXED_SOLDIERS) onChange(true, num)
              }}
              onBlur={() => {
                setIsFocused(false)
                if (!valid) setDraft(String(count))
              }}
              className={clsx(
                'bg-white dark:bg-white/5 px-3 border rounded-xl outline-none w-36 h-8 font-semibold text-gray-900 dark:text-white text-sm text-center',
                valid ? 'border-gray-300 dark:border-white/15 focus:border-emerald-500 dark:focus:border-emerald-400/70' : 'border-rose-500 ring-1 ring-rose-500/40'
              )}
            />
          </div>
          <div
            dir="auto"
            className={clsx('font-bold text-[12px]', valid ? 'text-emerald-600 dark:text-emerald-400' : 'text-rose-600 dark:text-rose-400')}
            style={{ textAlign: 'center' }}
          >
            {valid
              ? `${describe(parsed)} ${t('tasks.soldiersWord', 'جندي')}`
              : t('tasks.fixedSoldiersInvalid', 'أدخل رقماً بين 1 و 50,000,000')}
          </div>
        </div>
      )}
    </div>
  )
}

/** عنوان قسم */
function SectionLabel({ text, noMargin = false }: { text: string; noMargin?: boolean }) {
  return (
    <div
      className="task-section-label"
      style={{
        color: '#9ca3af',
        fontSize: '12px',
        fontWeight: 600,
        marginBottom: noMargin ? '0px' : '6px',
      }}
    >
      {text}
    </div>
  )
}

// ─── Resource definitions ────────────────────────────────────────────────────

const MARCH_RESOURCES = [
  { v: 2, img: '/images/gather/map_food.png',    resKey: 'resources.food' },
  { v: 3, img: '/images/gather/map_wood.png',    resKey: 'resources.wood' },
  { v: 4, img: '/images/gather/map_iron.png',    resKey: 'resources.iron' },
  { v: 5, img: '/images/gather/map_silver.png',  resKey: 'resources.silver' },
  { v: 6, img: '/images/gather/map_crystal.png', resKey: 'resources.crystal' },
  { v: 1, img: '/images/gather/map_gold.png',    resKey: 'resources.gold' },
]

const TRANSPORT_RESOURCES = [
  { id: 1002, key: 'food',    img: '/images/resources/res_food.png',    resKey: 'resources.food' },
  { id: 1003, key: 'wood',    img: '/images/resources/res_wood.png',    resKey: 'resources.wood' },
  { id: 1004, key: 'iron',    img: '/images/resources/res_iron.png',    resKey: 'resources.iron' },
  { id: 1005, key: 'silver',  img: '/images/resources/res_silver.png',  resKey: 'resources.silver' },
  { id: 1006, key: 'crystal', img: '/images/resources/res_crystal.png', resKey: 'resources.crystal' },
]

const WATERMILL_RESOURCES = [
  { key: 'food',    img: '/images/watermill/uretimtahil.png',  resKey: 'resources.food'    },
  { key: 'wood',    img: '/images/watermill/uretimodun.png',   resKey: 'resources.wood'    },
  { key: 'iron',    img: '/images/watermill/uretimdemir.png',  resKey: 'resources.iron'    },
  { key: 'diamond', img: '/images/watermill/uretimkuvars.png', resKey: 'resources.diamond' },
]

const FOUNTAIN_RESOURCES: readonly {
  key: string
  aliases: readonly string[]
  resKey: string
  img: string
}[] = [
  { key: 'food',    aliases: ['food'],                        resKey: 'resources.food',    img: '/images/fountain/food.png' },
  { key: 'wood',    aliases: ['wood'],                        resKey: 'resources.wood',    img: '/images/fountain/wood.png' },
  { key: 'iron',    aliases: ['iron'],                        resKey: 'resources.iron',    img: '/images/fountain/iron.png' },
  { key: 'steel',   aliases: ['steel', 'coal'],               resKey: 'resources.steel',   img: '/images/fountain/steel.png' },
  { key: 'silver',  aliases: ['silver', 'mithril', 'diamond'], resKey: 'resources.silver', img: '/images/fountain/silver.png' },
  { key: 'crystal', aliases: ['crystal'],                     resKey: 'resources.crystal', img: '/images/fountain/crystal.png' },
]

const WATERMILL_BOOST_RESOURCES = [
  { key: 'food',   resKey: 'resources.food',   img: '/images/boosts/icon_building_up_food.png' },
  { key: 'wood',   resKey: 'resources.wood',   img: '/images/boosts/icon_building_up_wood.png' },
  { key: 'iron',   resKey: 'resources.iron',   img: '/images/boosts/icon_building_up_iron.png' },
  { key: 'silver', resKey: 'resources.silver', img: '/images/boosts/icon_building_up_silver.png' },
  { key: 'crystal', resKey: 'resources.crystal', img: '/images/boosts/icon_building_up_crystal.png' },
] as const

// أنواع القوات والتدريب العسكري
const BARRACKS_TYPES = [
  { key: 'infantry', labelKey: 'tasks.infantry', emoji: '🛡️', img: '/images/soldiers/armyicon_s_401.png' },
  { key: 'cavalry',  labelKey: 'tasks.cavalry',  emoji: '🐎', img: '/images/soldiers/armyicon_s_501.png' },
  { key: 'archers',  labelKey: 'tasks.archers',  emoji: '🏹', img: '/images/soldiers/armyicon_s_601.png' },
  { key: 'chariots', labelKey: 'tasks.chariots', emoji: '🚜', img: '/images/soldiers/armyicon_s_701.png' },
]

export const PET_TARGETS = [
  { id: 1251, name: 'الحصان',              labelKey: 'tasks.pet_1251', emoji: '🐎', img: '/images/pets/1251.png' },
  { id: 1252, name: 'الفهد',               labelKey: 'tasks.pet_1252', emoji: '🐆', img: '/images/pets/1252.png' },
  { id: 1253, name: 'الصقر',               labelKey: 'tasks.pet_1253', emoji: '🦅', img: '/images/pets/1253.png' },
  { id: 1254, name: 'جمل عربي',            labelKey: 'tasks.pet_1254', emoji: '🐪', img: '/images/pets/1254.png' },
  { id: 1255, name: 'ذئب عربي',            labelKey: 'tasks.pet_1255', emoji: '🐺', img: '/images/pets/1255.png' },
  { id: 1256, name: 'أسد عربي',            labelKey: 'tasks.pet_1256', emoji: '🦁', img: '/images/pets/1256.png' },
  { id: 1257, name: 'الوشق',               labelKey: 'tasks.pet_1257', emoji: '🐱', img: '/images/pets/1257.png' },
  { id: 1258, name: 'أيّل',                labelKey: 'tasks.pet_1258', emoji: '🦌', img: '/images/pets/1258.png' },
  { id: 1259, name: 'فيل',                 labelKey: 'tasks.pet_1259', emoji: '🐘', img: '/images/pets/1259.png' },
  { id: 1260, name: 'دب',                  labelKey: 'tasks.pet_1260', emoji: '🐻', img: '/images/pets/1260.png' },
  { id: 1261, name: 'المها',               labelKey: 'tasks.pet_1261', emoji: '🦌', img: '/images/pets/1261.png' },
  { id: 1262, name: 'ثعبان',               labelKey: 'tasks.pet_1262', emoji: '🐍', img: '/images/pets/1262.png' },
  { id: 1263, name: 'اللآما',              labelKey: 'tasks.pet_1263', emoji: '🦙', img: '/images/pets/1263.png' },
  { id: 1264, name: 'الضب',                labelKey: 'tasks.pet_1264', emoji: '🦎', img: '/images/pets/1264.png' },
  { id: 1265, name: 'النمر الأبيض',         labelKey: 'tasks.pet_1265', emoji: '🐅', img: '/images/pets/1265.png' },
  { id: 1266, name: 'طائر حورس',           labelKey: 'tasks.pet_1266', emoji: '🦅', img: '/images/pets/1266.png' },
  { id: 1267, name: 'تنين المجد التليد',    labelKey: 'tasks.pet_1267', emoji: '🐉', img: '/images/pets/1267.png' },
  { id: 1268, name: 'الغوريلا',            labelKey: 'tasks.pet_1268', emoji: '🦍', img: '/images/pets/1268.png' },
] as const

const WORKSHOP_MATERIALS = [
  { id: 200101, labelKey: 'tasks.herb',       img: '/images/materials/2001.png' },
  { id: 200201, labelKey: 'tasks.purpleWood', img: '/images/materials/2002.png' },
  { id: 200301, labelKey: 'tasks.bronze',     img: '/images/materials/2003.png' },
  { id: 200401, labelKey: 'tasks.ruby',       img: '/images/materials/2004.png' },
  { id: 200501, labelKey: 'tasks.fur',        img: '/images/materials/2005.png' },
  { id: 200601, labelKey: 'tasks.horn',       img: '/images/materials/2006.png' },
] as const

const DEFAULT_WORKSHOP_MATERIAL_IDS = WORKSHOP_MATERIALS.map(m => m.id)

export const EQUIPMENT_CATEGORIES = [
  { key: 'weapon',   labelKey: 'tasks.equipWeapon',   img: '/images/daily/equip/weapon.png' },
  { key: 'clothes',  labelKey: 'tasks.equipClothes',  img: '/images/daily/equip/clothes.png' },
  { key: 'helmet',   labelKey: 'tasks.equipHelmet',   img: '/images/daily/equip/helmet.png' },
  { key: 'trousers', labelKey: 'tasks.equipTrousers', img: '/images/daily/equip/trousers.png' },
  { key: 'shoes',    labelKey: 'tasks.equipShoes',    img: '/images/daily/equip/shoes.png' },
  { key: 'ring',     labelKey: 'tasks.equipRing',     img: '/images/daily/equip/ring.png' },
] as const

export interface LordSkillDef {
  id: string
  img: string
  labelKey: string
  category: 'battle' | 'develop' | 'auxiliary'
}

export const LORD_SKILLS: LordSkillDef[] = [
  // ⚔️ قتال (Battle - 6)
  { id: '11011', img: '/images/skills/lord/Battle_11.png', labelKey: 'tasks.skill11011', category: 'battle' },
  { id: '11028', img: '/images/skills/lord/Battle_28.png', labelKey: 'tasks.skill11028', category: 'battle' },
  { id: '11029', img: '/images/skills/lord/Battle_29.png', labelKey: 'tasks.skill11029', category: 'battle' },
  { id: '11042', img: '/images/skills/lord/Battle_42.png', labelKey: 'tasks.skill11042', category: 'battle' },
  { id: '11056', img: '/images/skills/lord/Battle_44.png', labelKey: 'tasks.skill11056', category: 'battle' },
  { id: '11057', img: '/images/skills/lord/Battle_45.png', labelKey: 'tasks.skill11057', category: 'battle' },

  // 🌾 تطوير (Develop - 5)
  { id: '12008', img: '/images/skills/lord/Develop_8.png', labelKey: 'tasks.skill12008', category: 'develop' },
  { id: '12022', img: '/images/skills/lord/Develop_22.png', labelKey: 'tasks.skill12022', category: 'develop' },
  { id: '12023', img: '/images/skills/lord/Develop_23.png', labelKey: 'tasks.skill12023', category: 'develop' },
  { id: '12031', img: '/images/skills/lord/Develop_31.png', labelKey: 'tasks.skill12031', category: 'develop' },
  { id: '12042', img: '/images/skills/lord/Develop_42.png', labelKey: 'tasks.skill12042', category: 'develop' },

  // 🛡️ دعم (Auxiliary - 5)
  { id: '13020', img: '/images/skills/lord/Assist_20.png', labelKey: 'tasks.skill13020', category: 'auxiliary' },
  { id: '13021', img: '/images/skills/lord/Assist_21.png', labelKey: 'tasks.skill13021', category: 'auxiliary' },
  { id: '13022', img: '/images/skills/lord/Assist_22.png', labelKey: 'tasks.skill13022', category: 'auxiliary' },
  { id: '13032', img: '/images/skills/lord/Assist_32.png', labelKey: 'tasks.skill13032', category: 'auxiliary' },
  { id: '13040', img: '/images/skills/lord/Assist_33.png', labelKey: 'tasks.skill13040', category: 'auxiliary' },
]

// ─── Style constants ─────────────────────────────────────────────────────────

const stepBtn: React.CSSProperties = {
  width: '24px', height: '24px', borderRadius: '6px',
  border: '1px solid rgba(var(--theme-primary-rgb),0.3)', background: 'rgba(var(--theme-primary-rgb),0.08)',
  color: 'var(--theme-primary-light)', cursor: 'pointer', fontSize: '14px',
  display: 'flex', alignItems: 'center', justifyContent: 'center',
  fontFamily: 'inherit',
}

const inputStyle: React.CSSProperties = {
  width: '100%', background: 'rgba(255,255,255,0.06)',
  border: '1px solid rgba(255,255,255,0.12)', borderRadius: '8px',
  padding: '6px 10px', fontSize: '12px', color: '#f0fdf4',
  outline: 'none', boxSizing: 'border-box', fontFamily: 'inherit',
}

// ─── Main Component ──────────────────────────────────────────────────────────

interface Props {
  tab?: TaskTab
  initialTab?: TaskTab
  castle: Castle
  userId: string
  onTabChange?: (tab: TaskTab) => void
  isBatchMode?: boolean
  batchTargetCount?: number
  onBatchSave?: (changedSections: Partial<CastleConfig>) => Promise<void>
}

function TaskTabContentInner({
  tab: externalTab,
  initialTab = 'gather',
  castle,
  userId,
  onTabChange,
  isBatchMode = false,
  batchTargetCount = 1,
  onBatchSave,
}: Props) {
  const { t, i18n } = useTranslation()
  const [internalTab, setInternalTab] = useState<TaskTab>(externalTab || initialTab)
  // آخر مستوى تدريب لكل نوع قوات (لاستعادته عند إعادة التشغيل بعد التوقيف المباشر)
  const lastTrainLevelRef = useRef<Record<string, number>>({})
  const [coordsError, setCoordsError] = useState(false)
  const [isSavingBatch, setIsSavingBatch] = useState(false)
  const [activeSkillCategory, setActiveSkillCategory] = useState<'all' | 'battle' | 'develop' | 'auxiliary'>('all')

  // حالة القائمة المنسدلة: مهمة واحدة فقط يمكن فتح خياراتها في الوقت نفسه (مغلقة افتراضياً)
  const [expandedTaskId, setExpandedTaskId] = useState<string | null>(null)

  const toggleTaskAccordion = (id: string) => {
    setExpandedTaskId(prev => prev === id ? null : id)
  }

  type AutoSaveStatus = 'idle' | 'saving' | 'saved' | 'error'
  const [saveStatus, setSaveStatus] = useState<AutoSaveStatus>('idle')
  const [saveErrorMsg, setSaveErrorMsg] = useState<string | null>(null)

  // Local draft of castle.config — allows instant optimistic UI updates
  const [draftConfig, setDraftConfig] = useState<CastleConfig>(() =>
    JSON.parse(JSON.stringify(castle.config))
  )
  const [savedConfig, setSavedConfig] = useState<CastleConfig>(() =>
    JSON.parse(JSON.stringify(castle.config))
  )

  const draftConfigRef = useRef<CastleConfig>(draftConfig)
  const lastSavedConfigRef = useRef<CastleConfig>(castle.config)
  const currentCastleIdRef = useRef<string>(castle.id)
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const idleTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const isSavingRef = useRef<boolean>(false)
  const hasPendingSaveRef = useRef<boolean>(false)

  // Always keep draftConfigRef in sync with draftConfig state
  draftConfigRef.current = draftConfig

  // Sync internalTab when externalTab changes
  useEffect(() => {
    if (externalTab && externalTab !== internalTab) {
      setInternalTab(externalTab)
    }
  }, [externalTab])

  const currentTab = externalTab ?? internalTab

  // إغلاق كافة القوائم المنسدلة عند تغيير التبويب (تكون كلها مقفلة افتراضياً)
  useEffect(() => {
    setExpandedTaskId(null)
  }, [currentTab])

  const updateConfig = useUpdateCastleConfig(userId, castle.id)

  const performSave = async () => {
    if (isBatchMode) return
    if (isSavingRef.current) {
      hasPendingSaveRef.current = true
      return
    }

    const currentDraft = draftConfigRef.current
    if (fastDeepEqual(currentDraft, lastSavedConfigRef.current)) {
      return
    }

    const fountainDraft = (currentDraft as any)?.fountain
    const trainDraft = (currentDraft as any)?.train
    const shieldDraft = (currentDraft as any)?.shield
    const researchDraft = (currentDraft as any)?.research
    const flowerDraft = (currentDraft as any)?.flower
    const wonderMerchantDraft = (currentDraft as any)?.wonder_merchant
    const materialSynthesisDraft = (currentDraft as any)?.material_synthesis
    const cureWoundedDraft = (currentDraft as any)?.cure_wounded
    const allianceDraft = (currentDraft as any)?.alliance
    const allianceHuntDraft = (currentDraft as any)?.alliance_hunt
    const petDraft = (currentDraft as any)?.pet
    const forgeEquipmentDraft = (currentDraft as any)?.forge_equipment
    const dailyTrainDraft = (currentDraft as any)?.daily_train
    const dailyQuestDraft = (currentDraft as any)?.daily_quest
    const mailRewardsDraft = (currentDraft as any)?.mail_rewards
    const buildingDraft = (currentDraft as any)?.building
    const arenaDraft = (currentDraft as any)?.arena
    const heroTrialDraft = (currentDraft as any)?.hero_trial
    const commandHallDraft = (currentDraft as any)?.command_hall
    const watermillDraft = (currentDraft as any)?.watermill
    const skillsDraft = (currentDraft as any)?.skills
    const materialWorkshopDraft = (currentDraft as any)?.material_workshop
    const staminaDraft = (currentDraft as any)?.stamina
    const caravanDraft = (currentDraft as any)?.caravan
    const marchManagerDraft = (currentDraft as any)?.march_manager
    isSavingRef.current = true
    setSaveStatus('saving')
    try {
      await updateConfig.mutateAsync({
        fountain: fountainDraft,
        train: trainDraft,
        shield: shieldDraft,
        research: researchDraft,
        flower: flowerDraft,
        wonder_merchant: wonderMerchantDraft,
        material_synthesis: materialSynthesisDraft,
        cure_wounded: cureWoundedDraft,
        alliance: allianceDraft,
        alliance_hunt: allianceHuntDraft,
        pet: petDraft,
        forge_equipment: forgeEquipmentDraft,
        daily_train: dailyTrainDraft,
        daily_quest: dailyQuestDraft || { enabled: true },
        mail_rewards: mailRewardsDraft || { enabled: true },
        building: buildingDraft,
        arena: arenaDraft,
        hero_trial: heroTrialDraft,
        command_hall: commandHallDraft,
        watermill: watermillDraft,
        skills: skillsDraft,
        material_workshop: materialWorkshopDraft,
        stamina: staminaDraft,
        caravan: caravanDraft,
        march_manager: marchManagerDraft,
      } as any)
      lastSavedConfigRef.current = JSON.parse(JSON.stringify(currentDraft))
      setSavedConfig(JSON.parse(JSON.stringify(currentDraft)))
      setSaveStatus('saved')
    } catch (e: any) {
      setSaveStatus('error')
      setSaveErrorMsg(e?.message || 'فشل الحفظ')
    } finally {
      isSavingRef.current = false
      if (hasPendingSaveRef.current) {
        hasPendingSaveRef.current = false
        performSave()
      }
    }
    return
  }

  const performSaveRef = useRef(performSave)
  performSaveRef.current = performSave

  const scheduleSave = (delayMs: number = 400) => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current)
    setSaveStatus('idle')
    saveTimerRef.current = setTimeout(() => {
      saveTimerRef.current = null
      performSaveRef.current()
    }, delayMs)
  }

  const flushSave = () => {
    if (saveTimerRef.current) {
      clearTimeout(saveTimerRef.current)
      saveTimerRef.current = null
      performSaveRef.current()
    }
  }

  // Cleanup on unmount — حفظ فوري لأي تعديل معلق قبل إغلاق القائمة لمنع فقدان البيانات
  useEffect(() => {
    return () => {
      if (saveTimerRef.current) {
        clearTimeout(saveTimerRef.current)
        saveTimerRef.current = null
        void performSaveRef.current()
      }
      if (idleTimerRef.current) clearTimeout(idleTimerRef.current)
    }
  }, [castle.id, isBatchMode])

  // Sync with API/props when castle changes
  useEffect(() => {
    if (currentCastleIdRef.current !== castle.id) {
      currentCastleIdRef.current = castle.id
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current)
      if (idleTimerRef.current) clearTimeout(idleTimerRef.current)
      lastSavedConfigRef.current = castle.config
      const fresh = JSON.parse(JSON.stringify(castle.config))
      draftConfigRef.current = fresh
      setSavedConfig(fresh)
      setDraftConfig(fresh)
      setSaveStatus('idle')
      setSaveErrorMsg(null)
      setCoordsError(false)
      return
    }

    // Only update from server if not currently saving and draft has no local pending edits
    if (
      !isSavingRef.current &&
      !fastDeepEqual(lastSavedConfigRef.current, castle.config)
    ) {
      if (fastDeepEqual(draftConfigRef.current, lastSavedConfigRef.current)) {
        lastSavedConfigRef.current = castle.config
        const fresh = JSON.parse(JSON.stringify(castle.config))
        draftConfigRef.current = fresh
        setSavedConfig(fresh)
        setDraftConfig(fresh)
      }
    }
  }, [castle.id, castle.config])

  const changesCount = useMemo(() => {
    if (!isBatchMode) return 0
    return countConfigChanges(savedConfig, draftConfig)
  }, [isBatchMode, savedConfig, draftConfig])

  const applyConfigChange = (
    updater: (prev: CastleConfig) => CastleConfig,
    delayMs: number = 250
  ) => {
    setDraftConfig(prev => {
      const next = updater(prev)
      draftConfigRef.current = next
      return next
    })
    if (!isBatchMode) {
      scheduleSave(delayMs)
    }
  }

  function update<K extends keyof CastleConfig>(
    key: K,
    patch: Partial<CastleConfig[K]>,
    delayMs: number = 250
  ) {
    applyConfigChange(prev => {
      const current = (prev[key] || {}) as Record<string, unknown>
      const merged: Record<string, unknown> = {
        ...current,
        ...(patch as Record<string, unknown>),
      }
      if (key === 'march_manager') {
        delete merged.formation_id
        const mmAny = merged as any
        merged.enabled = Boolean(
          mmAny.treasure_escort?.enabled ||
          mmAny.daily_hunt?.enabled ||
          mmAny.daily_gather?.enabled ||
          mmAny.explore_ruins?.enabled ||
          mmAny.resource_help?.enabled ||
          mmAny.hunt_monsters?.enabled ||
          mmAny.gather_resources?.enabled ||
          mmAny.gather_speed_buff?.enabled
        )
      }
      return {
        ...prev,
        [key]: merged as CastleConfig[K],
      }
    }, delayMs)
  }

  const toggle = (key: keyof CastleConfig) => (v: boolean) =>
    update(key, { enabled: v } as Partial<CastleConfig[typeof key]>, 150)

  const handleTabChange = (newTab: TaskTab) => {
    if (newTab === currentTab) return

    // Flush any pending debounced change immediately before switching tab
    flushSave()

    // التحقق من إحداثيات مساعدة الموارد إذا كانت مفعّلة
    const tr = draftConfig.march_manager?.resource_help
    if (tr?.enabled) {
      const hasX = tr.target_x != null && tr.target_x > 0
      const hasY = tr.target_y != null && tr.target_y > 0
      if (!hasX || !hasY) {
        toast.error(t('tasks.coordsRequiredToNavigate'), {
          id: 'transport-missing-coords',
          duration: 4500,
        })
        setCoordsError(true)
        if (currentTab !== 'transport') {
          setInternalTab('transport')
          onTabChange?.('transport')
        }
        return
      }
    }

    setCoordsError(false)
    setInternalTab(newTab)
    onTabChange?.(newTab)
  }

  const isPending = updateConfig.isPending || isSavingBatch

  const handleSave = async () => {
    if (changesCount === 0 || isPending) return

    // التحقق من إحداثيات مساعدة الموارد عند الحفظ
    const tr = draftConfig.march_manager?.resource_help
    if (tr?.enabled) {
      const hasX = tr.target_x != null && tr.target_x > 0
      const hasY = tr.target_y != null && tr.target_y > 0
      if (!hasX || !hasY) {
        toast.error(t('tasks.coordsRequiredToSave'), {
          id: 'transport-missing-coords',
          duration: 4500,
        })
        setCoordsError(true)
        setInternalTab('transport')
        onTabChange?.('transport')
        return
      }
    }

    const changedSections: Partial<CastleConfig> = {}
    for (const key of Object.keys(draftConfig) as (keyof CastleConfig)[]) {
      if (!fastDeepEqual(draftConfig[key], savedConfig[key])) {
        ;(changedSections as Record<string, unknown>)[key] = draftConfig[key]
      }
    }

    const fountainConfig = (draftConfig as any)?.fountain
    const trainConfig = (draftConfig as any)?.train
    const shieldConfig = (draftConfig as any)?.shield
    const researchConfig = (draftConfig as any)?.research
    const flowerConfig = (draftConfig as any)?.flower
    const wonderMerchantConfig = (draftConfig as any)?.wonder_merchant
    const materialSynthesisConfig = (draftConfig as any)?.material_synthesis
    const cureWoundedConfig = (draftConfig as any)?.cure_wounded
    const allianceConfig = (draftConfig as any)?.alliance
    const allianceHuntConfig = (draftConfig as any)?.alliance_hunt
    const petConfig = (draftConfig as any)?.pet
    const forgeEquipmentConfig = (draftConfig as any)?.forge_equipment
    const dailyTrainConfig = (draftConfig as any)?.daily_train
    const dailyQuestConfig = (draftConfig as any)?.daily_quest
    const mailRewardsConfig = (draftConfig as any)?.mail_rewards
    const buildingConfig = (draftConfig as any)?.building
    const arenaConfig = (draftConfig as any)?.arena
    const heroTrialConfig = (draftConfig as any)?.hero_trial
    const commandHallConfig = (draftConfig as any)?.command_hall
    const watermillConfig = (draftConfig as any)?.watermill
    const skillsConfig = (draftConfig as any)?.skills
    const materialWorkshopConfig = (draftConfig as any)?.material_workshop
    const staminaConfig = (draftConfig as any)?.stamina
    const caravanConfig = (draftConfig as any)?.caravan
    const marchManagerConfig = (draftConfig as any)?.march_manager
    const payloadToSave = {
      ...(fountainConfig !== undefined ? { fountain: fountainConfig } : {}),
      ...(trainConfig !== undefined ? { train: trainConfig } : {}),
      ...(shieldConfig !== undefined ? { shield: shieldConfig } : {}),
      ...(researchConfig !== undefined ? { research: researchConfig } : {}),
      ...(flowerConfig !== undefined ? { flower: flowerConfig } : {}),
      ...(wonderMerchantConfig !== undefined ? { wonder_merchant: wonderMerchantConfig } : {}),
      ...(materialSynthesisConfig !== undefined ? { material_synthesis: materialSynthesisConfig } : {}),
      ...(cureWoundedConfig !== undefined ? { cure_wounded: cureWoundedConfig } : {}),
      ...(allianceConfig !== undefined ? { alliance: allianceConfig } : {}),
      ...(allianceHuntConfig !== undefined ? { alliance_hunt: allianceHuntConfig } : {}),
      ...(petConfig !== undefined ? { pet: petConfig } : {}),
      ...(forgeEquipmentConfig !== undefined ? { forge_equipment: forgeEquipmentConfig } : {}),
      ...(dailyTrainConfig !== undefined ? { daily_train: dailyTrainConfig } : {}),
      ...(dailyQuestConfig !== undefined ? { daily_quest: dailyQuestConfig } : { daily_quest: { enabled: true } }),
      ...(mailRewardsConfig !== undefined ? { mail_rewards: mailRewardsConfig } : { mail_rewards: { enabled: true } }),
      ...(buildingConfig !== undefined ? { building: buildingConfig } : {}),
      ...(arenaConfig !== undefined ? { arena: arenaConfig } : {}),
      ...(heroTrialConfig !== undefined ? { hero_trial: heroTrialConfig } : {}),
      ...(commandHallConfig !== undefined ? { command_hall: commandHallConfig } : {}),
      ...(watermillConfig !== undefined ? { watermill: watermillConfig } : {}),
      ...(skillsConfig !== undefined ? { skills: skillsConfig } : {}),
      ...(materialWorkshopConfig !== undefined ? { material_workshop: materialWorkshopConfig } : {}),
      ...(staminaConfig !== undefined ? { stamina: staminaConfig } : {}),
      ...(caravanConfig !== undefined ? { caravan: caravanConfig } : {}),
      ...(marchManagerConfig !== undefined ? { march_manager: marchManagerConfig } : {}),
    }
    try {
      if (isBatchMode) {
        if (onBatchSave) {
          await onBatchSave(payloadToSave as any)
          toast.success(t('tasks.savedSuccess', 'تم حفظ الإعدادات بنجاح'))
        }
        return
      }

      await updateConfig.mutateAsync(payloadToSave as any)
      setSavedConfig(JSON.parse(JSON.stringify(draftConfig)))
      lastSavedConfigRef.current = JSON.parse(JSON.stringify(draftConfig))
      setSaveStatus('saved')
      toast.success(t('tasks.savedSuccess', 'تم حفظ الإعدادات بنجاح'))
    } catch (err: any) {
      toast.error(localizeApiError(err?.message, t) || t('tasks.saveError', 'فشل حفظ الإعدادات'))
    }
    return
  }

  const handleCancel = () => {
    if (changesCount === 0) return
    const restored = JSON.parse(JSON.stringify(savedConfig))
    draftConfigRef.current = restored
    setDraftConfig(restored)
    setCoordsError(false)
    toast.success(t('common.success'))
  }

  const cfg = draftConfig

  function renderTabContent() {
    const tab = currentTab

    // ─────────────────────────────────────────────────────────────────────────
    // 1. جمع الموارد (Gather)
    // ─────────────────────────────────────────────────────────────────────────
    if (tab === 'gather') {
      const mm: any = cfg.march_manager || {}
      const gr: any = mm.gather_resources || {
        enabled: false,
        resource: 'wood',
        res_type: 3,
        level: 0,
        max_distance: 120,
      }
      const gsb: any = mm.gather_speed_buff || { enabled: false }

      const RES_KEY_BY_V: Record<number, string> = {
        2: 'food',
        3: 'wood',
        4: 'iron',
        5: 'silver',
        6: 'crystal',
        1: 'gold',
      }
      const V_BY_RES_KEY: Record<string, number> = {
        food: 2,
        wood: 3,
        iron: 4,
        silver: 5,
        crystal: 6,
        diamond: 6,
        gold: 1,
      }

      const selectedResKey = String(gr.resource || RES_KEY_BY_V[Number(gr.res_type)] || 'wood').toLowerCase()
      const selectedResV = V_BY_RES_KEY[selectedResKey] ?? 3
      // السقف الرسمي لمستوى البحث في خريطة المملكة (worldMapMonsterSearch.lua: الذهب 7، البقية 8)
      const maxGatherLevel = selectedResKey === 'gold' ? 7 : 8
      const gatherLevel = Math.min(Math.max(0, Number(gr.level ?? 0)), maxGatherLevel)

      const updateGatherResources = (patch: Record<string, unknown>, delayMs = 200) => {
        const nextGr = { ...gr, ...patch }
        const nextKey = String(nextGr.resource || 'wood').toLowerCase()
        const nextMaxLv = nextKey === 'gold' ? 7 : 8
        const nextLv = Math.min(Math.max(0, Number(nextGr.level ?? 0)), nextMaxLv)
        const nextEnabled = Boolean(nextGr.enabled)
        update(
          'march_manager',
          {
            ...(nextEnabled ? { enabled: true } : {}),
            gather_resources: {
              enabled: nextEnabled,
              resource: nextKey,
              level: nextLv,
            },
          } as any,
          delayMs
        )
      }

      const updateGatherBuff = (enabled: boolean) => {
        update(
          'march_manager',
          {
            ...(enabled ? { enabled: true } : {}),
            gather_speed_buff: { ...gsb, enabled },
          } as any,
          150
        )
      }

      return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
          <TaskRow
            id="gather_resources"
            img="/images/gather/icon_map_mineral_collect.png"
            label={t('tasks.gatherResources')}
            openWithToggle
            enabled={Boolean(gr.enabled)}
            onToggle={v => updateGatherResources({ enabled: v }, 150)}
            comingSoon={false}
          >
            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px', paddingTop: '4px' }}>
              <div>
                <SectionLabel text={t('tasks.resourceType', 'نوع المورد')} />
                <div className="gap-1 sm:gap-2 grid grid-cols-6">
                  {MARCH_RESOURCES.map(r => (
                    <ResCard
                      key={r.v}
                      img={r.img}
                      label={t(r.resKey)}
                      selected={selectedResV === r.v}
                      iconSize={30}
                      onClick={() =>
                        updateGatherResources({
                          resource: RES_KEY_BY_V[r.v] || 'wood',
                          res_type: r.v,
                        })
                      }
                    />
                  ))}
                </div>
              </div>

              <div className="flex flex-wrap justify-between items-center gap-2.5 pt-1">
                <SectionLabel text={t('common.level', 'المستوى')} noMargin />
                <Stepper
                  value={gatherLevel}
                  min={0}
                  max={maxGatherLevel}
                  formatLabel={v => (v === 0 ? t('common.auto', 'تلقائي') : `Lv.${v}`)}
                  onChange={v => updateGatherResources({ level: v })}
                />
              </div>
            </div>
          </TaskRow>

          <TaskRow
            id="gather_speed_buff"
            img="/images/gather/gather_speed_buff.png"
            label={t('tasks.gatherBoost')}
            enabled={Boolean(gsb.enabled)}
            onToggle={updateGatherBuff}
            comingSoon={false}
          />
        </div>
      )
    }

  // ─────────────────────────────────────────────────────────────────────────
  // 2. التدريب العسكري (Train) — نظام بطاقات الثكنات المستقلة مطابق لبوت العثمانية
  // ─────────────────────────────────────────────────────────────────────────
  if (tab === 'train') {
    const tr = cfg.train || { enabled: false, levels: { infantry: 0, cavalry: 0, archers: 0, chariots: 0 } }
    const trLevels = (tr as any).levels || { infantry: 0, cavalry: 0, archers: 0, chariots: 0 }

    type BarracksKey = 'infantry' | 'cavalry' | 'archers' | 'chariots'

    // مستوى 0 = هذا النوع غير مفعّل للتدريب (نفس نموذج البيانات السابق: train.levels)
    const setLevel = (key: BarracksKey, lv: number) => {
      if (lv > 0) lastTrainLevelRef.current[key] = lv
      update('train', { levels: { ...trLevels, [key]: lv } } as any)
    }

    // توقيف مباشر بضغطة واحدة؛ عند إعادة التشغيل يعود المستوى السابق (أو 1)
    const toggleTroop = (key: BarracksKey, on: boolean) => {
      if (on) {
        setLevel(key, lastTrainLevelRef.current[key] || 1)
      } else {
        lastTrainLevelRef.current[key] = Number(trLevels[key]) || 1
        setLevel(key, 0)
      }
    }

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
        <TaskRow
          id="train"
          img="/images/soldiers/icon_building_training_finish.png"
          label={t('tasks.militaryTraining')}
          openWithToggle
          enabled={tr.enabled}
          onToggle={toggle('train')}
          comingSoon={false}
        >
          {/* 4 صفوف ثابتة (نوع واحد لكل صف): عدّاد المستوى من 0 (متوقف) إلى 12 */}
          {/* عند إلغاء التدريب ككل: كل الصفوف مقفلة وباهتة حتى يُعاد تفعيله */}
          <div
            inert={!tr.enabled}
            aria-disabled={!tr.enabled}
            style={{
              display: 'flex', flexDirection: 'column', gap: '6px', paddingTop: '2px',
              opacity: tr.enabled ? 1 : 0.45,
              pointerEvents: tr.enabled ? 'auto' : 'none',
              filter: tr.enabled ? 'none' : 'grayscale(0.6)',
            }}
          >
            {BARRACKS_TYPES.map(b => {
              const key = b.key as BarracksKey
              const level = Number(trLevels[key]) || 0
              const isOn = level > 0
              return (
                <div
                  key={key}
                  className={clsx(
                    'flex justify-between items-center gap-1.5 sm:gap-2 px-2 sm:px-2.5 py-1.5 border rounded-xl',
                    isOn
                      ? 'bg-primary-500/10 border-primary-500/40'
                      : 'bg-gray-50 dark:bg-white/[0.04] border-gray-200 dark:border-white/10'
                  )}
                >
                  <div className="flex items-center gap-1.5 sm:gap-2 min-w-0">
                    <img
                      src={b.img}
                      alt=""
                      style={{ width: '22px', height: '22px', objectFit: 'contain', flexShrink: 0, opacity: isOn ? 1 : 0.55 }}
                      onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
                    />
                    <span
                      className={clsx(
                        'font-semibold text-xs truncate',
                        isOn ? 'text-gray-900 dark:text-gray-100' : 'text-gray-500 dark:text-gray-400'
                      )}
                    >
                      {t(b.labelKey)}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
                    {isOn ? (
                      <Stepper
                        compact
                        value={level}
                        min={1}
                        max={12}
                        onChange={v => setLevel(key, v)}
                      />
                    ) : (
                      <span className="text-[11px] text-gray-400 dark:text-gray-500">{t('tasks.troopOff')}</span>
                    )}
                    <Toggle value={isOn} onChange={on => toggleTroop(key, on)} size="sm" disabled={!tr.enabled} />
                  </div>
                </div>
              )
            })}
          </div>
        </TaskRow>
      </div>
    )
  }

  // ─────────────────────────────────────────────────────────────────────────
  // 3. الهجوم (Combat / march_manager)
  // ─────────────────────────────────────────────────────────────────────────

  // ─────────────────────────────────────────────────────────────────────────
  // 3. الهجوم (Combat / march_manager)
  // ─────────────────────────────────────────────────────────────────────────
  if (tab === 'combat') {
    const mm: any = cfg.march_manager || {}
    const hm: any = mm.hunt_monsters || { enabled: false, monster_type: 'normal', monster_level: 0 }
    const expRuins: any = mm.explore_ruins || { enabled: false, explore_time: 14400, formation: 1 }
    const te: any = mm.treasure_escort || { enabled: false }
    const ruinsFormation = Number(expRuins.formation ?? mm.formation_id ?? 1) || 1

    const RUINS_DURATIONS = [
      { sec: 900,   labelKey: 'tasks.ruins15m', fallback: '15 دقيقة' },
      { sec: 3600,  labelKey: 'tasks.ruins1h',  fallback: '1 ساعة' },
      { sec: 14400, labelKey: 'tasks.ruins4h',  fallback: '4 ساعات' },
      { sec: 28800, labelKey: 'tasks.ruins8h',  fallback: '8 ساعات' },
    ]

    const normalizeRuinsSec = (raw: unknown): number => {
      const n = Number(raw)
      if ([900, 3600, 14400, 28800].includes(n)) return n
      if (n === 15) return 900
      if (n === 1) return 3600
      if (n === 4) return 14400
      if (n === 8) return 28800
      return 14400
    }

    const ruinsEnabled = Boolean(expRuins.enabled ?? false)
    const ruinsExploreSec = normalizeRuinsSec(expRuins.explore_time ?? 14400)

    const updateRuins = (patch: { enabled?: boolean; explore_time?: number; formation?: number }) => {
      const nextEnabled = patch.enabled !== undefined ? patch.enabled : ruinsEnabled
      const nextSec = patch.explore_time !== undefined ? normalizeRuinsSec(patch.explore_time) : ruinsExploreSec
      const nextFormation = patch.formation !== undefined ? patch.formation : ruinsFormation
      update(
        'march_manager',
        {
          explore_ruins: {
            enabled: nextEnabled,
            explore_time: nextSec,
            formation: nextFormation,
          },
        } as any,
        150
      )
    }

    // تحديث حراسة الكنز بدون حفظ formation_id إطلاقاً في قاعدة البيانات
    const updateTreasureEscort = (patch: { enabled?: boolean }) => {
      const nextEnabled = patch.enabled !== undefined ? patch.enabled : Boolean(te.enabled)
      update(
        'march_manager',
        {
          treasure_escort: { enabled: nextEnabled },
        } as any,
        150
      )
    }

    const normalEnabled = Boolean(hm.enabled && hm.monster_type !== 'nebula')
    const nebulaEnabled = Boolean(hm.enabled && hm.monster_type === 'nebula')
    const rawMinLv = Number(hm.monster_min_level ?? hm.monster_level ?? 0) || 0
    const rawMaxLv = Number(hm.monster_max_level ?? hm.monster_level ?? 0) || 0
    const normalMinLevel = normalEnabled ? rawMinLv : 0
    const normalMaxLevel = normalEnabled ? rawMaxLv : 0
    const nebulaMinLevel = nebulaEnabled ? rawMinLv : 0
    const nebulaMaxLevel = nebulaEnabled ? rawMaxLv : 0
    const fixedSoldiersEnabled = Boolean(hm.fixed_soldiers_enabled ?? false)
    const fixedSoldiersCount = (() => {
      const v = Number(hm.fixed_soldiers_count ?? 100000)
      return Number.isFinite(v) && v >= 1 && v <= MAX_FIXED_SOLDIERS ? Math.trunc(v) : 100000
    })()
    const maxSoldierLvEnabled = Boolean(hm.max_soldier_level_enabled ?? false)
    const maxSoldierLv = (() => {
      const v = Number(hm.max_soldier_level ?? 10)
      return Number.isFinite(v) && v >= 1 && v <= 14 ? Math.trunc(v) : 10
    })()

    const minSoldierLv = (() => {
      const v = Number(hm.min_soldier_level ?? 1)
      return Number.isFinite(v) && v >= 1 && v <= maxSoldierLv ? Math.trunc(v) : 1
    })()

    const FORMATION_SLOTS = [
      { id: 1, img: '/images/combat/slot1.png' },
      { id: 2, img: '/images/combat/slot2.png' },
      { id: 3, img: '/images/combat/slot3.png' },
      { id: 4, img: '/images/combat/slot4.png' },
    ]

    const setMonsterOption = (
      type: 'normal' | 'nebula',
      enabled: boolean,
      minLv?: number,
      maxLv?: number
    ) => {
      const curMin = type === 'nebula' ? nebulaMinLevel : normalMinLevel
      const curMax = type === 'nebula' ? nebulaMaxLevel : normalMaxLevel
      let lo = minLv !== undefined ? minLv : curMin
      let hi = maxLv !== undefined ? maxLv : curMax
      if (lo > 0 && hi > 0 && lo > hi) {
        if (minLv !== undefined) hi = lo
        else lo = hi
      }
      update(
        'march_manager',
        {
          ...(enabled ? { enabled: true } : {}),
          hunt_monsters: {
            enabled,
            monster_type: type,
            monster_level: hi,
            monster_min_level: lo,
            monster_max_level: hi,
            max_soldier_level_enabled: maxSoldierLvEnabled,
            min_soldier_level: minSoldierLv,
            fixed_soldiers_enabled: fixedSoldiersEnabled,
            fixed_soldiers_count: fixedSoldiersCount,
            max_soldier_level: maxSoldierLv,
          },
        } as any,
        150
      )
    }

    const setSoldierRange = (rangeEnabled: boolean, lo: number, hi: number) => {
      const cleanHi = Math.min(14, Math.max(1, Math.trunc(hi)))
      const cleanLo = Math.min(cleanHi, Math.max(1, Math.trunc(lo)))
      update(
        'march_manager',
        {
          hunt_monsters: {
            enabled: Boolean(hm.enabled ?? false),
            monster_type: (hm.monster_type === 'nebula' ? 'nebula' : 'normal') as 'normal' | 'nebula',
            monster_level: Number(hm.monster_level ?? 0) || 0,
            monster_min_level: rawMinLv,
            monster_max_level: rawMaxLv,
            max_soldier_level_enabled: rangeEnabled,
            max_soldier_level: cleanHi,
            min_soldier_level: cleanLo,
            fixed_soldiers_enabled: fixedSoldiersEnabled,
            fixed_soldiers_count: fixedSoldiersCount,
          },
        } as any,
        150
      )
    }

    // اختيار صريح لكل حد على حدة: لا يتحرك الحد الآخر أبداً (مستوى واحد = الحدان متساويان)
    const setMinTier = (v: number) => setSoldierRange(true, v, maxSoldierLv)
    const setMaxTier = (v: number) => setSoldierRange(true, minSoldierLv, v)

    const setFixedSoldiers = (fixedEnabled: boolean, fixedCount: number) => {
      update(
        'march_manager',
        {
          hunt_monsters: {
            enabled: Boolean(hm.enabled ?? false),
            monster_type: (hm.monster_type === 'nebula' ? 'nebula' : 'normal') as 'normal' | 'nebula',
            monster_level: Number(hm.monster_level ?? 0) || 0,
            monster_min_level: rawMinLv,
            monster_max_level: rawMaxLv,
            max_soldier_level_enabled: maxSoldierLvEnabled,
            max_soldier_level: maxSoldierLv,
            min_soldier_level: minSoldierLv,
            fixed_soldiers_enabled: fixedEnabled,
            fixed_soldiers_count: Math.min(MAX_FIXED_SOLDIERS, Math.max(1, Math.trunc(fixedCount))),
          },
        } as any,
        150
      )
    }

    const renderFixedSoldiers = () => (
      <FixedSoldiersField
        enabled={fixedSoldiersEnabled}
        count={fixedSoldiersCount}
        onChange={setFixedSoldiers}
      />
    )

    const normalizeNebulaStep = (v: number, prev: number) => {
      if (v > 0 && v < 41) return prev === 0 ? 41 : 0
      return v
    }

    const formatMonsterRangeSummary = (lo: number, hi: number) => {
      if (lo === 0 && hi === 0) return t('common.auto', 'تلقائي')
      if (lo === hi) return `Lv.${hi}`
      if (lo === 0) return `≤ Lv.${hi}`
      if (hi === 0) return `≥ Lv.${lo}`
      return `Lv.${lo}–${hi}`
    }

    const soldierRangeLabel = minSoldierLv === maxSoldierLv ? `T${minSoldierLv}` : `T${minSoldierLv}–T${maxSoldierLv}`
    const capSummarySuffix = `${maxSoldierLvEnabled ? ` • ${soldierRangeLabel}` : ''}${fixedSoldiersEnabled ? ` • ${fixedSoldiersCount.toLocaleString('en-US')}` : ''}`

    const renderMaxSoldierCap = () => (
      <div className="flex flex-col gap-2 mt-1 pt-2 border-gray-200 dark:border-white/10 border-t">
        <div className="flex flex-wrap justify-between items-center gap-2.5">
          <SectionLabel text={t('tasks.maxSoldierLevel', 'نطاق مستوى الوحدات')} noMargin />
          <Toggle
            value={maxSoldierLvEnabled}
            onChange={v => setSoldierRange(v, minSoldierLv, maxSoldierLv)}
            size="sm"
          />
        </div>
        {maxSoldierLvEnabled && (
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap justify-between items-center gap-2.5">
              <span className="text-[11px] text-gray-500 dark:text-white/55">
                {t('tasks.soldierRangeMin', 'من')}
              </span>
              <Stepper
                value={minSoldierLv}
                min={1}
                max={maxSoldierLv}
                formatLabel={v => `T${v}`}
                onChange={setMinTier}
              />
            </div>
            <div className="flex flex-wrap justify-between items-center gap-2.5">
              <span className="text-[11px] text-gray-500 dark:text-white/55">
                {t('tasks.soldierRangeMax', 'إلى')}
              </span>
              <Stepper
                value={maxSoldierLv}
                min={minSoldierLv}
                max={14}
                formatLabel={v => `T${v}`}
                onChange={setMaxTier}
              />
            </div>
          </div>
        )}
      </div>
    )

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
        {/* 1) الوحوش (العادية: 1–40 أو 0 تلقائي — نطاق من/إلى) */}
        <TaskRow
          id="combat_monsters"
          img="/images/combat/monster_all.png"
          label={t('tasks.invaders', 'الوحوش')}
          summary={`${formatMonsterRangeSummary(normalMinLevel, normalMaxLevel)}${capSummarySuffix}`}
          enabled={normalEnabled}
          onToggle={v => setMonsterOption('normal', v)}
          comingSoon={false}
        >
          <div className="flex flex-col gap-2 pt-0.5">
            <div className="flex flex-wrap justify-between items-center gap-2.5">
              <SectionLabel text={`${t('common.level', 'المستوى')} (${t('tasks.soldierRangeMin', 'من')})`} noMargin />
              <Stepper
                value={normalMinLevel}
                min={0}
                max={40}
                formatLabel={v => (v === 0 ? t('common.auto', 'تلقائي') : `Lv.${v}`)}
                onChange={v => setMonsterOption('normal', true, v, undefined)}
              />
            </div>
            <div className="flex flex-wrap justify-between items-center gap-2.5">
              <SectionLabel text={`${t('common.level', 'المستوى')} (${t('tasks.soldierRangeMax', 'إلى')})`} noMargin />
              <Stepper
                value={normalMaxLevel}
                min={0}
                max={40}
                formatLabel={v => (v === 0 ? t('common.auto', 'تلقائي') : `Lv.${v}`)}
                onChange={v => setMonsterOption('normal', true, undefined, v)}
              />
            </div>
          </div>
          {renderMaxSoldierCap()}
          {renderFixedSoldiers()}
        </TaskRow>

        {/* 2) وحوش السحاب (41–50 أو 0 تلقائي — نطاق من/إلى) */}
        <TaskRow
          id="combat_nebula"
          img="/images/combat/nebula_monster.png"
          label={t('tasks.eliteRebels', 'وحوش السحاب')}
          summary={`${formatMonsterRangeSummary(nebulaMinLevel, nebulaMaxLevel)}${capSummarySuffix}`}
          enabled={nebulaEnabled}
          onToggle={v => setMonsterOption('nebula', v)}
          comingSoon={false}
        >
          <div className="flex flex-col gap-2 pt-0.5">
            <div className="flex flex-wrap justify-between items-center gap-2.5">
              <SectionLabel text={`${t('common.level', 'المستوى')} (${t('tasks.soldierRangeMin', 'من')})`} noMargin />
              <Stepper
                value={nebulaMinLevel}
                min={0}
                max={50}
                formatLabel={v => (v === 0 ? t('common.auto', 'تلقائي') : `Lv.${v}`)}
                onChange={v => setMonsterOption('nebula', true, normalizeNebulaStep(v, nebulaMinLevel), undefined)}
              />
            </div>
            <div className="flex flex-wrap justify-between items-center gap-2.5">
              <SectionLabel text={`${t('common.level', 'المستوى')} (${t('tasks.soldierRangeMax', 'إلى')})`} noMargin />
              <Stepper
                value={nebulaMaxLevel}
                min={0}
                max={50}
                formatLabel={v => (v === 0 ? t('common.auto', 'تلقائي') : `Lv.${v}`)}
                onChange={v => setMonsterOption('nebula', true, undefined, normalizeNebulaStep(v, nebulaMaxLevel))}
              />
            </div>
          </div>
          {renderMaxSoldierCap()}
          {renderFixedSoldiers()}
        </TaskRow>

        {/* 3) الأطلال */}
        <TaskRow
          id="combat_ruins"
          img="/images/combat/kesif.png"
          label={t('tasks.ruins', 'الأطلال')}
          summary={(() => {
            const d = RUINS_DURATIONS.find(x => x.sec === ruinsExploreSec) || RUINS_DURATIONS[2]
            return `${t(d.labelKey, d.fallback)} • ${t('tasks.formation', 'تشكيلة')} ${ruinsFormation}`
          })()}
          enabled={ruinsEnabled}
          onToggle={v => updateRuins({ enabled: v })}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
            {/* اختيار التشكيلة المحفوظة الخاصة بالأطلال */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
              <SectionLabel text={t('tasks.formation', 'تشكيلة')} />
              <div className="gap-1.5 sm:gap-2 grid grid-cols-4">
                {FORMATION_SLOTS.map(slot => {
                  const isSelected = ruinsFormation === slot.id
                  return (
                    <button
                      key={slot.id}
                      type="button"
                      onClick={() => updateRuins({ formation: slot.id })}
                      className={clsx('task-res-card', isSelected ? 'selected' : 'unselected')}
                      style={{
                        minHeight: '52px',
                        padding: '7px 4px',
                        borderRadius: '10px',
                        border: isSelected
                          ? '1.5px solid rgba(var(--theme-primary-rgb),0.65)'
                          : '1px solid rgba(255,255,255,0.10)',
                        background: isSelected
                          ? 'rgba(var(--theme-primary-rgb),0.14)'
                          : 'rgba(255,255,255,0.04)',
                        display: 'flex',
                        flexDirection: 'column',
                        alignItems: 'center',
                        justifyContent: 'center',
                        gap: '4px',
                        cursor: 'pointer',
                      }}
                    >
                      <img
                        src={slot.img}
                        alt={`${t('tasks.formation', 'تشكيلة')} ${slot.id}`}
                        style={{ width: '28px', height: '28px', objectFit: 'contain' }}
                      />
                      <span
                        style={{
                          fontSize: '11.5px',
                          fontWeight: isSelected ? 700 : 500,
                          color: isSelected ? 'var(--theme-primary-light)' : '#9ca3af',
                        }}
                      >
                        <span className="sm:hidden">{slot.id}</span>
                        <span className="hidden sm:inline">{t('tasks.formation', 'تشكيلة')} {slot.id}</span>
                      </span>
                    </button>
                  )
                })}
              </div>
            </div>

            {/* مدة المسيرة */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
              <SectionLabel text={t('tasks.marchDuration', 'مدة المسيرة')} />
              <div className="gap-2 grid grid-cols-2 sm:grid-cols-4">
                {RUINS_DURATIONS.map(d => {
                  const isSelected = ruinsExploreSec === d.sec
                  return (
                    <button
                      key={d.sec}
                      type="button"
                      onClick={() => updateRuins({ explore_time: d.sec })}
                      className={clsx('task-troop-btn', isSelected ? 'selected' : 'unselected')}
                      style={{
                        minHeight: '42px',
                        padding: '8px 6px',
                        borderRadius: '9px',
                        border: isSelected
                          ? '1.5px solid rgba(var(--theme-primary-rgb),0.65)'
                          : '1px solid rgba(255,255,255,0.10)',
                        background: isSelected
                          ? 'rgba(var(--theme-primary-rgb),0.14)'
                          : 'rgba(255,255,255,0.04)',
                        color: isSelected ? 'var(--theme-primary-light)' : '#9ca3af',
                        fontSize: '12px',
                        fontWeight: isSelected ? 700 : 500,
                        cursor: 'pointer',
                        fontFamily: 'inherit',
                      }}
                    >
                      {t(d.labelKey, d.fallback)}
                    </button>
                  )
                })}
              </div>
            </div>
          </div>
        </TaskRow>

        {/* 4) حراسة الكنز (بدون حفظ رقم التشكيلة في قاعدة البيانات) */}
        <TaskRow
          id="combat_treasure_escort"
          img="/images/daily/ganimetkaravani.png"
          label={t('tasks.treasureEscort', 'حراسة الكنز')}
          enabled={Boolean(te.enabled)}
          onToggle={v => updateTreasureEscort({ enabled: v })}
          comingSoon={false}
        />
      </div>
    )
  }


  // ─────────────────────────────────────────────────────────────────────────
  // 4. دعم الموارد (Watermill / Resource Support)
  // ─────────────────────────────────────────────────────────────────────────
  if (tab === 'watermill') {
    const wm = (cfg as any).watermill || { enabled: false, resources: ['food', 'wood', 'iron', 'silver', 'crystal'] }
    const selectedRes: string[] = Array.isArray(wm.resources)
      ? wm.resources
      : (typeof wm.types === 'string' && wm.types === 'all'
          ? ['food', 'wood', 'iron', 'silver', 'crystal']
          : (typeof wm.types === 'string' && wm.types ? [wm.types] : ['food', 'wood', 'iron', 'silver', 'crystal']))

    const activeCount = WATERMILL_BOOST_RESOURCES.filter(r => selectedRes.includes(r.key)).length

    const toggleRes = (key: string) => {
      const next = selectedRes.includes(key)
        ? selectedRes.filter(k => k !== key)
        : [...selectedRes, key]
      update('watermill' as any, { resources: next, types: next })
    }

    const selectAll = () => {
      update('watermill' as any, { resources: WATERMILL_BOOST_RESOURCES.map(r => r.key), types: 'all' })
    }

    const deselectAll = () => {
      update('watermill' as any, { resources: [], types: [] })
    }

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
        <TaskRow
          id="watermill"
          img="/images/watermill/uretimbonusust.png"
          label={t('tasks.watermillBonus')}
          openWithToggle
          enabled={Boolean(wm.enabled)}
          onToggle={v => update('watermill' as any, { enabled: v })}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', paddingTop: '4px' }}>
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                marginBottom: '2px',
                flexWrap: 'wrap',
                gap: '6px',
              }}
            >
              <span style={{ fontSize: '12px', fontWeight: 600, color: '#e2e8f0' }}>
                {t('tasks.bonusTypes', 'أنواع المكافآت')} ({activeCount}/{WATERMILL_BOOST_RESOURCES.length})
              </span>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <button
                  type="button"
                  onClick={selectAll}
                  className="task-fountain-btn-select-all"
                >
                  {t('common.selectAll', 'تحديد الكل')}
                </button>
                <button
                  type="button"
                  onClick={deselectAll}
                  className="task-fountain-btn-deselect-all"
                >
                  {t('common.cancelAll', 'إلغاء الكل')}
                </button>
              </div>
            </div>

            {/* شبكة بطاقات الموارد الخمسة */}
            <div className="gap-1.5 sm:gap-2 grid grid-cols-5">
              {WATERMILL_BOOST_RESOURCES.map(r => {
                const isSelected = selectedRes.includes(r.key)
                return (
                  <button
                    key={r.key}
                    type="button"
                    onClick={() => toggleRes(r.key)}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: '5px',
                      minHeight: '58px',
                      padding: '8px 2px',
                      borderRadius: '10px',
                      border: isSelected
                        ? '1.5px solid rgba(var(--theme-primary-rgb),0.6)'
                        : '1px solid rgba(255,255,255,0.08)',
                      background: isSelected
                        ? 'rgba(var(--theme-primary-rgb),0.12)'
                        : 'rgba(255,255,255,0.03)',
                      color: isSelected ? 'var(--theme-primary-light)' : '#9ca3af',
                      cursor: 'pointer',
                      fontFamily: 'inherit',
                    }}
                  >
                    <img
                      src={r.img}
                      alt={t(r.resKey)}
                      style={{
                        width: '30px',
                        height: '30px',
                        objectFit: 'contain',
                        opacity: isSelected ? 1 : 0.45,
                      }}
                      onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
                    />
                    <span style={{ fontSize: '10.5px', fontWeight: isSelected ? 600 : 500, whiteSpace: 'nowrap', maxWidth: '100%', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {t(r.resKey)}
                    </span>
                  </button>
                )
              })}
            </div>
          </div>
        </TaskRow>
      </div>
    )
  }


  // ─────────────────────────────────────────────────────────────────────────
  // 5. مساعدة الموارد (Transport)
  // ─────────────────────────────────────────────────────────────────────────
  if (tab === 'transport') {
    const mm: any = cfg.march_manager || {}
    const tr: any = mm.transport || { enabled: false, target_x: null, target_y: null, resource_ids: [1002, 1003, 1004] }
    const rh: any = mm.resource_help || {
      enabled: Boolean(tr.enabled),
      target_x: tr.target_x ?? null,
      target_y: tr.target_y ?? null,
      resources: 'food,wood,iron',
      keep_reserve: 0,
      respect_target_limit: true,
    }

    const KEY_BY_ID: Record<number, string> = {
      1002: 'food',
      1003: 'wood',
      1004: 'iron',
      1005: 'silver',
      1006: 'crystal',
    }
    const ID_BY_KEY: Record<string, number> = {
      food: 1002,
      wood: 1003,
      iron: 1004,
      silver: 1005,
      mithril: 1005,
      crystal: 1006,
    }

    const parseSelectedIds = (): number[] => {
      if (typeof rh.resources === 'string' && rh.resources.trim()) {
        const ids = rh.resources
          .split(',')
          .map((s: string) => ID_BY_KEY[s.trim().toLowerCase()])
          .filter((n: number | undefined): n is number => typeof n === 'number')
        if (ids.length > 0) return Array.from(new Set(ids))
      }
      if (Array.isArray(tr.resource_ids) && tr.resource_ids.length > 0) {
        return tr.resource_ids.map((n: any) => Number(n)).filter((n: number) => Boolean(KEY_BY_ID[n]))
      }
      return [1002]
    }

    const helpEnabled = Boolean(rh.enabled ?? tr.enabled ?? false)
    const targetX = rh.target_x ?? tr.target_x ?? null
    const targetY = rh.target_y ?? tr.target_y ?? null
    const selectedIds = parseSelectedIds()

    const isXValid = targetX != null && Number(targetX) > 0
    const isYValid = targetY != null && Number(targetY) > 0
    const hasInvalidCoords = helpEnabled && (!isXValid || !isYValid)

    const updateResourceHelp = (
      patch: { enabled?: boolean; target_x?: number | null; target_y?: number | null; resource_ids?: number[] },
      delayMs = 200
    ) => {
      const nextEnabled = patch.enabled !== undefined ? patch.enabled : helpEnabled
      const nextX = patch.target_x !== undefined ? patch.target_x : targetX
      const nextY = patch.target_y !== undefined ? patch.target_y : targetY
      const nextIds = patch.resource_ids !== undefined ? patch.resource_ids : selectedIds
      const cleanIds = nextIds.length > 0 ? nextIds : [1002]
      const resCsv = cleanIds.map(id => KEY_BY_ID[id]).filter(Boolean).join(',')

      const nextValid = nextX != null && Number(nextX) > 0 && nextY != null && Number(nextY) > 0
      if (nextEnabled && nextValid) {
        setCoordsError(false)
      }

      const mmPatch = {
        ...(nextEnabled ? { enabled: true } : {}),
        resource_help: {
          enabled: nextEnabled,
          target_x: nextX,
          target_y: nextY,
          resources: resCsv,
        },
      } as any

      // لا نحفظ تلقائياً إذا كانت الميزة مفعّلة وإحدى الإحداثيات فارغة أو 0
      if (nextEnabled && !nextValid) {
        setDraftConfig(prev => {
          const next = {
            ...prev,
            march_manager: { ...(prev.march_manager || {}), ...mmPatch },
          } as CastleConfig
          draftConfigRef.current = next
          return next
        })
        return
      }

      update('march_manager', mmPatch, delayMs)
    }

    const handleCoordChange = (axis: 'target_x' | 'target_y', raw: string) => {
      // إزالة أي أحرف غير رقمية ومنع الرقم 0 (إزالة الأصفار البادئة)
      const digits = raw.replace(/[^0-9]/g, '').replace(/^0+/, '')
      if (!digits) {
        updateResourceHelp({ [axis]: null }, 250)
        return
      }
      const num = Math.min(1199, Math.max(1, parseInt(digits, 10)))
      updateResourceHelp({ [axis]: num }, 250)
    }

    const toggleHelpResource = (resId: number) => {
      const exists = selectedIds.includes(resId)
      if (exists && selectedIds.length <= 1) return // الإبقاء على مورد واحد على الأقل
      const nextIds = exists
        ? selectedIds.filter(id => id !== resId)
        : [...selectedIds, resId]
      updateResourceHelp({ resource_ids: nextIds }, 150)
    }

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
        <TaskRow
          id="resource_help"
          img="/images/transport/transport.png"
          label={t('tasks.transportResources', 'مساعدة الموارد')}
          openWithToggle
          enabled={helpEnabled}
          onToggle={v => updateResourceHelp({ enabled: v }, 150)}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '12px', paddingTop: '4px' }}>
            {/* إدخال الإحداثيات X و Y (أكبر من 0 فقط) */}
            <div>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: '12px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                  <span style={{ color: '#9ca3af', fontSize: '12px', fontWeight: 700, minWidth: '14px' }}>X</span>
                  <input
                    type="text"
                    inputMode="numeric"
                    pattern="[1-9][0-9]*"
                    placeholder="1 - 1199"
                    value={targetX != null && Number(targetX) > 0 ? String(targetX) : ''}
                    onChange={e => handleCoordChange('target_x', e.target.value)}
                    className="sm:text-sm text-base"
                    style={{
                      width: '100%',
                      height: '32px',
                      minHeight: '32px',
                      padding: '3px 8px',
                      borderRadius: '8px',
                      background: 'rgba(0,0,0,0.35)',
                      border: !isXValid
                        ? '1px solid rgba(239,68,68,0.65)'
                        : '1px solid rgba(255,255,255,0.12)',
                      color: '#f0fdf4',
                      fontFamily: 'monospace',
                      textAlign: 'center',
                      outline: 'none',
                    }}
                  />
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                  <span style={{ color: '#9ca3af', fontSize: '12px', fontWeight: 700, minWidth: '14px' }}>Y</span>
                  <input
                    type="text"
                    inputMode="numeric"
                    pattern="[1-9][0-9]*"
                    placeholder="1 - 1199"
                    value={targetY != null && Number(targetY) > 0 ? String(targetY) : ''}
                    onChange={e => handleCoordChange('target_y', e.target.value)}
                    className="sm:text-sm text-base"
                    style={{
                      width: '100%',
                      height: '32px',
                      minHeight: '32px',
                      padding: '3px 8px',
                      borderRadius: '8px',
                      background: 'rgba(0,0,0,0.35)',
                      border: !isYValid
                        ? '1px solid rgba(239,68,68,0.65)'
                        : '1px solid rgba(255,255,255,0.12)',
                      color: '#f0fdf4',
                      fontFamily: 'monospace',
                      textAlign: 'center',
                      outline: 'none',
                    }}
                  />
                </div>
              </div>

              {(hasInvalidCoords || coordsError) && (
                <div style={{ color: '#f87171', fontSize: '11px', marginTop: '6px' }}>
                  {t('tasks.invalidCoordsWarning')}
                </div>
              )}
            </div>

            {/* اختيار الموارد المراد المساعدة بها */}
            <div>
              <SectionLabel text={t('tasks.resourceType', 'نوع المورد')} />
              <div className="gap-1.5 sm:gap-2 grid grid-cols-5">
                {TRANSPORT_RESOURCES.map(r => (
                  <ResCard
                    key={r.id}
                    img={r.img}
                    label={t(r.resKey)}
                    selected={selectedIds.includes(r.id)}
                    iconSize={26}
                    onClick={() => toggleHelpResource(r.id)}
                  />
                ))}
              </div>
            </div>
          </div>
        </TaskRow>
      </div>
    )
  }


  // ─────────────────────────────────────────────────────────────────────────
  // 7. النشاط اليومي (Daily Activity)
  // ─────────────────────────────────────────────────────────────────────────
  if (tab === 'daily') {
    const fl = cfg.flower || { enabled: false, allow_gold: false }
    const wm = cfg.wonder_merchant || { enabled: false }
    const ms = cfg.material_synthesis || { enabled: false }
    const cw = (cfg as any).cure_wounded || { enabled: false, mode: 'daily' }
    const fe = (cfg as any).forge_equipment || { enabled: false, category: 'weapon' }
    const dt = (cfg as any).daily_train || { enabled: false }
    const ar = (cfg as any).arena || { enabled: false, arena_type: 'kingdom', auto_claim_rewards: true }
    const ht = (cfg as any).hero_trial || { enabled: false }
    const ch = (cfg as any).command_hall || { enabled: false, mode: 'daily', max_rounds: 1, allow_marches: false, auto_claim_rewards: true, auto_upgrade_hall: true }
    const mmDaily: any = cfg.march_manager || {}
    const dailyHuntEnabled = Boolean(mmDaily.daily_hunt?.enabled)
    const dailyGatherEnabled = Boolean(mmDaily.daily_gather?.enabled)

    const toggleDailyMarch = (key: 'daily_hunt' | 'daily_gather') => (enabled: boolean) => {
      update(
        'march_manager',
        {
          ...(enabled ? { enabled: true } : {}),
          [key]: { enabled },
        } as any,
        150
      )
    }

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
        {/* الهجوم على الوحوش (النشاط اليومي - مستوى تلقائي بدون تشكيلة) */}
        <TaskRow
          id="daily_hunt"
          img="/images/combat/monster_all.png"
          label={t('tasks.dailyHunt', 'الهجوم على الوحوش (النشاط اليومي)')}
          enabled={dailyHuntEnabled}
          onToggle={toggleDailyMarch('daily_hunt')}
          comingSoon={false}
        />

        {/* جمع الموارد (النشاط اليومي - مستوى تلقائي) */}
        <TaskRow
          id="daily_gather"
          img="/images/gather/icon_map_mineral_collect.png"
          label={t('tasks.dailyGather', 'جمع الموارد (النشاط اليومي)')}
          enabled={dailyGatherEnabled}
          onToggle={toggleDailyMarch('daily_gather')}
          comingSoon={false}
        />
        {/* مهام التحالف (التبرع لعلوم التحالف) */}
        <TaskRow
          id="alliance"
          img="/images/daily/lonca.png"
          label={t('tasks.allianceTasks', 'مهام التحالف')}
          enabled={Boolean(cfg.alliance?.enabled)}
          onToggle={toggle('alliance')}
          comingSoon={false}
        />

        {/* صيد التحالف (3 جولات يومياً) */}
        <TaskRow
          id="alliance_hunt"
          img="/images/daily/alliance_hunt_tiger.png"
          label={t('tasks.alliance_hunt', 'صيد التحالف')}
          enabled={Boolean(cfg.alliance_hunt?.enabled)}
          onToggle={toggle('alliance_hunt')}
          comingSoon={false}
        />

        {/* مهمة الحيوان (استلام الجوائز والإطعام المجاني) */}
        <TaskRow
          id="pet"
          emoji="🦁"
          img="/images/daily/pet.png"
          label={t('tasks.pet', 'رعاية وجوائز الحيوانات')}
          summary={(() => {
            const p = PET_TARGETS.find(x => x.id === (cfg.pet?.target_pet || 1256)) || PET_TARGETS[5]
            return t(p.labelKey, p.name)
          })()}
          enabled={cfg.pet?.enabled ?? false} onToggle={toggle('pet')}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {/* تفاصيل آلية المهمة وصمام الأمان */}


            {/* الحيوان المستهدف للإطعام المجاني */}
            <div>
              <div className="gap-1.5 sm:gap-2 grid grid-cols-4 md:grid-cols-6 pt-1">
                {PET_TARGETS.map(p => {
                  const isSelected = (cfg.pet?.target_pet === p.id) ||
                                     (!cfg.pet?.target_pet && (p.id as number) === 1256)
                  return (
                    <button
                      key={p.id}
                      type="button"
                      className={clsx(
                        'flex sm:flex-row flex-col items-center gap-1 sm:gap-2 px-1 sm:px-2.5 py-1.5 sm:py-2 rounded-xl min-h-[44px] text-center sm:text-start select-none task-pet-btn',
                        isSelected
                          ? 'border-[1.5px] border-primary-500/80 bg-primary-500/15 text-primary-600 dark:text-primary-300 ring-1 ring-primary-500/40 font-semibold'
                          : 'border border-gray-200 dark:border-white/10 bg-gray-50/70 dark:bg-white/[0.03] text-gray-700 dark:text-gray-300 font-normal'
                      )}
                      onClick={() => update('pet', { target_pet: p.id })}
                      title={t(p.labelKey, p.name)}
                    >
                      <div className="flex justify-center items-center bg-black/5 dark:bg-black/25 p-0.5 rounded-lg w-7 sm:w-8 h-7 sm:h-8 shrink-0">
                        <img
                          src={p.img}
                          alt={p.name}
                          loading="lazy"
                          className="drop-shadow-xs w-full h-full object-contain select-none filter"
                        />
                      </div>
                      <span className="sm:flex-1 w-full sm:w-auto text-[10px] sm:text-xs text-center sm:text-start truncate leading-tight">
                        {t(p.labelKey, p.name)}
                      </span>
                    </button>
                  )
                })}
              </div>
            </div>
          </div>
        </TaskRow>

        {/* نافورة الأمنيات الملكية وبئر الحظ (Trevi Fountain) */}
        {(() => {
          const ft = cfg.fountain || {
            enabled: false,
            resources: ['food', 'wood', 'iron', 'steel', 'silver', 'crystal'],
            gold_times: 0,
          }
          const selectedRes: string[] = Array.isArray(ft.resources) ? ft.resources : []
          const isFountainResSelected = (item: (typeof FOUNTAIN_RESOURCES)[number]) =>
            item.aliases.some(alias => selectedRes.includes(alias))
          const activeResCount = FOUNTAIN_RESOURCES.filter(isFountainResSelected).length

          const toggleRes = (item: (typeof FOUNTAIN_RESOURCES)[number]) => {
            const cleaned = selectedRes.filter(k => !item.aliases.includes(k))
            const next = isFountainResSelected(item)
              ? cleaned
              : [...cleaned, item.key]
            update('fountain', { resources: next })
          }

          const selectAll = () => {
            update('fountain', { resources: FOUNTAIN_RESOURCES.map(r => r.key) })
          }

          const deselectAll = () => {
            update('fountain', { resources: [] })
          }

          const currentGoldTimes = Math.max(0, Number(ft.gold_times) || 0)
          const isGoldAllowed = currentGoldTimes > 0

          const fountainSummary = `${t('tasks.summaryResourcesRatio', '{{active}}/{{total}} موارد', { active: activeResCount, total: FOUNTAIN_RESOURCES.length })} • ${isGoldAllowed ? t('tasks.summaryGoldLimit', { amount: currentGoldTimes }) : t('tasks.summaryFreeOnly', 'مجاني فقط')}`

          return (
            <TaskRow
              id="fountain"
              img="/images/fountain/fountain.png"
              label={t('tasks.fountainOfWishes')}
              summary={fountainSummary}
              enabled={ft.enabled}
              onToggle={toggle('fountain')}
              comingSoon={false}

            >
              <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', paddingTop: '2px' }}>
                {/* ── قسم اختيار الموارد الستة للتمني ── */}
                <div>
                  <div style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginBottom: '6px',
                    flexWrap: 'wrap',
                    gap: '6px',
                  }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <span className={clsx('task-fountain-counter-badge', activeResCount > 0 ? 'active' : 'empty')}>
                        {t('tasks.countOfTotalResources', { active: activeResCount, total: FOUNTAIN_RESOURCES.length })}
                      </span>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                      <button
                        type="button"
                        onClick={selectAll}
                        className="task-fountain-btn-select-all"
                      >
                        {t('common.selectAll')}
                      </button>
                      <button
                        type="button"
                        onClick={deselectAll}
                        className="task-fountain-btn-deselect-all"
                      >
                        {t('common.cancelAll')}
                      </button>
                    </div>
                  </div>

                  {/* شبكة بطاقات الموارد الستة */}
                  <div className="gap-2 grid grid-cols-3 sm:grid-cols-6">
                    {FOUNTAIN_RESOURCES.map(r => {
                      const isSelected = isFountainResSelected(r)
                      return (
                        <button
                          key={r.key}
                          type="button"
                          className={clsx('task-fountain-card', isSelected ? 'selected' : 'unselected')}
                          onClick={() => toggleRes(r)}
                        >
                          <div className={clsx('task-fountain-icon-box', isSelected ? 'selected' : 'unselected')}>
                            <img
                              src={r.img}
                              alt={t(r.resKey)}
                              style={{
                                width: '26px',
                                height: '26px',
                                objectFit: 'contain',
                                opacity: isSelected ? 1 : 0.6,
                              }}
                              onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
                            />
                          </div>
                          <span className={clsx('task-fountain-name', isSelected ? 'selected' : 'unselected')}>
                            {t(r.resKey)}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                </div>

                {/* ── قسم الشراء بالذهب ── */}
                {(() => {
                  const handleToggleGold = (enabled: boolean) => {
                    if (enabled) {
                      update('fountain', {
                        gold_times: Math.max(1, Number(ft.gold_times) || 1),
                      })
                    } else {
                      update('fountain', {
                        gold_times: 0,
                      })
                    }
                  }

                  const setGoldCount = (val: number) => {
                    const count = Math.max(0, val)
                    update('fountain', {
                      gold_times: count,
                    })
                  }

                  return (
                    <div className={clsx('task-fountain-gold-box', isGoldAllowed ? 'enabled' : 'disabled')}>
                      <div className="flex justify-between items-center gap-2.5">
                        <div className="flex items-center gap-2 min-w-0">
                          <img
                            src="/images/fountain/gold.png"
                            alt="Gold"
                            style={{
                              width: '22px',
                              height: '22px',
                              objectFit: 'contain',
                              flexShrink: 0,
                              opacity: isGoldAllowed ? 1 : 0.6,
                            }}
                            onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
                          />
                          <span className={clsx('task-fountain-gold-title', isGoldAllowed ? 'enabled' : 'disabled')}>
                            {t('tasks.allowGoldPurchase')}
                          </span>
                        </div>

                        <Toggle
                          value={isGoldAllowed}
                          onChange={handleToggleGold}
                          size="sm"
                        />
                      </div>

                      {isGoldAllowed && (
                        <div className="flex flex-wrap justify-between items-center gap-2.5 pt-2 border-white/10 border-t">
                          <span className="font-semibold text-xs task-section-label">
                            {t('common.times', 'مرة')}
                          </span>
                          <Stepper
                            value={currentGoldTimes}
                            min={1}
                            max={50}
                            onChange={setGoldCount}
                          />
                        </div>
                      )}
                    </div>
                  )
                })()}
              </div>
            </TaskRow>
          )
        })()}

        {/* إهداء الزهور (النشاط اليومي) */}
        <TaskRow
          id="flower"
          emoji="🌸"
          img="/images/daily/flower.png"
          label={t('tasks.giveFlowers', 'إهداء الزهور (النشاط اليومي)')}
          summary={fl.allow_gold ? t('tasks.summaryWithGold', 'شراء بالذهب') : t('tasks.summaryFreeOnly', 'مجاني فقط')}
          enabled={Boolean(fl.enabled)}
          onToggle={toggle('flower')}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', paddingTop: '2px' }}>
            {/* خيار السماح بالشراء بالذهب (allow_gold) */}
            <div style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: '10px',
              minHeight: '42px',
              padding: '8px 10px',
              background: fl.allow_gold ? 'rgba(245,158,11,0.08)' : 'rgba(255,255,255,0.03)',
              border: fl.allow_gold ? '1px solid rgba(245,158,11,0.25)' : '1px solid rgba(255,255,255,0.06)',
              borderRadius: '10px',
            }}>
              <div>
                <div style={{
                  fontSize: '12px',
                  fontWeight: 600,
                  color: fl.allow_gold ? '#fbbf24' : '#e2e8f0',
                }}>
                  {t('tasks.allowGoldFlower', 'السماح بالشراء بالذهب (10 ذهب) إذا نفدت زهور الحقيبة')}
                </div>
              </div>
              <Toggle
                value={Boolean(fl.allow_gold)}
                onChange={v => update('flower', { allow_gold: v })}
                size="sm"
              />
            </div>
          </div>
        </TaskRow>

        {/* التاجر العجيب (النشاط اليومي) */}
        <TaskRow
          id="wonder_merchant"
          emoji="🏪"
          img="/images/prestige/kacakci.png"
          label={t('tasks.wonderMerchant', 'التاجر العجيب (النشاط اليومي)')}
          enabled={Boolean(wm.enabled)}
          onToggle={toggle('wonder_merchant')}
          comingSoon={false}
        />

        {/* تجميع المواد (النشاط اليومي) */}
        <TaskRow
          id="material_synthesis"
          emoji="⚒️"
          img="/images/daily/material_synthesis.png"
          label={t('tasks.materialSynthesis', 'تجميع المواد (النشاط اليومي)')}
          enabled={Boolean(ms.enabled)}
          onToggle={toggle('material_synthesis')}
          comingSoon={false}
        />

        {/* تصنيع العتاد (النشاط اليومي - Forge Equipment) */}
        <TaskRow
          id="forge_equipment"
          img="/images/daily/forge_equipment.png"
          label={t('tasks.forgeEquipment')}
          summary={(() => {
            const c = EQUIPMENT_CATEGORIES.find(x => x.key === (fe.category || 'weapon')) || EQUIPMENT_CATEGORIES[0]
            return t(c.labelKey)
          })()}
          enabled={Boolean(fe.enabled)}
          onToggle={toggle('forge_equipment' as any)}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', paddingTop: '4px' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px' }}>
              <span style={{ fontSize: '12px', color: '#94a3b8', fontWeight: 500 }}>
                {t('tasks.forgeCategory',"صنف العتاد المطلوب:")}
              </span>
            </div>

            {/* شبكة اختيار الأصناف الستة بأيقوناتها المستخرجة */}
            <div className="gap-2 grid grid-cols-3 sm:grid-cols-6 pt-1">
              {EQUIPMENT_CATEGORIES.map(cat => {
                const isSelected = (fe.category || 'weapon') === cat.key
                return (
                  <button
                    key={cat.key}
                    type="button"
                    onClick={() => update('forge_equipment' as any, { category: cat.key }, 150)}
                    style={{
                      minHeight: '58px',
                      padding: '8px 6px',
                      borderRadius: '10px',
                      border: isSelected ? '1.5px solid rgba(var(--theme-primary-rgb),0.6)' : '1px solid rgba(255,255,255,0.08)',
                      background: isSelected ? 'rgba(var(--theme-primary-rgb),0.12)' : 'rgba(255,255,255,0.03)',
                      color: isSelected ? 'var(--theme-primary-light)' : '#9ca3af',
                      fontSize: '11.5px',
                      fontWeight: isSelected ? 600 : 500,
                      cursor: 'pointer',
                      fontFamily: 'inherit',
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: '5px',
                    }}
                  >
                    <img
                      src={cat.img}
                      alt={t(cat.labelKey)}
                      style={{
                        width: '24px',
                        height: '24px',
                        objectFit: 'contain',
                        opacity: isSelected ? 1 : 0.75,
                      }}
                      onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
                    />
                    <span style={{ fontSize: '11.5px', whiteSpace: 'nowrap' }}>
                      {t(cat.labelKey)}
                    </span>
                  </button>
                )
              })}
            </div>
          </div>
        </TaskRow>

        {/* علاج المصابين (النشاط اليومي) */}
        <TaskRow
          id="cure_wounded"
          emoji="⛺"
          img="/images/daily/cure_wounded.png"
          label={t('tasks.cureWounded', 'علاج المصابين (النشاط اليومي)')}
          summary={cw.mode === 'all' ? t('tasks.summaryAllShort', 'الكل') : t('tasks.summaryDailyShort', 'يومي')}
          enabled={Boolean(cw.enabled)}
          onToggle={toggle('cure_wounded')}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', paddingTop: '4px' }}>
            <div className="flex sm:flex-row flex-col sm:justify-between sm:items-center gap-2">
              <span className="font-medium text-xs task-section-label" style={{ color: '#94a3b8' }}>
                {t('tasks.cureWoundedModeLabel', 'نمط علاج المصابين:')}
              </span>
              <div
                className="sm:inline-flex gap-1.5 grid grid-cols-1 p-1 w-full sm:w-auto"
                style={{ background: 'rgba(255,255,255,0.05)', borderRadius: '10px', border: '1px solid rgba(255,255,255,0.08)' }}
              >
                <button
                  type="button"
                  onClick={() => update('cure_wounded' as any, { mode: 'daily' }, 150)}
                  style={{
                    minHeight: '38px',
                    padding: '6px 10px',
                    borderRadius: '8px',
                    fontSize: '12px',
                    fontWeight: cw.mode !== 'all' ? 600 : 400,
                    background: cw.mode !== 'all' ? 'rgba(59, 130, 246, 0.25)' : 'transparent',
                    border: cw.mode !== 'all' ? '1px solid rgba(59, 130, 246, 0.4)' : '1px solid transparent',
                    color: cw.mode !== 'all' ? '#60a5fa' : '#94a3b8',
                    cursor: 'pointer',
                  }}
                >
                  {t('tasks.cureWoundedModeDaily', '🩺 النشاط اليومي (المتبقي حتى 500)')}
                </button>
                <button
                  type="button"
                  onClick={() => update('cure_wounded' as any, { mode: 'all' }, 150)}
                  style={{
                    minHeight: '38px',
                    padding: '6px 10px',
                    borderRadius: '8px',
                    fontSize: '12px',
                    fontWeight: cw.mode === 'all' ? 600 : 400,
                    background: cw.mode === 'all' ? 'rgba(59, 130, 246, 0.25)' : 'transparent',
                    border: cw.mode === 'all' ? '1px solid rgba(59, 130, 246, 0.4)' : '1px solid transparent',
                    color: cw.mode === 'all' ? '#60a5fa' : '#94a3b8',
                    cursor: 'pointer',
                  }}
                >
                  {t('tasks.cureWoundedModeAll', '🏥 علاج جميع المصابين')}
                </button>
              </div>
            </div>
          </div>
        </TaskRow>

        {/* تدريب جنود النشاط اليومي (Daily Activity Troop Training) */}
        <TaskRow
          id="daily_train"
          img="/images/soldiers/icon_building_training_finish.png"
          label={t('tasks.dailyTrain', 'تدريب جنود النشاط اليومي (250 وحدة Lv.1)')}
          enabled={Boolean(dt.enabled)}
          onToggle={toggle('daily_train' as any)}
          comingSoon={false}
        />


        {/* تحدي الحلبة (Arena Challenge) */}
        <TaskRow
          id="arena"
          emoji="🏟️"
          img="/images/daily/icon_build_121.png"
          label={t('tasks.arena.title', 'تحدي الحلبة')}
          desc={t('tasks.arena.defenseNotice')}
          summary={`${ar.mode === 'per_cycle' ? t('tasks.summaryCycleShort', 'كل دورة') : t('tasks.summaryDailyShort', 'يومي')} • ${ar.arena_type === 'global' ? t('tasks.summaryGlobalShort', 'العالم') : t('tasks.summaryKingdomShort', 'المملكة')}`}
          enabled={Boolean(ar.enabled)}
          onToggle={toggle('arena' as any)}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', paddingTop: '4px' }}>
            <div className="flex sm:flex-row flex-col sm:justify-between sm:items-center gap-2">
              <span className="font-medium text-xs task-section-label" style={{ color: '#94a3b8' }}>
                {t('tasks.arena.modeLabel', 'نمط التنفيذ:')}
              </span>
              <div
                className="sm:inline-flex gap-1.5 grid grid-cols-2 p-1 w-full sm:w-auto"
                style={{ background: 'rgba(255,255,255,0.05)', borderRadius: '10px', border: '1px solid rgba(255,255,255,0.08)' }}
              >
                <button
                  type="button"
                  onClick={() => update('arena' as any, { mode: 'daily' }, 150)}
                  style={{
                    minHeight: '38px',
                    padding: '6px 10px',
                    borderRadius: '8px',
                    fontSize: '12px',
                    fontWeight: ar.mode !== 'per_cycle' ? 600 : 400,
                    background: ar.mode !== 'per_cycle' ? 'rgba(59, 130, 246, 0.25)' : 'transparent',
                    border: ar.mode !== 'per_cycle' ? '1px solid rgba(59, 130, 246, 0.4)' : '1px solid transparent',
                    color: ar.mode !== 'per_cycle' ? '#60a5fa' : '#94a3b8',
                    cursor: 'pointer',
                  }}
                >
                  {t('tasks.arena.modeDaily', 'النشاط اليومي فقط (3/3)')}
                </button>
                <button
                  type="button"
                  onClick={() => update('arena' as any, { mode: 'per_cycle' }, 150)}
                  style={{
                    minHeight: '38px',
                    padding: '6px 10px',
                    borderRadius: '8px',
                    fontSize: '12px',
                    fontWeight: ar.mode === 'per_cycle' ? 600 : 400,
                    background: ar.mode === 'per_cycle' ? 'rgba(59, 130, 246, 0.25)' : 'transparent',
                    border: ar.mode === 'per_cycle' ? '1px solid rgba(59, 130, 246, 0.4)' : '1px solid transparent',
                    color: ar.mode === 'per_cycle' ? '#60a5fa' : '#94a3b8',
                    cursor: 'pointer',
                  }}
                >
                  {t('tasks.arena.modePerCycle', 'تحدي واحد كل دورة')}
                </button>
              </div>
            </div>

            <div className="flex sm:flex-row flex-col sm:justify-between sm:items-center gap-2">
              <span className="font-medium text-xs task-section-label" style={{ color: '#94a3b8' }}>
                {t('tasks.arena.typeLabel', 'نوع الحلبة:')}
              </span>
              <div
                className="sm:inline-flex gap-1.5 grid grid-cols-2 p-1 w-full sm:w-auto"
                style={{ background: 'rgba(255,255,255,0.05)', borderRadius: '10px', border: '1px solid rgba(255,255,255,0.08)' }}
              >
                <button
                  type="button"
                  onClick={() => update('arena' as any, { arena_type: 'kingdom' }, 150)}
                  style={{
                    minHeight: '38px',
                    padding: '6px 10px',
                    borderRadius: '8px',
                    fontSize: '12px',
                    fontWeight: ar.arena_type !== 'global' ? 600 : 400,
                    background: ar.arena_type !== 'global' ? 'rgba(59, 130, 246, 0.25)' : 'transparent',
                    border: ar.arena_type !== 'global' ? '1px solid rgba(59, 130, 246, 0.4)' : '1px solid transparent',
                    color: ar.arena_type !== 'global' ? '#60a5fa' : '#94a3b8',
                    cursor: 'pointer',
                  }}
                >
                  {t('tasks.arena.kingdom', 'حلبة المملكة (يومياً)')}
                </button>
                <button
                  type="button"
                  onClick={() => update('arena' as any, { arena_type: 'global' }, 150)}
                  style={{
                    minHeight: '38px',
                    padding: '6px 10px',
                    borderRadius: '8px',
                    fontSize: '12px',
                    fontWeight: ar.arena_type === 'global' ? 600 : 400,
                    background: ar.arena_type === 'global' ? 'rgba(59, 130, 246, 0.25)' : 'transparent',
                    border: ar.arena_type === 'global' ? '1px solid rgba(59, 130, 246, 0.4)' : '1px solid transparent',
                    color: ar.arena_type === 'global' ? '#60a5fa' : '#94a3b8',
                    cursor: 'pointer',
                  }}
                >
                  {t('tasks.arena.global', 'حلبة العالم (الأحد تلقائياً)')}
                </button>
              </div>
            </div>
          </div>
        </TaskRow>

        {/* كفاءة الجندي (Hero Trial - مهمة النشاط اليومي رقم 25) */}
        <TaskRow
          id="hero_trial"
          emoji="⚔️"
          img="/images/daily/hero_trial.png"
          label={t('tasks.hero_trial.title', 'كفاءة الجندي')}
          enabled={Boolean(ht.enabled)}
          onToggle={toggle('hero_trial' as any)}
          comingSoon={false}
        />

        {/* مهام قاعة القيادة (Command Hall Tasks - مهمة النشاط اليومي رقم 33) */}
        <TaskRow
          id="command_hall"
          emoji="🏛️"
          img="/images/daily/command_hall.png"
          label={t('tasks.command_hall.title', 'مهام قاعة القيادة')}
          summary={`${ch.mode === 'full' ? `${t('tasks.summaryAllShort', 'الكل')}${Number(ch.max_rounds) > 1 ? ` ×${Math.min(5, Number(ch.max_rounds))}` : ''}` : t('tasks.summaryDailyShort', 'يومي')}${ch.allow_marches ? ` • ${t('tasks.summaryMarchesOn', 'مسيرات')}` : ''}`}
          enabled={Boolean(ch.enabled)}
          onToggle={toggle('command_hall' as any)}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', paddingTop: '2px' }}>
            {/* نمط التنفيذ: النشاط اليومي (دورة واحدة يومياً) أو دورة كاملة مستمرة */}
            <div className="flex sm:flex-row flex-col sm:justify-between sm:items-center gap-2">
              <span className="font-semibold text-xs" style={{ color: '#e2e8f0' }}>
                {t('tasks.command_hall.modeLabel', 'نمط التنفيذ')}
              </span>
              <div
                className="sm:inline-flex gap-1.5 grid grid-cols-1 p-1 w-full sm:w-auto"
                style={{ background: 'rgba(255,255,255,0.05)', borderRadius: '10px', border: '1px solid rgba(255,255,255,0.08)' }}
              >
                <button
                  type="button"
                  onClick={() => update('command_hall' as any, { mode: 'daily' }, 150)}
                  style={{
                    minHeight: '38px',
                    padding: '6px 10px',
                    borderRadius: '8px',
                    fontSize: '12px',
                    fontWeight: ch.mode !== 'full' ? 600 : 400,
                    background: ch.mode !== 'full' ? 'rgba(59, 130, 246, 0.25)' : 'transparent',
                    border: ch.mode !== 'full' ? '1px solid rgba(59, 130, 246, 0.4)' : '1px solid transparent',
                    color: ch.mode !== 'full' ? '#60a5fa' : '#94a3b8',
                    cursor: 'pointer',
                  }}
                >
                  {t('tasks.command_hall.modeDaily', 'النشاط اليومي (دورة واحدة يومياً)')}
                </button>
                <button
                  type="button"
                  onClick={() => update('command_hall' as any, { mode: 'full' }, 150)}
                  style={{
                    minHeight: '38px',
                    padding: '6px 10px',
                    borderRadius: '8px',
                    fontSize: '12px',
                    fontWeight: ch.mode === 'full' ? 600 : 400,
                    background: ch.mode === 'full' ? 'rgba(59, 130, 246, 0.25)' : 'transparent',
                    border: ch.mode === 'full' ? '1px solid rgba(59, 130, 246, 0.4)' : '1px solid transparent',
                    color: ch.mode === 'full' ? '#60a5fa' : '#94a3b8',
                    cursor: 'pointer',
                  }}
                >
                  {t('tasks.command_hall.modeFull', 'دورة كاملة مستمرة')}
                </button>
              </div>
            </div>

            {/* عدد الدورات المتتالية في نمط الدورة الكاملة (1 إلى 5) */}
            {ch.mode === 'full' && (
              <div className="flex sm:flex-row flex-col sm:justify-between sm:items-center gap-2">
                <span className="font-semibold text-xs" style={{ color: '#e2e8f0' }}>
                  {t('tasks.command_hall.maxRoundsLabel', 'عدد الدورات المتتالية')}
                </span>
                <div
                  className="inline-flex gap-1 p-1"
                  style={{ background: 'rgba(255,255,255,0.05)', borderRadius: '10px', border: '1px solid rgba(255,255,255,0.08)' }}
                >
                  {[1, 2, 3, 4, 5].map(n => {
                    const activeRounds = Math.max(1, Math.min(5, Number(ch.max_rounds) || 1))
                    const isSelected = activeRounds === n
                    return (
                      <button
                        key={n}
                        type="button"
                        onClick={() => update('command_hall' as any, { max_rounds: n }, 150)}
                        style={{
                          minWidth: '34px',
                          minHeight: '34px',
                          padding: '4px 8px',
                          borderRadius: '8px',
                          fontSize: '12px',
                          fontWeight: isSelected ? 700 : 400,
                          background: isSelected ? 'rgba(59, 130, 246, 0.25)' : 'transparent',
                          border: isSelected ? '1px solid rgba(59, 130, 246, 0.45)' : '1px solid transparent',
                          color: isSelected ? '#60a5fa' : '#94a3b8',
                          cursor: 'pointer',
                        }}
                      >
                        {n}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}

            {/* خيار السماح بالمسير القتالي للمعارك */}
            <div style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: '10px',
              minHeight: '42px',
              padding: '8px 10px',
              background: ch.allow_marches ? 'rgba(239,68,68,0.08)' : 'rgba(255,255,255,0.03)',
              border: ch.allow_marches ? '1px solid rgba(239,68,68,0.25)' : '1px solid rgba(255,255,255,0.06)',
              borderRadius: '10px',
            }}>
              <div>
                <div style={{
                  fontSize: '12px',
                  fontWeight: 600,
                  color: ch.allow_marches ? '#f87171' : '#e2e8f0',
                }}>
                  {t('tasks.command_hall.allowMarches', 'السماح بإرسال فيالق للمهام القتالية عند توفر جنود وطوابير')}
                </div>
              </div>
              <Toggle
                value={Boolean(ch.allow_marches)}
                onChange={v => update('command_hall' as any, { allow_marches: v })}
                size="sm"
              />
            </div>

            {/* خيار الترقية التلقائية لمستوى قاعة القيادة */}
            <div style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: '10px',
              minHeight: '42px',
              padding: '8px 10px',
              background: ch.auto_upgrade_hall !== false ? 'rgba(59,130,246,0.08)' : 'rgba(255,255,255,0.03)',
              border: ch.auto_upgrade_hall !== false ? '1px solid rgba(59,130,246,0.25)' : '1px solid rgba(255,255,255,0.06)',
              borderRadius: '10px',
            }}>
              <div>
                <div style={{
                  fontSize: '12px',
                  fontWeight: 600,
                  color: ch.auto_upgrade_hall !== false ? '#60a5fa' : '#e2e8f0',
                }}>
                  {t('tasks.command_hall.autoUpgradeHall', 'ترقية مستوى قاعة القيادة تلقائياً عند اكتمال النقاط المطلوبة')}
                </div>
              </div>
              <Toggle
                value={Boolean(ch.auto_upgrade_hall !== false)}
                onChange={v => update('command_hall' as any, { auto_upgrade_hall: v })}
                size="sm"
              />
            </div>
          </div>
        </TaskRow>
      </div>
    )
  }

  // ─────────────────────────────────────────────────────────────────────────
  // 8. التطوير والمكافآت (Building)
  // ─────────────────────────────────────────────────────────────────────────
  if (tab === 'building') {
    const bld = cfg.building
    const sk = cfg.skills || { enabled: false, target_skills: [] }
    const sh = cfg.shield || { enabled: false, duration: '8h', allow_gold: false }
    const targetSkills = Array.isArray(sk.target_skills) ? sk.target_skills : []

    const mw = (cfg as any).material_workshop || { enabled: false, selected_materials: DEFAULT_WORKSHOP_MATERIAL_IDS }
    const selectedMaterials: number[] = Array.isArray(mw.selected_materials) && mw.selected_materials.length > 0
      ? mw.selected_materials
      : DEFAULT_WORKSHOP_MATERIAL_IDS

    const toggleMaterial = (id: number) => {
      let next: number[]
      if (selectedMaterials.includes(id)) {
        if (selectedMaterials.length <= 1) {
          return
        }
        next = selectedMaterials.filter((x: number) => x !== id)
      } else {
        next = [...selectedMaterials, id]
      }
      update('material_workshop' as any, { selected_materials: next })
    }

    const selectAllMaterials = () => {
      update('material_workshop' as any, { selected_materials: [...DEFAULT_WORKSHOP_MATERIAL_IDS] })
    }

    const isSkillSelected = (id: string) => {
      if (targetSkills.includes(id)) return true
      if (id === '12008' && (targetSkills.includes('harvest') || targetSkills.includes('warehouse'))) return true
      if (id === '12022' && (targetSkills.includes('gather') || targetSkills.includes('fast_dig'))) return true
      if (id === '13021' && targetSkills.includes('stamina')) return true
      return false
    }

    const toggleLordSkill = (id: string) => {
      const selected = isSkillSelected(id)
      let next: string[]
      if (selected) {
        next = targetSkills.filter(x => x !== id && x !== 'harvest' && x !== 'gather' && x !== 'warehouse' && x !== 'stamina' && x !== 'fast_dig')
      } else {
        next = [...targetSkills, id]
      }
      update('skills', { target_skills: next })
    }

    const filteredSkills = activeSkillCategory === 'all'
      ? LORD_SKILLS
      : LORD_SKILLS.filter(s => s.category === activeSkillCategory)

    const selectAllFilteredSkills = () => {
      const idsToAdd = filteredSkills.map(s => s.id)
      const merged = Array.from(new Set([...targetSkills, ...idsToAdd]))
      update('skills', { target_skills: merged })
    }

    const deselectAllFilteredSkills = () => {
      const idsToRemove = new Set(filteredSkills.map(s => s.id))
      if (activeSkillCategory === 'all' || activeSkillCategory === 'develop') {
        idsToRemove.add('harvest')
        idsToRemove.add('gather')
        idsToRemove.add('warehouse')
        idsToRemove.add('fast_dig')
      }
      if (activeSkillCategory === 'all' || activeSkillCategory === 'auxiliary') {
        idsToRemove.add('stamina')
      }
      const next = targetSkills.filter(x => !idsToRemove.has(x))
      update('skills', { target_skills: next })
    }

    const selectedSkillsCount = LORD_SKILLS.filter(s => isSkillSelected(s.id)).length

    const targetBuildings = bld.target_buildings ?? {
      farm: true,
      sawmill: true,
      iron_mine: true,
      quartz_mine: true,
      hospital: true,
      military_tent: true,
    }

    const toggleTargetBuilding = (key: string) => {
      const current = targetBuildings[key as keyof typeof targetBuildings] ?? true
      const updated = {
        ...targetBuildings,
        [key]: !current,
      }
      update('building', { target_buildings: updated })
    }

    const selectAllBuildings = () => {
      update('building', {
        target_buildings: {
          farm: true,
          sawmill: true,
          iron_mine: true,
          quartz_mine: true,
          hospital: true,
          military_tent: true,
        },
      })
    }

    const deselectAllBuildings = () => {
      update('building', {
        target_buildings: {
          farm: false,
          sawmill: false,
          iron_mine: false,
          quartz_mine: false,
          hospital: false,
          military_tent: false,
        },
      })
    }

    const supportBuildingOptions = [
      { key: 'farm',          nameKey: 'tasks.bldFarm',         bid: '201', img: '/images/gather/map_food.png' },
      { key: 'sawmill',       nameKey: 'tasks.bldSawmill',      bid: '202', img: '/images/gather/map_wood.png' },
      { key: 'iron_mine',     nameKey: 'tasks.bldIronMine',     bid: '203', img: '/images/gather/map_iron.png' },
      { key: 'quartz_mine',   nameKey: 'tasks.bldQuartzMine',   bid: '204', img: '/images/gather/map_silver.png' },
      { key: 'hospital',      nameKey: 'tasks.bldHospital',     bid: '206', img: '/images/development/camps/hospital_tent.png' },
      { key: 'military_tent', nameKey: 'tasks.bldMilitaryTent', bid: '205', img: '/images/development/camps/military_tent.png' },
    ]

    const activeBuildingsCount = Object.values(targetBuildings).filter(Boolean).length

    const toggleBuilding = (v: boolean) => {
      if (!v) {
        // إغلاق القائمة المنسدلة فوراً
        setExpandedTaskId(prev => (prev === 'building' || prev === t('tasks.executeBuilding')) ? null : prev)
        // إلغاء تفعيل البناء العام وكافة المهام والخيارات التابعة له
        update('building', {
          enabled: false,
          upgrade_castle: false,
          speedup_castle: false,
          upgrade_support_buildings: false,
        }, 150)
      } else {
        // تفعيل البناء العام مع القلعة والمباني الموصى بها افتراضياً
        update('building', {
          enabled: true,
          upgrade_castle: true,
          upgrade_support_buildings: true,
        }, 150)
      }
    }

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
        {/* تنفيذ البناء */}
        <TaskRow
          id="building"
          img="/images/development/insaat.png"
          label={t('tasks.executeBuilding')}
          summary={[
            bld.upgrade_castle ? t('tasks.castleOnly') : '',
            bld.speedup_castle ? t('tasks.useSpeedup') : '',
            bld.upgrade_support_buildings ? t('tasks.summaryBuildingsCount', '{{count}} مباني', { count: activeBuildingsCount }) : '',
          ].filter(Boolean).join(' • ') || t('tasks.castleAndSupport')}
          enabled={bld.enabled}
          onToggle={toggleBuilding}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            {/* تنبيه توضيحي بأن إغلاق الرئيسي يغلق الفرعي */}
            <div style={{
              display: 'flex', alignItems: 'center', gap: '6px',
              padding: '6px 10px', borderRadius: '8px',
              background: 'rgba(255,255,255,0.02)',
              border: '1px solid rgba(255,255,255,0.06)',
              fontSize: '11px', color: '#9ca3af',
            }}>
              <span>💡</span>
              <span>{t('tasks.buildingMasterNotice')}</span>
            </div>

            {/* القلعة فقط */}
            <div style={{
              display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px',
              minHeight: '42px', padding: '8px 10px',
              background: bld.upgrade_castle ? 'rgba(var(--theme-primary-rgb),0.06)' : 'rgba(255,255,255,0.02)',
              border: bld.upgrade_castle ? '1px solid rgba(var(--theme-primary-rgb),0.2)' : '1px solid rgba(255,255,255,0.05)',
              borderRadius: '10px',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
                <div style={{
                  width: '28px', height: '28px', borderRadius: '7px',
                  background: 'rgba(255,255,255,0.04)', display: 'flex', alignItems: 'center', justifyContent: 'center',
                  border: '1px solid rgba(255,255,255,0.08)', flexShrink: 0,
                }}>
                  <img src="/images/development/insaat.png" alt="" style={{ width: '18px', height: '18px', objectFit: 'contain' }} />
                </div>
                <div style={{ minWidth: 0 }}>
                  <div style={{ color: '#f0fdf4', fontWeight: 600, fontSize: '12px' }}>{t('tasks.castleOnly')}</div>
                </div>
              </div>
              <Toggle
                value={Boolean(bld.upgrade_castle)}
                onChange={v => {
                  const willHaveActive = v || Boolean(bld.upgrade_support_buildings)
                  update('building', {
                    upgrade_castle: v,
                    speedup_castle: v ? bld.speedup_castle : false,
                    enabled: willHaveActive,
                  })
                  if (!willHaveActive) {
                    setExpandedTaskId(prev => (prev === 'building' || prev === t('tasks.executeBuilding')) ? null : prev)
                  }
                }}
                size="sm"
              />
            </div>

            {/* استخدام التسريع */}
            <div style={{
              display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px',
              minHeight: '42px', padding: '8px 10px',
              background: bld.speedup_castle ? 'rgba(var(--theme-primary-rgb),0.06)' : 'rgba(255,255,255,0.02)',
              border: bld.speedup_castle ? '1px solid rgba(var(--theme-primary-rgb),0.2)' : '1px solid rgba(255,255,255,0.05)',
              borderRadius: '10px',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
                <div style={{
                  width: '28px', height: '28px', borderRadius: '7px',
                  background: 'rgba(255,255,255,0.04)', display: 'flex', alignItems: 'center', justifyContent: 'center',
                  border: '1px solid rgba(255,255,255,0.08)', flexShrink: 0,
                }}>
                  <img src="/images/development/speedup.png" alt="" style={{ width: '18px', height: '18px', objectFit: 'contain' }} />
                </div>
                <div style={{ minWidth: 0 }}>
                  <div style={{ color: '#f0fdf4', fontWeight: 600, fontSize: '12px' }}>{t('tasks.useSpeedup')}</div>
                  <div style={{ color: '#6b7280', fontSize: '10px', marginTop: '1px' }}>{t('tasks.speedupCastleDesc')}</div>
                </div>
              </div>
              <Toggle
                value={Boolean(bld.speedup_castle)}
                onChange={v => {
                  update('building', {
                    speedup_castle: v,
                    ...(v ? { upgrade_castle: true, enabled: true } : {}),
                  })
                }}
                size="sm"
              />
            </div>

            {/* ترقية المعسكرات والمباني الداعمة */}
            <div style={{
              display: 'flex', flexDirection: 'column', gap: '8px',
              padding: '8px 10px',
              background: bld.upgrade_support_buildings ? 'rgba(var(--theme-primary-rgb),0.06)' : 'rgba(255,255,255,0.02)',
              border: bld.upgrade_support_buildings ? '1px solid rgba(var(--theme-primary-rgb),0.2)' : '1px solid rgba(255,255,255,0.05)',
              borderRadius: '10px',
            }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px', minHeight: '28px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
                  <div style={{
                    width: '28px', height: '28px', borderRadius: '7px',
                    background: 'rgba(255,255,255,0.04)', display: 'flex', alignItems: 'center', justifyContent: 'center',
                    border: '1px solid rgba(255,255,255,0.08)', flexShrink: 0,
                  }}>
                    <img src="/images/development/camps/military_tent.png" alt="" style={{ width: '22px', height: '20px', objectFit: 'contain' }} />
                  </div>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ color: '#f0fdf4', fontWeight: 600, fontSize: '12px' }}>{t('tasks.upgradeSupportBuildings')}</div>
                  </div>
                </div>
                <Toggle
                  value={Boolean(bld.upgrade_support_buildings)}
                  onChange={v => {
                    const willHaveActive = v || Boolean(bld.upgrade_castle)
                    update('building', {
                      upgrade_support_buildings: v,
                      enabled: willHaveActive,
                    })
                    if (!willHaveActive) {
                      setExpandedTaskId(prev => (prev === 'building' || prev === t('tasks.executeBuilding')) ? null : prev)
                    }
                  }}
                  size="sm"
                />
              </div>

              {/* شبكة المباني الـ 6 التفاعلية */}
              {bld.upgrade_support_buildings && (
                <div className="task-support-bld-box" style={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '6px',
                  marginTop: '4px',
                  padding: '8px',
                  background: 'rgba(0,0,0,0.3)',
                  borderRadius: '9px',
                  border: '1px solid rgba(255,255,255,0.06)',
                }}>
                  {/* شريط التحكم السريع ومعلومات التفعيل */}
                  <div style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    flexWrap: 'wrap',
                    gap: '6px',
                    paddingBottom: '4px',
                    borderBottom: '1px solid rgba(255,255,255,0.06)',
                  }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                      <span style={{
                        padding: '1px 7px',
                        borderRadius: '8px',
                        background: activeBuildingsCount > 0 ? 'rgba(var(--theme-primary-rgb),0.15)' : 'rgba(239,68,68,0.15)',
                        border: activeBuildingsCount > 0 ? '1px solid rgba(var(--theme-primary-rgb),0.3)' : '1px solid rgba(239,68,68,0.3)',
                        color: activeBuildingsCount > 0 ? '#4ade80' : '#f87171',
                        fontSize: '11px',
                        fontWeight: 600,
                      }}>
                        {t('tasks.activeBuildingsRatio', { active: activeBuildingsCount, total: 6 })}
                      </span>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                      <button
                        type="button"
                        onClick={selectAllBuildings}
                        style={{
                          background: 'rgba(var(--theme-primary-rgb),0.12)',
                          border: '1px solid rgba(var(--theme-primary-rgb),0.25)',
                          borderRadius: '8px',
                          padding: '5px 10px',
                          minHeight: '30px',
                          color: '#86efac',
                          fontSize: '11.5px',
                          fontWeight: 600,
                          cursor: 'pointer',
                          fontFamily: 'inherit',
                        }}
                      >
                        {t('common.selectAll')}
                      </button>
                      <button
                        type="button"
                        onClick={deselectAllBuildings}
                        style={{
                          background: 'rgba(255,255,255,0.04)',
                          border: '1px solid rgba(255,255,255,0.08)',
                          borderRadius: '8px',
                          padding: '5px 10px',
                          minHeight: '30px',
                          color: '#9ca3af',
                          fontSize: '11.5px',
                          fontWeight: 500,
                          cursor: 'pointer',
                          fontFamily: 'inherit',
                        }}
                      >
                        {t('common.cancelAll')}
                      </button>
                    </div>
                  </div>

                  {/* الشبكة التفاعلية للمباني الـ 6 (سطران × 3 أعمدة) */}
                  <div className="gap-1.5 sm:gap-2 grid grid-cols-3">
                    {supportBuildingOptions.map(b => {
                      const isSelected = Boolean(targetBuildings[b.key as keyof typeof targetBuildings] ?? true)
                      return (
                        <button
                          key={b.key}
                          type="button"
                          className={clsx('relative flex flex-col justify-center items-center p-2 rounded-xl min-w-0 cursor-pointer task-support-bld-card', isSelected ? 'selected' : 'unselected')}
                          onClick={() => toggleTargetBuilding(b.key)}
                          style={{
                            background: isSelected
                              ? 'rgba(var(--theme-primary-rgb),0.12)'
                              : 'rgba(255,255,255,0.02)',
                            border: isSelected
                              ? '1.5px solid rgba(var(--theme-primary-rgb),0.45)'
                              : '1px solid rgba(255,255,255,0.06)',
                            opacity: isSelected ? 1 : 0.45,
                            fontFamily: 'inherit',
                          }}
                        >
                          <img
                            src={b.img}
                            alt={t(b.nameKey)}
                            className="w-11 sm:w-12 h-10 sm:h-11 object-contain select-none shrink-0"
                          />

                          <span
                            className="mt-1 w-full text-[11px] sm:text-xs text-center truncate leading-tight task-support-bld-name"
                            style={{
                              color: isSelected ? '#f0fdf4' : '#9ca3af',
                              fontWeight: isSelected ? 600 : 500,
                            }}
                          >
                            {t(b.nameKey)}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                </div>
              )}
            </div>
          </div>
        </TaskRow>

        {/* أبحاث المعهد (البحث الموصى به) */}
        <TaskRow
          id="research"
          img="/images/development/icon_building_research.png"
          label={t('tasks.conductResearch')}
          enabled={Boolean(cfg.research?.enabled)}
          onToggle={toggle('research')}
          comingSoon={false}
        />

        {/* مهارات الأمير (Lord Skills) */}
        <TaskRow
          id="skills"
          img="/images/skills/lord/Develop_8.png"
          label={t('tasks.lordSkills', 'مهارات الأمير')}
          summary={`${selectedSkillsCount} / 16`}
          enabled={Boolean(sk.enabled)}
          onToggle={v => update('skills', { enabled: v })}
          comingSoon={false}
        >
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: '10px',
              paddingTop: '4px',
            }}
          >
            {/* بار التصنيفات وأزرار تحديد الكل */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: '8px',
                borderBottom: '1px solid rgba(255,255,255,0.06)',
                paddingBottom: '8px',
              }}
            >
              {/* تصنيفات المهارات: الكل، قتال، تطوير، دعم */}
              <div style={{ display: 'flex', alignItems: 'center', gap: '5px', flexWrap: 'wrap' }}>
                {[
                  { key: 'all', label: t('common.all', 'الكل'), emoji: '🌟', count: 16 },
                  { key: 'battle', label: t('tasks.skillCategoryBattle', 'قتال'), emoji: '⚔️', count: 6 },
                  { key: 'develop', label: t('tasks.skillCategoryDevelop', 'تطوير'), emoji: '🌾', count: 5 },
                  { key: 'auxiliary', label: t('tasks.skillCategoryAuxiliary', 'دعم'), emoji: '🛡️', count: 5 },
                ].map(cat => {
                  const isActive = activeSkillCategory === cat.key
                  return (
                    <button
                      key={cat.key}
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        setActiveSkillCategory(cat.key as any)
                      }}
                      style={{
                        minHeight: '32px',
                        padding: '5px 10px',
                        fontSize: '11.5px',
                        fontWeight: isActive ? 600 : 400,
                        borderRadius: '8px',
                        border: isActive ? '1px solid rgba(var(--theme-primary-rgb),0.5)' : '1px solid rgba(255,255,255,0.08)',
                        background: isActive ? 'rgba(var(--theme-primary-rgb),0.15)' : 'rgba(255,255,255,0.03)',
                        color: isActive ? 'var(--theme-primary-light)' : '#9ca3af',
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        gap: '4px',
                      }}
                    >
                      <span>{cat.emoji}</span>
                      <span>{cat.label}</span>
                      <span style={{ opacity: 0.7, fontSize: '10px' }}>({cat.count})</span>
                    </button>
                  )
                })}
              </div>

              {/* عداد المهارات المختارة وأزرار التحديد السريع */}
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <span style={{ fontSize: '11px', color: '#9ca3af' }}>
                  ({selectedSkillsCount}/16)
                </span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation()
                    if (!sk.enabled) update('skills', { enabled: true })
                    selectAllFilteredSkills()
                  }}
                  style={{
                    minHeight: '30px',
                    padding: '5px 10px',
                    fontSize: '11.5px',
                    borderRadius: '8px',
                    border: '1px solid rgba(var(--theme-primary-rgb),0.3)',
                    background: 'rgba(var(--theme-primary-rgb),0.08)',
                    color: 'var(--theme-primary-light)',
                    cursor: 'pointer',
                  }}
                >
                  {t('common.selectAll', 'تحديد الكل')}
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation()
                    deselectAllFilteredSkills()
                  }}
                  style={{
                    minHeight: '30px',
                    padding: '5px 10px',
                    fontSize: '11.5px',
                    borderRadius: '8px',
                    border: '1px solid rgba(255,255,255,0.1)',
                    background: 'rgba(255,255,255,0.04)',
                    color: '#9ca3af',
                    cursor: 'pointer',
                  }}
                >
                  {t('common.deselectAll', 'إلغاء الكل')}
                </button>
              </div>
            </div>

            {/* شبكة كروت المهارات */}
            <div className="gap-2 grid grid-cols-3 sm:grid-cols-4 md:grid-cols-5">
              {filteredSkills.map(skill => {
                const selected = isSkillSelected(skill.id)
                return (
                  <button
                    key={skill.id}
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      if (!sk.enabled) update('skills', { enabled: true })
                      toggleLordSkill(skill.id)
                    }}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: '6px',
                      minHeight: '72px',
                      padding: '10px 6px',
                      borderRadius: '10px',
                      border: selected
                        ? '1.5px solid rgba(var(--theme-primary-rgb),0.6)'
                        : '1px solid rgba(255,255,255,0.08)',
                      background: selected
                        ? 'rgba(var(--theme-primary-rgb),0.12)'
                        : 'rgba(255,255,255,0.03)',
                      cursor: 'pointer',
                      position: 'relative',
                    }}
                  >
                    {/* أيقونة المهارة */}
                    <img
                      src={skill.img}
                      alt={t(skill.labelKey)}
                      style={{
                        width: '36px',
                        height: '36px',
                        objectFit: 'contain',
                        filter: selected ? 'none' : 'grayscale(30%) opacity(0.85)',
                      }}
                      onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
                    />

                    {/* اسم المهارة */}
                    <span
                      style={{
                        fontSize: '11px',
                        fontWeight: selected ? 600 : 400,
                        color: selected ? 'var(--theme-primary-light)' : '#9ca3af',
                        textAlign: 'center',
                        lineHeight: '1.2',
                      }}
                    >
                      {t(skill.labelKey)}
                    </span>

                    {/* علامة التحديد الصغيرة */}
                    {selected && (
                      <div
                        style={{
                          position: 'absolute',
                          top: '4px',
                          right: '4px',
                          width: '14px',
                          height: '14px',
                          borderRadius: '50%',
                          background: 'var(--theme-primary)',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          color: '#fff',
                          fontSize: '9px',
                          fontWeight: 'bold',
                        }}
                      >
                        ✓
                      </div>
                    )}
                  </button>
                )
              })}
            </div>
          </div>
        </TaskRow>

        {/* معمل المواد (Material Workshop) — قائمة قابلة للطي والفتح (مغلقة افتراضياً) */}
        <TaskRow
          id="material_workshop"
          img="/images/materials/2003.png"
          label={t('tasks.materialWorkshop', 'معمل المواد')}
          summary={`${selectedMaterials.length} / ${WORKSHOP_MATERIALS.length}`}
          enabled={Boolean(mw.enabled)}
          onToggle={v => update('material_workshop' as any, { enabled: v })}
          comingSoon={false}
        >
          {/* محتوى القائمة القابلة للفتح والغلق (المواد المراد إنتاجها) */}
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: '10px',
              paddingTop: '4px',
            }}
          >
            {/* بار الرأس وزر تحديد الكل */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: '8px',
                borderBottom: '1px solid rgba(255,255,255,0.06)',
                paddingBottom: '8px',
              }}
            >
              <span style={{ fontSize: '12px', color: '#9ca3af' }}>
                {t('tasks.selectedMaterials', 'المواد المراد إنتاجها وتكريرها')}
              </span>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  selectAllMaterials()
                }}
                style={{
                  minHeight: '30px',
                  padding: '5px 10px',
                  fontSize: '11.5px',
                  borderRadius: '8px',
                  border: '1px solid rgba(var(--theme-primary-rgb),0.3)',
                  background: 'rgba(var(--theme-primary-rgb),0.08)',
                  color: 'var(--theme-primary-light)',
                  cursor: 'pointer',
                }}
              >
                {t('common.selectAll', 'تحديد الكل')}
              </button>
            </div>

            {/* شبكة كروت المواد */}
            <div className="gap-2 grid grid-cols-3 sm:grid-cols-4 md:grid-cols-6">
              {WORKSHOP_MATERIALS.map(mat => {
                const selected = selectedMaterials.includes(mat.id)
                return (
                  <button
                    key={mat.id}
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      if (!mw.enabled) update('material_workshop' as any, { enabled: true })
                      toggleMaterial(mat.id)
                    }}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: '6px',
                      minHeight: '70px',
                      padding: '10px 6px',
                      borderRadius: '10px',
                      border: selected
                        ? '1.5px solid rgba(var(--theme-primary-rgb),0.6)'
                        : '1px solid rgba(255,255,255,0.08)',
                      background: selected
                        ? 'rgba(var(--theme-primary-rgb),0.12)'
                        : 'rgba(255,255,255,0.03)',
                      cursor: 'pointer',
                      position: 'relative',
                    }}
                  >
                    {/* أيقونة المادة */}
                    <img
                      src={mat.img}
                      alt={t(mat.labelKey)}
                      style={{
                        width: '36px',
                        height: '36px',
                        objectFit: 'contain',
                        filter: selected ? 'none' : 'grayscale(30%) opacity(0.85)',
                      }}
                      onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
                    />

                    {/* اسم المادة */}
                    <span
                      style={{
                        fontSize: '11px',
                        fontWeight: selected ? 600 : 400,
                        color: selected ? 'var(--theme-primary-light)' : '#9ca3af',
                        textAlign: 'center',
                        lineHeight: '1.2',
                      }}
                    >
                      {t(mat.labelKey)}
                    </span>

                    {/* شارة التحديد */}
                    {selected && (
                      <div
                        style={{
                          position: 'absolute',
                          top: '4px',
                          right: '4px',
                          width: '14px',
                          height: '14px',
                          borderRadius: '50%',
                          background: 'var(--theme-primary)',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          color: '#fff',
                          fontSize: '9px',
                          fontWeight: 'bold',
                        }}
                      >
                        ✓
                      </div>
                    )}
                  </button>
                )
              })}
            </div>
          </div>
        </TaskRow>

        {/* طاقة القلعة (Stamina Management) */}
        {(() => {
          const rawStamina = (cfg.stamina || {}) as Partial<StaminaConfig>
          const staminaCfg = {
            enabled: Boolean(rawStamina.enabled),
            gold_buy_enabled: Boolean(rawStamina.gold_buy_enabled),
            gold_trigger_stamina: typeof rawStamina.gold_trigger_stamina === 'number' ? rawStamina.gold_trigger_stamina : 50,
            gold_buy_stamina_amount: typeof rawStamina.gold_buy_stamina_amount === 'number' ? rawStamina.gold_buy_stamina_amount : 50,
          }

          return (
            <TaskRow
              id="stamina"
              img="/images/daily/dayaniklilik_2.png"
              label={t('tasks.stamina.title', 'طاقة القلعة')}
              summary={staminaCfg.gold_buy_enabled ? t('tasks.summaryGoldLimit', { amount: staminaCfg.gold_trigger_stamina }) : t('tasks.summaryFreeOnly', 'مجاني فقط')}
              enabled={staminaCfg.enabled}
              onToggle={toggle('stamina')}
              comingSoon={false}
            >
              <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', paddingTop: '4px' }}>
                {/* خيار الشراء بالذهب عند نفاذ الحزم المجانية */}
                <div style={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '10px',
                  padding: '9px 11px',
                  background: staminaCfg.gold_buy_enabled ? 'rgba(234, 179, 8, 0.08)' : 'rgba(255,255,255,0.03)',
                  border: staminaCfg.gold_buy_enabled ? '1px solid rgba(234, 179, 8, 0.25)' : '1px solid rgba(255,255,255,0.06)',
                  borderRadius: '10px',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                      <img
                        src="/images/fountain/gold.png"
                        alt=""
                        style={{
                          width: '18px',
                          height: '18px',
                          objectFit: 'contain',
                          opacity: staminaCfg.gold_buy_enabled ? 1 : 0.6,
                        }}
                        onError={e => { (e.target as HTMLImageElement).style.display = 'none' }}
                      />
                      <span style={{
                        fontSize: '12px',
                        fontWeight: 600,
                        color: staminaCfg.gold_buy_enabled ? '#fbbf24' : '#e2e8f0',
                      }}>
                        {t('tasks.stamina.goldBuyEnabledLabel', 'السماح بالشراء بالذهب عند نفاذ الحزم المجانية')}
                      </span>
                    </div>
                    <Toggle
                      value={staminaCfg.gold_buy_enabled}
                      onChange={v => update('stamina', { gold_buy_enabled: v })}
                      size="sm"
                    />
                  </div>

                  {staminaCfg.gold_buy_enabled && (
                    <div style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: '10px',
                      paddingTop: '8px',
                      borderTop: '1px solid rgba(234, 179, 8, 0.12)',
                    }}>
                      {/* سقف الطاقة لتفعيل الشراء بالذهب */}
                      <div className="flex flex-wrap justify-between items-center gap-2.5">
                        <span className="flex-1 min-w-[160px] font-medium text-xs" style={{ color: '#fde68a' }}>
                          {t('tasks.stamina.goldTriggerStaminaLabel', 'سقف الطاقة لتفعيل الشراء بالذهب')}
                        </span>
                        <Stepper
                          value={staminaCfg.gold_trigger_stamina}
                          min={10}
                          max={200}
                          step={10}
                          onChange={v => update('stamina', { gold_trigger_stamina: v })}
                        />
                      </div>

                      {/* كمية الطاقة للشراء في المرة الواحدة */}
                      <div className="flex flex-wrap justify-between items-center gap-2.5">
                        <span className="flex-1 min-w-[160px] font-medium text-xs" style={{ color: '#fde68a' }}>
                          {t('tasks.stamina.goldBuyStaminaAmountLabel', 'كمية الطاقة للشراء في المرة الواحدة')}
                        </span>
                        <Stepper
                          value={staminaCfg.gold_buy_stamina_amount}
                          min={50}
                          max={500}
                          step={50}
                          onChange={v => update('stamina', { gold_buy_stamina_amount: v })}
                        />
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </TaskRow>
          )
        })()}

        {/* الدرع التلقائي (Peace Shield) */}
        <TaskRow
          id="shield"
          img="/images/development/peace_shield.png"
          label={t('tasks.peaceShield')}
          summary={`${sh.duration === '24h' ? t('tasks.hours24') : sh.duration === '3d' ? t('tasks.days3') : t('tasks.hours8')} • ${sh.allow_gold ? t('tasks.summaryWithGold', 'شراء بالذهب') : t('tasks.summaryNoGold', 'بدون ذهب')}`}
          enabled={Boolean(sh.enabled)}
          onToggle={toggle('shield')}
          comingSoon={false}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', paddingTop: '2px' }}>
            {/* مدة الدرع - القائمة المنسدلة */}
            <div>
              <select
                value={sh.duration || '8h'}
                className="sm:text-xs text-base task-shield-select"
                onChange={e => update('shield', { duration: e.target.value as typeof sh.duration })}
                style={{
                  width: '100%',
                  minHeight: '42px',
                  background: 'rgba(255,255,255,0.06)',
                  border: '1px solid rgba(255,255,255,0.15)',
                  borderRadius: '10px',
                  padding: '8px 12px',
                  color: '#f0fdf4',
                  outline: 'none',
                  cursor: 'pointer',
                  fontFamily: 'inherit',
                }}
              >
                <option value="8h" style={{ background: '#111a11', color: '#f0fdf4' }}>
                  {t('tasks.hours8')}
                </option>
                <option value="24h" style={{ background: '#111a11', color: '#f0fdf4' }}>
                  {t('tasks.hours24')}
                </option>
                <option value="3d" style={{ background: '#111a11', color: '#f0fdf4' }}>
                  {t('tasks.days3')}
                </option>
              </select>
            </div>

            {/* خيار السماح بالشراء بالذهب (allow_gold) */}
            <div style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: '10px',
              minHeight: '42px',
              padding: '8px 10px',
              background: sh.allow_gold ? 'rgba(245,158,11,0.08)' : 'rgba(255,255,255,0.03)',
              border: sh.allow_gold ? '1px solid rgba(245,158,11,0.25)' : '1px solid rgba(255,255,255,0.06)',
              borderRadius: '10px',
            }}>
              <div>
                <div style={{
                  fontSize: '12px',
                  fontWeight: 600,
                  color: sh.allow_gold ? '#fbbf24' : '#e2e8f0',
                }}>
                  {t('tasks.buyWithGold')}
                </div>
              </div>
              <Toggle
                value={Boolean(sh.allow_gold)}
                onChange={v => update('shield', { allow_gold: v })}
                size="sm"
              />
            </div>
          </div>
        </TaskRow>
      </div>
    )
  }

  return null
  }

  const transportHasMissingCoords = Boolean(
  coordsError &&
  cfg.march_manager?.resource_help?.enabled &&
  (!cfg.march_manager.resource_help.target_x || cfg.march_manager.resource_help.target_x <= 0 ||
   !cfg.march_manager.resource_help.target_y || cfg.march_manager.resource_help.target_y <= 0)
)

  // صلاحيات المهام المحددة للمستخدم من لوحة المشرف (null = جميع الـ 29 مهمة مفتوحة)
  const allowedTasksSet = useMemo(() => {
    if (castle.allowed_tasks === null || castle.allowed_tasks === undefined) return null
    return new Set<string>(Array.isArray(castle.allowed_tasks) ? castle.allowed_tasks : [])
  }, [castle.allowed_tasks])

  const accordionCtxValue = useMemo(
    () => ({
      expandedTaskId,
      toggleTask: toggleTaskAccordion,
      allowedTasks: allowedTasksSet,
    }),
    [expandedTaskId, allowedTasksSet]
  )

      return (
    <div className="relative space-y-4 w-full task-tab-content-root">
      <div className="space-y-2.5 w-full">
        <TaskTabs
          active={currentTab}
          onChange={handleTabChange}
          errorTab={transportHasMissingCoords ? 'transport' : null}
        />

        {/* AutoSave Status Row — يظهر حصراً واستثنائياً فقط إذا حدث خطأ في الحفظ */}
        {!isBatchMode && saveStatus === 'error' && (
          <div className="flex justify-end items-center px-1 min-h-[20px] text-xs select-none">
            <span className="inline-flex items-center gap-2 font-medium text-[11px] text-rose-400">
              <span>{t('common.saveFailed', 'فشل الحفظ')}{saveErrorMsg ? `: ${saveErrorMsg}` : ''}</span>
              <button
                type="button"
                onClick={() => performSave()}
                className="font-semibold text-rose-300 underline cursor-pointer"
              >
                {t('common.retry', 'إعادة المحاولة')}
              </button>
            </span>
          </div>
        )}

        {/* Compact Single-Row Action Bar for Batch Mode */}
        {isBatchMode && changesCount > 0 && (
          <div className="flex flex-nowrap justify-between items-center gap-2.5 px-3 py-1.5 border rounded-xl w-full text-xs select-none batch-action-bar">
            {/* Target Accounts Count */}
            <div className="flex items-center gap-2 min-w-0 truncate shrink">
              <span className="bg-primary-500 dark:bg-primary-400 rounded-full w-2 h-2 shrink-0" />
              <span className="font-medium text-[11px] sm:text-xs whitespace-nowrap batch-count-text">
                <span className="ml-1 font-bold batch-count-num">   {batchTargetCount}   </span>

                {t('accounts.accountUnit', 'حساب')}
              </span>
            </div>

            {/* Actions: Cancel & Save Button */}
            <div className="flex items-center gap-1 sm:gap-1.5 shrink-0">
              <button
                type="button"
                disabled={isPending}
                onClick={handleCancel}
                className="px-2.5 py-1 rounded-lg font-medium text-[11px] sm:text-xs whitespace-nowrap active:scale-95 cursor-pointer batch-cancel-btn"
              >
                {t('common.cancel', 'إلغاء')}
              </button>

              <button
                type="button"
                disabled={isPending || batchTargetCount === 0}
                onClick={handleSave}
                className={clsx(
                  'flex items-center gap-1.5 px-3 py-1 rounded-lg font-semibold text-[11px] sm:text-xs whitespace-nowrap active:scale-95 batch-lux-btn',
                  !isPending && batchTargetCount > 0
                    ? 'bg-primary-600 text-white cursor-pointer border border-primary-500 dark:border-primary-400/30'
                    : 'bg-gray-100 dark:bg-white/10 text-gray-400 dark:text-gray-500 cursor-not-allowed opacity-60'
                )}
              >
                {isPending ? (
                  <Loader2 size={12} className="text-white animate-spin shrink-0" />
                ) : (
                  <Check size={12} className="stroke-[2.5] text-white shrink-0" />
                )}
                <span>
                  {t('common.save', 'حفظ')} ({changesCount})
                </span>
              </button>
            </div>
          </div>
        )}
      </div>



      <TaskAccordionContext.Provider value={accordionCtxValue}>
        {renderTabContent()}
      </TaskAccordionContext.Provider>
    </div>
  )
}

export const TaskTabContent = React.memo(TaskTabContentInner)
