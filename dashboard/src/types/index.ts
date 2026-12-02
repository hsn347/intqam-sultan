// ════════════════════════════════════════════════════
//  Firebase Types — مشتقة من firebase_schema.json
// ════════════════════════════════════════════════════

export interface Subscription {
  plan_id?: string
  plan_name: string
  status: 'active' | 'expired' | 'suspended' | 'pending_approval'
  started_at: string
  expires_at: string
  days_remaining: number
  months_duration?: number
  max_castles_allowed: number
  current_castles_count: number
  pending_castles_count?: number
  total_castles_count?: number
  allowed_castles_count?: number
  running_castles_count?: number
}

export interface AdminStats {
  totalUsers: number
  activeSubscriptions: number
  pendingUsers: number
  expiredUsers: number
  bannedUsers: number
  totalCastles: number
  allowedCastles: number
  allowedCastlesQuota: number
  runningCastles: number
  activeBots: number
  connectedBots: number
}

export interface PackageTabDef {
  id: string
  label_ar: string
  label_en: string
  label_tr: string
}

export interface PackageTaskCatalogItem {
  key: string
  tab: string
  label_ar: string
  label_en: string
  label_tr: string
}

export interface PackageDefinition {
  id: string
  name_ar: string
  name_en: string
  name_tr: string
  desc_ar?: string
  desc_en?: string
  desc_tr?: string
  color: string
  allowed_tasks: string[]
  is_trial_default: boolean
  is_active: boolean
  sort_order: number
  active_subs_count?: number
  created_at?: string
  updated_at?: string
}

export interface UserSubscriptionSlot {
  id: number
  user_id: string
  package_id: string
  package_name_ar: string
  package_name_en: string
  package_name_tr: string
  package_color: string
  allowed_tasks: string[]
  max_castles: number
  used_castles: number
  free_castles: number
  expires_at: string
  days_remaining: number
  status: 'active' | 'expired' | 'suspended'
  is_valid: boolean
  is_trial?: boolean
  created_at?: string
}

export interface CastlePackageBadge {
  subscription_id: number
  package_id: string
  name_ar: string
  name_en: string
  name_tr: string
  color: string
  expires_at: string
}

export interface CastleRequestedPackage {
  package_id: string
  name_ar: string
  name_en: string
  name_tr: string
  color: string
}

export interface UserRequestedPackageSummary extends CastleRequestedPackage {
  count: number
}

export interface User {
  uid: string
  username: string
  email: string
  phone?: string
  role: 'user' | 'admin' | 'merchant_admin' | string
  tenant_domain?: string
  is_super_admin?: boolean
  is_merchant_admin?: boolean
  created_at: string
  is_banned: boolean
  banned_reason?: string
  subscription: Subscription
  subscriptions?: UserSubscriptionSlot[]
  requested_packages_summary?: UserRequestedPackageSummary[]
}

export interface CastleInfo {
  lord_name: string
  castle_name: string
  server_id: number
  castle_level: number
  lord_power: number
  vip_level: number
  alliance_name: string
  coordinates: { x: number; y: number }
  avatar?: string
  image_id?: number
  castle_skin?: number | null
}

export interface Resources {
  food: number
  wood: number
  iron: number
  silver?: number
  diamond: number
  gold: number
  stamina: number
  unprotected_food?: number
  unprotected_wood?: number
  unprotected_iron?: number
  unprotected_silver?: number
  unprotected_diamond?: number
  safe_food?: number
  safe_wood?: number
  safe_iron?: number
  safe_silver?: number
  safe_diamond?: number
  last_updated: string
}

export type BotState = 'running' | 'idle' | 'error' | 'sealed' | 'paused' | 'pending' | 'disconnected' | 'reconnecting' | 'waiting' | 'deploying'

export interface BotStatus {
  state: BotState
  last_run_time: string
  next_run_time: string
  last_run_message: string
  active_marches: number
  max_marches: number
  last_error: string | null
  // حالة الاتصال الفعلية (connected | disconnected | reconnecting | waiting | idle | sealed)
  conn_state?: string
  conn_message?: string
  conn_updated?: string
  is_sealed?: boolean
  seal_type?: number | null
  seal_reason?: string | null
}

// ─── Task Configs ─────────────────────────────────────
export interface BaseTaskConfig {
  enabled: boolean
}
export type SimpleToggleConfig = BaseTaskConfig

export interface ArenaConfig extends BaseTaskConfig {
  mode?: 'daily' | 'per_cycle'
  arena_type: 'kingdom' | 'global'
  auto_claim_rewards: boolean
}

export interface CommandHallConfig extends BaseTaskConfig {
  mode: 'daily' | 'full'
  max_rounds?: number
  allow_marches: boolean
  allow_snipe?: boolean
  allow_rescue?: boolean
  allow_dialogue?: boolean
  allow_army_group?: boolean
  auto_claim_rewards: boolean
  auto_upgrade_hall: boolean
  min_safety_stamina?: number
}

export interface StaminaConfig {
  enabled: boolean
  gold_buy_enabled: boolean
  gold_trigger_stamina: number
  gold_buy_stamina_amount: number
}

export type EquipmentCategory = 'weapon' | 'clothes' | 'helmet' | 'trousers' | 'shoes' | 'ring'

export interface TrainLevels {
  infantry: number
  cavalry: number
  archers: number
  chariots: number
}

export interface MaterialWorkshopConfig extends BaseTaskConfig {
  selected_materials?: number[]
  materials?: string[]
}

export interface TreasureEscortConfig extends BaseTaskConfig {
  free_refresh: boolean
  formation_id: number
  use_saved_formation: boolean
  use_auto_fill: boolean
  require_full_legion: boolean
  exclude_defend: boolean
}

export interface MarchManagerConfig extends BaseTaskConfig {
  max_duration_minutes?: number
  gather_speed_buff: { enabled: boolean }
  treasure_escort: { enabled: boolean }
  daily_hunt: { enabled: boolean }
  daily_gather: { enabled: boolean }
  explore_ruins: { enabled: boolean; explore_time: number; formation: number }
  resource_help: { enabled: boolean; target_x: number | null; target_y: number | null; resources: string }
  hunt_monsters: { enabled: boolean; monster_type: 'normal' | 'nebula'; monster_level: number }
  gather_resources: { enabled: boolean; resource: string; level: number }
}

export interface PrestigeSubtasks {
  smuggler: boolean
  watermill: boolean
  train: boolean
  fortress: boolean
}

export interface CastleConfig {
  city_harvest: BaseTaskConfig
  research: BaseTaskConfig
  alliance: BaseTaskConfig
  port: BaseTaskConfig
  train: BaseTaskConfig & { levels: TrainLevels }
  pet: BaseTaskConfig & { target_pet: number }
  territory_expansion: BaseTaskConfig
  torch_chest?: BaseTaskConfig
  open_torch_chest?: BaseTaskConfig
  hero_consign?: BaseTaskConfig
  shield: BaseTaskConfig & { duration: '8h' | '24h' | '3d'; allow_gold: boolean }
  flower?: BaseTaskConfig & { allow_gold: boolean }
  wonder_merchant?: BaseTaskConfig
  material_synthesis?: BaseTaskConfig
  cure_wounded?: BaseTaskConfig & { mode: 'daily' | 'all' }
  forge_equipment?: BaseTaskConfig & { category: EquipmentCategory }
  daily_train?: BaseTaskConfig
  daily_quest?: BaseTaskConfig
  mail_rewards?: BaseTaskConfig
  arena?: ArenaConfig
  hero_trial?: SimpleToggleConfig
  command_hall?: CommandHallConfig
  stamina?: StaminaConfig
  skills: BaseTaskConfig & { target_skills: string[] }
  hero_draw: BaseTaskConfig
  treasure_pavilion: BaseTaskConfig
  blacksmith_forge: BaseTaskConfig
  imperial_mausoleum: BaseTaskConfig
  alliance_treasure: BaseTaskConfig & { index?: number }
  daily_luxury_gift: BaseTaskConfig
  vip_gift: BaseTaskConfig
  tactics_hall: BaseTaskConfig & { tactic: string }
  watermill: BaseTaskConfig & { resources?: string[]; types?: string | string[]; allow_shop_buy?: boolean }
  fountain: BaseTaskConfig & { resources: string[]; allow_gold: boolean; gold_times: number; use_gold?: boolean }
  material_workshop?: MaterialWorkshopConfig
  caravan: BaseTaskConfig
  port_delegate: BaseTaskConfig & { shop_item: string }
  savings_bank: BaseTaskConfig & { days: number }
  building: BaseTaskConfig & { upgrade_castle: boolean; speedup_castle: boolean; upgrade_support_buildings: boolean; target_buildings?: Record<string, boolean> }
  prestige: BaseTaskConfig & { subtasks: PrestigeSubtasks }
  march_manager: MarchManagerConfig
  troy_treasure?: BaseTaskConfig & {
    subtasks?: {
      claim_quests?: boolean
      [key: string]: any
    }
  }
  warrior_exchange?: BaseTaskConfig & { count: number }
  gather_boost?: BaseTaskConfig
  gold_gather?: { enabled: boolean; locations: GoldLocation[] }
}

export type BotConfig = CastleConfig


export interface Castle {
  id: string
  castle_id: string
  email: string
  password?: string
  is_active: boolean
  created_at: string
  castle_info: CastleInfo
  resources: Resources
  bot_status: BotStatus
  loop_interval?: number
  config: CastleConfig
  subscription_ids?: number[]
  packages?: CastlePackageBadge[]
  allowed_tasks?: string[] | null
  requested_package_ids?: string[]
  requested_packages?: CastleRequestedPackage[]
}

export const DEFAULT_CASTLE_CONFIG: CastleConfig = {
  // المهام الأولية الستة مفعّلة مع الإضافة الأولية وبقية المهام الاختيارية مغلقة افتراضياً
  city_harvest: { enabled: false },
  research: { enabled: false },
  alliance: { enabled: true },
  port: { enabled: false },
  daily_train: { enabled: false },
  train: { enabled: false, levels: { infantry: 0, cavalry: 0, archers: 0, chariots: 0 } },
  pet: { enabled: true, target_pet: 1251 },
  territory_expansion: { enabled: false },
  torch_chest: { enabled: false },
  open_torch_chest: { enabled: false },
  hero_consign: { enabled: false },
  shield: { enabled: false, duration: '8h', allow_gold: false },
  flower: { enabled: false, allow_gold: false },
  wonder_merchant: { enabled: true },
  material_synthesis: { enabled: true },
  cure_wounded: { enabled: false, mode: 'daily' },
  forge_equipment: { enabled: false, category: 'weapon' },
  daily_quest: { enabled: true },
  mail_rewards: { enabled: true },
  arena: { enabled: true, mode: 'daily', arena_type: 'kingdom', auto_claim_rewards: true },
  hero_trial: { enabled: false },
  command_hall: { enabled: false, mode: 'daily', max_rounds: 1, allow_marches: true, allow_snipe: true, allow_rescue: true, allow_dialogue: true, allow_army_group: true, auto_claim_rewards: true, auto_upgrade_hall: true, min_safety_stamina: 10 },
  stamina: {
    enabled: false,
    gold_buy_enabled: false,
    gold_trigger_stamina: 50,
    gold_buy_stamina_amount: 50,
  },
  skills: { enabled: false, target_skills: [] },
  hero_draw: { enabled: false },
  treasure_pavilion: { enabled: false },
  blacksmith_forge: { enabled: false },
  imperial_mausoleum: { enabled: false },
  alliance_treasure: { enabled: false, index: 1 },
  daily_luxury_gift: { enabled: false },
  vip_gift: { enabled: false },
  tactics_hall: { enabled: false, tactic: 'القلعة الفارغة' },
  watermill: { enabled: false, resources: ['food', 'wood', 'iron', 'silver', 'crystal'], types: 'all', allow_shop_buy: false },
  fountain: { enabled: true, resources: ['food'], allow_gold: false, gold_times: 0 },
  material_workshop: { enabled: false, selected_materials: [200101, 200201, 200301, 200401, 200501, 200601] },
  caravan: { enabled: false },
  port_delegate: { enabled: false, shop_item: 'all' },
  savings_bank: { enabled: false, days: 7 },
  building: { enabled: false, upgrade_castle: false, speedup_castle: false, upgrade_support_buildings: false },
  prestige: {
    enabled: false,
    subtasks: {
      smuggler: false,
      watermill: false,
      train: false,
      fortress: false,
    },
  },
  troy_treasure: {
    enabled: false,
    subtasks: {
      claim_quests: false,
    },
  },
  warrior_exchange: { enabled: false, count: 15 },
  gather_boost: { enabled: false },
  march_manager: {
    enabled: false,
    max_duration_minutes: 20,
    gather_speed_buff: { enabled: false },
    treasure_escort: { enabled: false },
    daily_hunt: { enabled: false },
    daily_gather: { enabled: false },
    explore_ruins: { enabled: false, explore_time: 14400, formation: 1 },
    resource_help: { enabled: false, target_x: null, target_y: null, resources: 'food,wood,iron' },
    hunt_monsters: { enabled: false, monster_type: 'normal', monster_level: 0 },
    gather_resources: { enabled: false, resource: 'wood', level: 0 },
  },
}

export interface CastleLog {
  id: string
  timestamp: string
  step: string
  title: string
  status: 'success' | 'error' | 'warning' | 'info'
  details: Record<string, unknown>
  message: string
}

// ─── UI Types ────────────────────────────────────────
export type Theme = 'dark' | 'light'
export type Language = 'ar' | 'en' | 'tr'

export type TaskTab =
  | 'gather'
  | 'train'
  | 'combat'
  | 'watermill'
  | 'transport'
  | 'daily'
  | 'building'

export interface GoldLocation {
  x: number
  y: number
  alliance_tag?: string
}

export interface StatsCard {
  label: string
  value: string | number
  icon: string
  color: string
  delta?: string
}
