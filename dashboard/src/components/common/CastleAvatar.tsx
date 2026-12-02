import React, { useEffect, useState } from 'react'
import { clsx } from 'clsx'

export type CastleVisualStatus = 'idle' | 'running' | 'waiting' | 'deploying' | 'disconnected' | 'error'

const VALID_CASTLE_SKINS = new Set<number>([
  0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19,
  20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37,
  38, 39, 40, 41, 42, 43, 44, 46, 47, 48, 50, 51, 52, 53, 54, 55, 56, 57,
  58, 59, 60, 61, 62, 63, 64, 65, 66, 68, 69, 70, 72, 73, 74, 75, 76, 79,
])

/**
 * Resolve the clean inner-city castle image path.
 * Unknown/uninitialized castles (`castleSkin == null`) display castle_00.
 */
export function getCastleSkinSrc(castleSkin?: number | null, useThumb = true): string {
  const skinId =
    typeof castleSkin === 'number' && Number.isFinite(castleSkin) && VALID_CASTLE_SKINS.has(castleSkin)
      ? castleSkin
      : 0
  const padded = String(skinId).padStart(2, '0')
  return useThumb
    ? `/images/castles/inner_thumb/castle_${padded}.webp`
    : `/images/castles/inner/castle_${padded}.png`
}

interface CastleAvatarProps {
  castleId: string
  avatar?: string
  castleSkin?: number | null
  castleLevel?: number
  alt: string
  levelTitle?: string
  status?: CastleVisualStatus
  size?: 'sm' | 'md' | 'lg'
  avatarFrameClassName?: string
}

const FRAMED_SIZES = {
  sm: 'w-11 h-11 sm:w-12 sm:h-12',
  md: 'w-11 h-11 sm:w-13 sm:h-13',
  lg: 'w-14 h-14 sm:w-16 sm:h-16',
} as const

const FRAMELESS_SIZES = {
  sm: 'w-13 h-13 sm:w-15 sm:h-15',
  md: 'w-14 h-14 sm:w-16 sm:h-16',
  lg: 'w-16 h-16 sm:w-20 sm:h-20',
} as const

const CASTLE_DROP_SHADOW: Record<CastleVisualStatus, string> = {
  idle: 'castle-skin-shadow-idle',
  running: 'castle-skin-shadow-running',
  waiting: 'castle-skin-shadow-waiting',
  deploying: 'castle-skin-shadow-deploying',
  disconnected: 'castle-skin-shadow-deploying',
  error: 'castle-skin-shadow-error',
}

function CastleAvatarInner({
  castleId,
  avatar = '',
  castleSkin,
  castleLevel = 0,
  alt,
  levelTitle,
  status = 'idle',
  size = 'md',
  avatarFrameClassName,
}: CastleAvatarProps) {
  const isCustomAvatar = Boolean(
    avatar && (avatar.startsWith('/') || avatar.includes('customAvatar') || avatar.startsWith('http'))
  )
  const customAvatarUrl = isCustomAvatar
    ? avatar.startsWith('http')
      ? avatar
      : `/api/castles/${castleId}/avatar`
    : ''

  const [customFailed, setCustomFailed] = useState(false)
  const [skinStage, setSkinStage] = useState<0 | 1 | 2>(0)

  useEffect(() => {
    setCustomFailed(false)
  }, [customAvatarUrl])

  useEffect(() => {
    setSkinStage(0)
  }, [castleSkin])

  const showCustom = isCustomAvatar && !customFailed
  const skinSrc =
    skinStage === 0
      ? getCastleSkinSrc(castleSkin, true)
      : skinStage === 1
      ? getCastleSkinSrc(castleSkin, false)
      : '/images/castles/inner/castle_00.png'

  return (
    <div className="relative flex-shrink-0">
      {showCustom ? (
        <div
          className={clsx(
            'flex justify-center items-center rounded-xl sm:rounded-2xl overflow-hidden font-black text-base castle-avatar',
            FRAMED_SIZES[size],
            avatarFrameClassName
          )}
        >
          <img
            src={customAvatarUrl}
            alt={alt}
            className="rounded-xl sm:rounded-2xl w-full h-full object-cover select-none"
            onError={() => setCustomFailed(true)}
            loading="lazy"
            decoding="async"
          />
        </div>
      ) : (
        <div className={clsx('relative flex justify-center items-center select-none', FRAMELESS_SIZES[size])}>
          <img
            src={skinSrc}
            alt={alt}
            className={clsx(
              'w-full h-full object-contain select-none castle-skin-img',
              CASTLE_DROP_SHADOW[status]
            )}
            onError={() => {
              setSkinStage(prev => (prev === 0 ? 1 : prev === 1 ? 2 : 2))
            }}
            loading="lazy"
            decoding="async"
          />
        </div>
      )}

      {castleLevel > 0 && (
        <span
          className={clsx(
            'absolute bg-gradient-to-br from-amber-500 to-amber-700 px-1.5 py-0.5 border border-amber-200/60 rounded-full shadow-sm font-black text-[9px] text-white leading-none select-none -end-0.5',
            showCustom ? '-bottom-1' : 'bottom-0'
          )}
          title={levelTitle}
        >
          {castleLevel}
        </span>
      )}
    </div>
  )
}

export const CastleAvatar = React.memo(CastleAvatarInner)
